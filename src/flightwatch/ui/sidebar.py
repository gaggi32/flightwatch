"""Left sidebar: brand, navigation, the list of watches and the check status (SPEC 7)."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from flightwatch import __version__, summary
from flightwatch.ui import icons, theme
from flightwatch.ui.theme import SPACE
from flightwatch.ui.tray import app_icon
from flightwatch.ui.widgets import hbox, icon_button, label, refresh_icon

NAV = [
    ("dashboard", "Dashboard", "dashboard"),
    ("alerts", "Alerts", "bell"),
    ("settings", "Settings", "settings"),
]
WIDTH = 232


class Sidebar(QFrame):
    navigate = Signal(str)  # "dashboard", "alerts", "settings"
    openWatch = Signal(int)
    themeToggled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(WIDTH)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.nav: dict[str, QPushButton] = {}
        self._watch_buttons: dict[int, QPushButton] = {}

        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(28, 28))
        brand = label("FlightWatch")
        brand.setObjectName("brand")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 2 * SPACE, 12, 12)
        layout.setSpacing(2)
        layout.addLayout(hbox(logo, brand, None, spacing=10, margins=4))
        layout.addSpacing(2 * SPACE)
        for key, text, icon_name in NAV:
            btn = QPushButton(text)
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("iconName", icon_name)
            btn.setIconSize(QSize(18, 18))
            btn.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
            self._group.addButton(btn)
            self.nav[key] = btn
            layout.addWidget(btn)

        layout.addSpacing(2 * SPACE)
        self.watches_title = label("Watches", "overline")
        layout.addWidget(self.watches_title)
        layout.addSpacing(4)
        self._watch_box = QWidget()
        self._watch_layout = QVBoxLayout(self._watch_box)
        self._watch_layout.setContentsMargins(0, 0, 0, 0)
        self._watch_layout.setSpacing(2)
        self._watch_layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._watch_box)
        scroll.setStyleSheet("background: transparent;")
        layout.addWidget(scroll, 1)

        self.status_dot = QLabel()
        self.status = label("", "caption", wrap=True)
        self.theme_button = icon_button("moon", "Switch to the light theme")
        self.theme_button.clicked.connect(self.themeToggled)
        self.version = label(f"v{__version__}", "faint")
        layout.addSpacing(SPACE)
        status_row = hbox(self.status_dot, self.status, spacing=8)
        status_row.setStretch(1, 1)
        layout.addLayout(status_row)
        layout.addSpacing(4)
        layout.addLayout(hbox(self.version, None, self.theme_button))
        self.apply_theme()

    def select(self, key: str | None, watch_id: int | None = None) -> None:
        """Highlight a nav item, or a watch (``key`` None)."""
        self._group.setExclusive(False)
        for k, btn in self.nav.items():
            btn.setChecked(k == key)
        for wid, btn in self._watch_buttons.items():
            btn.setChecked(key is None and wid == watch_id)
        self._group.setExclusive(True)

    def set_watches(self, items: list[summary.WatchSummary], current: int | None) -> None:
        keep: dict[int, QPushButton] = {}
        for i, s in enumerate(items):
            wid = s.watch.id or 0
            btn = self._watch_buttons.pop(wid, None)
            if btn is None:
                btn = QPushButton()
                btn.setObjectName("watchNav")
                btn.setCheckable(True)
                btn.setCursor(Qt.CursorShape.PointingHandCursor)
                btn.clicked.connect(lambda _=False, w=wid: self.openWatch.emit(w))
            price = summary.money(s.currency, s.price) if s.price is not None else "No price yet"
            if not s.watch.enabled:
                price = "Paused" if s.price is None else f"{price} · paused"
            btn.setText(f"{s.watch.route}\n{price}")
            btn.setToolTip(s.watch.name)
            btn.setChecked(wid == current)
            self._watch_layout.insertWidget(i, btn)
            keep[wid] = btn
        for btn in self._watch_buttons.values():
            btn.deleteLater()
        self._watch_buttons = keep
        self.watches_title.setVisible(bool(items))

    def set_status(self, text: str, tone: str) -> None:
        p = theme.current()
        colour = {"good": p.good, "bad": p.bad, "warn": p.warn, "busy": p.accent}.get(
            tone, p.text_faint
        )
        self.status.setText(text)
        self.status_dot.setPixmap(_dot(colour))

    def apply_theme(self) -> None:
        p = theme.current()
        for btn in self.nav.values():
            name = str(btn.property("iconName"))
            btn.setIcon(icons.icon(name, p.text_muted, 18))
        dark = p.name == "dark"
        self.theme_button.setProperty("iconName", "sun" if dark else "moon")
        self.theme_button.setToolTip(
            "Switch to the light theme" if dark else "Switch to the dark theme"
        )
        refresh_icon(self.theme_button)


def _dot(colour: str) -> QPixmap:
    px = QPixmap(20, 20)
    px.setDevicePixelRatio(2)
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(1, 1, 8, 8)
    painter.end()
    return px
