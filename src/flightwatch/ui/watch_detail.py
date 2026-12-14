"""Watch detail: price history chart per date pair and a table of recent checks (SPEC 7).

The chart (pyqtgraph) draws the price over time for the chosen date pair,
the target price as a dashed line, Google's typical price range as a shaded
band and a hover tooltip with the details of the nearest check. With "All
date pairs" each pair gets its own line. The table is sortable and can be
exported to CSV.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, ClassVar

import pyqtgraph as pg
from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QPointF,
    QSortFilterProxyModel,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QScrollArea,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from flightwatch import datepairs, db, summary
from flightwatch.serpapi_client import TripType
from flightwatch.ui import theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import (
    Badge,
    Card,
    Toggle,
    button,
    hbox,
    label,
    level_badge_text,
    refresh_icon,
)

SERIES_COLOURS = ["accent", "#60a5fa", "#f59e0b", "#a78bfa", "#f472b6", "#84cc16", "#22d3ee"]
ALL_PAIRS = -1
SORT_ROLE = Qt.ItemDataRole.UserRole + 1

ModelIndex = QModelIndex | QPersistentModelIndex


# --- table ------------------------------------------------------------------------


class ChecksModel(QAbstractTableModel):
    COLUMNS: ClassVar[list[str]] = [
        "Checked",
        "Dates",
        "Price",
        "Google",
        "Airlines",
        "Stops",
        "Duration",
        "Status",
    ]

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checks: list[db.Check] = []
        self._pairs: dict[int | None, db.DatePair] = {}
        self._currency = ""

    def set_checks(self, watch: db.Watch, checks: list[db.Check]) -> None:
        self.beginResetModel()
        self._checks = checks
        self._pairs = {p.id: p for p in watch.date_pairs}
        self._currency = watch.currency
        self.endResetModel()

    def check(self, row: int) -> db.Check:
        return self._checks[row]

    def rowCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._checks)

    def columnCount(self, parent: ModelIndex = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self.COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = 0) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        return None

    def data(self, index: ModelIndex, role: int = 0) -> Any:
        if not index.isValid():
            return None
        c = self._checks[index.row()]
        col = index.column()
        pair = self._pairs.get(c.date_pair_id)
        p = theme.current()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(c, col, pair)
        if role == SORT_ROLE:
            values: list[Any] = [
                c.checked_at.timestamp(),
                pair.outbound.toordinal() if pair else 0,
                c.price if c.price is not None else 10**12,
                c.price_level or "",
                ", ".join(c.airlines),
                c.stops if c.stops is not None else 99,
                c.duration_minutes or 0,
                c.error or "",
            ]
            return values[col]
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == 7 and c.failed:
                return QColor(p.bad)
            if col == 3 and c.price_level == "low":
                return QColor(p.good)
            if col == 3 and c.price_level == "high":
                return QColor(p.bad)
            if col in (0, 5, 6):
                return QColor(p.text_muted)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (2, 5, 6):
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and c.failed:
            return c.error
        return None

    def _display(self, c: db.Check, col: int, pair: db.DatePair | None) -> str:
        if col == 0:
            return summary.local_time_text(c.checked_at)
        if col == 1:
            return datepairs.label(pair.outbound, pair.return_date) if pair else "(deleted)"
        if col == 2:
            return summary.money(self._currency, c.price) if c.price is not None else "–"
        if col == 3:
            return (c.price_level or "").capitalize()
        if col == 4:
            return ", ".join(c.airlines)
        if col == 5:
            return "" if c.stops is None else "Nonstop" if c.stops == 0 else str(c.stops)
        if col == 6:
            return summary.duration_text(c.duration_minutes)
        if c.failed:
            return c.error or "Failed"
        return "OK" if c.price is not None else "No flights found"


# --- chart --------------------------------------------------------------------------


DAY = 86_400


class DayAxis(pg.DateAxisItem):
    """Date axis whose day ticks read "6 Dec" instead of a bare "06"."""

    def tickStrings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        if not DAY <= spacing < 28 * DAY:
            return list(super().tickStrings(values, scale, spacing))
        out = []
        for value in values:
            try:
                day = datetime.fromtimestamp(value)
            except (OverflowError, OSError, ValueError):
                out.append("")
                continue
            out.append(f"{day.day} {day:%b}")
        return out


TIP_GAP = 12  # px between the hovered point and its tooltip
TIP_MARGIN = 4  # px kept free between the tooltip and the plot's edge


class PriceChart(pg.PlotWidget):
    """Price history with target line, typical band and a hover tooltip."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent=parent, axisItems={"bottom": DayAxis(orientation="bottom")})
        self.setMinimumHeight(300)
        self.setMenuEnabled(False)
        self.hideButtons()
        self.getPlotItem().setMouseEnabled(x=True, y=False)
        self._points: list[tuple[float, float, str]] = []  # x, y, tooltip html
        self._cursor = pg.InfiniteLine(angle=90, movable=False)
        self._tip = pg.TextItem(anchor=(0, 1))
        self._dot = pg.ScatterPlotItem(size=10)
        self.scene().sigMouseMoved.connect(self._on_mouse)
        self.apply_theme()

    def apply_theme(self) -> None:
        p = theme.current()
        self.setBackground(p.surface)
        item = self.getPlotItem()
        for name in ("left", "bottom"):
            axis = item.getAxis(name)
            axis.setPen(pg.mkPen(p.border_strong))
            axis.setTextPen(pg.mkPen(p.text_muted))
            axis.setStyle(tickLength=-4)
        item.showGrid(x=False, y=True, alpha=0.25)
        self._cursor.setPen(pg.mkPen(p.border_strong, width=1, style=Qt.PenStyle.DashLine))
        self._tip.fill = pg.mkBrush(p.surface_alt)
        self._tip.border = pg.mkPen(p.border_strong)
        self._tip.setColor(p.text)
        self._dot.setPen(pg.mkPen(p.surface, width=2))
        self._dot.setBrush(pg.mkBrush(p.accent))

    def plot_watch(self, watch: db.Watch, checks: list[db.Check], pair_id: int) -> None:
        """Draw one pair (or every pair with ``ALL_PAIRS``). ``checks`` are newest first."""
        p = theme.current()
        item = self.getPlotItem()
        item.clear()
        self._points = []
        pairs = {pr.id: pr for pr in watch.date_pairs}
        ok = [c for c in reversed(checks) if c.price is not None and not c.failed]
        shown = [pid for pid in pairs if pid in {c.date_pair_id for c in ok}]
        selected = shown if pair_id == ALL_PAIRS else [pair_id]
        lows: list[float] = []
        for n, pid in enumerate(selected):
            series = [c for c in ok if c.date_pair_id == pid]
            if not series:
                continue
            xs = [c.checked_at.timestamp() for c in series]
            ys = [float(c.price or 0) for c in series]
            lows += ys
            colour = SERIES_COLOURS[n % len(SERIES_COLOURS)]
            colour = p.accent if colour == "accent" else colour
            if pair_id != ALL_PAIRS:
                band = [(x, c.typical_low, c.typical_high) for x, c in zip(xs, series, strict=True)]
                band = [b for b in band if b[1] is not None and b[2] is not None]
                if len(band) >= 1:
                    bx = [b[0] for b in band]
                    if len(band) == 1:
                        bx = [bx[0] - 3600, bx[0] + 3600]
                        band = band * 2
                    low = pg.PlotDataItem(bx, [b[1] for b in band], pen=pg.mkPen(None))
                    high = pg.PlotDataItem(bx, [b[2] for b in band], pen=pg.mkPen(None))
                    fill = pg.FillBetweenItem(
                        low, high, brush=pg.mkBrush(theme.qcolor(p.text_muted, 0.12))
                    )
                    item.addItem(low)
                    item.addItem(high)
                    item.addItem(fill)
                    lows += [float(b[1]) for b in band] + [float(b[2]) for b in band]  # type: ignore[arg-type]
            item.plot(
                xs,
                ys,
                pen=pg.mkPen(colour, width=2),
                symbol="o",
                symbolSize=6,
                symbolBrush=pg.mkBrush(colour),
                symbolPen=pg.mkPen(p.surface, width=1.5),
                antialias=True,
            )
            pair = pairs.get(pid)
            when = datepairs.label(pair.outbound, pair.return_date) if pair else ""
            for x, c in zip(xs, series, strict=True):
                self._points.append((x, float(c.price or 0), self._tip_html(watch, c, when)))
        target = watch.rules.target_price if watch.rules.target_enabled else None
        if target:
            line = pg.InfiniteLine(
                pos=target,
                angle=0,
                movable=False,
                pen=pg.mkPen(p.warn, width=1.5, style=Qt.PenStyle.DashLine),
                label=f"Target {summary.money(watch.currency, target)}",
                labelOpts={"position": 0.02, "color": p.warn, "anchors": [(0, 1), (0, 1)]},
            )
            item.addItem(line)
            lows.append(float(target))
        if lows:
            lo, hi = min(lows), max(lows)
            pad = max(20.0, (hi - lo) * 0.15)
            item.setYRange(lo - pad, hi + pad, padding=0)
        if self._points:
            xs_all = [pt[0] for pt in self._points]
            span = max(xs_all) - min(xs_all)
            pad_x = max(1800.0, span * 0.04)
            item.setXRange(min(xs_all) - pad_x, max(xs_all) + pad_x, padding=0)
        for extra in (self._cursor, self._dot, self._tip):
            item.addItem(extra, ignoreBounds=True)
            extra.hide()

    def has_points(self) -> bool:
        return bool(self._points)

    @staticmethod
    def _tip_html(watch: db.Watch, c: db.Check, when: str) -> str:
        p = theme.current()
        rows = [
            f"<b style='font-size:14px'>{summary.money(watch.currency, c.price or 0)}</b>",
            f"<span style='color:{p.text_muted}'>{summary.local_time_text(c.checked_at)}</span>",
            when,
        ]
        if c.airlines:
            rows.append(", ".join(c.airlines))
        extra = []
        if c.stops is not None:
            extra.append(
                "nonstop" if c.stops == 0 else f"{c.stops} stop{'s' if c.stops != 1 else ''}"
            )
        if c.duration_minutes:
            extra.append(summary.duration_text(c.duration_minutes))
        if extra:
            rows.append(" · ".join(extra))
        if c.price_level:
            rows.append(f"Google: {c.price_level}")
        if c.typical_low is not None and c.typical_high is not None:
            rows.append(
                f"Typical {summary.money(watch.currency, c.typical_low)}–"
                f"{c.typical_high:,}".replace(",", "'")
            )
        return "<div style='padding:4px'>" + "<br>".join(rows) + "</div>"

    def _on_mouse(self, pos: QPointF) -> None:
        item = self.getPlotItem()
        if not self._points or not item.sceneBoundingRect().contains(pos):
            for extra in (self._cursor, self._dot, self._tip):
                extra.hide()
            return
        mouse = item.vb.mapSceneToView(pos)
        view = item.vb.viewRange()
        x_span = (view[0][1] - view[0][0]) or 1
        y_span = (view[1][1] - view[1][0]) or 1
        x, y, html = min(
            self._points,
            key=lambda pt: (
                ((pt[0] - mouse.x()) / x_span) ** 2 + ((pt[1] - mouse.y()) / y_span) ** 2 * 0.2
            ),
        )
        self._cursor.setPos(x)
        self._dot.setData([x], [y])
        self._tip.setHtml(html)
        self._place_tip(x, y)
        for extra in (self._cursor, self._dot, self._tip):
            extra.show()

    def _place_tip(self, x: float, y: float) -> None:
        """Put the tooltip beside the point, moved as needed to stay inside the plot.

        The plot clips its items, so a box that always sat above its point lost
        its first lines whenever the price was near the top.
        """
        vb = self.getPlotItem().vb
        area = vb.sceneBoundingRect()
        point = vb.mapViewToScene(QPointF(x, y))
        size = self._tip.textItem.boundingRect()
        left = point.x() + TIP_GAP
        if left + size.width() > area.right() - TIP_MARGIN:
            left = point.x() - TIP_GAP - size.width()
        left = max(left, area.left() + TIP_MARGIN)
        top = min(point.y() - size.height(), area.bottom() - TIP_MARGIN - size.height())
        top = max(top, area.top() + TIP_MARGIN)
        # TextItem is placed by its anchor: the spot in the box (as a fraction of
        # its size, may lie outside 0-1) that sits on the data point.
        self._tip.setAnchor(((point.x() - left) / size.width(), (point.y() - top) / size.height()))
        self._tip.setPos(x, y)


