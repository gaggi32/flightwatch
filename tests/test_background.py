"""The background loop: planning, worker jobs, the QTimer runner and its hold-offs."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pytestqt.qtbot import QtBot

from flightwatch import background, config, db, scheduler
from flightwatch.background import BatchOutcome, CheckRunner, run_job
from flightwatch.config import AlertRules, Settings
from flightwatch.serpapi_client import (
    AccountInfo,
    ErrorKind,
    SearchBudget,
    SearchQuery,
    SearchResult,
    SerpApiError,
)

T0 = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
TARGET = AlertRules(target_enabled=True, target_price=1000, errors_enabled=False)


class Clock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Client:
    """Fake search client: counts against the budget, answers ``price`` or raises ``error``."""

    def __init__(self, budget: SearchBudget, price: int = 900, error: ErrorKind | None = None):
        self.budget = budget
        self.price = price
        self.error = error
        self.closed = False
        self.queries: list[SearchQuery] = []

    def search(self, query: SearchQuery, *, watch_id: int | None = None) -> SearchResult:
        self.queries.append(query)
        if self.budget.reserve(watch_id) is None:
            raise SerpApiError(ErrorKind.BUDGET_EXHAUSTED, "budget used up")
        if self.error is not None:
            raise SerpApiError(self.error, f"fake {self.error}")
        return SearchResult(price=self.price, airlines=("KLM",), booking_url="https://g/f")

    def close(self) -> None:
        self.closed = True


def factory(price: int = 900, error: ErrorKind | None = None, made: list[Client] | None = None):
    def make(budget: SearchBudget) -> Client:
        client = Client(budget, price, error)
        if made is not None:
            made.append(client)
        return client

    return make


class Sink:
    def __init__(self) -> None:
        self.toasts: list[tuple[str, str, int | None]] = []

    def show_alert(self, title: str, message: str, watch_id: int | None = None) -> None:
        self.toasts.append((title, message, watch_id))


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """A database file with one watch and two never-checked date pairs."""
    path = tmp_path / "fw.db"
    conn = db.connect(path)
    db.add_watch(
        conn,
        db.Watch(
            name="Ecuador",
            origins=["ZRH"],
            destinations=["UIO"],
            rules=TARGET,
            date_pairs=[
                db.DatePair(date(2027, 7, 3), date(2027, 7, 31)),
                db.DatePair(date(2027, 7, 10), date(2027, 8, 7)),
            ],
        ),
        now=T0 - timedelta(days=1),
    )
    conn.close()
    return path


def pair_ids(path: Path) -> list[int]:
    conn = db.connect(path)
    try:
        return scheduler.all_active_pairs(conn)
    finally:
        conn.close()


def count(path: Path, sql: str) -> int:
    conn = db.connect(path)
    try:
        return int(conn.execute(sql).fetchone()[0])
    finally:
        conn.close()


# --- Qt-free planning and jobs ---------------------------------------------------


def test_plan_puts_never_checked_pairs_first_and_respects_last_run(db_path: Path) -> None:
    conn = db.connect(db_path)
    ledger = scheduler.BudgetLedger(conn, 240, 1, Clock())
    first = scheduler.plan(conn, ledger, T0)
    assert first.due == pair_ids(db_path)
    assert first.active_pairs == 2
    assert first.next_check == T0
    db.set_pair_checked(conn, first.due[0], T0)
    db.set_pair_checked(conn, first.due[1], T0)
    later = scheduler.plan(conn, ledger, T0 + timedelta(minutes=5))
    assert later.due == []
    assert later.interval is not None
    assert later.next_check == T0 + later.interval
    conn.close()


def test_plan_stops_when_the_budget_is_used(db_path: Path) -> None:
    conn = db.connect(db_path)
    ledger = scheduler.BudgetLedger(conn, 1, 1, Clock())
    db.record_search(conn, T0)
    assert scheduler.plan(conn, ledger, T0).due == []
    conn.close()


def test_run_job_checks_stores_and_delivers(db_path: Path) -> None:
    made: list[Client] = []
    outcome = run_job(db_path, Settings(), pair_ids(db_path), factory(900, made=made), Clock())
    assert outcome.searches_sent == 2
    assert made[0].closed
    assert [n.title for n in outcome.notices] == ["ZRH → UIO: CHF 900"] * 2
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 2
    assert count(db_path, "SELECT COUNT(*) FROM date_pairs WHERE last_checked_at IS NULL") == 0
    assert count(db_path, "SELECT COUNT(*) FROM alerts WHERE status != 'delivered'") == 0


# --- daily SerpApi account check --------------------------------------------------


class AccountClient(Client):
    """A client whose Account API answers ``left`` (or raises ``account_error``)."""

    def __init__(self, budget: SearchBudget, left: int, account_error: bool = False) -> None:
        super().__init__(budget)
        self.left = left
        self.account_error = account_error
        self.account_calls = 0

    def account(self) -> AccountInfo:
        self.account_calls += 1
        if self.account_error:
            raise SerpApiError(ErrorKind.NETWORK, "offline")
        return AccountInfo(plan_name="Free", searches_per_month=250, searches_left=self.left)


def account_factory(left: int, made: list[AccountClient], account_error: bool = False):
    def make(budget: SearchBudget) -> AccountClient:
        client = AccountClient(budget, left, account_error)
        made.append(client)
        return client

    return make


def test_account_left_caps_the_budget_and_counts_later_searches(db_path: Path) -> None:
    conn = db.connect(db_path)
    clock = Clock()
    ledger = scheduler.BudgetLedger(conn, 240, 1, clock)
    assert ledger.status().account_left is None
    assert ledger.status().remaining == 240
    db.add_account_snapshot(conn, db.AccountSnapshot(T0, 5, 250))
    clock.now = T0 + timedelta(hours=1)
    db.record_search(conn, clock.now)
    status = ledger.status()
    assert status.account_left == 4  # 5 then, minus the one sent since
    assert status.remaining == 4 and status.account_limited
    conn.close()


def test_account_snapshot_from_a_previous_cycle_is_ignored(db_path: Path) -> None:
    conn = db.connect(db_path)
    db.add_account_snapshot(conn, db.AccountSnapshot(T0 - timedelta(days=20), 3))
    ledger = scheduler.BudgetLedger(conn, 240, 1, Clock())  # cycle started 1 Dec
    assert ledger.status().account_left is None
    assert ledger.status().remaining == 240
    conn.close()


def test_a_bigger_account_does_not_raise_the_own_budget(db_path: Path) -> None:
    conn = db.connect(db_path)
    db.add_account_snapshot(conn, db.AccountSnapshot(T0, 5000))
    status = scheduler.BudgetLedger(conn, 240, 1, Clock()).status()
    assert status.remaining == 240 and not status.account_limited
    conn.close()


def test_run_job_syncs_the_account_once_a_day(db_path: Path) -> None:
    made: list[AccountClient] = []
    clock = Clock()
    run_job(db_path, Settings(), pair_ids(db_path), account_factory(100, made), clock)
    assert made[-1].account_calls == 1
    clock.now = T0 + timedelta(hours=23)
    run_job(db_path, Settings(), pair_ids(db_path), account_factory(100, made), clock)
    assert made[-1].account_calls == 0  # synced less than a day ago
    clock.now = T0 + timedelta(hours=25)
    run_job(db_path, Settings(), pair_ids(db_path), account_factory(100, made), clock)
    assert made[-1].account_calls == 1
    assert count(db_path, "SELECT COUNT(*) FROM account_snapshots") == 2


def test_an_empty_account_stops_checks_before_any_search(db_path: Path) -> None:
    made: list[AccountClient] = []
    outcome = run_job(db_path, Settings(), pair_ids(db_path), account_factory(0, made), Clock())
    assert outcome.searches_sent == 0
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 0


def test_a_failed_account_check_does_not_stop_the_checks(db_path: Path) -> None:
    made: list[AccountClient] = []
    factory_ = account_factory(100, made, account_error=True)
    outcome = run_job(db_path, Settings(), pair_ids(db_path), factory_, Clock())
    assert outcome.searches_sent == 2
    assert count(db_path, "SELECT COUNT(*) FROM account_snapshots") == 0


def test_run_job_holds_alerts_in_quiet_hours_then_sends_a_summary(db_path: Path) -> None:
    quiet = Settings(quiet_hours_enabled=True, quiet_start="11:00", quiet_end="13:00")
    held = run_job(db_path, quiet, pair_ids(db_path), factory(900), Clock(T0))
    assert held.notices == []
    assert count(db_path, "SELECT COUNT(*) FROM alerts WHERE status = 'held'") == 2
    after = run_job(db_path, quiet, [], None, Clock(T0 + timedelta(hours=2)))
    assert [n.title for n in after.notices] == ["FlightWatch: 2 alerts during quiet hours"]
    assert count(db_path, "SELECT COUNT(*) FROM alerts WHERE status = 'held'") == 0


def test_run_pairs_stops_after_an_invalid_key_and_skips_unknown_ids(db_path: Path) -> None:
    conn = db.connect(db_path)
    ledger = scheduler.BudgetLedger(conn, 240, 1, Clock())
    client = Client(ledger, error=ErrorKind.INVALID_KEY)
    reports = scheduler.run_pairs(conn, client, ledger, [999, *pair_ids(db_path)], clock=Clock())
    assert len(reports) == 1
    assert reports[0].error_kind == ErrorKind.INVALID_KEY
    conn.close()


def test_run_pairs_searches_in_the_settings_language(db_path: Path) -> None:
    conn = db.connect(db_path)
    ledger = scheduler.BudgetLedger(conn, 240, 1, Clock())
    client = Client(ledger)
    scheduler.run_pairs(conn, client, ledger, pair_ids(db_path), clock=Clock(), hl="de")
    assert client.queries and {q.hl for q in client.queries} == {"de"}
    conn.close()


def test_run_job_sends_ntfy(db_path: Path) -> None:
    sent: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    http = httpx.Client(transport=httpx.MockTransport(handle))
    run_job(db_path, Settings(ntfy_topic="fw"), pair_ids(db_path), factory(900), Clock(), http)
    assert [s["title"] for s in sent] == ["ZRH → UIO: CHF 900"] * 2
    assert sent[0]["click"] == "https://g/f"


# --- the Qt runner ---------------------------------------------------------------


Make = Callable[..., CheckRunner]


@pytest.fixture
def make_runner(qtbot: QtBot, db_path: Path) -> Iterator[Make]:
    runners: list[CheckRunner] = []

    def make(**kw: object) -> CheckRunner:
        kw.setdefault("client_factory", factory(900))
        kw.setdefault("clock", Clock())
        settings = kw.pop("settings", Settings())
        runner = CheckRunner(db_path, settings, **kw)  # type: ignore[arg-type]
        runners.append(runner)
        return runner

    yield make
    for runner in runners:
        runner.shutdown()


def test_tick_runs_due_checks_in_a_worker_and_shows_toasts(qtbot: QtBot, make_runner: Make) -> None:
    sink = Sink()
    runner = make_runner(desktop=sink)
    with qtbot.waitSignal(runner.batchFinished, timeout=5000) as blocker:
        runner.start()
    outcome: BatchOutcome = blocker.args[0]
    assert outcome.searches_sent == 2
    assert [t[0] for t in sink.toasts] == ["ZRH → UIO: CHF 900"] * 2
    assert sink.toasts[0][2] is not None  # toast click opens the watch
    assert not runner.busy
    assert runner.last_plan is not None and runner.last_plan.due == []  # nothing due right after
    assert runner.current_prices()[0].price == 900


def test_paused_runner_does_not_check(make_runner: Make, db_path: Path) -> None:
    runner = make_runner(settings=Settings(paused=True))
    runner.tick()
    assert not runner.busy
    assert runner.next_check_at() is None
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 0


def test_unpausing_runs_due_checks(qtbot: QtBot, make_runner: Make) -> None:
    runner = make_runner(settings=Settings(paused=True))
    with qtbot.waitSignal(runner.pausedChanged), qtbot.waitSignal(runner.batchFinished):
        runner.set_paused(False)
    assert runner.settings.paused is False


def test_no_api_key_means_no_checks(
    make_runner: Make, monkeypatch: pytest.MonkeyPatch, db_path: Path
) -> None:
    monkeypatch.setattr(config, "get_api_key", lambda: None)
    runner = make_runner(client_factory=None)
    runner.tick()
    assert not runner.busy
    assert "SerpApi key" in runner.status
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 0


def test_invalid_key_holds_scheduled_checks(qtbot: QtBot, make_runner: Make, db_path: Path) -> None:
    clock = Clock()
    runner = make_runner(client_factory=factory(error=ErrorKind.INVALID_KEY), clock=clock)
    with qtbot.waitSignal(runner.batchFinished):
        runner.tick()
    assert runner.hold_until == T0 + background.HOLD_AFTER_FATAL
    assert "rejected" in runner.status or "invalid" in runner.status
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 1  # stopped after the first
    clock.now += timedelta(minutes=10)
    runner.tick()  # the second pair is still due, but held
    assert not runner.busy
    # An explicit "Check now" tries again.
    with qtbot.waitSignal(runner.batchFinished):
        assert runner.check_now() == 2
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 2


def test_check_now_while_busy_is_queued(qtbot: QtBot, make_runner: Make, db_path: Path) -> None:
    runner = make_runner()
    assert runner.check_now_cost() == 2
    finished: list[BatchOutcome] = []
    runner.batchFinished.connect(finished.append)
    runner.check_now()
    assert runner.busy
    runner.check_now()  # queued until the first batch reports back
    qtbot.waitUntil(lambda: len(finished) == 2, timeout=5000)
    assert count(db_path, "SELECT COUNT(*) FROM searches") == 4


def test_runner_sends_ntfy_through_the_worker(qtbot: QtBot, make_runner: Make) -> None:
    sent: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(500)

    runner = make_runner(
        settings=Settings(ntfy_topic="fw"),
        ntfy_http_factory=lambda: httpx.Client(transport=httpx.MockTransport(handle)),
    )
    with qtbot.waitSignal(runner.batchFinished) as blocker:
        runner.tick()
    assert len(sent) == 2
    assert blocker.args[0].ntfy_errors == ["ntfy server ntfy.sh refused the message (HTTP 500)."]
    assert "ntfy" in runner.status


def test_a_crashing_job_is_reported_not_fatal(qtbot: QtBot, make_runner: Make) -> None:
    def broken(budget: SearchBudget) -> Client:
        raise RuntimeError("boom")

    runner = make_runner(client_factory=broken)
    with qtbot.waitSignal(runner.batchFinished) as blocker:
        runner.tick()
    assert blocker.args[0].error == "RuntimeError: boom"
    assert "boom" in runner.status
    assert not runner.busy  # no instant retry loop: held like a fatal error
    assert runner.hold_until is not None
    assert background.describe(blocker.args[0]) == ["job error: RuntimeError: boom"]
