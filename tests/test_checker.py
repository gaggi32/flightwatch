"""Alert rules (SPEC 5), deduplication and running a check end to end."""

import sqlite3
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from conftest import load_fixture
from flightwatch import db
from flightwatch.checker import (
    CheckContext,
    Rule,
    evaluate,
    query_for,
    run_check,
)
from flightwatch.config import AlertRules
from flightwatch.scheduler import BudgetLedger, due_pairs
from flightwatch.serpapi_client import (
    ErrorKind,
    SearchQuery,
    SearchResult,
    SerpApiClient,
    SerpApiError,
    TripType,
)

T0 = datetime(2026, 12, 12, 8, 0, tzinfo=UTC)

ALL_OFF = AlertRules(
    target_enabled=False,
    drop_enabled=False,
    low_level_enabled=False,
    all_time_low_enabled=False,
    rise_enabled=False,
    errors_enabled=False,
)


def ctx(
    price: int | None = 1000,
    *,
    rules: AlertRules = ALL_OFF,
    history: db.History | None = None,
    level: str | None = None,
    error: ErrorKind | None = None,
    **kw: object,
) -> CheckContext:
    result = None if error else SearchResult(price=price, price_level=level, airlines=("KLM",))
    base = CheckContext(
        watch_id=1,
        watch_name="Ecuador",
        route="ZRH → UIO",
        currency="CHF",
        rules=rules,
        date_pair_id=10,
        dates="2027-07-03 → 2027-07-31",
        history=history or db.History(),
        result=result,
        error_kind=error,
        check_id=100,
        budget_total=240,
        budget_remaining=200,
        cycle_start=datetime(2026, 12, 1, tzinfo=UTC),
        last_success_check_id=99,
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def rules_of(context: CheckContext) -> list[Rule]:
    return [a.rule for a in evaluate(context)]


def H(**kw: object) -> db.History:
    return db.History(**kw)  # type: ignore[arg-type]


# --- rule 1: target -------------------------------------------------------------

TARGET = replace(ALL_OFF, target_enabled=True, target_price=1000)


def test_target_fires_at_or_below() -> None:
    assert rules_of(ctx(1000, rules=TARGET)) == [Rule.TARGET]
    assert rules_of(ctx(950, rules=TARGET)) == [Rule.TARGET]
    assert rules_of(ctx(1001, rules=TARGET)) == []


def test_target_fires_again_only_on_further_drop() -> None:
    assert rules_of(ctx(950, rules=TARGET, history=H(target_alerted_low=950))) == []
    assert rules_of(ctx(980, rules=TARGET, history=H(target_alerted_low=950))) == []
    assert rules_of(ctx(949, rules=TARGET, history=H(target_alerted_low=950))) == [Rule.TARGET]


def test_target_off_or_unset() -> None:
    assert rules_of(ctx(500, rules=replace(TARGET, target_enabled=False))) == []
    assert rules_of(ctx(500, rules=replace(TARGET, target_price=None))) == []


def test_alert_content() -> None:
    (alert,) = evaluate(ctx(950, rules=TARGET))
    assert alert.title == "ZRH → UIO: CHF 950"
    assert "target of CHF 1'000" in alert.message
    assert "2027-07-03" in alert.message and "KLM" in alert.message
    assert alert.price == 950
    assert alert.dedup_key == "target:10:950"


# --- rule 2: drop ---------------------------------------------------------------

DROP_ABS = replace(ALL_OFF, drop_enabled=True, drop_amount=50, drop_percent=None)
DROP_PCT = replace(ALL_OFF, drop_enabled=True, drop_amount=None, drop_percent=10.0)


def test_drop_since_last_check() -> None:
    assert rules_of(ctx(950, rules=DROP_ABS, history=H(last_price=1000))) == [Rule.DROP]
    assert rules_of(ctx(951, rules=DROP_ABS, history=H(last_price=1000))) == []
    assert rules_of(ctx(900, rules=DROP_ABS)) == []  # first check: nothing to compare


def test_drop_percent_below_lowest_seen() -> None:
    history = H(last_price=1500, pair_low=1000)
    assert rules_of(ctx(900, rules=DROP_PCT, history=history)) == [Rule.DROP]
    assert rules_of(ctx(901, rules=DROP_PCT, history=history)) == []


def test_drop_either_condition_gives_one_alert() -> None:
    both = replace(DROP_ABS, drop_percent=10.0)
    alerts = evaluate(ctx(800, rules=both, history=H(last_price=1000, pair_low=1000)))
    assert [a.rule for a in alerts] == [Rule.DROP]
    assert "Down CHF 200" in alerts[0].message and "20% below" in alerts[0].message


def test_drop_disabled() -> None:
    off = replace(DROP_ABS, drop_enabled=False)
    assert rules_of(ctx(500, rules=off, history=H(last_price=1000))) == []


# --- rule 3: Google "low" -------------------------------------------------------

LOW = replace(ALL_OFF, low_level_enabled=True)


def test_low_level_only_on_change() -> None:
    assert rules_of(ctx(rules=LOW, level="low")) == [Rule.LOW_LEVEL]  # unknown -> low
    assert rules_of(ctx(rules=LOW, level="low", history=H(last_level="typical"))) == [
        Rule.LOW_LEVEL
    ]
    assert rules_of(ctx(rules=LOW, level="low", history=H(last_level="low"))) == []
    assert rules_of(ctx(rules=LOW, level="typical", history=H(last_level="low"))) == []
    assert rules_of(ctx(rules=LOW, level="high")) == []


# --- rule 4: all-time low -------------------------------------------------------

ATL = replace(ALL_OFF, all_time_low_enabled=True)


def test_all_time_low() -> None:
    assert rules_of(ctx(999, rules=ATL, history=H(watch_low=1000))) == [Rule.ALL_TIME_LOW]
    assert rules_of(ctx(1000, rules=ATL, history=H(watch_low=1000))) == []  # equal is not new
    assert rules_of(ctx(500, rules=ATL)) == []  # the first price ever is not news


# --- rule 5: rise ---------------------------------------------------------------

RISE = replace(ALL_OFF, rise_enabled=True, rise_amount=100)


def test_rise_is_off_by_default() -> None:
    defaults = AlertRules()
    assert Rule.RISE not in rules_of(ctx(2000, rules=defaults, history=H(last_price=1000)))


def test_rise() -> None:
    assert rules_of(ctx(1100, rules=RISE, history=H(last_price=1000))) == [Rule.RISE]
    assert rules_of(ctx(1099, rules=RISE, history=H(last_price=1000))) == []
    assert rules_of(ctx(1100, rules=RISE)) == []


# --- no price -------------------------------------------------------------------


def test_no_flights_found_fires_no_price_rule() -> None:
    every = AlertRules(target_enabled=True, target_price=5000, rise_enabled=True)
    assert rules_of(ctx(None, rules=every, history=H(last_price=1000, watch_low=900))) == []


# --- rule 6: errors -------------------------------------------------------------

ERRORS = replace(ALL_OFF, errors_enabled=True)


def test_quota_below_ten_percent() -> None:
    assert rules_of(ctx(rules=ERRORS, budget_remaining=24)) == []  # exactly 10 %
    alerts = evaluate(ctx(rules=ERRORS, budget_remaining=23))
    assert [a.rule for a in alerts] == [Rule.QUOTA_LOW]
    assert alerts[0].dedup_key == "quota_low:2026-12-01"  # once per billing cycle


def test_invalid_key() -> None:
    alerts = evaluate(ctx(rules=ERRORS, error=ErrorKind.INVALID_KEY))
    assert [a.rule for a in alerts] == [Rule.INVALID_KEY]
    assert alerts[0].dedup_key == "invalid_key:99"  # re-arms after the next success


def test_serpapi_account_out_of_searches() -> None:
    assert rules_of(ctx(rules=ERRORS, error=ErrorKind.QUOTA_EXHAUSTED)) == [Rule.QUOTA_EXHAUSTED]


def test_three_failures_in_a_row() -> None:
    first = ctx(rules=ERRORS, error=ErrorKind.NETWORK)
    assert rules_of(first) == []
    assert rules_of(replace(first, history=H(failure_streak=1, failure_streak_start=98))) == []
    third = replace(first, history=H(failure_streak=2, failure_streak_start=98))
    (alert,) = evaluate(third)
    assert alert.rule == Rule.FAILURES
    assert alert.dedup_key == "failures:1:98"
    fourth = replace(first, history=H(failure_streak=3, failure_streak_start=98))
    assert evaluate(fourth)[0].dedup_key == "failures:1:98"  # same incident, deduped


def test_error_alerts_can_be_switched_off() -> None:
    assert rules_of(ctx(rules=ALL_OFF, error=ErrorKind.INVALID_KEY, budget_remaining=0)) == []


def test_failed_check_fires_no_price_rule() -> None:
    every = AlertRules(target_enabled=True, target_price=5000, errors_enabled=False)
    assert rules_of(ctx(rules=every, error=ErrorKind.SERVER, history=H(last_price=1))) == []


# --- run_check: database, dedup, quiet hours -------------------------------------


class FakeClient:
    """Returns queued results (or raises queued errors); counts against the budget."""

    def __init__(self, budget: BudgetLedger) -> None:
        self.budget = budget
        self.queue: list[SearchResult | SerpApiError] = []
        self.queries: list[SearchQuery] = []

    def search(self, query: SearchQuery, *, watch_id: int | None = None) -> SearchResult:
        if self.budget.reserve(watch_id) is None:
            raise SerpApiError(ErrorKind.BUDGET_EXHAUSTED, "budget used up")
        self.queries.append(query)
        item = self.queue.pop(0)
        if isinstance(item, SerpApiError):
            raise item
        return item


class Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Env:
    def __init__(self, conn: sqlite3.Connection, rules: AlertRules, budget: int = 240) -> None:
        self.conn = conn
        self.clock = Clock(T0)
        self.ledger = BudgetLedger(conn, budget, 1, clock=self.clock)
        self.client = FakeClient(self.ledger)
        self.watch = db.add_watch(
            conn,
            db.Watch(
                name="Ecuador",
                origins=["ZRH"],
                destinations=["UIO"],
                rules=rules,
                date_pairs=[
                    db.DatePair(date(2027, 7, 3), date(2027, 7, 31)),
                    db.DatePair(date(2027, 7, 10), date(2027, 8, 7)),
                ],
            ),
            now=T0,
        )

    def run(
        self,
        outcome: int | SerpApiError | None,
        level: str | None = None,
        pair: int = 0,
        quiet: bool = False,
    ) -> list[str]:
        self.clock.now += timedelta(hours=3)
        if isinstance(outcome, SerpApiError):
            self.client.queue.append(outcome)
        else:
            self.client.queue.append(SearchResult(price=outcome, price_level=level))
        report = run_check(
            self.conn,
            self.client,
            self.ledger,
            self.watch,
            self.watch.date_pairs[pair],
            self.clock.now,
            quiet=quiet,
        )
        return [a.rule for a in report.alerts]


def test_same_rule_pair_and_price_never_alerts_twice(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, drop_enabled=True, drop_amount=100, drop_percent=None))
    assert env.run(1000) == []
    assert env.run(900) == ["drop"]
    assert env.run(1000) == []
    assert env.run(900) == []  # same drop to the same price again: deduplicated
    assert env.run(800) == ["drop"]  # a new price is a new alert
    assert len(db.list_alerts(conn)) == 2