# --- page -----------------------------------------------------------------------------


class StatTile(Card):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__("card", parent)
        self.body.setSpacing(4)
        self.title = label(title, "overline")
        self.value = label("–", "priceSmall")
        self.note = label("", "caption")
        self.body.addWidget(self.title)
        self.body.addWidget(self.value)
        self.body.addWidget(self.note)

    def set(self, value: str, note: str = "", tone: str = "") -> None:
        self.value.setText(value)
        self.note.setText(note)
        theme.set_prop(self.note, "tone", tone)


class WatchDetailPage(QWidget):
    back = Signal()
    editRequested = Signal(int)

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.store = store
        self.watch: db.Watch | None = None
        self._pair_choice: int | None = None

        self.back_button = button("Dashboard", "ghost", "chevron_left")
        self.back_button.clicked.connect(self.back)
        self.title = label("", "title")
        self.subtitle = label("", "muted")
        self.level_badge = Badge()
        self.enabled_toggle = Toggle()
        self.enabled_toggle.setToolTip("Check this watch on schedule")
        self.enabled_label = label("Active", "caption")
        self.check_button = button("Check now", None, "refresh")
        self.edit_button = button("Edit", None, "edit")
        self.delete_button = button("Delete", "danger", "trash")
        self.google_button = button("Google Flights", "ghost", "external")

        self.best = StatTile("Current best")
        self.low = StatTile("All-time low")
        self.typical = StatTile("Google typical range")
        self.next = StatTile("Next check")

        self.pair_combo = QComboBox()
        self.pair_combo.setMinimumWidth(280)
        self.chart = PriceChart()
        self.chart_empty = label(
            "No prices yet. The chart fills in after the first check.", "muted"
        )
        self.chart_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.legend = label("", "caption")

        self.model = ChecksModel(self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(SORT_ROLE)
        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(0, Qt.SortOrder.DescendingOrder)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.verticalHeader().setDefaultSectionSize(36)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        header.setHighlightSections(False)
        self.table.setMinimumHeight(320)
        self.table.doubleClicked.connect(self._open_check)
        self.export_button = button("Export CSV", None, "download")
        self.table_count = label("", "caption")

        # layout
        body = QWidget()
        body.setObjectName("scrollBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4 * SPACE, 2 * SPACE, 4 * SPACE, 4 * SPACE)
        layout.setSpacing(2 * SPACE)
        layout.addLayout(hbox(self.back_button, None))
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        head_text.addLayout(hbox(self.title, self.level_badge, None))
        head_text.addWidget(self.subtitle)
        head = QHBoxLayout()
        head.setSpacing(SPACE)
        head.addLayout(head_text, 1)
        head_items: list[QWidget] = [self.enabled_toggle, self.enabled_label]
        head_buttons: list[QWidget] = [
            self.google_button,
            self.check_button,
            self.edit_button,
            self.delete_button,
        ]
        for w in head_items:
            head.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addSpacing(SPACE)
        for w in head_buttons:
            head.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)
        tiles = QHBoxLayout()
        tiles.setSpacing(2 * SPACE)
        for tile in (self.best, self.low, self.typical, self.next):
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)

        chart_card = Card()
        chart_card.body.addLayout(hbox(label("Price history", "h3"), None, self.pair_combo))
        chart_card.body.addWidget(self.chart, 1)
        chart_card.body.addWidget(self.chart_empty)
        chart_card.body.addWidget(self.legend)
        layout.addWidget(chart_card)

        layout.addLayout(
            hbox(label("Recent checks", "h3"), self.table_count, None, self.export_button)
        )
        layout.addWidget(self.table)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.enabled_toggle.toggled.connect(self._on_enabled)
        self.check_button.clicked.connect(self._check_now)
        self.edit_button.clicked.connect(
            lambda: self.watch and self.editRequested.emit(self.watch.id)
        )
        self.delete_button.clicked.connect(self._delete)
        self.google_button.clicked.connect(self._open_google)
        self.export_button.clicked.connect(self._export)
        self.pair_combo.currentIndexChanged.connect(self._on_pair_changed)

    @property
    def watch_id(self) -> int | None:
        return self.watch.id if self.watch else None

    def show_watch(self, watch_id: int) -> bool:
        watch = self.store.watch(watch_id)
        if watch is None:
            return False
        if self.watch is None or self.watch.id != watch_id:
            self._pair_choice = None
        self.watch = watch
        self.refresh()
        return True

    def apply_theme(self) -> None:
        self.chart.apply_theme()
        for b in (
            self.back_button,
            self.check_button,
            self.edit_button,
            self.delete_button,
            self.google_button,
            self.export_button,
        ):
            refresh_icon(b)
        if self.watch is not None:
            self.refresh()

    def refresh(self) -> None:
        if self.watch is None:
            return
        watch = self.store.watch(self.watch.id or 0)
        if watch is None:  # deleted elsewhere
            self.watch = None
            self.back.emit()
            return
        self.watch = watch
        s = self.store.watch_summary(watch)
        now = self.store.now()
        self.title.setText(watch.route)
        trip = "Round trip" if watch.trip_type == TripType.ROUND_TRIP else "One way"
        people = f"{watch.adults} adult{'s' if watch.adults != 1 else ''}"
        self.subtitle.setText(
            " · ".join(
                [watch.name, trip, summary.CABIN_LABELS.get(int(watch.travel_class), ""), people]
            )
        )
        text, tone = level_badge_text(s.level)
        self.level_badge.set(text, tone)
        self.enabled_toggle.blockSignals(True)
        self.enabled_toggle.setChecked(watch.enabled)
        self.enabled_toggle.blockSignals(False)
        self.enabled_label.setText("Active" if watch.enabled else "Paused")
        cost = self.store.check_cost(watch.id)
        busy = self.store.runner.busy
        self.check_button.setText(
            "Checking…" if busy else f"Check now ({cost} search{'es' if cost != 1 else ''})"
        )
        self.check_button.setEnabled(cost > 0 and not busy)
        self.check_button.setToolTip(
            "Runs one search per active date pair right now" if cost else "No active date pairs"
        )
        self.google_button.setEnabled(bool(s.booking_url))

        # tiles
        if s.price is not None:
            change, tone_c, _ = _change(s)
            self.best.set(summary.money(watch.currency, s.price), change, tone_c)
        else:
            self.best.set("–", "No price yet")
        low = self.store.watch_low(watch.id or 0)
        self.low.set(
            summary.money(watch.currency, low) if low is not None else "–",
            "Since the watch was created",
        )
        checks = self.store.checks(watch.id or 0)
        typical = next(
            (c for c in checks if c.typical_low is not None and c.typical_high is not None), None
        )
        if typical is not None:
            self.typical.set(
                f"{typical.typical_low:,}–{typical.typical_high:,}".replace(",", "'"),
                f"{watch.currency}, from Google",
            )
        else:
            self.typical.set("–", "Google gives no range yet")
        self.next.set(
            summary.countdown_text(s.next_check, now).replace("in ", "").capitalize()
            if watch.enabled and s.next_check
            else "Paused"
            if not watch.enabled or self.store.settings.paused
            else "–",
            f"Last check {summary.ago_text(s.last_checked, now)}"
            if s.last_checked
            else "Not checked yet",
        )

        # pair selector
        self.pair_combo.blockSignals(True)
        self.pair_combo.clear()
        self.pair_combo.addItem("All date pairs", ALL_PAIRS)
        for pair in watch.date_pairs:
            text = datepairs.label(pair.outbound, pair.return_date)
            if not pair.enabled:
                text += " (off)"
            self.pair_combo.addItem(text, pair.id)
        choice = self._pair_choice
        if choice is None:
            choice = s.pair.id if s.pair and s.pair.id is not None else ALL_PAIRS
        index = self.pair_combo.findData(choice)
        self.pair_combo.setCurrentIndex(max(0, index))
        self.pair_combo.blockSignals(False)
        self._draw(checks)

    def _draw(self, checks: list[db.Check] | None = None) -> None:
        if self.watch is None:
            return
        pair_id = self.pair_combo.currentData()
        pair_id = ALL_PAIRS if pair_id is None else int(pair_id)
        if checks is None:
            checks = self.store.checks(self.watch.id or 0)
        self.chart.plot_watch(self.watch, checks, pair_id)
        self.chart.setVisible(self.chart.has_points())
        self.chart_empty.setVisible(not self.chart.has_points())
        legend = []
        if pair_id != ALL_PAIRS:
            legend.append("shaded band: Google's typical price range")
        if self.watch.rules.target_enabled and self.watch.rules.target_price:
            legend.append("dashed line: your target price")
        text = " · ".join(legend)
        self.legend.setText(text[:1].upper() + text[1:])
        self.legend.setVisible(bool(legend) and self.chart.has_points())
        rows = checks if pair_id == ALL_PAIRS else [c for c in checks if c.date_pair_id == pair_id]
        self.model.set_checks(self.watch, rows)
        self.table_count.setText(f"{len(rows)} check{'s' if len(rows) != 1 else ''}")
        self.export_button.setEnabled(bool(rows))

    def _on_pair_changed(self, _index: int) -> None:
        data = self.pair_combo.currentData()
        self._pair_choice = None if data is None else int(data)
        self._draw()

    def _on_enabled(self, enabled: bool) -> None:
        if self.watch is not None and self.watch.id is not None:
            self.store.set_watch_enabled(self.watch.id, enabled)

    def _check_now(self) -> None:
        if self.watch is not None and self.watch.id is not None:
            self.store.check_now(self.watch.id)
            self.refresh()

    def _open_google(self) -> None:
        if self.watch is None:
            return
        s = self.store.watch_summary(self.watch)
        if s.booking_url:
            QDesktopServices.openUrl(QUrl(s.booking_url))

    def _open_check(self, index: QModelIndex) -> None:
        check = self.model.check(self.proxy.mapToSource(index).row())
        if check.booking_url:
            QDesktopServices.openUrl(QUrl(check.booking_url))

    def _delete(self) -> None:
        if self.watch is None or self.watch.id is None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Delete watch")
        box.setText(f"Delete the watch {self.watch.route}?")
        box.setInformativeText(
            "Its price history and alerts are deleted too. This cannot be undone."
        )
        delete = box.addButton("Delete", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        delete.setProperty("variant", "danger")
        box.exec()
        if box.clickedButton() is delete:
            watch_id = self.watch.id
            self.watch = None
            self.store.delete_watch(watch_id)
            self.back.emit()

    def export_path_suggestion(self) -> str:
        if self.watch is None:
            return "checks.csv"
        stem = "-".join(self.watch.origins + self.watch.destinations).lower()
        return f"flightwatch-{stem}-{datetime.now():%Y%m%d}.csv"

    def _export(self) -> None:
        if self.watch is None:
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export checks",
            str(Path.home() / self.export_path_suggestion()),
            "CSV files (*.csv)",
        )
        if path:
            self.export_csv(Path(path))

    def export_csv(self, path: Path) -> int:
        """Write the checks shown in the table (all of them, not just the visible rows)."""
        assert self.watch is not None
        rows = [self.model.check(r) for r in range(self.model.rowCount())]
        path.write_text(summary.checks_csv(self.watch, rows), encoding="utf-8-sig")
        return len(rows)


def _change(s: summary.WatchSummary) -> tuple[str, str, str | None]:
    if s.change is None:
        return ("First price for these dates", "muted", None)
    if s.change == 0:
        return ("No change since the last check", "muted", None)
    tone = "good" if s.change < 0 else "bad"
    return (f"{summary.signed_money(s.currency, s.change)} since the last check", tone, None)
