"""Small shared widgets: labels, cards, badges, sparkline, range bar, toggle,
segmented control, flow layout, card grid, banners, empty states, the question
dialog and the page stack. Movement goes through ``ui/motion.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import (
    QCoreApplication,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QBoxLayout,
    QButtonGroup,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

from flightwatch.ui import icons, motion, theme
from flightwatch.ui.theme import SPACE


def label(text: str = "", role: str | None = None, *, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    if role:
        widget.setProperty("role", role)
    widget.setWordWrap(wrap)
    return widget


def button(
    text: str, variant: str | None = None, icon_name: str | None = None, tooltip: str = ""
) -> QPushButton:
    widget = QPushButton(text)
    if variant:
        widget.setProperty("variant", variant)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        widget.setToolTip(tooltip)
    if icon_name:
        widget.setProperty("iconName", icon_name)
        refresh_icon(widget)
    return widget


def refresh_icon(widget: QAbstractButton) -> None:
    """Re-tint a button's icon for the current theme (after a theme switch)."""
    name = widget.property("iconName")
    if not name:
        return
    p = theme.current()
    variant = widget.property("variant")
    colour = p.on_accent if variant == "primary" else p.bad if variant == "danger" else p.text_muted
    size = QSize(16, 16)
    if isinstance(widget, QPushButton) and widget.text():
        size = QSize(20, 16)  # some air between the icon and the text
    icon = QIcon()
    for mode, tint in ((QIcon.Mode.Normal, colour), (QIcon.Mode.Disabled, p.text_faint)):
        drawn = icons.pixmap(str(name), tint, 16)
        wide = QPixmap(round(size.width() * drawn.devicePixelRatio()), drawn.height())
        wide.setDevicePixelRatio(drawn.devicePixelRatio())
        wide.fill(Qt.GlobalColor.transparent)
        painter = QPainter(wide)
        painter.drawPixmap(0, 0, drawn)
        painter.end()
        icon.addPixmap(wide, mode)
    widget.setIcon(icon)
    widget.setIconSize(size)


def icon_button(icon_name: str, tooltip: str, variant: str = "ghost") -> QToolButton:
    widget = QToolButton()
    widget.setObjectName("iconButton")
    widget.setProperty("variant", variant)
    widget.setProperty("iconName", icon_name)
    widget.setToolTip(tooltip)
    widget.setAccessibleName(tooltip)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    refresh_icon(widget)
    return widget


def hbox(*items: QWidget | int | None, spacing: int = SPACE, margins: int = 0) -> QHBoxLayout:
    """A row; an int adds that much fixed space, None adds a stretch."""
    layout = QHBoxLayout()
    _fill(layout, items, spacing, margins)
    return layout


def capped(widget: QWidget, width: int) -> QHBoxLayout:
    """A widget that fills the row up to ``width`` and stays left.

    Use this, not a bare maximum width in a column: the column would measure
    wrapped text at the full width and cut off its last line.
    """
    widget.setMaximumWidth(width)
    row = hbox(spacing=0)
    row.addWidget(widget, 100)
    row.addStretch(1)
    return row


def vbox(*items: QWidget | int | None, spacing: int = SPACE, margins: int = 0) -> QVBoxLayout:
    layout = QVBoxLayout()
    _fill(layout, items, spacing, margins)
    return layout


def _fill(
    layout: QHBoxLayout | QVBoxLayout,
    items: Sequence[QWidget | int | None],
    spacing: int,
    margins: int,
) -> None:
    layout.setSpacing(spacing)
    layout.setContentsMargins(margins, margins, margins, margins)
    for item in items:
        if item is None:
            layout.addStretch(1)
        elif isinstance(item, int):
            layout.addSpacing(item)
        else:
            layout.addWidget(item)