def test_same_price_on_another_pair_still_alerts(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, target_enabled=True, target_price=1000))
    assert env.run(900, pair=0) == ["target"]
    assert env.run(900, pair=1) == ["target"]
    assert env.run(900, pair=1) == []


def test_target_once_then_only_lower_through_database(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, target_enabled=True, target_price=1000))
    assert env.run(1100) == []
    assert env.run(990) == ["target"]
    assert env.run(995) == []  # still under target, but not lower
    assert env.run(1200) == []
    assert env.run(990) == []  # back to the alerted price
    assert env.run(970) == ["target"]


def test_low_level_change_through_database(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, low_level_enabled=True))
    assert env.run(1000, "typical") == []
    assert env.run(990, "low") == ["low_level"]
    assert env.run(980, "low") == []  # still low: no repeat
    assert env.run(None) == []  # no flights, no level: last known level stays "low"
    assert env.run(985, "low") == []
    assert env.run(1100, "typical") == []
    assert env.run(1000, "low") == ["low_level"]


def test_all_time_low_across_pairs(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, all_time_low_enabled=True))
    assert env.run(1000, pair=0) == []
    assert env.run(1050, pair=1) == []
    assert env.run(990, pair=1) == ["all_time_low"]
    assert env.run(995, pair=0) == []  # lowest for pair 0, but not for the watch


