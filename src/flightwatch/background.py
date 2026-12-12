"""Background running: the QTimer loop and the QThreadPool worker (SPEC 4 and 6).

``CheckRunner`` lives in the UI thread. Every tick it asks ``scheduler.plan``
which date pairs are due and hands them to a worker, which opens its own
database connection, runs the checks (``scheduler.run_pairs``), sends the
new alerts to ntfy (``alerts.deliver``) and, after quiet hours, the held
summary (``alerts.release_held``). The result comes back to the UI thread by
a queued signal, where the desktop toasts are shown.

The pool runs one job at a time, so two batches never race for the budget.
Network calls never run in the UI thread.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal

from flightwatch import alerts, checker, config, db, scheduler
from flightwatch.config import Settings
from flightwatch.serpapi_client import ErrorKind, SearchBudget, SerpApiClient, SerpApiError

log = logging.getLogger(__name__)

TICK_MS = 60_000
SHUTDOWN_WAIT_MS = 10_000
# After an invalid key, an empty SerpApi account or a crashed job (a bug),
# scheduled checks wait this long instead of retrying (and maybe spending a
# search) every tick.
HOLD_AFTER_FATAL = timedelta(hours=1)
FATAL_ERRORS = frozenset({ErrorKind.INVALID_KEY, ErrorKind.QUOTA_EXHAUSTED})

ClientFactory = Callable[[SearchBudget], checker.SearchClient]


@dataclass
class BatchOutcome:
    """What one worker job did, handed back to the UI thread."""

    reports: list[checker.CheckReport] = field(default_factory=list)
    notices: list[alerts.Notice] = field(default_factory=list)
    ntfy_errors: list[str] = field(default_factory=list)
    error: str | None = None  # the job itself crashed (a bug), never a SerpApi error

    @property
    def searches_sent(self) -> int:
        return sum(1 for r in self.reports if r.sent)


def run_job(
    db_path: Path,
    settings: Settings,
    pair_ids: list[int],
    client_factory: ClientFactory | None,
    clock: Callable[[], datetime] = scheduler.local_now,
    ntfy_http: httpx.Client | None = None,
) -> BatchOutcome:
    """The worker's job, runnable without Qt: checks, then alert delivery."""
    outcome = BatchOutcome()
    conn = db.connect(db_path)
    try:
        ledger = scheduler.BudgetLedger(conn, settings.monthly_budget, settings.billing_day, clock)
        quiet = alerts.now_quiet(settings, clock())
        if pair_ids and client_factory is not None:
            client = client_factory(ledger)
            try:
                sync_account(conn, client, ledger, clock)
                outcome.reports = scheduler.run_pairs(
                    conn, client, ledger, pair_ids, quiet=quiet, clock=clock, hl=settings.language
                )
            finally:
                close = getattr(client, "close", None)
                if callable(close):
                    close()
        for step in (alerts.deliver, None if quiet else alerts.release_held):
            if step is None:
                continue
            result = step(conn, settings, http=ntfy_http)
            outcome.notices += result.notices
            outcome.ntfy_errors += [e for e in result.ntfy_errors if e not in outcome.ntfy_errors]
    finally:
        conn.close()
    return outcome


def sync_account(
    conn: sqlite3.Connection,
    client: object,
    ledger: scheduler.BudgetLedger,
    clock: Callable[[], datetime],
) -> db.AccountSnapshot | None:
    """Once a day, ask SerpApi how many searches the account really has left.

    Free (the Account API costs no search). The ledger then never plans more
    searches than the account has, e.g. when the key is also used elsewhere.
    Failures are only logged: the checks themselves report key and network
    problems.
    """
    account = getattr(client, "account", None)
    if not callable(account) or not ledger.account_sync_due():
        return None
    try:
        info = account()
    except SerpApiError as exc:
        log.info("SerpApi account check failed: %s", exc)
        return None
    left = getattr(info, "searches_left", None)
    if not isinstance(left, int):
        return None
    snapshot = db.AccountSnapshot(clock(), left, getattr(info, "searches_per_month", None))
    db.add_account_snapshot(conn, snapshot)
    log.info("SerpApi account: %s searches left", left)
    return snapshot