class Card(QFrame):
    """A rounded surface. ``clicked`` fires on a click that is not on a child button."""

    clicked = Signal()

    def __init__(self, name: str = "card", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(2 * SPACE, 2 * SPACE, 2 * SPACE, 2 * SPACE)
        self.body.setSpacing(SPACE)
        self._press: QPoint | None = None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            self._press is not None
            and event.button() == Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press).manhattanLength() < 8
        ):
            self.clicked.emit()
        self._press = None
        super().mouseReleaseEvent(event)


class RowPanel(Card):
    """Settings as rows split by hairlines: what it is and a hint on the left, the
    controls on the right."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("section", parent)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(0)

    def add(self, title: str, *controls: QWidget, hint: str | QLabel = "") -> QWidget:
        """One row; returns it."""
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addStretch(1)
        name = label(title)
        texts.addWidget(name)
        if isinstance(hint, str) and hint:
            hint = label(hint, "hint", wrap=True)
        if isinstance(hint, QLabel):
            texts.addWidget(hint)
        texts.addStretch(1)
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(2 * SPACE)
        layout.addLayout(texts, 1)
        for control in controls:
            if not control.accessibleName():
                control.setAccessibleName(title)
            layout.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        if controls:
            name.setBuddy(controls[0])
        self._append(row)
        return row

    def add_foot(self, *widgets: QWidget) -> None:
        """Buttons and results that belong to the whole group."""
        row = QWidget()
        layout = QVBoxLayout(row)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(SPACE)
        for widget in widgets:
            layout.addWidget(widget)
        self._append(row)

    def _append(self, row: QWidget) -> None:
        if self.body.count():
            self.body.addWidget(divider())
        self.body.addWidget(row)


def divider(vertical: bool = False) -> QFrame:
    line = QFrame()
    line.setObjectName("vdivider" if vertical else "divider")
    return line


def kbd(text: str) -> QLabel:
    """A keycap, for naming a shortcut."""
    cap = QLabel(text)
    cap.setObjectName("kbd")
    cap.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
    return cap


class CountLabel(QLabel):
    """A number that counts to its new value instead of jumping there.

    Only a change you are looking at counts up or down; the first value, and
    any set while the label is hidden, are simply shown.
    """

    def __init__(self, role: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", role)
        self._value: int | None = None
        self._from = 0
        self._format: Callable[[int], str] = str
        self._tween = motion.Tween(self, self._step)

    def set_number(self, value: int, fmt: Callable[[int], str] = str) -> None:
        old, self._value, self._format = self._value, value, fmt
        if old == value and self._tween.running:
            return
        if old is None or old == value or not self.isVisible():
            self._tween.stop()
            self.setText(fmt(value))
            return
        self._from = old
        self._tween.run(motion.COUNT_MS)

    def set_text(self, text: str) -> None:
        """Words instead of a number ("No price yet")."""
        self._tween.stop()
        self._value = None
        self.setText(text)

    def _step(self, t: float) -> None:
        if self._value is not None:
            self.setText(self._format(round(motion.mix(self._from, self._value, t))))


class ElidedLabel(QLabel):
    """One line that ends in "…" when there is no room for all of it.

    The whole text is in the tooltip then. It never forces its parent wider.
    """

    def __init__(self, role: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if role:
            self.setProperty("role", role)
        self.setMinimumWidth(1)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def paintEvent(self, event: QPaintEvent) -> None:
        room = self.contentsRect()
        shown = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, room.width()
        )
        self.setToolTip(self.text() if shown != self.text() else "")
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        painter.drawText(room, int(self.alignment()), shown)
        painter.end()


class Badge(QLabel):
    def __init__(self, text: str = "", tone: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("badge")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.set(text, tone)

    def set(self, text: str, tone: str = "") -> None:
        self.setText(text)
        self.setVisible(bool(text))
        theme.set_prop(self, "tone", tone)


LEVEL_BADGES = {
    "low": ("Low price", "good"),
    "typical": ("Typical", ""),
    "high": ("High price", "bad"),
}


def level_badge_text(level: str | None) -> tuple[str, str]:
    """Google price level → (badge text, tone)."""
    return LEVEL_BADGES.get(level or "", ("", ""))


class Sparkline(QWidget):
    """Recent prices as a small line: the usual range as a soft band, the target as a
    dashed line, and the last point marked."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: list[int] = []
        self._band: tuple[int, int] | None = None
        self._target: int | None = None
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(52)

    def set_values(
        self,
        values: Sequence[int],
        band: tuple[int, int] | None = None,
        target: int | None = None,
    ) -> None:
        self._values = list(values)
        self._band = band
        self._target = target
        self.setToolTip(
            f"Last {len(values)} checks: low {min(values):,}, high {max(values):,}".replace(
                ",", "'"
            )
            if values
            else "No prices yet"
        )
        self.update()

    def values(self) -> list[int]:
        return list(self._values)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(4, 5, -5, -5)
        values = self._values
        if len(values) < 2:
            painter.setPen(QPen(QColor(p.border_strong), 1, Qt.PenStyle.DashLine))
            y = rect.center().y()
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            if values:
                painter.setBrush(QColor(p.accent))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(rect.right(), y), 4, 4)
            painter.end()
            return
        # The prices set the scale; band and target only show where they fall into it.
        low, high = min(values), max(values)
        pad = max(1.0, (high - low) * 0.12, high * 0.004)
        bottom, top = low - pad, high + pad

        def y_of(value: float) -> float:
            return rect.bottom() - (value - bottom) / (top - bottom) * rect.height()

        if self._band is not None:
            upper = max(rect.top(), y_of(self._band[1]))
            lower = min(rect.bottom(), y_of(self._band[0]))
            if lower > upper:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(p.surface_alt))
                painter.drawRoundedRect(
                    QRectF(rect.left(), upper, rect.width(), lower - upper), 4, 4
                )
        if self._target is not None and bottom <= self._target <= top:
            painter.setPen(QPen(QColor(p.warn), 1, Qt.PenStyle.DashLine))
            y = y_of(self._target)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
        step = rect.width() / (len(values) - 1)
        points = [QPointF(rect.left() + i * step, y_of(v)) for i, v in enumerate(values)]
        line = QPainterPath(points[0])
        for pt in points[1:]:
            line.lineTo(pt)
        pen = QPen(QColor(p.accent), 2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(line)
        painter.setPen(QPen(QColor(p.surface), 2))
        painter.setBrush(QColor(p.accent))
        painter.drawEllipse(points[-1], 5, 5)
        painter.end()


class RangeBar(QWidget):
    """Where a price sits against Google's usual range, with the target as a tick."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._price: int | None = None
        self._usual: tuple[int, int] | None = None
        self._target: int | None = None
        self.setFixedHeight(18)
        self.setMinimumWidth(80)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, price: int | None, usual: tuple[int, int] | None, target: int | None) -> None:
        self._price, self._usual, self._target = price, usual, target
        self.setVisible(price is not None and usual is not None)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._price is None or self._usual is None:
            return
        p = theme.current()
        low, high = self._usual
        values = [low, high, self._price, *([self._target] if self._target else [])]
        pad = max(1.0, (max(values) - min(values)) * 0.12)
        start, end = min(values) - pad, max(values) + pad
        rect = QRectF(self.rect()).adjusted(6, 0, -6, 0)
        y = rect.center().y()

        def x_of(value: float) -> float:
            return rect.left() + (value - start) / (end - start) * rect.width()

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(p.surface_alt))
        painter.drawRoundedRect(QRectF(rect.left() - 4, y - 3, rect.width() + 8, 6), 3, 3)
        painter.setBrush(QColor(p.border_strong))
        painter.drawRoundedRect(QRectF(x_of(low), y - 3, x_of(high) - x_of(low), 6), 3, 3)
        if self._target:
            painter.setBrush(QColor(p.warn))
            painter.drawRoundedRect(QRectF(x_of(self._target) - 1, y - 8, 2, 16), 1, 1)
        colour = p.good if self._price < low else p.bad if self._price > high else p.accent
        painter.setPen(QPen(QColor(p.surface), 2))
        painter.setBrush(QColor(colour))
        painter.drawEllipse(QPointF(x_of(self._price), y), 6, 6)
        painter.end()


class BudgetMeter(QWidget):
    """Searches used so far, with a tick where an even pace over the cycle would be."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.share = 0.0
        self.pace = 0.0
        self.tone = ""
        self._shown = 0.0
        self._from = 0.0
        self._tween = motion.Tween(self, self._step)
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set(self, share: float, pace: float, tone: str) -> None:
        share, self.pace, self.tone = min(1.0, max(0.0, share)), min(1.0, max(0.0, pace)), tone
        if share != self.share:
            self.share = share
            self._from = self._shown
            if self.isVisible():
                self._tween.run(motion.COUNT_MS)
            else:
                self._tween.stop()
                self._shown = share
        self.update()

    def _step(self, t: float) -> None:
        self._shown = motion.mix(self._from, self.share, t)
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        track = QRectF(0, 3, self.width(), 6)
        painter.setBrush(QColor(p.surface_hover))
        painter.drawRoundedRect(track, 3, 3)
        if self._shown > 0:
            colour = {"bad": p.bad, "warn": p.warn}.get(self.tone, p.accent)
            painter.setBrush(QColor(colour))
            painter.drawRoundedRect(QRectF(0, 3, max(6.0, track.width() * self._shown), 6), 3, 3)
        if 0 < self.pace < 1:
            x = track.width() * self.pace
            painter.setBrush(QColor(p.surface))
            painter.drawRect(QRectF(x - 2.5, 0, 5, 12))
            painter.setBrush(QColor(p.text_muted))
            painter.drawRoundedRect(QRectF(x - 1, 0, 2, 12), 1, 1)
        painter.end()


class RouteLine(QWidget):
    """The line between two airports, with a little plane on its way."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.round_trip = True
        self.setFixedHeight(20)
        self.setMinimumWidth(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        y, mid = self.height() / 2, self.width() / 2
        painter.setPen(QPen(QColor(p.border_strong), 1.5))
        painter.drawLine(QPointF(7, y), QPointF(mid - 12, y))
        painter.drawLine(QPointF(mid + 12, y), QPointF(self.width() - 7, y))
        painter.setBrush(QColor(p.surface))
        painter.drawEllipse(QPointF(4, y), 2.5, 2.5)
        painter.drawEllipse(QPointF(self.width() - 4, y), 2.5, 2.5)
        jet = icons.pixmap("jet", p.accent, 16)
        painter.drawPixmap(QPointF(mid - 8, y - 8), jet)
        painter.end()


class Toggle(QAbstractButton):
    """An on/off switch with a short slide animation."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, 24)
        self._offset = 0.0
        self._from = 0.0
        self._anim = motion.Tween(self, self._slide)
        self.toggled.connect(self._animate)

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._anim.stop()
        self._offset = 1.0 if checked else 0.0
        self.update()

    def _animate(self, checked: bool) -> None:
        self._from = self._offset
        self._anim.run(200 if self.isVisible() else 0)

    def _slide(self, t: float) -> None:
        self._offset = motion.mix(self._from, 1.0 if self.isChecked() else 0.0, t)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(40, 24)

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        track = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        on = QColor(p.accent)
        off = QColor(p.border_strong)
        t = self._offset
        colour = QColor(
            round(off.red() + (on.red() - off.red()) * t),
            round(off.green() + (on.green() - off.green()) * t),
            round(off.blue() + (on.blue() - off.blue()) * t),
        )
        if not self.isEnabled():
            colour.setAlphaF(0.4)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        # A held knob stretches toward where it is going.
        d = track.height() - 6
        w = d + (4 if self.isDown() else 0)
        x = track.left() + 3 + t * (track.width() - 6 - w)
        painter.setBrush(QColor(p.on_accent if p.name == "dark" and t > 0.5 else "#fffefb"))
        painter.drawRoundedRect(QRectF(x, track.top() + 3, w, d), d / 2, d / 2)
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(p.text), 1))
            painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        painter.end()


