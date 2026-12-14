"""The screens' window onto the data: watches, checks, alerts, budget and settings.

``Store`` lives in the UI thread with its own SQLite connection (the worker
opens another one). Edits made here are small and quick; searches never
run here, they go through the ``CheckRunner``. ``changed`` tells every screen
to refresh after an edit or a finished batch.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from flightwatch import db, scheduler, summary
from flightwatch.background import CheckRunner
from flightwatch.config import Settings
from flightwatch.ui.updater import Updater


class Store(QObject):
    changed = Signal()  # watches, checks or alerts changed
    settingsChanged = Signal(object)  # Settings, after the user saved them
    themeChanged = Signal(str)
    prefsChanged = Signal()  # a small choice (order, motion...) that is saved at once

    def __init__(
        self,
        db_path: Path,
        settings: Settings,
        runner: CheckRunner,
        *,
        clock: Callable[[], datetime] = scheduler.local_now,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.db_path = db_path
        self.settings = settings
        self.runner = runner
        self.clock = clock
        self.conn = db.connect(db_path)
        self.closed = False
        self.updates = Updater(self)
        runner.batchFinished.connect(self._on_batch)

    def close(self) -> None:
        self.closed = True
        self.updates.stop()
        self.conn.close()

    def _on_batch(self, _outcome: object) -> None:
        if not self.closed:
            self.changed.emit()

    # --- reads ------------------------------------------------------------------

    def now(self) -> datetime:
        return self.clock()

    def watches(self) -> list[db.Watch]:
        return db.list_watches(self.conn)

    def watch(self, watch_id: int) -> db.Watch | None:
        return db.get_watch(self.conn, watch_id)

    def interval(self) -> timedelta | None:
        plan = self.runner.last_plan
        if plan is not None:
            return plan.interval
        budget = self.budget()
        return scheduler.check_interval(
            self.now(),
            budget.cycle_end,
            budget.remaining,
            db.active_pair_count(self.conn),
            timedelta(minutes=self.settings.min_interval_minutes),
        )

    def budget(self) -> scheduler.BudgetStatus:
        return scheduler.BudgetLedger(
            self.conn, self.settings.monthly_budget, self.settings.billing_day, self.clock
        ).status()

    def summaries(self) -> list[summary.WatchSummary]:
        return summary.summaries(
            self.conn, self.interval(), self.now(), paused=self.settings.paused
        )

    def watch_summary(self, watch: db.Watch) -> summary.WatchSummary:
        return summary.summarize(
            self.conn, watch, self.interval(), self.now(), paused=self.settings.paused
        )

    def checks(
        self, watch_id: int, date_pair_id: int | None = None, limit: int = 500
    ) -> list[db.Check]:
        return db.recent_checks(self.conn, watch_id, date_pair_id=date_pair_id, limit=limit)

    def alerts(self, limit: int = 1000) -> list[db.Alert]:
        return db.list_alerts(self.conn, limit=limit)

    def watch_low(self, watch_id: int) -> int | None:
        row = self.conn.execute(
            "SELECT MIN(price) FROM checks WHERE watch_id = ? AND error_kind IS NULL", (watch_id,)
        ).fetchone()
        return row[0] if row else None

    def pair_prices(self, watch: db.Watch) -> list[summary.PairPrice]:
        return summary.pair_prices(self.conn, watch)

    def newest_alert_id(self) -> int:
        return db.newest_alert_id(self.conn)

    def unseen_alerts(self) -> int:
        """Alerts since the user last looked at the Alerts page."""
        seen, newest = self.settings.alerts_seen_id, self.newest_alert_id()
        if seen < 0 or newest < seen:
            # First run with this setting, or the newest alerts went with a deleted
            # watch (SQLite then hands out their ids again): start from here.
            self.update_prefs(alerts_seen_id=newest)
            return 0
        return db.alerts_since(self.conn, seen)

    def mark_alerts_seen(self) -> None:
        newest = self.newest_alert_id()
        if newest != self.settings.alerts_seen_id:
            self.update_prefs(alerts_seen_id=newest)

    def estimate(self, new_pairs: int, exclude_watch_id: int | None) -> summary.IntervalEstimate:
        ledger = scheduler.BudgetLedger(
            self.conn, self.settings.monthly_budget, self.settings.billing_day, self.clock
        )
        return summary.estimate_interval(
            self.conn,
            ledger,
            self.now(),
            timedelta(minutes=self.settings.min_interval_minutes),
            new_pairs=new_pairs,
            exclude_watch_id=exclude_watch_id,
        )

    def check_cost(self, watch_id: int | None = None) -> int:
        return self.runner.check_now_cost(watch_id)

    # --- writes -----------------------------------------------------------------

    def update_prefs(self, **changes: object) -> None:
        """Change settings that apply at once and have no "Save changes" step."""
        for name, value in changes.items():
            if not hasattr(self.settings, name):
                raise AttributeError(f"unknown setting {name}")
            setattr(self.settings, name, value)
        self.prefsChanged.emit()

    def save_watch(self, watch: db.Watch) -> db.Watch:
        if watch.id is None:
            db.add_watch(self.conn, watch, now=self.now())
        else:
            db.update_watch(self.conn, watch)
        self._edited()
        return watch

    def delete_watch(self, watch_id: int) -> None:
        db.delete_watch(self.conn, watch_id)
        self._edited()

    def set_watch_enabled(self, watch_id: int, enabled: bool) -> None:
        db.set_watch_enabled(self.conn, watch_id, enabled)
        self._edited()

    def check_now(self, watch_id: int | None = None) -> int:
        return self.runner.check_now(watch_id)

    def _edited(self) -> None:
        self.changed.emit()
        self.runner.tick()  # new date pairs may be due right away