def test_rise_through_database(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, rise_enabled=True, rise_amount=50))
    assert env.run(1000) == []
    assert env.run(1060) == ["rise"]


def test_default_rules_on_a_typical_run(conn: sqlite3.Connection) -> None:
    env = Env(conn, AlertRules())  # drop 50 / 5 %, low level, all-time low
    assert env.run(1000, "typical") == []
    assert env.run(1020, "typical") == []
    assert env.run(940, "low") == ["drop", "low_level", "all_time_low"]


def test_three_failed_checks_alert_once(conn: sqlite3.Connection) -> None:
    env = Env(conn, ERRORS)
    net = SerpApiError(ErrorKind.NETWORK, "down")
    assert env.run(net) == []
    assert env.run(net, pair=1) == []
    assert env.run(net) == ["failures"]
    assert env.run(net) == []  # same streak
    assert env.run(1000) == []
    assert env.run(net) == []
    assert env.run(net) == []
    assert env.run(net) == ["failures"]  # a new streak alerts again


def test_invalid_key_alerts_once_per_incident(conn: sqlite3.Connection) -> None:
    env = Env(conn, ERRORS)
    bad = SerpApiError(ErrorKind.INVALID_KEY, "rejected")
    assert env.run(bad) == ["invalid_key"]
    assert env.run(bad) == []
    assert env.run(1000) == []  # user fixed the key
    assert env.run(bad) == ["invalid_key"]


