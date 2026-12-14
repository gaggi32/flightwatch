"""Alerts: history of every alert with filters by watch, kind and text (SPEC 6, 7).

The newest first, grouped by day: each day is a panel with one row per alert.
Double-click (or Enter) opens a price alert's Google Flights link; an alert
without a link opens its watch.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QPersistentModelIndex,
    QRect,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from flightwatch import db, summary
from flightwatch.ui import icons, theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import EmptyState, Segmented, label

KIND_ROLE = Qt.ItemDataRole.UserRole + 1
WATCH_ROLE = Qt.ItemDataRole.UserRole + 2
TEXT_ROLE = Qt.ItemDataRole.UserRole + 3
DAY_ROLE = Qt.ItemDataRole.UserRole + 4
ALERT_ROLE = Qt.ItemDataRole.UserRole + 5

# rule → (icon, tone)
LOOKS = {
    "target": ("target", "good"),
    "drop": ("trend_down", "good"),
    "low_level": ("tag", "good"),
    "all_time_low": ("star", "good"),
    "rise": ("trend_up", "warn"),
    "summary": ("moon", ""),
}
STATUS_TEXT = {"held": "Waits for quiet hours to end", "pending": "Sending"}

ModelIndex = QModelIndex | QPersistentModelIndex


def kind_of(alert: db.Alert) -> str:
    return "error" if alert.rule in summary.ERROR_RULE_NAMES else "price"


class AlertsModel(QAbstractListModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._alerts: list[db.Alert] = []
        self._routes: dict[int | None, str] = {}

    def set_alerts(self, alerts: list[db.Alert], routes: dict[int | None, str]) -> None:
        if alerts == self._alerts and routes == self._routes:
            return  # keeps the scroll position and the selection
        self.beginResetModel()
        self._alerts = alerts
        self._routes = routes
        self.endResetModel()

    def alert(self, row: int) -> db.Alert:
        return self._alerts[row]

    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._alerts)

    def data(self, index: ModelIndex, role: int = 0) -> Any:
        if not index.isValid():
            return None
        a = self._alerts[index.row()]
        if role == ALERT_ROLE:
            return a
        if role == DAY_ROLE:
            return a.created_at.astimezone().date()
        if role == KIND_ROLE:
            return kind_of(a)
        if role == WATCH_ROLE:
            return a.watch_id
        if role == TEXT_ROLE:
            route = self._routes.get(a.watch_id, "")
            return f"{route} {rule_text(a)} {a.title} {a.message}".casefold()
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            return f"{rule_text(a)}: {a.title}. {a.message}"
        if role == Qt.ItemDataRole.ToolTipRole:
            more = ""
            if a.url:
                more = "\n\nDouble-click to open it on Google Flights"
            elif a.watch_id in self._routes and a.watch_id is not None:
                more = "\n\nDouble-click to open the watch"
            return f"{a.title}\n{a.message}{more}"
        return None


def rule_text(alert: db.Alert) -> str:
    return summary.RULE_LABELS.get(alert.rule, alert.rule.replace("_", " ").capitalize())


class AlertDelegate(QStyledItemDelegate):
    """Draws a day's heading, then its alerts as rows of one panel."""

    ROW = 64
    HEAD = 46
    GAP = 8

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.today = date.today()

    @staticmethod
    def _edges(index: ModelIndex) -> tuple[bool, bool]:
        """(first of its day, last of its day) among the rows showing."""
        model, row, day = index.model(), index.row(), index.data(DAY_ROLE)
        first = row == 0 or model.index(row - 1, 0).data(DAY_ROLE) != day
        last = row == model.rowCount() - 1 or model.index(row + 1, 0).data(DAY_ROLE) != day
        return first, last

    def sizeHint(self, option: QStyleOptionViewItem, index: ModelIndex) -> QSize:
        first, last = self._edges(index)
        return QSize(200, self.ROW + (self.HEAD if first else 0) + (self.GAP if last else 0))

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: ModelIndex) -> None:
        p = theme.current()
        alert: db.Alert = index.data(ALERT_ROLE)
        first, last = self._edges(index)
        area: QRect = option.rect
        state = option.state
        left = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        right = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(theme.app_font())
        if first:
            font.setPixelSize(13)
            font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(font)
            painter.setPen(QColor(p.text_muted))
            head = QRect(area.left() + 2, area.top(), area.width(), self.HEAD - 6)
            painter.drawText(
                head,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                summary.day_heading(index.data(DAY_ROLE), self.today),
            )
            area = area.adjusted(0, self.HEAD, 0, 0)
        row = QRect(area.left(), area.top(), area.width() - 1, self.ROW)

        # The panel: this row's slice of one rounded box around the whole day.
        painter.save()
        painter.setClipRect(row.adjusted(0, 0, 1, 1 if last else 0))
        box = QRectF(row).adjusted(0.5, 0.5 if first else -30, -0.5, -0.5 if last else 30)
        hovered = bool(state & QStyle.StateFlag.State_MouseOver)
        chosen = bool(state & QStyle.StateFlag.State_Selected)
        painter.setPen(QPen(QColor(p.border), 1))
        fill = p.accent_soft if chosen else p.surface_alt if hovered else p.surface
        painter.setBrush(QColor(fill))
        painter.drawRoundedRect(box, theme.RADIUS, theme.RADIUS)
        painter.restore()
        if not first:
            painter.fillRect(QRect(row.left() + 1, row.top(), row.width() - 2, 1), QColor(p.border))

        icon_name, tone = LOOKS.get(alert.rule, ("alert", "bad"))
        colours = {
            "good": (p.good, p.good_soft),
            "warn": (p.warn, p.warn_soft),
            "bad": (p.bad, p.bad_soft),
        }
        ink, soft = colours.get(tone, (p.text_muted, p.surface_alt))
        centre = row.center().y() + 1
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(soft))
        painter.drawEllipse(QRect(row.left() + 18, centre - 17, 34, 34))
        painter.drawPixmap(row.left() + 26, centre - 9, icons.pixmap(icon_name, ink, 18))

        text = row.adjusted(68, 11, -20, -11)
        half = text.height() // 2
        top = QRect(text.left(), text.top(), text.width(), half)
        bottom = QRect(text.left(), text.top() + half, text.width(), half)

        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(p.text_faint))
        when = f"{alert.created_at.astimezone():%H:%M}"
        painter.drawText(top, right, when)
        when_width = painter.fontMetrics().horizontalAdvance(when)
        note = STATUS_TEXT.get(alert.status, "") or rule_text(alert)
        if alert.status == "held":
            painter.setPen(QColor(p.warn))
        painter.drawText(bottom, right, note)
        note_width = painter.fontMetrics().horizontalAdvance(note)

        painter.setPen(QColor(p.text_muted))
        message = " · ".join(line.strip() for line in alert.message.splitlines() if line.strip())
        room = bottom.adjusted(0, 0, -note_width - 20, 0)
        elide = Qt.TextElideMode.ElideRight
        painter.drawText(room, left, painter.fontMetrics().elidedText(message, elide, room.width()))
        font.setPixelSize(14)
        font.setWeight(QFont.Weight.Medium)
        painter.setFont(font)
        painter.setPen(QColor(p.text))
        room = top.adjusted(0, 0, -when_width - 20, 0)
        painter.drawText(
            room, left, painter.fontMetrics().elidedText(alert.title, elide, room.width())
        )
        painter.restore()


