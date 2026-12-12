"""Alerts: history of every alert with filters by watch, kind and text (SPEC 6, 7).

Double-clicking a price alert opens its Google Flights link; the watch
column's context leads back to the watch.
"""

from __future__ import annotations

from typing import Any, ClassVar

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from flightwatch import db, summary
from flightwatch.ui import theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import EmptyState, Segmented, label

SORT_ROLE = Qt.ItemDataRole.UserRole + 1
KIND_ROLE = Qt.ItemDataRole.UserRole + 2
WATCH_ROLE = Qt.ItemDataRole.UserRole + 3
TEXT_ROLE = Qt.ItemDataRole.UserRole + 4

ModelIndex = QModelIndex | QPersistentModelIndex


def kind_of(alert: db.Alert) -> str:
    return "error" if alert.rule in summary.ERROR_RULE_NAMES else "price"


class AlertsModel(QAbstractTableModel):
    COLUMNS: ClassVar[list[str]] = ["When", "Watch", "Alert", "Details", "Status"]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._alerts: list[db.Alert] = []
        self._routes: dict[int | None, str] = {}

    def set_alerts(self, alerts: list[db.Alert], routes: dict[int | None, str]) -> None:
        self.beginResetModel()
        self._alerts = alerts
        self._routes = routes
        self.endResetModel()

    def alert(self, row: int) -> db.Alert:
        return self._alerts[row]

    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._alerts)

    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def data(self, index: ModelIndex, role: int = 0) -> Any:
        if not index.isValid():
            return None
        a = self._alerts[index.row()]
        col = index.column()
        p = theme.current()
        route = self._routes.get(a.watch_id, "All watches" if a.watch_id is None else "(deleted)")
        if role == Qt.ItemDataRole.DisplayRole:
            return [
                summary.local_time_text(a.created_at),
                route,
                summary.RULE_LABELS.get(a.rule, a.rule.replace("_", " ").capitalize()),
                f"{a.title}: {a.message.splitlines()[0] if a.message else ''}",
                {"held": "Held (quiet hours)", "pending": "Sending", "delivered": "Sent"}.get(
                    a.status, a.status
                ),
            ][col]
        if role == SORT_ROLE:
            return [a.created_at.timestamp(), route, a.rule, a.title, a.status][col]
        if role == KIND_ROLE:
            return kind_of(a)
        if role == WATCH_ROLE:
            return a.watch_id
        if role == TEXT_ROLE:
            return f"{route} {a.title} {a.message}".casefold()
        if role == Qt.ItemDataRole.ToolTipRole and col == 3:
            return f"{a.title}\n{a.message}" + (
                f"\n\nDouble-click to open {a.url}" if a.url else ""
            )
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 2:
                return QColor(p.bad if kind_of(a) == "error" else p.accent)
            if col in (0, 4):
                return QColor(p.text_muted)
        return None


class AlertsFilter(QSortFilterProxyModel):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.kind = "all"
        self.watch_id: int | None = None
        self.text = ""
        self.setSortRole(SORT_ROLE)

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
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setDefaultSectionSize(38)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        self.table.doubleClicked.connect(self._open)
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
        layout.addWidget(self.table, 1)
        layout.addWidget(self.no_match)
        layout.addWidget(self.empty)
        layout.addStretch(0)

        self.kind.changed.connect(lambda v: self._filter(kind=str(v)))
        self.watch_combo.currentIndexChanged.connect(
            lambda _i: self._filter(watch_id=self.watch_combo.currentData())
        )
        self.search.textChanged.connect(lambda t: self._filter(text=t))

    def refresh(self) -> None:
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
        has_any = self.model.rowCount() > 0
        shown = self.proxy.rowCount() > 0
        self.empty.setVisible(not has_any)
        self.table.setVisible(has_any and shown)
        self.no_match.setVisible(has_any and not shown)

    def _open(self, index: QModelIndex) -> None:
        alert = self.model.alert(self.proxy.mapToSource(index).row())
        if alert.url:
            QDesktopServices.openUrl(QUrl(alert.url))
        elif alert.watch_id is not None:
            self.openWatch.emit(alert.watch_id)