class _JobSignals(QObject):
    done = Signal(object)


class _Job(QRunnable):
    def __init__(self, work: Callable[[], BatchOutcome], signals: _JobSignals) -> None:
        super().__init__()
        self._work = work
        self._signals = signals

    def run(self) -> None:
        try:
            outcome = self._work()
        except Exception as exc:  # a bug: report it, never kill the loop
            log.exception("background job failed")
            outcome = BatchOutcome(error=f"{type(exc).__name__}: {exc}")
        self._signals.done.emit(outcome)


def serpapi_factory(api_key: str) -> ClientFactory:
    def make(budget: SearchBudget) -> checker.SearchClient:
        return SerpApiClient(api_key, budget)

    return make


class CheckRunner(QObject):
    """Runs due checks around the clock and delivers their alerts.

    ``client_factory`` None means: the real SerpApi client with the key from
    the keyring, read when a batch starts. Pass a factory for the debug
    check and in tests.
    """

    busyChanged = Signal(bool)
    batchFinished = Signal(object)  # BatchOutcome
    planChanged = Signal()
    statusChanged = Signal(str)
    pausedChanged = Signal(bool)

    def __init__(
        self,
        db_path: Path,
        settings: Settings,
        *,
        client_factory: ClientFactory | None = None,
        desktop: alerts.DesktopSink | None = None,
        clock: Callable[[], datetime] = scheduler.local_now,
        tick_ms: int = TICK_MS,
        ntfy_http_factory: Callable[[], httpx.Client] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.db_path = db_path
        self.settings = settings
        self.desktop = desktop
        self._client_factory = client_factory
        self._clock = clock
        self._ntfy_http_factory = ntfy_http_factory
        self._conn = db.connect(db_path)  # UI-thread reads only; the worker opens its own
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._busy = False
        self._queued: list[int] | None = None
        self._signals: _JobSignals | None = None
        self.last_plan: scheduler.Plan | None = None
        self.hold_until: datetime | None = None
        self._closed = False
        self.status = ""
        self._timer = QTimer(self)
        self._timer.setInterval(tick_ms)
        self._timer.timeout.connect(self.tick)

    # --- state ------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def paused(self) -> bool:
        return self.settings.paused

    def set_paused(self, paused: bool) -> None:
        """Pause scheduled checks ("Check now" still works). The caller saves the settings."""
        if paused == self.settings.paused:
            return
        self.settings.paused = paused
        self.pausedChanged.emit(paused)
        self._set_status("Paused" if paused else "")
        if not paused:
            self.tick()

    def update_settings(self, settings: Settings) -> None:
        """New settings (or a new key): also lifts a hold after a fatal error."""
        self.settings = settings
        self.hold_until = None
        self.tick()

    def ledger(self) -> scheduler.BudgetLedger:
        return scheduler.BudgetLedger(
            self._conn, self.settings.monthly_budget, self.settings.billing_day, self._clock
        )

    def current_prices(self) -> list[db.CurrentPrice]:
        return db.current_prices(self._conn)

    def next_check_at(self) -> datetime | None:
        if self.paused or self.last_plan is None:
            return None
        return self.last_plan.next_check

    def check_now_cost(self, watch_id: int | None = None) -> int:
        """Searches "Check now" would spend (shown to the user before running, SPEC 4)."""
        return scheduler.check_now_cost(len(scheduler.all_active_pairs(self._conn, watch_id)))

    # --- running ------------------------------------------------------------------

    def start(self) -> None:
        self._timer.start()
        QTimer.singleShot(0, self.tick)

    def shutdown(self) -> None:
        """Stop the timer and wait (bounded) for a running job before the app quits."""
        self._closed = True
        self._timer.stop()
        self._queued = None
        self._pool.clear()
        if not self._pool.waitForDone(SHUTDOWN_WAIT_MS):
            log.warning("a background check was still running at shutdown")
        self._conn.close()

    def tick(self) -> None:
        """One step of the loop. Safe to call any time; skips while a job runs."""
        if self._busy or self._closed:
            return
        now = self._clock()
        min_interval = timedelta(minutes=self.settings.min_interval_minutes)
        self.last_plan = scheduler.plan(self._conn, self.ledger(), now, min_interval)
        self.planChanged.emit()
        held = self.hold_until is not None and now < self.hold_until
        due = [] if self.paused or held else self.last_plan.due
        quiet = alerts.now_quiet(self.settings, now)
        deliver = alerts.has_undelivered(self._conn, include_held=not quiet)
        if due or deliver:
            self._submit(due)

    def check_now(self, watch_id: int | None = None) -> int:
        """Check every active pair now (one watch, or all). Returns the searches it costs."""
        ids = scheduler.all_active_pairs(self._conn, watch_id)
        if not ids:
            return 0
        self.hold_until = None  # an explicit request tries again
        if self._busy:
            self._queued = (self._queued or []) + [i for i in ids if i not in (self._queued or [])]
        else:
            self._submit(ids)
        return len(ids)

    def _client_factory_now(self) -> ClientFactory | None:
        if self._client_factory is not None:
            return self._client_factory
        key = config.get_api_key()
        if not key:
            return None
        return serpapi_factory(key)

    def _submit(self, pair_ids: list[int]) -> None:
        factory = self._client_factory_now() if pair_ids else None
        if pair_ids and factory is None:
            self._set_status("Add your SerpApi key in Settings to start checking.")
            pair_ids = []
            if not alerts.has_undelivered(self._conn, include_held=True):
                return
        settings = replace(self.settings)  # the worker gets its own copy
        db_path, clock, http_factory = self.db_path, self._clock, self._ntfy_http_factory

        def work() -> BatchOutcome:
            http = http_factory() if http_factory else None
            try:
                return run_job(db_path, settings, pair_ids, factory, clock, http)
            finally:
                if http is not None:
                    http.close()

        signals = _JobSignals()
        signals.done.connect(self._on_done)
        self._signals = signals  # keep alive until the job reports back
        self._set_busy(True)
        self._pool.start(_Job(work, signals))

    def _on_done(self, outcome: BatchOutcome) -> None:
        self._signals = None
        if self._closed:
            return
        self._set_busy(False)
        if outcome.error or any(r.error_kind in FATAL_ERRORS for r in outcome.reports):
            self.hold_until = self._clock() + HOLD_AFTER_FATAL
        for notice in outcome.notices:
            if self.desktop is not None:
                self.desktop.show_alert(notice.title, notice.message, notice.watch_id)
            else:
                log.info("alert: %s | %s", notice.title, notice.message.replace("\n", " | "))
        self._set_status(_status_text(outcome, self.paused))
        self.batchFinished.emit(outcome)
        if self._queued:
            queued, self._queued = self._queued, None
            self._submit(queued)
        else:
            self.tick()  # refresh the plan; nothing is due right after a batch

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self.busyChanged.emit(busy)

    def _set_status(self, text: str) -> None:
        if text != self.status:
            self.status = text
            self.statusChanged.emit(text)


def _status_text(outcome: BatchOutcome, paused: bool) -> str:
    if outcome.error:
        return f"Background check failed: {outcome.error}"
    errors = [r.error for r in outcome.reports if r.error]
    if errors:
        return errors[-1]
    if outcome.ntfy_errors:
        return outcome.ntfy_errors[-1]
    return "Paused" if paused else ""


def describe(outcome: BatchOutcome) -> list[str]:
    """Plain-text lines about a batch (for the debug command's console output)."""
    lines: list[str] = []
    for report in outcome.reports:
        check: Any = report.check
        if check is None:
            lines.append(f"not sent: {report.error}")
        elif check.failed:
            lines.append(f"check {check.id}: failed ({check.error_kind}): {check.error}")
        else:
            airlines = ", ".join(check.airlines) or "-"
            lines.append(
                f"check {check.id}: price {check.price}, level {check.price_level}, {airlines}"
            )
        lines += [f"  alert [{a.rule}] {a.title}" for a in report.alerts]
    lines += [f"toast: {n.title}" for n in outcome.notices]
    lines += [f"ntfy error: {e}" for e in outcome.ntfy_errors]
    if outcome.error:
        lines.append(f"job error: {outcome.error}")
    return lines
