"""Read models and text formatting for the screens (SPEC 7). No Qt here.

The dashboard cards, the watch detail page and the add/edit dialog get their
numbers from here, so the logic behind them is unit tested without a
display: best current price per watch, change since the last check,
sparkline values, next check per watch, the live interval estimate and the
CSV export.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from flightwatch import db, scheduler
from flightwatch.checker import Rule

SPARKLINE_POINTS = 30

RULE_LABELS: dict[str, str] = {
    Rule.TARGET: "Target price",
    Rule.DROP: "Price drop",
    Rule.LOW_LEVEL: "Google says low",
    Rule.ALL_TIME_LOW: "All-time low",
    Rule.RISE: "Price rise",
    Rule.QUOTA_LOW: "Budget low",
    Rule.QUOTA_EXHAUSTED: "Out of searches",
    Rule.INVALID_KEY: "Invalid key",
    Rule.FAILURES: "Checks failing",
    "summary": "Quiet-hours summary",
}
ERROR_RULE_NAMES = frozenset(
    {Rule.QUOTA_LOW, Rule.QUOTA_EXHAUSTED, Rule.INVALID_KEY, Rule.FAILURES}
)

CABIN_LABELS = {1: "Economy", 2: "Premium economy", 3: "Business", 4: "First"}
STOPS_LABELS = {
    0: "Any number of stops",
    1: "Nonstop only",
    2: "1 stop or fewer",
    3: "2 stops or fewer",
}


# --- formatting -------------------------------------------------------------------


def money(currency: str, amount: int) -> str:
    """ "CHF 1'234" (Swiss style thousands, prices are whole numbers)."""
    return f"{currency} {amount:,}".replace(",", "'")


def signed_money(currency: str, amount: int) -> str:
    sign = "+" if amount > 0 else "−" if amount < 0 else "±"
    return f"{sign}{money(currency, abs(amount))}"


def duration_text(minutes: int | None) -> str:
    if minutes is None:
        return ""
    hours, mins = divmod(minutes, 60)
    return f"{hours} h {mins:02d} min" if hours else f"{mins} min"


def span_text(delta: timedelta) -> str:
    """A rough length of time: "2 d 4 h", "6 h 10 min", "25 min", "under a minute"."""
    seconds = int(delta.total_seconds())
    if seconds < 60:
        return "under a minute"
    minutes = seconds // 60
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h" if hours else f"{days} d"
    if hours:
        return f"{hours} h {mins:02d} min" if mins else f"{hours} h"
    return f"{mins} min"


def countdown_text(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "Not scheduled"
    if at <= now:
        return "Due now"
    return f"in {span_text(at - now)}"


def ago_text(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "never"
    delta = now - at
    if delta < timedelta(minutes=1):
        return "just now"
    return f"{span_text(delta)} ago"


def local_time_text(at: datetime) -> str:
    return at.astimezone().strftime("%d %b %Y, %H:%M")


# --- dashboard cards ------------------------------------------------------------------


@dataclass
class WatchSummary:
    """Everything one dashboard card shows."""

    watch: db.Watch
    price: int | None = None  # best latest price over the active date pairs
    pair: db.DatePair | None = None  # the date pair with that price
    change: int | None = None  # that pair's change since its previous successful check
    level: str | None = None  # Google price level of that check
    booking_url: str | None = None
    sparkline: list[int] = field(default_factory=list)  # oldest first
    last_checked: datetime | None = None
    next_check: datetime | None = None
    last_error: str | None = None  # the newest check failed with this message

    @property
    def currency(self) -> str:
        return self.watch.currency


def _pair_prices(conn: sqlite3.Connection, pair_id: int, limit: int) -> list[sqlite3.Row]:
    """Successful checks of one pair, newest first."""
    return conn.execute(
        "SELECT id, price, price_level, booking_url FROM checks "
        "WHERE date_pair_id = ? AND error_kind IS NULL AND price IS NOT NULL "
        "ORDER BY checked_at DESC, id DESC LIMIT ?",
        (pair_id, limit),
    ).fetchall()


def next_check_for(
    watch: db.Watch, interval: timedelta | None, now: datetime, *, paused: bool = False
) -> datetime | None:
    if paused:
        return None
    last = {p.id: p.last_checked_at for p in watch.active_pairs if p.id is not None}
    return scheduler.next_check_at(now, last, interval)


def summarize(
    conn: sqlite3.Connection,
    watch: db.Watch,
    interval: timedelta | None,
    now: datetime,
    *,
    paused: bool = False,
) -> WatchSummary:
    summary = WatchSummary(watch=watch)
    pairs = watch.active_pairs or watch.date_pairs
    best: tuple[int, db.DatePair, list[sqlite3.Row]] | None = None
    for pair in pairs:
        if pair.id is None:
            continue
        rows = _pair_prices(conn, pair.id, SPARKLINE_POINTS)
        if rows and (best is None or rows[0]["price"] < best[0]):
            best = (rows[0]["price"], pair, rows)
    if best is not None:
        price, pair, rows = best
        summary.price = price
        summary.pair = pair
        summary.level = rows[0]["price_level"]
        summary.booking_url = rows[0]["booking_url"]
        summary.sparkline = [r["price"] for r in reversed(rows)]
        if len(rows) > 1:
            summary.change = price - rows[1]["price"]
    newest = db.recent_checks(conn, watch.id or 0, limit=1)
    if newest:
        summary.last_checked = newest[0].checked_at
        if newest[0].failed:
            summary.last_error = newest[0].error or "The last check failed."
        if summary.booking_url is None:
            summary.booking_url = newest[0].booking_url
    summary.next_check = next_check_for(watch, interval, now, paused=paused)
    return summary


def summaries(
    conn: sqlite3.Connection, interval: timedelta | None, now: datetime, *, paused: bool = False
) -> list[WatchSummary]:
    return [summarize(conn, w, interval, now, paused=paused) for w in db.list_watches(conn)]


# --- add/edit dialog: live interval estimate ----------------------------------------------


@dataclass(frozen=True)
class IntervalEstimate:
    interval: timedelta | None
    active_pairs: int
    remaining: int

    def text(self) -> str:
        if self.active_pairs == 0:
            return "Add a date pair to see how often it will be checked."
        if self.interval is None:
            return (
                f"{self.active_pairs} active date pairs need more searches than the "
                f"{self.remaining} left this cycle: checks resume after the reset."
            )
        pairs = (
            "1 active date pair"
            if self.active_pairs == 1
            else f"{self.active_pairs} active date pairs"
        )
        return (
            f"With {pairs} in all watches, each is checked about every {span_text(self.interval)}."
        )


def estimate_interval(
    conn: sqlite3.Connection,
    ledger: scheduler.BudgetLedger,
    now: datetime,
    min_interval: timedelta,
    *,
    new_pairs: int,
    exclude_watch_id: int | None = None,
) -> IntervalEstimate:
    """The check interval if a watch with ``new_pairs`` active pairs is saved.

    ``exclude_watch_id`` is the watch being edited: its stored pairs are
    replaced by ``new_pairs``.
    """
    others = sum(
        len(w.active_pairs)
        for w in db.list_watches(conn, enabled_only=True)
        if w.id != exclude_watch_id
    )
    total = others + max(0, new_pairs)
    budget = ledger.status()
    interval = scheduler.check_interval(
        now, budget.cycle_end, budget.remaining, total, min_interval
    )
    return IntervalEstimate(interval=interval, active_pairs=total, remaining=budget.remaining)


# --- watch detail: CSV export --------------------------------------------------------------

CSV_HEADER = [
    "checked_at",
    "outbound",
    "return",
    "price",
    "currency",
    "price_level",
    "typical_low",
    "typical_high",
    "airlines",
    "stops",
    "duration_minutes",
    "booking_url",
    "error",
]


def checks_csv(watch: db.Watch, checks: Iterable[db.Check]) -> str:
    """The checks as CSV text (UTF-8, comma separated, ISO timestamps in UTC)."""
    pairs = {p.id: p for p in watch.date_pairs}
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_HEADER)
    for check in checks:
        pair = pairs.get(check.date_pair_id)
        writer.writerow(
            [
                db.to_db_time(check.checked_at),
                pair.outbound.isoformat() if pair else "",
                pair.return_date.isoformat() if pair and pair.return_date else "",
                "" if check.price is None else check.price,
                watch.currency,
                check.price_level or "",
                "" if check.typical_low is None else check.typical_low,
                "" if check.typical_high is None else check.typical_high,
                "; ".join(check.airlines),
                "" if check.stops is None else check.stops,
                "" if check.duration_minutes is None else check.duration_minutes,
                check.booking_url or "",
                check.error or "",
            ]
        )
    return out.getvalue()
