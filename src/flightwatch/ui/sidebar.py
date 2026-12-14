"""Left sidebar: brand, navigation, the list of watches and the check status (SPEC 7).

One highlight marks where you are and glides between the items, whether a
page or a watch. A count next to "Alerts" says how many came since you last
looked.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from flightwatch import __version__, summary
from flightwatch.ui import icons, motion, theme
from flightwatch.ui.theme import SPACE
from flightwatch.ui.tray import app_icon
from flightwatch.ui.widgets import hbox, icon_button, label, refresh_icon

NAV = [
    ("dashboard", "Dashboard", "dashboard"),
    ("alerts", "Alerts", "bell"),
    ("settings", "Settings", "settings"),
]
WIDTH = 248


class WatchRow(QPushButton):
    """A watch in the sidebar: the route, its price and which way it last went."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(50)
        self.route = ""
        self.name = ""
        self.price = ""
        self.change = 0
        self.paused = False

    def set_summary(self, s: summary.WatchSummary) -> None:
        self.route = s.watch.route
        self.name = (
            s.watch.name if s.watch.name != s.watch.route else summary.places(s.watch.destinations)
        )
        self.price = summary.money(s.currency, s.price) if s.price is not None else ""
        self.change = s.change or 0
        self.paused = not s.watch.enabled
        state = "paused" if self.paused else self.price or "no price yet"
        self.setToolTip(f"{s.watch.name}\n{self.route}: {state}")
        self.setAccessibleName(f"{self.route}, {state}")
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.hasFocus():
            painter.setPen(QPen(QColor(p.border_strong), 1))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        strong = self.isChecked() or self.underMouse()
        box = self.rect().adjusted(11, 7, -11, -7)
        top = QRect(box.left(), box.top(), box.width(), box.height() // 2)
        bottom = QRect(box.left(), top.bottom() + 1, box.width(), box.height() - top.height())
        left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        right = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter

        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        price = "Paused" if self.paused else self.price
        used = painter.fontMetrics().horizontalAdvance(price) + (10 if price else 0)
        painter.setPen(QColor(p.text_faint if self.paused or not strong else p.text))
        painter.drawText(top, int(right), price)
        painter.setPen(QColor(p.text if strong else p.text_muted))
        room = top.adjusted(0, 0, -used, 0)
        elide = Qt.TextElideMode.ElideRight
        painter.drawText(
            room, int(left), painter.fontMetrics().elidedText(self.route, elide, room.width())
        )
        font.setPixelSize(12)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(p.text_faint))
        arrow = 16 if self.change and not self.paused else 0
        room = bottom.adjusted(0, 0, -arrow - 4, 0)
        painter.drawText(
            room, int(left), painter.fontMetrics().elidedText(self.name, elide, room.width())
        )
        if arrow:
            down = self.change < 0
            pic = icons.pixmap("arrow_down" if down else "arrow_up", p.good if down else p.bad, 12)
            painter.drawPixmap(QPointF(bottom.right() - 11, bottom.center().y() - 5), pic)
        painter.end()


