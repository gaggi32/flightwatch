"""Watch detail: price history chart per date pair and a table of recent checks (SPEC 7).

The strip above the chart compares the date pairs: each with its latest price,
the cheapest marked. Choosing one draws its price over time (pyqtgraph), the
target price as a dashed line, Google's usual range as a shaded band and a
hover tooltip with the details of the nearest check. "All dates" draws every
pair; the first five have a colour of their own, shown as a dot on their tile,
the rest are grey. The table is sortable and can be exported to CSV.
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
    QPoint,
    QPointF,
    QRectF,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QFont,
    QFontMetrics,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QPushButton,
    QScrollArea,
    QTableView,
    QToolButton,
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
    CountLabel,
    ElidedLabel,
    RangeBar,
    SideBySide,
    TilePanel,
    Toggle,
    ask,
    button,
    hbox,
    icon_button,
    label,
    level_badge_text,
    refresh_icon,
)

ALL_PAIRS = -1
SORT_ROLE = Qt.ItemDataRole.UserRole + 1

ModelIndex = QModelIndex | QPersistentModelIndex


def series_colour(watch: db.Watch, pair_id: int | None) -> str:
    """A date pair's colour in the "All dates" chart.

    It follows the pair, not its price, so it never changes while you look.
    After the five tested colours every further pair is grey.
    """
    p = theme.current()
    ids = [pair.id for pair in watch.date_pairs]
    index = ids.index(pair_id) if pair_id in ids else len(p.series)
    return p.series[index] if index < len(p.series) else p.text_faint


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
    RIGHT_ALIGNED: ClassVar[set[int]] = {2, 5, 6}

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
        if orientation != Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.COLUMNS[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:  # headers sit over their values
            side = (
                Qt.AlignmentFlag.AlignRight
                if section in self.RIGHT_ALIGNED
                else Qt.AlignmentFlag.AlignLeft
            )
            return int(side | Qt.AlignmentFlag.AlignVCenter)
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
            if col in (0, 5, 6, 7):
                return QColor(p.text_muted)
        if role == Qt.ItemDataRole.TextAlignmentRole and col in self.RIGHT_ALIGNED:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ToolTipRole and c.failed:
            return c.error
        return None

    def _display(self, c: db.Check, col: int, pair: db.DatePair | None) -> str:
        if col == 0:
            return summary.local_time_text(c.checked_at)
        if col == 1:
            return datepairs.short_label(pair.outbound, pair.return_date) if pair else "(deleted)"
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
        self._dot = pg.ScatterPlotItem(size=11)
        self.scene().sigMouseMoved.connect(self._on_mouse)
        self.apply_theme()

    def apply_theme(self) -> None:
        p = theme.current()
        self.setBackground(p.surface)
        item = self.getPlotItem()
        for name in ("left", "bottom"):
            axis = item.getAxis(name)
            axis.setPen(pg.mkPen(p.border if name == "bottom" else None))
            axis.setTextPen(pg.mkPen(p.text_faint))
            axis.setStyle(tickLength=0, tickTextOffset=8, tickAlpha=0)
        self._cursor.setPen(pg.mkPen(p.border_strong, width=1, style=Qt.PenStyle.DashLine))
        self._tip.fill = pg.mkBrush(p.surface)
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
        for pid in selected:
            series = [c for c in ok if c.date_pair_id == pid]
            if not series:
                continue
            xs = [c.checked_at.timestamp() for c in series]
            ys = [float(c.price or 0) for c in series]
            lows += ys
            colour = series_colour(watch, pid) if pair_id == ALL_PAIRS else p.accent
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
                    fill = pg.FillBetweenItem(low, high, brush=pg.mkBrush(p.surface_alt))
                    item.addItem(low)
                    item.addItem(high)
                    fill.setZValue(-30)  # under the grid
                    item.addItem(fill)
                    lows += [float(b[1]) for b in band] + [float(b[2]) for b in band]  # type: ignore[arg-type]
            item.plot(
                xs,
                ys,
                pen=pg.mkPen(colour, width=2),
                symbol="o",
                # Every check is a dot while they are few; a long history is a plain line.
                symbolSize=7 if len(xs) <= 40 else 0,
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
                label=f"Your target, {summary.money(watch.currency, target)}",
                labelOpts={"position": 0.02, "color": p.warn, "anchors": [(0, 1), (0, 1)]},
            )
            item.addItem(line)
            lows.append(float(target))
        if lows:
            lo, hi = min(lows), max(lows)
            pad = max(20.0, (hi - lo) * 0.15)
            item.setYRange(lo - pad, hi + pad, padding=0)
            self._draw_grid(lo - pad, hi + pad)
        if self._points:
            xs_all = [pt[0] for pt in self._points]
            span = max(xs_all) - min(xs_all)
            pad_x = max(1800.0, span * 0.04)
            item.setXRange(min(xs_all) - pad_x, max(xs_all) + pad_x, padding=0)
        for extra in (self._cursor, self._dot, self._tip):
            item.addItem(extra, ignoreBounds=True)
            extra.hide()

    def _draw_grid(self, low: float, high: float) -> None:
        """Quiet lines at round prices (the axis' own grid is drawn over the data)."""
        step = 10.0 ** len(str(int(max(1.0, high - low)))) / 10
        while (high - low) / step < 3:
            step /= 2
        while (high - low) / step > 6:
            step *= 2
        step = max(1.0, step)
        ticks = []
        value = (low // step + 1) * step
        while value < high:
            line = pg.InfiniteLine(
                pos=value, angle=0, movable=False, pen=pg.mkPen(theme.current().chart_grid)
            )
            line.setZValue(-20)
            self.getPlotItem().addItem(line, ignoreBounds=True)
            ticks.append((value, f"{round(value):,}".replace(",", "'")))
            value += step
        self.getPlotItem().getAxis("left").setTicks([ticks])

    def has_points(self) -> bool:
        return bool(self._points)

    @staticmethod
    def _tip_html(watch: db.Watch, c: db.Check, when: str) -> str:
        p = theme.current()
        rows = [
            f"<span style='font-size:15px; font-weight:600'>"
            f"{summary.money(watch.currency, c.price or 0)}</span>",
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
                f"Usually {summary.money(watch.currency, c.typical_low)}–"
                f"{c.typical_high:,}".replace(",", "'")
            )
        # A one-cell table: the rich text of Qt has no padding for anything else.
        return f"<table cellpadding='6'><tr><td>{'<br>'.join(rows)}</td></tr></table>"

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


class StatTile(QWidget):
    """One column of the numbers panel."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title = label(title, "overline")
        self.value = CountLabel("stat")
        self.note = ElidedLabel("caption")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(20, 14, 8, 14)
        self.body.setSpacing(0)
        self.body.addWidget(self.title)
        self.body.addWidget(self.value)
        self.body.addWidget(self.note)
        self.body.addStretch(1)
        self.set("–")

    def set(self, value: str, note: str = "", tone: str = "") -> None:
        self.value.set_text(value)
        self.set_note(note, tone)

    def set_price(self, currency: str, price: int, note: str, tone: str = "") -> None:
        self.value.set_number(price, lambda v: summary.money(currency, v))
        self.set_note(note, tone)

    def set_note(self, note: str, tone: str = "") -> None:
        self.note.setText(note)
        theme.set_prop(self.note, "tone", tone)


class PairTile(QPushButton):
    """A date pair (or "All dates") with its latest price."""

    def __init__(self, pair_id: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pair_id = pair_id
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.top = ""
        self.bottom = ""
        self.cheapest = False
        self.off = False
        self.dot: str | None = None
        self._fonts = (QFont(theme.app_font()), QFont(theme.app_font()))
        self._fonts[0].setPixelSize(12)
        self._fonts[1].setPixelSize(15)
        self._fonts[1].setWeight(QFont.Weight.DemiBold)

    def sizeHint(self) -> QSize:
        widths = [
            QFontMetrics(font).horizontalAdvance(text)
            for font, text in zip(self._fonts, (self.top, self.bottom), strict=True)
        ]
        extra = 14 if self.dot else 0
        return QSize(max(widths[0] + extra, widths[1]) + 28, 54)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chosen = self.isChecked()
        edge = p.accent if chosen or self.hasFocus() else p.border_strong
        painter.setPen(QPen(QColor(edge), 1))
        hovered = p.surface_alt if self.underMouse() else p.surface
        painter.setBrush(QColor(p.accent_soft if chosen else hovered))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)
        x = 14
        if self.dot:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(self.dot))
            painter.drawEllipse(QRectF(x, 14, 8, 8))
            x += 14
        painter.setFont(self._fonts[0])
        painter.setPen(QColor(p.text_faint if self.off else p.text_muted))
        painter.drawText(QPoint(x, 22), self.top)
        painter.setFont(self._fonts[1])
        colour = p.text_faint if self.off else p.good if self.cheapest else p.text
        painter.setPen(QColor(colour))
        painter.drawText(QPoint(14, 42), self.bottom)
        painter.end()


class PairStrip(QScrollArea):
    """The date pairs side by side with their latest prices; one of them is chosen."""

    changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tiles: list[PairTile] = []
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        box = QWidget()
        box.setObjectName("scrollBody")
        self._row = QHBoxLayout(box)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(SPACE)
        self._row.addStretch(1)
        self.setWidget(box)
        self.setFixedHeight(54)

    def set_pairs(
        self, watch: db.Watch, prices: list[summary.PairPrice], chosen: int, *, dots: bool
    ) -> None:
        wanted = [item.pair.id or 0 for item in prices]
        if len(prices) != 1:
            wanted.insert(0, ALL_PAIRS)
        if [tile.pair_id for tile in self.tiles] != wanted:
            for tile in self.tiles:
                self._group.removeButton(tile)
                tile.hide()
                tile.deleteLater()
            self.tiles = []
            for n, pair_id in enumerate(wanted):
                tile = PairTile(pair_id)
                tile.clicked.connect(lambda _=False, i=pair_id: self.changed.emit(i))
                self._group.addButton(tile)
                self._row.insertWidget(n, tile)
                self.tiles.append(tile)
        n = len(prices)
        if n != 1:
            self.tiles[0].top = "All dates"
            self.tiles[0].bottom = f"{n} pairs"
        for tile, item in zip(self.tiles[-n:] if n else [], prices, strict=True):
            tile.top = short_dates(item.pair)
            tile.bottom = (
                summary.money(watch.currency, item.price) if item.price is not None else "No price"
            )
            tile.cheapest = item.cheapest and n > 1
            tile.off = not item.pair.enabled
            tile.dot = series_colour(watch, item.pair.id) if dots else None
            full = datepairs.label(item.pair.outbound, item.pair.return_date)
            notes = [full]
            if tile.cheapest:
                notes.append("The cheapest of these dates")
            if tile.off:
                notes.append("Switched off, not checked")
            tile.setToolTip("\n".join(notes))
            tile.setAccessibleName(f"{full}, {tile.bottom}")
        for tile in self.tiles:
            tile.setChecked(tile.pair_id == chosen)
            tile.updateGeometry()
            tile.update()
        self._fit()

    def _fit(self) -> None:
        """Room for the scrollbar only when the dates do not fit."""
        need = sum(t.sizeHint().width() + SPACE for t in self.tiles) - SPACE
        self.setFixedHeight(54 + (14 if need > self.width() else 0))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        bar = self.horizontalScrollBar()
        if bar.maximum() == 0:
            event.ignore()  # nothing to scroll here: the page scrolls
            return
        delta = event.angleDelta()
        bar.setValue(bar.value() - (delta.x() or delta.y()))
        event.accept()


def short_dates(pair: db.DatePair) -> str:
    """ "27 Feb → 20 Mar", with the year when it is needed to tell."""
    out = f"{pair.outbound.day} {pair.outbound:%b}"
    if pair.return_date is None:
        return f"{out} {pair.outbound.year}"
    return f"{out} → {pair.return_date.day} {pair.return_date:%b}"


class WatchDetailPage(QWidget):
    back = Signal()
    editRequested = Signal(int)

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.store = store
        self.watch: db.Watch | None = None
        self._pair_choice: int | None = None  # what the user picked; None: the cheapest
        self._pair_shown = ALL_PAIRS

        self.back_button = button("Dashboard", "back", "chevron_left", "Back (Esc)")
        self.back_button.clicked.connect(self.back)
        self.title = label("", "title")
        self.subtitle = ElidedLabel("muted")
        self.level_badge = Badge()
        self.enabled_toggle = Toggle()
        self.enabled_toggle.setToolTip("Check this watch on schedule")
        self.enabled_label = label("Active", "caption")
        self.check_button = button("Check now", None, "refresh")
        self.edit_button = button("Edit", None, "edit")
        self.google_button = button("Google Flights", None, "external")
        self.more_button = icon_button("more", "More")
        self.more_menu = QMenu(self.more_button)
        self.export_action = QAction("Export checks as CSV…", self.more_menu)
        self.delete_action = QAction("Delete watch…", self.more_menu)
        self.more_menu.addAction(self.export_action)
        self.more_menu.addSeparator()
        self.more_menu.addAction(self.delete_action)
        self.more_button.setMenu(self.more_menu)
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)

        self.best = StatTile("Best price now")
        self.low = StatTile("Lowest seen")
        self.typical = StatTile("Usual price, says Google")
        self.range_bar = RangeBar()
        self.typical.body.insertWidget(2, self.range_bar)
        self.next = StatTile("Next check")

        self.pairs = PairStrip()
        self.chart = PriceChart()
        self.chart_empty = label(
            "No prices yet. The chart fills in after the first check.", "muted"
        )
        self.chart_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.legend = label("", "hint")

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
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(72)
        header.setResizeContentsPrecision(30)  # measuring every row is slow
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
        names = QWidget()
        head_text = QVBoxLayout(names)
        head_text.setContentsMargins(0, 0, 0, 0)
        head_text.setSpacing(2)
        head_text.addLayout(hbox(self.title, self.level_badge, None, spacing=12))
        head_text.addWidget(self.subtitle)
        actions = QWidget()
        head = QHBoxLayout(actions)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(SPACE)
        head_items: list[QWidget] = [self.enabled_toggle, self.enabled_label]
        head_buttons: list[QWidget] = [
            self.check_button,
            self.google_button,
            self.edit_button,
            self.more_button,
        ]
        for w in head_items:
            head.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addSpacing(SPACE)
        for w in head_buttons:
            head.addWidget(w, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addStretch(1)
        layout.addWidget(SideBySide(names, actions))
        layout.addWidget(TilePanel((self.best, self.low, self.typical, self.next)))

        chart_card = Card()
        chart_card.body.setContentsMargins(20, 2 * SPACE, 20, 2 * SPACE)
        chart_card.body.setSpacing(12)
        chart_card.body.addLayout(hbox(label("Price history", "h3"), None, self.legend, spacing=12))
        chart_card.body.addWidget(self.pairs)
        chart_card.body.addWidget(self.chart, 1)
        chart_card.body.addWidget(self.chart_empty)
        layout.addWidget(chart_card)

        self.checks_head = QWidget()
        self.checks_head.setLayout(
            hbox(label("Recent checks", "h3"), self.table_count, None, self.export_button)
        )
        layout.addWidget(self.checks_head)
        layout.addWidget(self.table, 100)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self.enabled_toggle.toggled.connect(self._on_enabled)
        self.check_button.clicked.connect(self._check_now)
        self.edit_button.clicked.connect(
            lambda: self.watch and self.editRequested.emit(self.watch.id)
        )
        self.delete_action.triggered.connect(self._delete)
        self.export_action.triggered.connect(self._export)
        self.google_button.clicked.connect(self._open_google)
        self.export_button.clicked.connect(self._export)
        self.pairs.changed.connect(self._on_pair_changed)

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
            self.more_button,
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
            self.best.set_price(watch.currency, s.price, change, tone_c)
        else:
            self.best.set("–", "No price yet")
        low = self.store.watch_low(watch.id or 0)
        if low is None:
            self.low.set("–", "Nothing checked yet")
        elif s.price is not None and s.price <= low:
            self.low.set_price(watch.currency, low, "That is now", "good")
        else:
            above = f"Now {summary.money(watch.currency, s.price - low)} above" if s.price else ""
            self.low.set_price(watch.currency, low, above or "Since the watch was created")
        checks = self.store.checks(watch.id or 0)
        usual = s.usual_range
        if usual is not None:
            text, tone = summary.usual_text(watch.currency, s.price, usual)
            self.typical.set(f"{usual[0]:,}–{usual[1]:,}".replace(",", "'"), text, tone)
        else:
            self.typical.set("–", "Google gives no range yet")
        self.range_bar.set(s.price, usual, s.target)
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

        # date pairs
        choice = self._pair_choice
        if choice is None or choice not in {ALL_PAIRS, *[pair.id for pair in watch.date_pairs]}:
            best = s.pair or (watch.date_pairs[0] if len(watch.date_pairs) == 1 else None)
            choice = best.id if best and best.id is not None else ALL_PAIRS
        self._pair_shown = choice
        self._draw(checks)

    def _draw(self, checks: list[db.Check] | None = None) -> None:
        if self.watch is None:
            return
        pair_id = self._pair_shown
        self.pairs.set_pairs(
            self.watch, self.store.pair_prices(self.watch), pair_id, dots=pair_id == ALL_PAIRS
        )
        if checks is None:
            checks = self.store.checks(self.watch.id or 0)
        self.chart.plot_watch(self.watch, checks, pair_id)
        self.chart.setVisible(self.chart.has_points())
        self.chart_empty.setVisible(not self.chart.has_points())
        usual = any(c.typical_low is not None for c in checks)
        self.legend.setText(
            "Shaded: the usual range, says Google" if pair_id != ALL_PAIRS and usual else ""
        )
        self.legend.setVisible(bool(self.legend.text()) and self.chart.has_points())
        rows = checks if pair_id == ALL_PAIRS else [c for c in checks if c.date_pair_id == pair_id]
        self.model.set_checks(self.watch, rows)
        # The dates say nothing new for one pair, nor the status when all went well.
        self.table.setColumnHidden(1, pair_id != ALL_PAIRS)
        all_well = all(c.price is not None and not c.failed for c in rows)
        self.table.setColumnHidden(7, all_well)
        header = self.table.horizontalHeader()
        fill, fit = QHeaderView.ResizeMode.Stretch, QHeaderView.ResizeMode.ResizeToContents
        header.setSectionResizeMode(4, fill if all_well else fit)
        header.setSectionResizeMode(7, fit if all_well else fill)
        self.table.setVisible(bool(rows))
        self.checks_head.setVisible(bool(rows))
        self.table_count.setText(f"{len(rows)} check{'s' if len(rows) != 1 else ''}")
        self.export_button.setEnabled(bool(rows))
        self.export_action.setEnabled(bool(rows))

    def choose_pair(self, pair_id: int) -> None:
        """Show one date pair in the chart and the table, or ``ALL_PAIRS``."""
        self._pair_choice = self._pair_shown = pair_id
        self._draw()

    def _on_pair_changed(self, pair_id: int) -> None:
        self.choose_pair(pair_id)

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
        if ask(
            self,
            f"Delete the watch {self.watch.route}?",
            "Its price history and alerts are deleted too. This cannot be undone.",
            "Delete",
            danger=True,
        ):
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
