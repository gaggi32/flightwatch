"""Budget and interval maths, quiet hours, catch-up after sleep, budget ledger."""

import sqlite3
from datetime import UTC, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pytest

from flightwatch import db
from flightwatch.scheduler import (
    BudgetLedger,
    check_interval,
    check_now_cost,
    cycle_bounds,
    days_until_reset,
    due_pairs,
    in_quiet_hours,
    next_check_at,
    quiet_hours_end,
)

CET = timezone(timedelta(hours=1))


def at(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, tz: timezone = UTC
) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=tz)


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


# --- billing cycle --------------------------------------------------------------


@pytest.mark.parametrize(
    ("now", "billing_day", "start", "end"),
    [
        (at(2026, 12, 12, 10), 1, at(2026, 12, 1), at(2027, 1, 1)),
        (at(2026, 12, 1, 0), 1, at(2026, 12, 1), at(2027, 1, 1)),  # exactly at reset
        (at(2026, 11, 30, 23, 59), 1, at(2026, 11, 1), at(2026, 12, 1)),
        (at(2026, 12, 12), 15, at(2026, 11, 15), at(2026, 12, 15)),
        (at(2026, 12, 20), 15, at(2026, 12, 15), at(2027, 1, 15)),
        (at(2027, 1, 5), 15, at(2026, 12, 15), at(2027, 1, 15)),  # across new year
        # Day 31 means "last day" in short months.
        (at(2027, 2, 10), 31, at(2027, 1, 31), at(2027, 2, 28)),
        (at(2027, 2, 28, 1), 31, at(2027, 2, 28), at(2027, 3, 31)),
        (at(2028, 2, 29, 1), 30, at(2028, 2, 29), at(2028, 3, 30)),  # leap year
    ],
)
def test_cycle_bounds(now: datetime, billing_day: int, start: datetime, end: datetime) -> None:
    assert cycle_bounds(now, billing_day) == (start, end)


def test_cycle_bounds_use_local_midnight() -> None:
    now = at(2026, 12, 31, 23, 30, tz=CET)  # 22:30 UTC, still December locally
    start, end = cycle_bounds(now, 1)
    assert start == at(2026, 12, 1, tz=CET)
    assert end == at(2027, 1, 1, tz=CET)


def test_cycle_bounds_across_dst() -> None:
    try:
        zurich = ZoneInfo("Europe/Zurich")
    except ZoneInfoNotFoundError:
        pytest.skip("no IANA time zone data on this machine (Windows without tzdata)")
    start, end = cycle_bounds(datetime(2027, 3, 20, 12, tzinfo=zurich), 1)
    assert start == datetime(2027, 3, 1, tzinfo=zurich)
    assert end == datetime(2027, 4, 1, tzinfo=zurich)
    # Same-zone subtraction in Python is wall-clock time; compare real elapsed time.
    assert end.astimezone(UTC) - start.astimezone(UTC) == timedelta(days=31) - timedelta(hours=1)


def test_cycle_bounds_need_aware_time() -> None:
    with pytest.raises(ValueError):
        cycle_bounds(datetime(2026, 1, 1), 1)


def test_days_until_reset() -> None:
    assert days_until_reset(at(2026, 12, 12, 10), 1) == 20  # 19 d 14 h, rounded up
    assert days_until_reset(at(2026, 12, 31, 23), 1) == 1
    assert days_until_reset(at(2026, 12, 1), 1) == 31


# --- interval -------------------------------------------------------------------


def test_interval_spreads_budget_over_cycle() -> None:
    now = at(2026, 12, 1)
    end = at(2026, 12, 31)  # 30 days left
    # 240 searches, 4 pairs: 60 rounds over 30 days -> every 12 hours.
    assert check_interval(now, end, 240, 4) == timedelta(hours=12)


def test_interval_respects_minimum() -> None:
    now = at(2026, 12, 30, 23)
    end = at(2026, 12, 31)  # 1 hour left, plenty of budget
    assert check_interval(now, end, 200, 1) == timedelta(minutes=30)
    assert check_interval(now, end, 200, 1, min_interval=timedelta(minutes=45)) == timedelta(
        minutes=45
    )


def test_interval_uses_whole_rounds_only() -> None:
    now = at(2026, 12, 1)
    end = at(2026, 12, 11)  # 10 days
    # 7 searches, 3 pairs: 2 full rounds -> every 5 days.
    assert check_interval(now, end, 7, 3) == timedelta(days=5)


def test_interval_none_when_nothing_to_do() -> None:
    now, end = at(2026, 12, 1), at(2026, 12, 31)
    assert check_interval(now, end, 240, 0) is None  # no active pairs
    assert check_interval(now, end, 0, 3) is None  # budget used up
    assert check_interval(now, end, 2, 3) is None  # not enough for one round


def test_interval_after_cycle_end_falls_back_to_minimum() -> None:
    assert check_interval(at(2027, 1, 2), at(2027, 1, 1), 10, 1) == timedelta(minutes=30)


def test_interval_grows_as_pairs_are_added() -> None:
    now, end = at(2026, 12, 1), at(2026, 12, 31)
    intervals = [check_interval(now, end, 240, n) for n in (1, 2, 5)]
    assert intervals == [timedelta(hours=3), timedelta(hours=6), timedelta(hours=15)]


def test_check_now_cost() -> None:
    assert check_now_cost(3) == 3
    assert check_now_cost(0) == 0


# --- due checks and sleep/wake catch-up -----------------------------------------


