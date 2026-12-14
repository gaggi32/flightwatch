"""Keeps track of whether a newer FlightWatch is out (``flightwatch/updates.py``).

Checks soon after the start and then once a day, if the setting is on. After a
failed check (often: no network yet at log-in) the next try is an hour later.
The dashboard shows a notice, Settings the state; both follow ``changed``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices

from flightwatch import __version__, updates
from flightwatch.ui import tasks
from flightwatch.updates import Release

if TYPE_CHECKING:
    from flightwatch.ui.store import Store

log = logging.getLogger(__name__)

FIRST_CHECK_MS = 10_000  # let the app start, and the network come up, first
TICK_MS = 60 * 60 * 1000
CHECK_EVERY = timedelta(hours=23)  # a little under a day, so hourly ticks do not drift


class Updater(QObject):
    changed = Signal()
    ticked = Signal()  # once an hour and after each check: time to tell the user

    def __init__(
        self,
        store: Store,
        *,
        running: str = __version__,
        fetch: Callable[[], Release | None] = updates.fetch_latest,
    ) -> None:
        super().__init__(store)
        self._store = store
        self._fetch = fetch
        self.running = running
        self.release: Release | None = None  # newer than the running version
        self.busy = False
        self.error = ""
        self.checked_at: datetime | None = None  # the last check that got an answer
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self.tick)
        self._first = QTimer(self)
        self._first.setSingleShot(True)
        self._first.setInterval(FIRST_CHECK_MS)
        self._first.timeout.connect(self.tick)

    def start(self) -> None:
        self._timer.start()
        self._first.start()

    def stop(self) -> None:
        self._timer.stop()
        self._first.stop()

    @property
    def possible(self) -> bool:
        """False when running from source: there is no version to compare."""
        return updates.is_release_build(self.running)

    def notice(self) -> Release | None:
        """The release to point out without being asked."""
        settings = self._store.settings
        if self.release is None or not settings.check_updates:
            return None
        return None if self.release.version == settings.update_skipped else self.release

    def tick(self) -> None:
        """Check if the setting is on and the last answer is a day old."""
        if self._store.settings.check_updates and (
            self.checked_at is None or self._store.now() - self.checked_at >= CHECK_EVERY
        ):
            self.check()
        self.ticked.emit()

    def check(self) -> None:
        if self.busy or not self.possible:
            return
        self.busy = True
        self.error = ""
        self.changed.emit()
        tasks.run(self._fetch, self._done, self._failed)

    def skip(self) -> None:
        """Do not mention this version again; a later one is announced as usual."""
        if self.release is not None:
            self._store.update_prefs(update_skipped=self.release.version)
            self.changed.emit()

    def open_page(self) -> None:
        if self.release is not None:
            QDesktopServices.openUrl(QUrl(self.release.url))

    def _done(self, latest: Release | None) -> None:
        self.busy = False
        if self._store.closed:  # the app is quitting
            return
        self.checked_at = self._store.now()
        newer = latest is not None and updates.is_newer(latest.version, self.running)
        self.release = latest if newer else None
        if self.release is not None:
            log.info("FlightWatch %s is out (running %s)", self.release.version, self.running)
        self.changed.emit()
        self.ticked.emit()

    def _failed(self, exc: Exception) -> None:
        self.busy = False
        known = isinstance(exc, updates.UpdateError)
        self.error = str(exc) if known else "Could not check for updates."
        log.info("update check failed: %s", self.error if known else type(exc).__name__)
        self.changed.emit()