class Sidebar(QFrame):
    navigate = Signal(str)  # "dashboard", "alerts", "settings"
    openWatch = Signal(int)
    themeToggled = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(WIDTH)
        self._mark = QFrame(self)
        self._mark.setObjectName("navMark")
        self._glide = motion.Glide(self._mark)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.nav: dict[str, QPushButton] = {}
        self._watch_buttons: dict[int, WatchRow] = {}

        self.logo = QLabel()
        self.logo.setPixmap(app_icon().pixmap(26, 26))
        brand = label("FlightWatch")
        brand.setObjectName("brand")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 2 * SPACE, 12, 12)
        layout.setSpacing(2)
        layout.addLayout(hbox(self.logo, brand, None, spacing=10, margins=4))
        layout.addSpacing(2 * SPACE)
        for n, (key, text, icon_name) in enumerate(NAV, start=1):
            btn = QPushButton(text)
            btn.setObjectName("navButton")
            btn.setCheckable(True)
            btn.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click needs no focus ring
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("iconName", icon_name)
            btn.setIconSize(QSize(18, 18))
            btn.setToolTip(f"{text} (Ctrl+{n})")
            btn.clicked.connect(lambda _=False, k=key: self.navigate.emit(k))
            self._group.addButton(btn)
            self.nav[key] = btn
            layout.addWidget(btn)
        self.alert_count = QLabel(self.nav["alerts"])
        self.alert_count.setObjectName("navCount")
        self.alert_count.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.alert_count.hide()
        self.alert_count.setFixedHeight(18)
        count_row = hbox(None, self.alert_count)
        count_row.setContentsMargins(0, 0, 10, 0)
        self.nav["alerts"].setLayout(count_row)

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
        scroll.viewport().setAutoFillBackground(False)
        self._watch_box.setObjectName("scrollBody")
        self._scroll = scroll
        self._watch_box.installEventFilter(self)
        scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._place(animate=False))
        layout.addWidget(scroll, 1)

        self.status_dot = QLabel()
        self.status = label("", "caption", wrap=True)
        self.theme_button = icon_button("moon", "Switch to the light theme")
        self.theme_button.clicked.connect(self.themeToggled)
        self.version = label("" if __version__.startswith("0.0.0") else f"v{__version__}", "faint")
        layout.addSpacing(SPACE)
        status_row = hbox(self.status_dot, self.status, spacing=8)
        status_row.setStretch(1, 1)
        status_row.setContentsMargins(10, 0, 0, 0)
        layout.addLayout(status_row)
        layout.addSpacing(4)
        foot = hbox(self.version, None, self.theme_button)
        foot.setContentsMargins(10, 0, 0, 0)
        layout.addLayout(foot)
        self.apply_theme()

    # --- the gliding highlight ----------------------------------------------------------

    def _checked(self) -> QPushButton | None:
        buttons: list[QPushButton] = [*self.nav.values(), *self._watch_buttons.values()]
        return next((b for b in buttons if b.isChecked()), None)

    def _place(self, *, animate: bool) -> None:
        target = self._checked()
        if target is None or target.width() <= 0:
            self._glide.to(None)
            return
        rect = QRect(target.mapTo(self, QPoint(0, 0)), target.size())
        if isinstance(target, WatchRow):  # cut off where the list scrolls away
            view = self._scroll.viewport()
            rect &= QRect(view.mapTo(self, QPoint(0, 0)), view.size())
        self._mark.lower()
        self._glide.to(rect, animate=animate)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            QTimer.singleShot(0, self, lambda: self._place(animate=False))
        return super().event(event)

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:  # rows came, went or moved
            QTimer.singleShot(0, self, lambda: self._place(animate=True))
        return False

    def select(self, key: str | None, watch_id: int | None = None) -> None:
        """Highlight a nav item, or a watch (``key`` None)."""
        self._group.setExclusive(False)
        for k, btn in self.nav.items():
            btn.setChecked(k == key)
        for wid, row in self._watch_buttons.items():
            row.setChecked(key is None and wid == watch_id)
        self._group.setExclusive(True)
        self._place(animate=True)

    # --- content --------------------------------------------------------------------------

    def set_watches(self, items: list[summary.WatchSummary], current: int | None) -> None:
        keep: dict[int, WatchRow] = {}
        for i, s in enumerate(items):
            wid = s.watch.id or 0
            row = self._watch_buttons.pop(wid, None)
            if row is None:
                row = WatchRow()
                row.clicked.connect(lambda _=False, w=wid: self.openWatch.emit(w))
            row.set_summary(s)
            row.setChecked(wid == current)
            if self._watch_layout.indexOf(row) != i:
                self._watch_layout.insertWidget(i, row)
            keep[wid] = row
        for row in self._watch_buttons.values():
            row.hide()
            row.deleteLater()
        self._watch_buttons = keep
        self.watches_title.setVisible(bool(items))
        self._place(animate=True)

    def set_alert_count(self, count: int) -> None:
        self.alert_count.setText("99+" if count > 99 else str(count))
        self.alert_count.setVisible(count > 0)
        self.alert_count.setToolTip(f"{count} new since you last looked")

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
            btn.setIconSize(QSize(18, 18))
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
