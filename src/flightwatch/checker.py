"""Runs one check and decides which alert rules fire (SPEC 5).

``evaluate`` is pure: given the result of a search (or its error), what is
known about the past and the budget, it returns the alerts that should fire.
``run_check`` wires it to the SerpApi client and the database. No Qt here.

Deduplication: every alert has a dedup key and the database refuses a second
alert with the same key. For price rules the key is rule + date pair + price,
so the same rule, date pair and price never alert twice. Error alerts use
keys that fire once per incident (per billing cycle, per failure streak).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from flightwatch import db
from flightwatch.config import AlertRules
from flightwatch.serpapi_client import (
    ErrorKind,
    SearchBudget,
    SearchQuery,
    SearchResult,
    SerpApiError,
)

FAILURE_STREAK_ALERT = 3  # SPEC 5.6: 3 failed checks in a row


class Rule(StrEnum):
    TARGET = "target"
    DROP = "drop"
    LOW_LEVEL = "low_level"
    ALL_TIME_LOW = "all_time_low"
    RISE = "rise"
    QUOTA_LOW = "quota_low"
    QUOTA_EXHAUSTED = "quota_exhausted"
    INVALID_KEY = "invalid_key"
    FAILURES = "failures"


ERROR_RULES = frozenset({Rule.QUOTA_LOW, Rule.QUOTA_EXHAUSTED, Rule.INVALID_KEY, Rule.FAILURES})


class Budget(SearchBudget, Protocol):
    """What the checker needs from the budget ledger (``scheduler.BudgetLedger``)."""

    @property
    def total(self) -> int: ...

    def remaining(self) -> int: ...

    def cycle_start(self) -> datetime: ...


class SearchClient(Protocol):
    def search(self, query: SearchQuery, *, watch_id: int | None = None) -> SearchResult: ...


@dataclass(frozen=True)
class AlertCandidate:
    rule: Rule
    dedup_key: str
    title: str
    message: str
    price: int | None = None
    url: str | None = None


@dataclass(frozen=True)
class CheckContext:
    """Everything ``evaluate`` looks at. ``result`` or ``error_kind`` is set, not both."""

    watch_name: str
    route: str
    currency: str
    rules: AlertRules
    date_pair_id: int
    dates: str
    history: db.History
    result: SearchResult | None = None
    error_kind: ErrorKind | None = None
    check_id: int = 0
    budget_total: int = 0
    budget_remaining: int = 0
    cycle_start: datetime | None = None
    last_success_check_id: int = 0  # newest successful check (any watch) before this one
    watch_id: int = 0


def _money(currency: str, amount: int) -> str:
    return f"{currency} {amount:,}".replace(",", "'")


def _price_alerts(ctx: CheckContext) -> list[AlertCandidate]:
    result = ctx.result
    if result is None or result.price is None:
        return []
    price = result.price
    rules, hist = ctx.rules, ctx.history
    out: list[AlertCandidate] = []
    details = ctx.dates
    if result.airlines:
        details += " · " + ", ".join(result.airlines)

    def add(rule: Rule, headline: str) -> None:
        out.append(
            AlertCandidate(
                rule=rule,
                dedup_key=f"{rule}:{ctx.date_pair_id}:{price}",
                title=f"{ctx.route}: {_money(ctx.currency, price)}",
                message=f"{headline}\n{ctx.watch_name} · {details}",
                price=price,
                url=result.booking_url,
            )
        )

    # 1. At or below target; again only if it drops further.
    target = rules.target_price if rules.target_enabled else None
    lower_than_before = hist.target_alerted_low is None or price < hist.target_alerted_low
    if target is not None and price <= target and lower_than_before:
        add(Rule.TARGET, f"At or below your target of {_money(ctx.currency, target)}")

    # 2. Drop of X since the last check, or X % below the lowest price seen.
    if rules.drop_enabled:
        reasons: list[str] = []
        if (
            rules.drop_amount
            and hist.last_price is not None
            and hist.last_price - price >= rules.drop_amount
        ):
            reasons.append(f"Down {_money(ctx.currency, hist.last_price - price)} since last check")
        if (
            rules.drop_percent
            and hist.pair_low is not None
            and price <= hist.pair_low * (1 - rules.drop_percent / 100)
        ):
            pct = (hist.pair_low - price) / hist.pair_low * 100
            reasons.append(f"{pct:.0f}% below the lowest price seen so far")
        if reasons:
            add(Rule.DROP, "; ".join(reasons))

    # 3. Google says "low", only on the change to low.
    if rules.low_level_enabled and result.price_level == "low" and hist.last_level != "low":
        add(Rule.LOW_LEVEL, "Google rates this price as low")

    # 4. New all-time low for the watch (needs at least one earlier price).
    if rules.all_time_low_enabled and hist.watch_low is not None and price < hist.watch_low:
        add(Rule.ALL_TIME_LOW, f"New all-time low (was {_money(ctx.currency, hist.watch_low)})")

    # 5. Rise of X since the last check ("book soon").
    if (
        rules.rise_enabled
        and rules.rise_amount
        and hist.last_price is not None
        and price - hist.last_price >= rules.rise_amount
    ):
        add(Rule.RISE, f"Up {_money(ctx.currency, price - hist.last_price)}: consider booking soon")

    return out


def _error_alerts(ctx: CheckContext) -> list[AlertCandidate]:
    if not ctx.rules.errors_enabled:
        return []
    out: list[AlertCandidate] = []
    cycle = ctx.cycle_start.date().isoformat() if ctx.cycle_start else "?"

    if ctx.budget_total > 0 and ctx.budget_remaining < ctx.budget_total * 0.10:
        out.append(
            AlertCandidate(
                rule=Rule.QUOTA_LOW,
                dedup_key=f"{Rule.QUOTA_LOW}:{cycle}",
                title="FlightWatch: search budget almost used up",
                message=(
                    f"{ctx.budget_remaining} of {ctx.budget_total} searches left this cycle. "
                    "Checks will slow down until the reset."
                ),
            )
        )

    if ctx.error_kind == ErrorKind.QUOTA_EXHAUSTED:
        out.append(
            AlertCandidate(
                rule=Rule.QUOTA_EXHAUSTED,
                dedup_key=f"{Rule.QUOTA_EXHAUSTED}:{cycle}",
                title="FlightWatch: SerpApi searches used up",
                message="Your SerpApi account has no searches left. Checks are paused.",
            )
        )

    if ctx.error_kind == ErrorKind.INVALID_KEY:
        # Once per run of failures: re-arms after any successful check.
        out.append(
            AlertCandidate(
                rule=Rule.INVALID_KEY,
                dedup_key=f"{Rule.INVALID_KEY}:{ctx.last_success_check_id}",
                title="FlightWatch: SerpApi key rejected",
                message="SerpApi does not accept your API key. Check it in Settings.",
            )
        )

    if ctx.error_kind is not None:
        streak = ctx.history.failure_streak + 1
        if streak >= FAILURE_STREAK_ALERT:
            start = ctx.history.failure_streak_start or ctx.check_id
            out.append(
                AlertCandidate(
                    rule=Rule.FAILURES,
                    dedup_key=f"{Rule.FAILURES}:{ctx.watch_id}:{start}",
                    title=f"FlightWatch: {ctx.route} checks failing",
                    message=f"{streak} checks in a row failed for {ctx.watch_name}.",
                )
            )
    return out


def evaluate(ctx: CheckContext) -> list[AlertCandidate]:
    """Alerts that fire for this check (before deduplication against stored alerts)."""
    return _price_alerts(ctx) + _error_alerts(ctx)


# --- running a check -----------------------------------------------------------


def query_for(watch: db.Watch, pair: db.DatePair, *, hl: str = "en") -> SearchQuery:
    return SearchQuery(
        origins=tuple(watch.origins),
        destinations=tuple(watch.destinations),
        outbound_date=pair.outbound,
        return_date=pair.return_date,
        trip_type=watch.trip_type,
        adults=watch.adults,
        travel_class=watch.travel_class,
        max_stops=watch.max_stops,
        currency=watch.currency,
        hl=hl,
    )


@dataclass
class CheckReport:
    """Outcome of ``run_check``. ``check`` is None if no search was sent (budget used up)."""

    check: db.Check | None
    alerts: list[db.Alert] = field(default_factory=list)
    error_kind: ErrorKind | None = None
    error: str | None = None

    @property
    def sent(self) -> bool:
        return self.check is not None


def run_check(
    conn: sqlite3.Connection,
    client: SearchClient,
    budget: Budget,
    watch: db.Watch,
    pair: db.DatePair,
    now: datetime,
    *,
    quiet: bool = False,
    hl: str = "en",
) -> CheckReport:
    """Run one search for one date pair, store it, and store the alerts that fire.

    Alerts are stored with status "held" during quiet hours, else "pending";
    the notifier delivers them later. A refused search (local budget used up)
    stores nothing and leaves the pair's last-run time unchanged.
    """
    assert watch.id is not None and pair.id is not None
    past = db.history(conn, watch.id, pair.id)
    last_success = db.last_success_check_id(conn)

    result: SearchResult | None = None
    error: SerpApiError | None = None
    try:
        result = client.search(query_for(watch, pair, hl=hl), watch_id=watch.id)
    except SerpApiError as exc:
        if exc.kind == ErrorKind.BUDGET_EXHAUSTED:
            return CheckReport(check=None, error_kind=exc.kind, error=exc.message)
        error = exc

    check = db.Check(watch_id=watch.id, date_pair_id=pair.id, checked_at=now)
    if result is not None:
        check.price = result.price
        check.price_level = result.price_level
        check.typical_low = result.typical_low
        check.typical_high = result.typical_high
        check.airlines = list(result.airlines)
        check.stops = result.stops
        check.duration_minutes = result.duration_minutes
        check.booking_url = result.booking_url
        check.response_hash = result.response_hash
    if error is not None:
        check.error_kind = str(error.kind)
        check.error = error.message
    db.add_check(conn, check)
    db.set_pair_checked(conn, pair.id, now)
    pair.last_checked_at = now

    ctx = CheckContext(
        watch_id=watch.id,
        watch_name=watch.name,
        route=watch.route,
        currency=watch.currency,
        rules=watch.rules,
        date_pair_id=pair.id,
        dates=pair.label,
        history=past,
        result=result,
        error_kind=error.kind if error else None,
        check_id=check.id or 0,
        budget_total=budget.total,
        budget_remaining=budget.remaining(),
        cycle_start=budget.cycle_start(),
        last_success_check_id=last_success,
    )
    stored: list[db.Alert] = []
    for candidate in evaluate(ctx):
        alert = db.Alert(
            rule=str(candidate.rule),
            title=candidate.title,
            message=candidate.message,
            dedup_key=candidate.dedup_key,
            created_at=now,
            watch_id=watch.id,
            date_pair_id=None if candidate.rule in ERROR_RULES else pair.id,
            check_id=check.id,
            price=candidate.price,
            url=candidate.url,
            status="held" if quiet else "pending",
        )
        saved = db.insert_alert(conn, alert)
        if saved is not None:
            stored.append(saved)
    return CheckReport(
        check=check,
        alerts=stored,
        error_kind=error.kind if error else None,
        error=error.message if error else None,
    )
