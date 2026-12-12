"""Read models for the screens: card numbers, interval estimate, CSV export, formatting."""

import csv
import io
import sqlite3
from datetime import UTC, date, datetime, timedelta
from typing import Any

from flightwatch import db, scheduler, summary

NOW = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)


def make_watch(conn: sqlite3.Connection, pairs: int = 2, enabled: bool = True) -> db.Watch:
    watch = db.Watch(
        name="Ecuador",
        origins=["ZRH"],
        destinations=["UIO"],
        enabled=enabled,
        date_pairs=[
            db.DatePair(outbound=date(2027, 7, 3 + 7 * i), return_date=date(2027, 7, 30 - i))
            for i in range(pairs)
        ],
    )
    return db.add_watch(conn, watch, now=NOW - timedelta(days=10))


def add(conn: sqlite3.Connection, watch: db.Watch, pair: int, hours_ago: int, **kw: Any) -> None:
    p = watch.date_pairs[pair]
    assert watch.id is not None and p.id is not None
    check = db.Check(
        watch_id=watch.id, date_pair_id=p.id, checked_at=NOW - timedelta(hours=hours_ago), **kw
    )
    db.add_check(conn, check)


def test_formatting() -> None:
    assert summary.money("CHF", 1234) == "CHF 1'234"
    assert summary.signed_money("CHF", -45) == "−CHF 45"
    assert summary.signed_money("EUR", 12) == "+EUR 12"
    assert summary.duration_text(890) == "14 h 50 min"
    assert summary.duration_text(45) == "45 min"
    assert summary.duration_text(None) == ""
    assert summary.span_text(timedelta(days=2, hours=4, minutes=3)) == "2 d 4 h"
    assert summary.span_text(timedelta(hours=6, minutes=5)) == "6 h 05 min"
    assert summary.span_text(timedelta(hours=3)) == "3 h"
    assert summary.span_text(timedelta(seconds=20)) == "under a minute"
    assert summary.countdown_text(NOW + timedelta(minutes=25), NOW) == "in 25 min"
    assert summary.countdown_text(NOW - timedelta(minutes=1), NOW) == "Due now"
    assert summary.countdown_text(None, NOW) == "Not scheduled"
    assert summary.ago_text(NOW - timedelta(hours=2), NOW) == "2 h ago"
    assert summary.ago_text(None, NOW) == "never"


def test_summary_takes_the_cheapest_pair_and_its_change(conn: sqlite3.Connection) -> None:
    watch = make_watch(conn)
    add(conn, watch, 0, 30, price=900, price_level="typical")
    add(conn, watch, 0, 20, price=880, price_level="typical")
    add(conn, watch, 1, 25, price=1000)
    add(conn, watch, 1, 10, price=850, price_level="low", booking_url="https://example.test/x")
    add(conn, watch, 0, 2, price=870, price_level="typical")
    s = summary.summarize(conn, watch, timedelta(hours=6), NOW)
    assert s.price == 850
    assert s.pair is not None and s.pair.id == watch.date_pairs[1].id
    assert s.change == -150
    assert s.level == "low"
    assert s.booking_url == "https://example.test/x"
    assert s.sparkline == [1000, 850]  # oldest first
    assert s.last_checked == NOW - timedelta(hours=2)
    assert s.last_error is None


def test_summary_without_checks(conn: sqlite3.Connection) -> None:
    watch = make_watch(conn, pairs=1)
    s = summary.summarize(conn, watch, timedelta(hours=6), NOW)
    assert s.price is None
    assert s.change is None
    assert s.sparkline == []
    assert s.next_check == NOW  # never checked: due now


def test_summary_reports_a_failed_last_check(conn: sqlite3.Connection) -> None:
    watch = make_watch(conn, pairs=1)
    add(conn, watch, 0, 5, price=500)
    add(conn, watch, 0, 1, error_kind="network", error="Could not reach SerpApi.")
    s = summary.summarize(conn, watch, timedelta(hours=6), NOW)
    assert s.price == 500
    assert s.change is None  # first price for these dates
    assert s.last_error == "Could not reach SerpApi."


def test_next_check_per_watch(conn: sqlite3.Connection) -> None:
    watch = make_watch(conn, pairs=2)
    for pair in watch.date_pairs:
        assert pair.id is not None
        db.set_pair_checked(conn, pair.id, NOW - timedelta(hours=1))
    watch = db.get_watch(conn, watch.id or 0)  # type: ignore[assignment]
    assert summary.next_check_for(watch, timedelta(hours=4), NOW) == NOW + timedelta(hours=3)
    assert summary.next_check_for(watch, timedelta(hours=4), NOW, paused=True) is None
    assert summary.next_check_for(watch, None, NOW) is None


def test_summaries_lists_every_watch(conn: sqlite3.Connection) -> None:
    make_watch(conn)
    make_watch(conn, enabled=False)
    assert len(summary.summaries(conn, timedelta(hours=6), NOW)) == 2


def test_interval_estimate_counts_new_pairs_and_skips_the_edited_watch(
    conn: sqlite3.Connection,
) -> None:
    edited = make_watch(conn, pairs=2)
    make_watch(conn, pairs=1)
    ledger = scheduler.BudgetLedger(conn, 240, 1, clock=lambda: NOW)
    est = summary.estimate_interval(conn, ledger, NOW, timedelta(minutes=30), new_pairs=3)
    assert est.active_pairs == 6
    est = summary.estimate_interval(
        conn, ledger, NOW, timedelta(minutes=30), new_pairs=3, exclude_watch_id=edited.id
    )
    assert est.active_pairs == 4
    _, end = scheduler.cycle_bounds(NOW, 1)
    assert est.interval == (end - NOW) / (240 // 4)
    assert "4 active date pairs" in est.text()


def test_interval_estimate_texts() -> None:
    assert "Add a date pair" in summary.IntervalEstimate(None, 0, 240).text()
    assert "checks resume after the reset" in summary.IntervalEstimate(None, 300, 240).text()
    text = summary.IntervalEstimate(timedelta(hours=5), 1, 240).text()
    assert text == "With 1 active date pair in all watches, each is checked about every 5 h."


def test_checks_csv(conn: sqlite3.Connection) -> None:
    watch = make_watch(conn, pairs=1)
    add(conn, watch, 0, 3, price=812, price_level="low", airlines=["Iberia", "LATAM"], stops=1)
    add(conn, watch, 0, 1, error_kind="network", error="Could not reach SerpApi.")
    checks = db.recent_checks(conn, watch.id or 0)
    rows = list(csv.reader(io.StringIO(summary.checks_csv(watch, checks))))
    assert rows[0] == summary.CSV_HEADER
    assert len(rows) == 3
    failed, ok = rows[1], rows[2]
    assert failed[-1] == "Could not reach SerpApi."
    assert ok[1:5] == ["2027-07-03", "2027-07-30", "812", "CHF"]
    assert ok[8] == "Iberia; LATAM"