def test_quota_low_alert_once_per_cycle(conn: sqlite3.Connection) -> None:
    env = Env(conn, ERRORS, budget=20)
    fired = [env.run(1000) for _ in range(20)]
    # After the 19th search 1 of 20 (5 %) is left: alert once, not again on the 20th.
    assert fired[17] == []
    assert fired[18] == ["quota_low"]
    assert fired[19] == []
    alert = db.list_alerts(conn)[0]
    assert alert.date_pair_id is None  # error alerts are not tied to a date pair


def test_budget_exhausted_sends_and_stores_nothing(conn: sqlite3.Connection) -> None:
    env = Env(conn, ERRORS, budget=1)
    env.run(1000)
    env.clock.now += timedelta(hours=3)
    report = run_check(
        conn, env.client, env.ledger, env.watch, env.watch.date_pairs[1], env.clock.now
    )
    assert not report.sent
    assert report.error_kind == ErrorKind.BUDGET_EXHAUSTED
    assert len(env.client.queries) == 1
    assert conn.execute("SELECT COUNT(*) FROM checks").fetchone()[0] == 1
    assert env.watch.date_pairs[1].last_checked_at is None


def test_check_is_stored_with_details(conn: sqlite3.Connection) -> None:
    env = Env(conn, ALL_OFF)
    env.client.queue.append(
        SearchResult(
            price=1094,
            price_level="low",
            typical_low=1250,
            typical_high=1700,
            airlines=("Avianca", "LATAM"),
            stops=1,
            duration_minutes=1010,
            booking_url="https://example.invalid/flights",
            response_hash="abc",
        )
    )
    pair = env.watch.date_pairs[0]
    report = run_check(conn, env.client, env.ledger, env.watch, pair, T0)
    assert report.sent and report.error is None
    assert env.watch.id is not None
    (stored,) = db.recent_checks(conn, env.watch.id)
    assert stored.price == 1094
    assert stored.airlines == ["Avianca", "LATAM"]
    assert stored.booking_url == "https://example.invalid/flights"
    assert stored.typical_low == 1250 and stored.typical_high == 1700
    assert pair.last_checked_at == T0


def test_failed_check_is_stored_and_counts_as_run(conn: sqlite3.Connection) -> None:
    env = Env(conn, ALL_OFF)
    env.run(SerpApiError(ErrorKind.RATE_LIMITED, "slow down"))
    assert env.watch.id is not None
    (stored,) = db.recent_checks(conn, env.watch.id)
    assert stored.failed and stored.error_kind == "rate_limited" and stored.price is None
    # A failing pair is not retried on every tick (that would burn the budget).
    assert env.watch.date_pairs[0].last_checked_at == env.clock.now


