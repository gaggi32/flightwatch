"""Tray icon: lowest current price in the tooltip, menu and desktop toasts (SPEC 6, 7).

Menu: Open, Check all now (with its search cost), Pause, Quit. Clicking a
toast asks the app to open the watch it is about. The real app icons come in
session 5; until then the icon is drawn here.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from flightwatch.db import CurrentPrice

ACCENT = QColor("#14b8a6")  # teal (SPEC 7)
TOAST_MS = 10_000
TOOLTIP_MAX = 127  # Windows cuts tray tooltips longer than this


def app_icon() -> QIcon:
    """A teal rounded square with a white paper plane."""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ACCENT)
        painter.drawRoundedRect(QRectF(0, 0, size, size), size * 0.22, size * 0.22)
        s = size / 64
        plane = QPainterPath(QPointF(14 * s, 32 * s))
        for x, y in ((50 * s, 16 * s), (40 * s, 50 * s), (30 * s, 38 * s)):
            plane.lineTo(x, y)
        plane.closeSubpath()
        painter.setBrush(QColor("white"))
        painter.drawPath(plane)
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def money(currency: str, amount: int) -> str:
    return f"{currency} {amount:,}".replace(",", "'")


def tooltip_text(prices: list[CurrentPrice], *, paused: bool = False) -> str:
    """ "FlightWatch" plus the cheapest current price per watch, cut to fit the tray."""
    head = "FlightWatch (paused)" if paused else "FlightWatch"
    if not prices:
        return f"{head}\nNo prices yet"
    lines = [head]
    for price in prices:
        line = f"{price.route}: {money(price.currency, price.price)}"
        if len("\n".join([*lines, line])) > TOOLTIP_MAX:
            break
        lines.append(line)
    return "\n".join(lines)


class TrayIcon(QSystemTrayIcon):
    """Implements ``alerts.DesktopSink``. The app connects the request signals."""

    openRequested = Signal()
    openWatchRequested = Signal(object)  # watch id or None
    checkAllRequested = Signal()
    pauseToggled = Signal(bool)
    quitRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(app_icon(), parent)
        self._toast_watch: int | None = None
        self._cost = 0
        self.menu = QMenu(parent)
        self.open_action = QAction("Open FlightWatch", self.menu)
        self.check_action = QAction("Check all now", self.menu)
        self.pause_action = QAction("Pause checks", self.menu)
        self.pause_action.setCheckable(True)
        self.quit_action = QAction("Quit", self.menu)
        self.menu.addAction(self.open_action)
        self.menu.addSeparator()
        self.menu.addAction(self.check_action)
        self.menu.addAction(self.pause_action)
        self.menu.addSeparator()
        self.menu.addAction(self.quit_action)
        self.setContextMenu(self.menu)

        self.open_action.triggered.connect(self.openRequested)
        self.check_action.triggered.connect(self.checkAllRequested)
        self.pause_action.toggled.connect(self.pauseToggled)
        self.quit_action.triggered.connect(self.quitRequested)
        self.activated.connect(self._on_activated)
        self.messageClicked.connect(self._on_message_clicked)
        self.set_prices([])

    def set_prices(self, prices: list[CurrentPrice]) -> None:
        self._prices = prices
        self.setToolTip(tooltip_text(prices, paused=self.pause_action.isChecked()))

    def set_paused(self, paused: bool) -> None:
        if self.pause_action.isChecked() != paused:
            self.pause_action.blockSignals(True)
            self.pause_action.setChecked(paused)
            self.pause_action.blockSignals(False)
        self.setToolTip(tooltip_text(self._prices, paused=paused))

    def set_check_cost(self, searches: int, busy: bool = False) -> None:
        """Show what "Check all now" costs before it is clicked (SPEC 4)."""
        self._cost = searches
        if busy:
            text = "Checking…"
        elif searches == 0:
            text = "Check all now (no active dates)"
        else:
            text = f"Check all now ({searches} search{'es' if searches != 1 else ''})"
        self.check_action.setText(text)
        self.check_action.setEnabled(searches > 0 and not busy)

    # alerts.DesktopSink
    def show_alert(self, title: str, message: str, watch_id: int | None = None) -> None:
        self._toast_watch = watch_id
        self.showMessage(title, message, self.icon(), TOAST_MS)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.openRequested.emit()

    def _on_message_clicked(self) -> None:
        self.openWatchRequested.emit(self._toast_watch)
