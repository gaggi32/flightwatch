"""Check scheduling: budget and interval maths plus the QTimer loop (SPEC 4).

The maths and the budget ledger in this module are free of Qt so they can be
unit tested; the QTimer loop that drives them comes in session 3 and is kept
separate. All datetimes are timezone-aware; the billing cycle and quiet hours
are computed in the timezone of the ``now`` that is passed in (the user's
local time in the app).
"""

from __future__ import annotations

import calendar
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from flightwatch import db

DEFAULT_MIN_INTERVAL = timedelta(minutes=30)
QUOTA_WARNING_FRACTION = 0.10  # SPEC 5.6: warn when less than 10 % of the budget is left


def local_now() -> datetime:
    return datetime.now().astimezone()


# --- billing cycle --------------------------------------------------------------


def _reset_at(year: int, month: int, billing_day: int, like: datetime) -> datetime:
    """Midnight of the billing day in that month; day 31 means the last day in short months."""
    day = min(billing_day, calendar.monthrange(year, month)[1])
    return datetime(year, month, day, tzinfo=like.tzinfo)


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def cycle_bounds(now: datetime, billing_day: int) -> tuple[datetime, datetime]:
    """Start (inclusive) and end (exclusive) of the billing cycle that contains ``now``."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    billing_day = min(31, max(1, billing_day))
    this_month = _reset_at(now.year, now.month, billing_day, now)
    if now >= this_month:
        start = this_month
        year, month = _shift_month(now.year, now.month, 1)
    else:
        year, month = _shift_month(now.year, now.month, -1)
        start = _reset_at(year, month, billing_day, now)
        year, month = now.year, now.month
    return start, _reset_at(year, month, billing_day, now)


def days_until_reset(now: datetime, billing_day: int) -> int:
    """Whole days until the budget resets, rounded up (a reset later today counts as 1)."""
    _, end = cycle_bounds(now, billing_day)
    seconds = (end - now).total_seconds()
    return max(0, -int(-seconds // 86400))


# --- interval and due checks ---------------------------------------------------


def check_interval(
    now: datetime,
    cycle_end: datetime,
    remaining_budget: int,
    active_pairs: int,
    min_interval: timedelta = DEFAULT_MIN_INTERVAL,
) -> timedelta | None:
    """Time between two checks of each date pair (SPEC 4).

    interval = remaining time in cycle / (remaining budget / active pairs),
    never shorter than ``min_interval``. Only whole rounds over all pairs are
    counted. None means "no checks until the budget resets" (no active pairs,
    or not enough budget left for one more round).
    """
    if active_pairs <= 0:
        return None
    rounds = remaining_budget // active_pairs
    if rounds <= 0:
        return None
    left = max(cycle_end - now, timedelta(0))
    return max(left / rounds, min_interval)


def due_pairs(
    now: datetime,
    last_checked: Mapping[int, datetime | None],
    interval: timedelta | None,
    limit: int | None = None,
) -> list[int]:
    """Date pair ids that are due now, most overdue first (never-checked pairs lead).

    Each overdue pair is returned once, however long it has been: after a
    sleep/wake the app runs the overdue checks once, not a backlog (SPEC 4).
    ``limit`` caps the count, e.g. to the searches left in the budget.
    """
    if interval is None:
        return []
    due = [
        (last, pair_id)
        for pair_id, last in last_checked.items()
        if last is None or last + interval <= now
    ]
    epoch = datetime.min.replace(tzinfo=now.tzinfo)
    due.sort(key=lambda item: (item[0] is not None, item[0] or epoch, item[1]))
    ids = [pair_id for _, pair_id in due]
    return ids if limit is None else ids[: max(0, limit)]


def next_check_at(
    now: datetime, last_checked: Mapping[int, datetime | None], interval: timedelta | None
) -> datetime | None:
    """When the next pair becomes due (``now`` if one is overdue); None if nothing is scheduled."""
    if interval is None or not last_checked:
        return None
    times = [now if last is None else max(now, last + interval) for last in last_checked.values()]
    return min(times)


def check_now_cost(active_pairs: int) -> int:
    """Searches a "Check now" on a watch will spend: one per enabled date pair."""
    return max(0, active_pairs)


# --- quiet hours ---------------------------------------------------------------


def in_quiet_hours(now: datetime, start: time, end: time) -> bool:
    """True inside [start, end) local time; windows may wrap past midnight. start == end: off."""
    if start == end:
        return False
    current = now.timetz().replace(tzinfo=None)
    if start < end:
        return start <= current < end
    return current >= start or current < end


def quiet_hours_end(now: datetime, start: time, end: time) -> datetime | None:
    """When the current quiet window ends (to send the held-alert summary); None if not quiet."""
    if not in_quiet_hours(now, start, end):
        return None
    candidate = now.replace(hour=end.hour, minute=end.minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


# --- budget ledger -------------------------------------------------------------


@dataclass(frozen=True)
class BudgetStatus:
    total: int
    used: int
    cycle_start: datetime
    cycle_end: datetime

    @property
    def remaining(self) -> int:
        return max(0, self.total - self.used)

    @property
    def low(self) -> bool:
        return self.total > 0 and self.remaining < self.total * QUOTA_WARNING_FRACTION


class BudgetLedger:
    """Counts searches in the database against the monthly budget.

    Implements ``serpapi_client.SearchBudget``: a search is recorded before it
    is sent and refused once the cycle's budget is used up. The count restarts
    by itself on the billing day because only searches inside the current
    cycle are counted.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        monthly_budget: int,
        billing_day: int = 1,
        clock: Callable[[], datetime] = local_now,
    ) -> None:
        self._conn = conn
        self.monthly_budget = monthly_budget
        self.billing_day = billing_day
        self._clock = clock

    @property
    def total(self) -> int:
        return self.monthly_budget

    def cycle_start(self) -> datetime:
        return cycle_bounds(self._clock(), self.billing_day)[0]

    def status(self) -> BudgetStatus:
        start, end = cycle_bounds(self._clock(), self.billing_day)
        return BudgetStatus(
            total=self.monthly_budget,
            used=db.searches_used(self._conn, start, end),
            cycle_start=start,
            cycle_end=end,
        )

    def remaining(self) -> int:
        return self.status().remaining

    def reserve(self, watch_id: int | None) -> int | None:
        if self.remaining() <= 0:
            return None
        return db.record_search(self._conn, self._clock(), watch_id)

    def release(self, token: int) -> None:
        db.delete_search(self._conn, token)