class AlertsFilter(QSortFilterProxyModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = "all"
        self.watch_id: int | None = None
        self.text = ""

    def set_filter(
        self, *, kind: str | None = None, watch_id: object = ..., text: str | None = None
    ) -> None:
        if hasattr(self, "beginFilterChange"):  # Qt 6.9+
            self.beginFilterChange()
        if kind is not None:
            self.kind = kind
        if watch_id is not ...:
            self.watch_id = watch_id  # type: ignore[assignment]
        if text is not None:
            self.text = text.strip().casefold()
        if hasattr(self, "endFilterChange"):
            self.endFilterChange()
        else:
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: ModelIndex) -> bool:
        model = self.sourceModel()
        index = model.index(row, 0, parent)
        if self.kind != "all" and model.data(index, KIND_ROLE) != self.kind:
            return False
        if self.watch_id is not None and model.data(index, WATCH_ROLE) != self.watch_id:
            return False
        return not (self.text and self.text not in model.data(index, TEXT_ROLE))


class AlertsPage(QWidget):
    openWatch = Signal(int)

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.store = store
        self.title = label("Alerts", "title")
        self.subtitle = label("", "muted")
        self.kind = Segmented([("All", "all"), ("Price alerts", "price"), ("Problems", "error")])
        self.watch_combo = QComboBox()
        self.watch_combo.setMinimumWidth(220)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search alerts")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(280)
        self.model = AlertsModel(self)
        self.proxy = AlertsFilter(self)
        self.proxy.setSourceModel(self.model)
        self.list = QListView()
        self.list.setObjectName("alertList")
        self.list.setModel(self.proxy)
        self.delegate = AlertDelegate(self.list)
        self.list.setItemDelegate(self.delegate)
        self.list.setMouseTracking(True)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.verticalScrollBar().setSingleStep(24)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.activated.connect(self._open)
        self.empty = EmptyState(
            "No alerts yet",
            "Alerts appear here when a price matches one of your rules, or when something "
            "needs your attention.",
        )
        self.no_match = label("No alerts match these filters.", "muted")
        self.no_match.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4 * SPACE, 3 * SPACE, 4 * SPACE, 4 * SPACE)
        layout.setSpacing(2 * SPACE)
        head = QVBoxLayout()
        head.setSpacing(2)
        head.addWidget(self.title)
        head.addWidget(self.subtitle)
        layout.addLayout(head)
        filters = QHBoxLayout()
        filters.setSpacing(SPACE)
        filters.addWidget(self.kind)
        filters.addWidget(self.watch_combo)
        filters.addStretch(1)
        filters.addWidget(self.search)
        layout.addLayout(filters)
        layout.addWidget(self.list, 1)
        layout.addWidget(self.no_match, 1)
        layout.addWidget(self.empty, 1)

        self.kind.changed.connect(lambda v: self._filter(kind=str(v)))
        self.watch_combo.currentIndexChanged.connect(
            lambda _i: self._filter(watch_id=self.watch_combo.currentData())
        )
        self.search.textChanged.connect(lambda t: self._filter(text=t))

    def refresh(self) -> None:
        self.delegate.today = self.store.now().astimezone().date()
        watches = self.store.watches()
        routes: dict[int | None, str] = {w.id: w.route for w in watches}
        alerts = self.store.alerts()
        self.model.set_alerts(alerts, routes)
        current = self.watch_combo.currentData()
        self.watch_combo.blockSignals(True)
        self.watch_combo.clear()
        self.watch_combo.addItem("All watches", None)
        for w in watches:
            self.watch_combo.addItem(w.route, w.id)
        self.watch_combo.setCurrentIndex(max(0, self.watch_combo.findData(current)))
        self.watch_combo.blockSignals(False)
        self.proxy.set_filter(watch_id=self.watch_combo.currentData())
        n = len(alerts)
        held = sum(1 for a in alerts if a.status == "held")
        sub = f"{n} alert{'s' if n != 1 else ''}"
        if held:
            sub += f" · {held} held until quiet hours end"
        self.subtitle.setText(sub)
        self._update_empty()

    def _filter(self, **kwargs: Any) -> None:
        self.proxy.set_filter(**kwargs)
        self._update_empty()

    def _update_empty(self) -> None:
        self.list.scheduleDelayedItemsLayout()  # other rows may now start or end a day
        has_any = self.model.rowCount() > 0
        shown = self.proxy.rowCount() > 0
        self.empty.setVisible(not has_any)
        self.list.setVisible(has_any and shown)
        self.no_match.setVisible(has_any and not shown)

    def _open(self, index: QModelIndex) -> None:
        alert = self.model.alert(self.proxy.mapToSource(index).row())
        if alert.url:
            QDesktopServices.openUrl(QUrl(alert.url))
        elif alert.watch_id is not None:
            self.openWatch.emit(alert.watch_id)
