"""Small shared widgets: labels, cards, badges, sparkline, toggle, segmented control,
flow layout, banners, empty states and the page stack with a soft slide-in.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QFrame,
    QGraphicsOpacityEffect,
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

from flightwatch.ui import icons, theme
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
    widget.setIcon(icons.icon(str(name), colour, 16))
    widget.setIconSize(QSize(16, 16))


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


def divider() -> QFrame:
    line = QFrame()
    line.setObjectName("divider")
    return line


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
    """A small line chart of recent prices with a soft flat fill and the last point marked."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: list[int] = []
        self.setMinimumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(44)

    def set_values(self, values: Sequence[int]) -> None:
        self._values = list(values)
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
        rect = QRectF(self.rect()).adjusted(3, 4, -4, -4)
        values = self._values
        if len(values) < 2:
            pen = QPen(theme.qcolor(p.border_strong), 1.5, Qt.PenStyle.DashLine)
            painter.setPen(pen)
            y = rect.center().y()
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            if values:
                painter.setBrush(QColor(p.accent))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(rect.right(), y), 3, 3)
            painter.end()
            return
        low, high = min(values), max(values)
        span = (high - low) or 1
        step = rect.width() / (len(values) - 1)
        points = [
            QPointF(rect.left() + i * step, rect.bottom() - (v - low) / span * rect.height())
            for i, v in enumerate(values)
        ]
        if high == low:
            points = [QPointF(pt.x(), rect.center().y()) for pt in points]
        line = QPainterPath(points[0])
        for pt in points[1:]:
            line.lineTo(pt)
        area = QPainterPath(line)
        area.lineTo(points[-1].x(), rect.bottom() + 4)
        area.lineTo(points[0].x(), rect.bottom() + 4)
        area.closeSubpath()
        painter.fillPath(area, theme.qcolor(p.accent, 0.12))
        pen = QPen(QColor(p.accent), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawPath(line)
        painter.setPen(QPen(QColor(p.surface), 2))
        painter.setBrush(QColor(p.accent))
        painter.drawEllipse(points[-1], 3.5, 3.5)
        painter.end()


class Toggle(QAbstractButton):
    """An on/off switch with a short slide animation."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(36, 20)
        self._offset = 0.0
        self._anim = QPropertyAnimation(self, b"offset", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = value
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def setChecked(self, checked: bool) -> None:
        super().setChecked(checked)
        self._anim.stop()
        self._offset = 1.0 if checked else 0.0
        self.update()

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._offset)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def sizeHint(self) -> QSize:
        return QSize(36, 20)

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
        d = track.height() - 4
        x = track.left() + 2 + t * (track.width() - 4 - d)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(x, track.top() + 2, d, d))
        if self.hasFocus():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(p.accent_hover), 1))
            painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        painter.end()


class Segmented(QWidget):
    """A row of exclusive buttons. ``changed`` sends the selected value."""

    changed = Signal(object)

    def __init__(
        self, options: Sequence[tuple[str, object]], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._values: list[object] = []
        for i, (text, value) in enumerate(options):
            btn = QPushButton(text)
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            if len(options) == 1:
                btn.setProperty("segment", "only")
            else:
                btn.setProperty(
                    "segment", "first" if i == 0 else "last" if i == len(options) - 1 else "middle"
                )
            self._group.addButton(btn, i)
            layout.addWidget(btn)
            self._values.append(value)
        layout.addStretch(1)
        if self._values:
            self._group.button(0).setChecked(True)
        self._group.idClicked.connect(lambda i: self.changed.emit(self._values[i]))

    def value(self) -> object:
        return self._values[self._group.checkedId()]

    def set_value(self, value: object) -> None:
        if value in self._values:
            self._group.button(self._values.index(value)).setChecked(True)

    def buttons(self) -> list[QAbstractButton]:
        return list(self._group.buttons())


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
    """Cards in equal columns that reflow with the window width."""

    def __init__(self, min_card_width: int = 300, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._min = min_card_width
        self._cards: list[QWidget] = []
        from PySide6.QtWidgets import QGridLayout

        self._grid = QGridLayout(self)
        # The columns follow the width, so the grid must not demand the width of all of them.
        self._grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(2 * SPACE)
        self._columns = 0

    def set_cards(self, cards: Sequence[QWidget]) -> None:
        for card in self._cards:
            if card not in cards:
                self._grid.removeWidget(card)
                card.deleteLater()
        self._cards = list(cards)
        self._columns = 0
        self._reflow()

    def cards(self) -> list[QWidget]:
        return list(self._cards)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._reflow()

    def card_min_width(self) -> int:
        widths = [c.minimumSizeHint().width() for c in self._cards]
        return max([self._min, *widths])

    def minimumSizeHint(self) -> QSize:
        return QSize(self.card_min_width(), self._grid.minimumSize().height())

    def sizeHint(self) -> QSize:
        return self.minimumSizeHint()

    def _reflow(self) -> None:
        width = max(1, self.width())
        card_width = self.card_min_width()
        columns = max(1, min(4, (width + 2 * SPACE) // (card_width + 2 * SPACE)))
        if columns == self._columns and all(self._grid.indexOf(c) >= 0 for c in self._cards):
            return
        self._columns = columns
        for card in self._cards:
            self._grid.removeWidget(card)
        for i, card in enumerate(self._cards):
            self._grid.addWidget(card, i // columns, i % columns)
        for c in range(4):
            self._grid.setColumnStretch(c, 1 if c < columns else 0)
        self.updateGeometry()


class Banner(QFrame):
    """A one-line notice with an optional action button."""

    actionClicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.text = label(wrap=True)
        self.action = button("", "ghost")
        self.action.clicked.connect(self.actionClicked)
        layout = hbox(self.text, None, self.action, margins=SPACE + 4)
        layout.setStretch(0, 1)
        self.setLayout(layout)
        self.hide()

    def show_message(self, text: str, tone: str = "", action: str = "") -> None:
        self.text.setText(text)
        self.action.setText(action)
        self.action.setVisible(bool(action))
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
        self.icon.setPixmap(icons.pixmap("plane", theme.current().accent, 32))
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
    """A stacked widget whose new page fades and slides in (160 ms) instead of popping."""

    DURATION_MS = 180
    SHIFT = 16

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pages")
        self._group: QParallelAnimationGroup | None = None
        self._animating: QWidget | None = None
        self.animate = True

    def show_page(self, widget: QWidget) -> None:
        if self.currentWidget() is widget:
            return
        if self._group is not None:
            self._group.stop()
            self._finish()
        self.setCurrentWidget(widget)
        if not self.animate or not self.isVisible():
            return
        effect = QGraphicsOpacityEffect(widget)
        effect.setOpacity(0.0)
        widget.setGraphicsEffect(effect)
        end = widget.pos()
        fade = QPropertyAnimation(effect, b"opacity", self)
        fade.setDuration(self.DURATION_MS)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        slide = QPropertyAnimation(widget, b"pos", self)
        slide.setDuration(self.DURATION_MS)
        slide.setStartValue(end + QPoint(0, self.SHIFT))
        slide.setEndValue(end)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        group = QParallelAnimationGroup(self)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.finished.connect(self._finish)
        self._group = group
        self._animating = widget
        group.start()

    def _finish(self) -> None:
        widget = self._animating
        if widget is not None:
            widget.setGraphicsEffect(None)  # type: ignore[arg-type]
            widget.move(0, 0)
            self._animating = None
        self._group = None