def test_never_checked_pairs_are_due_first() -> None:
    now = at(2026, 12, 12, 12)
    last = {1: now - timedelta(hours=7), 2: None, 3: now - timedelta(hours=9), 4: now}
    assert due_pairs(now, last, timedelta(hours=6)) == [2, 3, 1]


def test_due_pairs_limit_and_no_interval() -> None:
    now = at(2026, 12, 12, 12)
    last = {1: None, 2: None, 3: None}
    assert due_pairs(now, last, timedelta(hours=1), limit=2) == [1, 2]
    assert due_pairs(now, last, timedelta(hours=1), limit=0) == []
    assert due_pairs(now, last, None) == []


def test_wake_from_sleep_runs_each_overdue_check_once() -> None:
    interval = timedelta(hours=2)
    went_to_sleep = at(2026, 12, 12, 22)
    last: dict[int, datetime | None] = {1: went_to_sleep, 2: went_to_sleep - timedelta(hours=1)}

    # The laptop sleeps 10 hours: five intervals missed for each pair.
    woke = went_to_sleep + timedelta(hours=10)
    due = due_pairs(woke, last, interval)
    assert due == [2, 1]  # each pair once, not five times

    for pair_id in due:  # the app runs them and records the time
        last[pair_id] = woke
    assert due_pairs(woke + timedelta(minutes=1), last, interval) == []
    assert next_check_at(woke + timedelta(minutes=1), last, interval) == woke + interval


def test_next_check_at() -> None:
    now = at(2026, 12, 12, 12)
    interval = timedelta(hours=4)
    assert next_check_at(now, {}, interval) is None
    assert next_check_at(now, {1: None}, None) is None
    assert next_check_at(now, {1: None}, interval) == now
    assert next_check_at(now, {1: now - timedelta(hours=10)}, interval) == now  # overdue
    last = {1: now - timedelta(hours=1), 2: now - timedelta(hours=3)}
    assert next_check_at(now, last, interval) == now + timedelta(hours=1)


# --- quiet hours ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("hour", "minute", "quiet"),
    [(21, 59, False), (22, 0, True), (23, 30, True), (0, 0, True), (6, 59, True), (7, 0, False)],
)
def test_quiet_hours_over_midnight(hour: int, minute: int, quiet: bool) -> None:
    now = at(2026, 12, 12, hour, minute, tz=CET)
    assert in_quiet_hours(now, time(22, 0), time(7, 0)) is quiet


def test_quiet_hours_same_day_and_disabled() -> None:
    assert in_quiet_hours(at(2026, 12, 12, 13), time(12), time(14))
    assert not in_quiet_hours(at(2026, 12, 12, 14), time(12), time(14))
    assert not in_quiet_hours(at(2026, 12, 12, 13), time(12), time(12))


def test_quiet_hours_end() -> None:
    start, end = time(22, 0), time(7, 0)
    assert quiet_hours_end(at(2026, 12, 12, 12, tz=CET), start, end) is None
    assert quiet_hours_end(at(2026, 12, 12, 23, tz=CET), start, end) == at(2026, 12, 13, 7, tz=CET)
    assert quiet_hours_end(at(2026, 12, 13, 3, tz=CET), start, end) == at(2026, 12, 13, 7, tz=CET)


# --- budget ledger and reset ----------------------------------------------------


def test_ledger_reserves_until_budget_used(conn: sqlite3.Connection) -> None:
    clock = Clock(at(2026, 12, 12, 10))
    ledger = BudgetLedger(conn, monthly_budget=3, billing_day=1, clock=clock)
    tokens = [ledger.reserve(None) for _ in range(3)]
    assert all(t is not None for t in tokens)
    assert ledger.remaining() == 0
    assert ledger.reserve(None) is None
    assert db.searches_used(conn, at(2026, 12, 1)) == 3

    first = tokens[0]
    assert first is not None
    ledger.release(first)
    assert ledger.remaining() == 1


def test_budget_resets_on_billing_day(conn: sqlite3.Connection) -> None:
    clock = Clock(at(2026, 12, 14, 23, 59))
    ledger = BudgetLedger(conn, monthly_budget=2, billing_day=15, clock=clock)
    assert ledger.reserve(None) is not None
    assert ledger.reserve(None) is not None
    assert ledger.reserve(None) is None
    status = ledger.status()
    assert status.used == 2 and status.remaining == 0 and status.low
    assert status.cycle_end == at(2026, 12, 15)

    clock.now = at(2026, 12, 15, 0, 1)  # billing day: fresh budget
    status = ledger.status()
    assert status.used == 0 and status.remaining == 2
    assert status.cycle_start == at(2026, 12, 15)
    assert ledger.reserve(None) is not None


def test_budget_status_low_threshold(conn: sqlite3.Connection) -> None:
    ledger = BudgetLedger(conn, monthly_budget=100, clock=Clock(at(2026, 12, 12)))
    for _ in range(90):
        ledger.reserve(None)
    assert not ledger.status().low  # exactly 10 % left
    ledger.reserve(None)
    assert ledger.status().low  # 9 % left


def test_budget_change_applies_immediately(conn: sqlite3.Connection) -> None:
    ledger = BudgetLedger(conn, monthly_budget=1, clock=Clock(at(2026, 12, 12)))
    ledger.reserve(None)
    assert ledger.reserve(None) is None
    ledger.monthly_budget = 5
    assert ledger.remaining() == 4