def test_quiet_hours_hold_alerts(conn: sqlite3.Connection) -> None:
    env = Env(conn, replace(ALL_OFF, target_enabled=True, target_price=1000))
    env.run(900, quiet=True)
    env.run(800, quiet=False)
    statuses = [a.status for a in db.list_alerts(conn)]
    assert statuses == ["pending", "held"]


def test_deleted_pair_id_is_not_reused(conn: sqlite3.Connection) -> None:
    # Dedup keys contain the pair id, so a new pair must never inherit an old id.
    env = Env(conn, replace(ALL_OFF, target_enabled=True, target_price=1000))
    assert env.run(900, pair=1) == ["target"]
    old_id = env.watch.date_pairs[1].id
    env.watch.date_pairs = [
        env.watch.date_pairs[0],
        db.DatePair(date(2027, 9, 1), date(2027, 9, 9)),
    ]
    db.update_watch(conn, env.watch)
    assert env.watch.date_pairs[1].id != old_id
    assert env.run(900, pair=1) == ["target"]


def test_query_for_watch() -> None:
    watch = db.Watch(
        name="x",
        origins=["ZRH", "BSL"],
        destinations=["LIS"],
        trip_type=TripType.ONE_WAY,
        currency="EUR",
    )
    query = query_for(watch, db.DatePair(date(2027, 4, 1)))
    params = query.params()
    assert params["departure_id"] == "ZRH,BSL"
    assert params["type"] == "2"
    assert params["currency"] == "EUR"


# --- end to end with the real client on fixtures ----------------------------------


def test_end_to_end_with_fixtures_and_restart(tmp_path: Path) -> None:
    """Real client + MockTransport + file DB; a restart does not re-spend searches."""
    responses = ["one_way_typical", "round_trip_low"]
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=load_fixture(responses.pop(0)))

    path = tmp_path / "fw.db"
    conn = db.connect(path)
    clock = Clock(T0)
    ledger = BudgetLedger(conn, 240, 1, clock=clock)
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = SerpApiClient("test-key-not-real", ledger, http=http)
    watch = db.add_watch(
        conn,
        db.Watch(
            name="Ecuador",
            origins=["ZRH"],
            destinations=["UIO", "GYE"],
            rules=AlertRules(target_enabled=True, target_price=1100),
            date_pairs=[db.DatePair(date(2027, 7, 3), date(2027, 7, 31))],
        ),
        now=T0,
    )
    pair = watch.date_pairs[0]
    first = run_check(conn, client, ledger, watch, pair, T0)
    assert first.check is not None and first.check.price == 140
    assert [a.rule for a in first.alerts] == ["target"]  # level "typical": no low alert

    clock.now = T0 + timedelta(hours=6)
    second = run_check(conn, client, ledger, watch, pair, clock.now)
    assert second.check is not None and second.check.price == 1094
    assert [a.rule for a in second.alerts] == ["low_level"]  # typical -> low; not below 140
    assert ledger.status().used == 2
    assert sent[1].url.params["arrival_id"] == "UIO,GYE"
    conn.close()

    # Restart a minute later: the persisted last-run time means nothing is due.
    conn = db.connect(path)
    reloaded = db.list_watches(conn)[0]
    last = {p.id: p.last_checked_at for p in reloaded.date_pairs if p.id is not None}
    assert due_pairs(clock.now + timedelta(minutes=1), last, timedelta(hours=6)) == []
    assert BudgetLedger(conn, 240, 1, clock=clock).status().used == 2
    conn.close()


@pytest.mark.parametrize(
    ("status", "fixture", "kind"),
    [(401, "invalid_key", "invalid_key"), (429, "out_of_searches", "quota_exhausted")],
)
def test_end_to_end_errors_from_fixtures(
    conn: sqlite3.Connection, status: int, fixture: str, kind: str
) -> None:
    http = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(status, json=load_fixture(fixture)))
    )
    ledger = BudgetLedger(conn, 240, 1, clock=Clock(T0))
    client = SerpApiClient("test-key-not-real", ledger, http=http)
    watch = db.add_watch(
        conn,
        db.Watch(
            name="x",
            origins=["ZRH"],
            destinations=["LIS"],
            date_pairs=[db.DatePair(date(2027, 5, 1), date(2027, 5, 8))],
        ),
        now=T0,
    )
    report = run_check(conn, client, ledger, watch, watch.date_pairs[0], T0)
    assert report.error_kind == kind
    assert [a.rule for a in report.alerts] == [kind]
