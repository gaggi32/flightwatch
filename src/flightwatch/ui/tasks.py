"""Run a slow call (Test key, test alert) in the thread pool and get the result back
in the UI thread, so the window never freezes on a network call.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

log = logging.getLogger(__name__)

_alive: set[_Signals] = set()  # keep signal objects alive until the job reports back


class _Signals(QObject):
    done = Signal(object)
    failed = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], Any], signals: _Signals) -> None:
        super().__init__()
        self._fn = fn
        self._signals = signals

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # reported to the caller, never raised in the pool
            self._signals.failed.emit(exc)
        else:
            self._signals.done.emit(result)


def run(
    fn: Callable[[], Any],
    on_done: Callable[[Any], None],
    on_error: Callable[[Exception], None],
) -> None:
    """Call ``fn`` in the global thread pool; ``on_done``/``on_error`` run in the UI thread."""
    signals = _Signals()  # no parent: it must outlive a widget closed meanwhile
    _alive.add(signals)

    def finish(callback: Callable[[Any], None], value: Any) -> None:
        _alive.discard(signals)
        try:
            callback(value)
        except RuntimeError:  # the owner widget was deleted meanwhile
            log.debug("task finished after its widget was closed")

    signals.done.connect(lambda value: finish(on_done, value))
    signals.failed.connect(lambda exc: finish(on_error, exc))
    QThreadPool.globalInstance().start(_Task(fn, signals))
