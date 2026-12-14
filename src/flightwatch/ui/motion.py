"""How things move: one easing, three levels, shared by every widget.

Timings and rules come from the sibling apps. What comes with an animation
also goes with one, going is a little quicker than coming, and input never
waits for any of it. The level is a setting:

- ``full``: pages and steps slide, cards glide to a new order, numbers count
- ``calm``: the same without the travelling: pages fade, the rest stays
- ``off``: everything lands at once
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import (
    QAbstractAnimation,
    QEasingCurve,
    QObject,
    QPointF,
    QRect,
    QVariantAnimation,
)
from PySide6.QtWidgets import QWidget

LEVELS = ("full", "calm", "off")

PAGE_MS = 280
GLIDE_MS = 280
REORDER_MS = 380
FOLD_IN_MS = 260
FOLD_OUT_MS = 220
COUNT_MS = 700

_level = "full"


def set_level(level: str) -> None:
    global _level
    _level = level if level in LEVELS else "full"


def level() -> str:
    return _level


def is_on() -> bool:
    return _level != "off"


def _bezier(x1: float, y1: float, x2: float, y2: float) -> QEasingCurve:
    curve = QEasingCurve(QEasingCurve.Type.BezierSpline)
    curve.addCubicBezierSegment(QPointF(x1, y1), QPointF(x2, y2), QPointF(1, 1))
    return curve


EASE_OUT = _bezier(0.2, 0.8, 0.2, 1.0)  # coming, gliding
EASE_IN = _bezier(0.4, 0.0, 0.6, 1.0)  # going


class Tween(QVariantAnimation):
    """Runs ``step(0.0 .. 1.0)``; restarting it mid-way is always safe."""

    def __init__(
        self, parent: QObject, step: Callable[[float], None], done: Callable[[], None] | None = None
    ) -> None:
        super().__init__(parent)
        self._step = step
        self._done = done
        self.setStartValue(0.0)
        self.setEndValue(1.0)
        self.valueChanged.connect(lambda value: self._step(float(value)))
        self.finished.connect(self._on_finished)

    def run(self, ms: int, curve: QEasingCurve = EASE_OUT) -> None:
        self.stop()
        if not is_on() or ms <= 0:
            self._step(1.0)
            self._on_finished()
            return
        self.setDuration(ms)
        self.setEasingCurve(curve)
        self.start()

    @property
    def running(self) -> bool:
        return self.state() == QAbstractAnimation.State.Running

    def _on_finished(self) -> None:
        if self._done is not None:
            self._done()


def mix(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def mix_rect(a: QRect, b: QRect, t: float) -> QRect:
    return QRect(
        round(mix(a.x(), b.x(), t)),
        round(mix(a.y(), b.y(), t)),
        round(mix(a.width(), b.width(), t)),
        round(mix(a.height(), b.height(), t)),
    )


class Glide(QObject):
    """Moves one highlight to the chosen item instead of every item switching its own.

    From nowhere it appears in place; only between two items it glides.
    """

    def __init__(self, mark: QWidget) -> None:
        super().__init__(mark)
        self.mark = mark
        self._from = QRect()
        self._to = QRect()
        self._tween = Tween(self, self._step)
        mark.hide()

    def to(self, rect: QRect | None, *, animate: bool = True) -> None:
        if rect is None or rect.isEmpty():
            self._tween.stop()
            self._to = QRect()
            self.mark.hide()
            return
        if rect == self._to and not self.mark.isHidden():
            return
        glide = animate and not self.mark.isHidden() and self.mark.isVisible()
        self._from = self.mark.geometry()
        self._to = QRect(rect)
        self.mark.show()
        if glide:
            self._tween.run(GLIDE_MS)
        else:
            self._tween.stop()
            self.mark.setGeometry(rect)

    def target(self) -> QRect:
        return QRect(self._to)

    def _step(self, t: float) -> None:
        self.mark.setGeometry(mix_rect(self._from, self._to, t))