class Segmented(QWidget):
    """A row of exclusive choices on one track; the raised piece glides to the chosen one.

    ``changed`` sends the selected value.
    """

    changed = Signal(object)

    def __init__(
        self, options: Sequence[tuple[str, object]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        track = QFrame()
        track.setObjectName("segTrack")
        self._mark = QFrame(track)
        self._mark.setObjectName("segMark")
        self._glide = motion.Glide(self._mark)
        row = QHBoxLayout(track)
        row.setContentsMargins(3, 3, 3, 3)
        row.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._values: list[object] = []
        for i, (text, value) in enumerate(options):
            btn = QPushButton(text)
            btn.setObjectName("segment")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._group.addButton(btn, i)
            row.addWidget(btn)
            self._values.append(value)
        track.installEventFilter(self)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(track)
        layout.addStretch(1)
        self._track = track
        if self._values:
            self._group.button(0).setChecked(True)
        self._group.idClicked.connect(self._on_click)

    def value(self) -> object:
        return self._values[self._group.checkedId()]

    def set_value(self, value: object) -> None:
        if value in self._values:
            self._group.button(self._values.index(value)).setChecked(True)
            self._place(animate=True)

    def buttons(self) -> list[QAbstractButton]:
        return list(self._group.buttons())

    def _on_click(self, index: int) -> None:
        self._place(animate=True)
        self.changed.emit(self._values[index])

    def _place(self, *, animate: bool) -> None:
        button = self._group.checkedButton()
        if button is not None and button.width() > 0:
            self._mark.lower()
            self._glide.to(button.geometry(), animate=animate)

    def eventFilter(self, watched: object, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest):
            layout = self._track.layout()
            if layout is not None:
                layout.activate()
            self._place(animate=False)
        return False


class SideBySide(QWidget):
    """Two parts in one row, the second at the right; below each other when the row is
    too narrow for both."""

    def __init__(self, first: QWidget, second: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._parts = (first, second)
        self._row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(12)
        self._row.addWidget(first, 1)
        self._row.addWidget(second)

    def is_stacked(self) -> bool:
        return self._row.direction() == QBoxLayout.Direction.TopToBottom

    def minimumSizeHint(self) -> QSize:
        hints = [part.minimumSizeHint() for part in self._parts]
        return QSize(max(h.width() for h in hints), self._row.minimumSize().height())

    def _fit(self) -> None:
        need = sum(part.minimumSizeHint().width() for part in self._parts) + self._row.spacing()
        down = need > self.width()
        if down != self.is_stacked():
            self._row.setDirection(
                QBoxLayout.Direction.TopToBottom if down else QBoxLayout.Direction.LeftToRight
            )

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            self._fit()
        return super().event(event)


class TilePanel(Card):
    """Tiles in one row split by hairlines, or two by two when they do not fit."""

    def __init__(self, tiles: Sequence[QWidget], parent: QWidget | None = None) -> None:
        super().__init__("card", parent)
        self.tiles = list(tiles)
        self.columns = 0
        self._grid = QGridLayout()
        self._grid.setSpacing(0)
        self.body.setContentsMargins(1, 1, 1, 1)
        self.body.addLayout(self._grid)
        self._arrange(len(self.tiles))
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)

    def _need(self, columns: int) -> int:
        widest = [0] * columns
        for n, tile in enumerate(self.tiles):
            widest[n % columns] = max(widest[n % columns], tile.minimumSizeHint().width())
        return sum(widest) + 2

    def minimumSizeHint(self) -> QSize:
        return QSize(self._need(2), super().minimumSizeHint().height())

    def _arrange(self, columns: int) -> None:
        if columns == self.columns:
            return
        self.columns = columns
        for n, tile in enumerate(self.tiles):
            self._grid.addWidget(tile, n // columns, n % columns)
        for column in range(len(self.tiles)):
            self._grid.setColumnStretch(column, 1 if column < columns else 0)

    def event(self, event: QEvent) -> bool:
        if event.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            n = len(self.tiles)
            self._arrange(n if self._need(n) <= self.width() else 2)
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        line = QColor(theme.current().border)
        for n, tile in enumerate(self.tiles):
            box = tile.geometry()
            if n % self.columns:
                painter.fillRect(box.left(), box.top(), 1, box.height(), line)
            if n >= self.columns:
                painter.fillRect(box.left(), box.top(), box.width(), 1, line)
        painter.end()


class FlowLayout(QLayout):
    """Lays children left to right and wraps (cards, chips)."""

    def __init__(self, parent: QWidget | None = None, spacing: int = SPACE) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self._spacing = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def addWidget(self, widget: QWidget) -> None:
        self.addChildWidget(widget)
        self._items.append(QWidgetItem(widget))
        self.invalidate()

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._layout(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._layout(rect, apply=True)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect: QRect, *, apply: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, row_h = area.x(), area.y(), 0
        for item in self._items:
            widget = item.widget()
            if widget is not None and widget.isHidden():
                continue
            hint = item.sizeHint()
            if x + hint.width() > area.right() + 1 and row_h > 0:
                x = area.x()
                y += row_h + self._spacing
                row_h = 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self._spacing
            row_h = max(row_h, hint.height())
        return y + row_h - rect.y() + m.bottom()


class CardGrid(QWidget):
    """Cards in equal columns that reflow with the window width.

    When the order changes, the cards that stay glide to their new place.
    """

    def __init__(self, min_card_width: int = 300, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._min = min_card_width
        self._cards: list[QWidget] = []
        self._from: dict[QWidget, QRect] = {}
        self._to: dict[QWidget, QRect] = {}
        self._tween = motion.Tween(self, self._step)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def set_cards(self, cards: Sequence[QWidget]) -> None:
        if list(cards) == self._cards:
            return
        moved = {card: card.geometry() for card in self._cards if card in cards}
        for card in self._cards:
            if card not in cards:
                card.hide()
                card.deleteLater()
        self._cards = list(cards)
        for card in self._cards:
            if card.parent() is not self:
                card.setParent(self)
                card.show()
        self.updateGeometry()
        self._place()
        if moved and self.isVisible() and motion.level() == "full":
            self._from = {
                card: old for card, old in moved.items() if old != self._to.get(card, old)
            }
            if self._from:
                for card, old in self._from.items():
                    card.setGeometry(old)
                self._tween.run(motion.REORDER_MS)

    def cards(self) -> list[QWidget]:
        return list(self._cards)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._place()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:  # a card wants another height
            self.updateGeometry()
            self._place(keep_moving=True)
        return super().event(event)

    def card_min_width(self) -> int:
        widths = [c.minimumSizeHint().width() for c in self._cards]
        return max([self._min, *widths])

    def columns(self, width: int) -> int:
        gap = 2 * SPACE
        return max(1, min(3, (max(1, width) + gap) // (self.card_min_width() + gap)))

    def minimumSizeHint(self) -> QSize:
        return QSize(self.card_min_width(), 0)

    def sizeHint(self) -> QSize:
        width = self.width() if self.width() > 0 else self.card_min_width()
        return QSize(self.card_min_width(), self.heightForWidth(width))

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        rects = self._rects(width)
        return max((r.bottom() + 1 for r in rects), default=0)

    def _rects(self, width: int) -> list[QRect]:
        gap = 2 * SPACE
        columns = self.columns(width)
        card_width = (width - gap * (columns - 1)) // columns
        rects: list[QRect] = []
        y = 0
        for start in range(0, len(self._cards), columns):
            row = self._cards[start : start + columns]
            height = max(
                c.heightForWidth(card_width) if c.hasHeightForWidth() else c.sizeHint().height()
                for c in row
            )
            rects += [QRect(i * (card_width + gap), y, card_width, height) for i in range(len(row))]
            y += height + gap
        return rects

    def _place(self, *, keep_moving: bool = False) -> None:
        self._to = dict(zip(self._cards, self._rects(self.width()), strict=True))
        if keep_moving and self._tween.running:
            return
        self._tween.stop()
        for card, rect in self._to.items():
            card.setGeometry(rect)

    def _step(self, t: float) -> None:
        for card, old in self._from.items():
            if card in self._to:
                card.setGeometry(motion.mix_rect(old, self._to[card], t))


class Fold(QWidget):
    """Makes room for its content and closes the gap again, instead of popping."""

    def __init__(self, content: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.content = content
        content.setParent(self)
        self._open = False
        self._t = 0.0
        self._from = 0.0
        self._tween = motion.Tween(self, self._step, self._done)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        content.hide()
        self.hide()

    def is_open(self) -> bool:
        return self._open

    def set_open(self, on: bool) -> None:
        if on == self._open:
            return
        self._open = on
        self._from = self._t
        if on:
            self.content.show()
            self.show()
        window = self.window()
        if window.isVisible() and (self.isVisible() or on):
            self._tween.run(
                motion.FOLD_IN_MS if on else motion.FOLD_OUT_MS,
                motion.EASE_OUT if on else motion.EASE_IN,
            )
        else:
            self._tween.stop()
            self._step(1.0)
            self._done()

    def _step(self, t: float) -> None:
        self._t = motion.mix(self._from, 1.0 if self._open else 0.0, t)
        self.updateGeometry()

    def _done(self) -> None:
        if not self._open:
            self.content.hide()
            self.hide()

    def _content_height(self, width: int) -> int:
        if self.content.hasHeightForWidth():
            return self.content.heightForWidth(width)
        return self.content.sizeHint().height()

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return round(self._content_height(width) * self._t)

    def sizeHint(self) -> QSize:
        width = self.width() or self.content.sizeHint().width()
        return QSize(self.content.sizeHint().width(), self.heightForWidth(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, 0)

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
            self._fit()
        return super().event(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        self.content.setGeometry(0, 0, self.width(), self._content_height(self.width()))


class Banner(QFrame):
    """A one-line notice with an optional action button and one to wave it away."""

    actionClicked = Signal()
    dismissed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.text = label(wrap=True)
        self.action = button("")
        self.action.clicked.connect(self.actionClicked)
        self.dismiss = button("", "ghost")
        self.dismiss.clicked.connect(self.dismissed)
        layout = hbox(self.text, self.dismiss, self.action, margins=SPACE + 4)
        layout.setStretch(0, 1)
        self.setLayout(layout)
        self.hide()

    def show_message(self, text: str, tone: str = "", action: str = "", dismiss: str = "") -> None:
        self.text.setText(text)
        self.action.setText(action)
        self.action.setVisible(bool(action))
        self.dismiss.setText(dismiss)
        self.dismiss.setVisible(bool(dismiss))
        theme.set_prop(self, "tone", tone)
        self.setVisible(bool(text))


class EmptyState(QFrame):
    def __init__(
        self,
        title: str,
        text: str,
        action: QPushButton | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("emptyState")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # The text sits in a column of fixed maximum width that fills it, so the
        # wrapped label gets a real width and asks for enough height (a label
        # centred by layout alignment gets its one-line size and is clipped).
        column = QWidget()
        column.setMaximumWidth(420)
        inner = vbox(spacing=SPACE)
        inner.setContentsMargins(0, 0, 0, 0)
        self.icon = QLabel()
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon.setPixmap(icons.pixmap("plane", theme.current().accent, 36))
        self.title = label(title, "h2")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text = label(text, "muted", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        for w in (self.icon, self.title, self.text):
            inner.addWidget(w)
        if action is not None:
            inner.addSpacing(SPACE)
            inner.addWidget(action, 0, Qt.AlignmentFlag.AlignHCenter)
        column.setLayout(inner)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(column, 100)
        row.addStretch(1)
        layout = vbox(margins=5 * SPACE)
        layout.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        self.setLayout(layout)


class PageStack(QStackedWidget):
    """A stacked widget whose pages leave and arrive instead of popping.

    ``direction`` says where the new page lies: 1 to the right (deeper), -1 to
    the left (back), 0 neither. Both pages are drawn from a picture taken once,
    so a page full of charts moves as smoothly as an empty one.
    """

    SHIFT = 28

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pages")
        self.animate = True
        self._overlay = _PageTurn(self)

    def is_turning(self) -> bool:
        return self._overlay.isVisible()

    def show_page(self, widget: QWidget, direction: int = 0) -> None:
        old = self.currentWidget()
        if old is widget:
            return
        self._overlay.finish()
        if old is None or not self.animate or not self.isVisible() or not motion.is_on():
            self.setCurrentWidget(widget)
            return
        before = old.grab()
        self.setCurrentWidget(widget)
        widget.setGeometry(self.contentsRect())
        # The picture must show the page as it will be: lay it out now, and let
        # the chart measure its axis, which it does while painting.
        for _ in range(2):
            QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
            after = widget.grab()
        shift = self.SHIFT if motion.level() == "full" else 0
        self._overlay.start(before, after, direction, shift)

    def show_step(self, index: int) -> None:
        """For pages in a row: later ones come from the right, earlier from the left."""
        widget = self.widget(index)
        if widget is not None:
            self.show_page(widget, 1 if index > self.currentIndex() else -1)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._overlay.finish()


class _PageTurn(QWidget):
    """Lies over the stack for the length of one page change."""

    def __init__(self, stack: QWidget) -> None:
        super().__init__(stack)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._old = QPixmap()
        self._new = QPixmap()
        self._direction = 0
        self._shift = 0
        self._t = 1.0
        self._tween = motion.Tween(self, self._step, self.finish)
        self.hide()

    def start(self, old: QPixmap, new: QPixmap, direction: int, shift: int) -> None:
        self._old, self._new = old, new
        self._direction, self._shift = direction, shift
        self._t = 0.0
        parent = self.parentWidget()
        assert parent is not None
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self._tween.run(motion.PAGE_MS)

    def finish(self) -> None:
        self._tween.stop()
        if not self.isHidden():
            self.hide()
            self._old = self._new = QPixmap()

    def _step(self, t: float) -> None:
        self._t = t
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.current().window))
        t, side = self._t, self._direction
        # The old page is gone by half way, so the two never read as a double exposure.
        painter.setOpacity(max(0.0, 1.0 - t * 2))
        painter.drawPixmap(QPointF(-side * self._shift * t, 0), self._old)
        painter.setOpacity(min(1.0, max(0.0, (t - 0.25) / 0.75)))
        rest = self._shift * (1 - t)
        offset = QPointF(side * rest, 0) if side else QPointF(0, rest / 3)
        painter.drawPixmap(offset, self._new)
        painter.end()


class AskDialog(QDialog):
    """A question in the app's own look, instead of the system's message box."""

    def __init__(
        self, title: str, text: str, confirm: str, *, danger: bool = False, parent: QWidget
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedWidth(440)
        self.confirm_button = button(confirm, "danger" if danger else "primary")
        self.cancel_button = button("Cancel", "ghost")
        self.confirm_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        layout = vbox(label(title, "h2", wrap=True), label(text, "muted", wrap=True))
        layout.setContentsMargins(3 * SPACE, 3 * SPACE, 3 * SPACE, 2 * SPACE)
        layout.addSpacing(SPACE)
        layout.addLayout(hbox(None, self.cancel_button, self.confirm_button))
        self.setLayout(layout)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.cancel_button.setFocus()  # Enter never deletes by accident


def ask(parent: QWidget, title: str, text: str, confirm: str, *, danger: bool = False) -> bool:
    dialog = AskDialog(title, text, confirm, danger=danger, parent=parent)
    try:
        return dialog.exec() == QDialog.DialogCode.Accepted
    finally:
        dialog.deleteLater()
