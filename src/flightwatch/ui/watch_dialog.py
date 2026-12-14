"""Add / edit watch dialog in four steps (SPEC 7).

1. Route: airport autocomplete from the bundled IATA list, several origins
   and destinations allowed. 2. Dates: add date pairs one by one or generate
   them ("every Saturday in July with a 4-week stay"). 3. Travellers, cabin,
   max stops, currency. 4. Alert rules with sensible defaults.
The footer shows the estimated check interval live as date pairs change.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from PySide6.QtCore import QDate, QPointF, QRect, QRectF, QSize, QStringListModel, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QShowEvent,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDateEdit,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from flightwatch import airports, datepairs, db
from flightwatch.config import AlertRules
from flightwatch.serpapi_client import MaxStops, TravelClass, TripType
from flightwatch.summary import CABIN_LABELS, STOPS_LABELS
from flightwatch.ui import icons, motion, theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import (
    Card,
    FlowLayout,
    PageStack,
    RowPanel,
    Segmented,
    Toggle,
    button,
    hbox,
    label,
    refresh_icon,
)

CURRENCIES = ["CHF", "EUR", "USD", "GBP", "CAD", "AUD", "NZD", "JPY", "SEK", "NOK", "DKK", "PLN",
              "CZK", "HUF", "BRL", "MXN", "COP", "PEN", "CLP", "ARS", "INR", "SGD", "HKD", "THB",
              "ZAR", "AED", "TRY", "ILS", "KRW", "CNY"]  # fmt: skip
STEPS = ["Route", "Dates", "Travellers", "Alerts"]


def qdate(d: date) -> QDate:
    return QDate(d.year, d.month, d.day)


def pydate(q: QDate) -> date:
    return date(q.year(), q.month(), q.day())


class Calendar(QCalendarWidget):
    """Draws its own days: a rounded one for the chosen day, a ring for today."""

    def paintCell(self, painter: QPainter, rect: QRect, day: QDate | date) -> None:
        p = theme.current()
        cell = day if isinstance(day, QDate) else qdate(day)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(rect, QColor(p.surface))
        pill = QRectF(0, 0, 32, 28)
        pill.moveCenter(QRectF(rect).center())
        ink = p.text
        if cell == self.selectedDate():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.accent))
            painter.drawRoundedRect(pill, 8, 8)
            ink = p.on_accent
        elif cell == QDate.currentDate():
            painter.setPen(QPen(QColor(p.border_strong), 1))
            painter.drawRoundedRect(pill, 8, 8)
        if cell < self.minimumDate() or cell.month() != self.monthShown():
            ink = p.text_faint if cell != self.selectedDate() else ink
        painter.setPen(QColor(ink))
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), str(cell.day()))
        painter.restore()


def date_edit(value: date, minimum: date) -> QDateEdit:
    edit = QDateEdit(qdate(value))
    edit.setCalendarPopup(True)
    edit.setCalendarWidget(Calendar())
    edit.setDisplayFormat("ddd d MMM yyyy")
    edit.setMinimumDate(qdate(minimum))
    edit.setMinimumWidth(150)
    style_calendar(edit.calendarWidget())
    return edit


def style_calendar(cal: QCalendarWidget) -> None:
    """A clean month grid: short day names, no week numbers or grid, theme colours."""
    pal = theme.current()
    cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
    cal.setHorizontalHeaderFormat(QCalendarWidget.HorizontalHeaderFormat.ShortDayNames)
    cal.setFirstDayOfWeek(Qt.DayOfWeek.Monday)
    cal.setGridVisible(False)
    cal.setMinimumSize(300, 260)
    days = QTextCharFormat()
    days.setForeground(QColor(pal.text))
    for day in Qt.DayOfWeek:
        if day != Qt.DayOfWeek(0):
            cal.setWeekdayTextFormat(day, days)  # no red weekends
    header = QTextCharFormat()
    header.setForeground(QColor(pal.text_muted))
    header.setFontPointSize(8)
    cal.setHeaderTextFormat(header)
    for name, icon_name in (
        ("qt_calendar_prevmonth", "chevron_left"),
        ("qt_calendar_nextmonth", "chevron_right"),
    ):
        nav = cal.findChild(QToolButton, name)
        if nav is not None:
            nav.setIcon(icons.icon(icon_name, pal.text, 16))
            nav.setIconSize(QSize(16, 16))


# --- airports ------------------------------------------------------------------------


class Chip(QFrame):
    removed = Signal(str)

    def __init__(self, code: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.code = code
        self.setObjectName("chip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        airport = airports.by_code(code)
        text = label(code)
        text.setToolTip(airport.label if airport else "Not in the bundled airport list")
        place = label(airport.city or airport.name if airport else "unknown code", "caption")
        close = QToolButton()
        close.setObjectName("chipClose")
        close.setIcon(icons.icon("close", theme.current().text_muted, 12))
        close.setIconSize(QSize(12, 12))
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.setToolTip(f"Remove {code}")
        close.clicked.connect(lambda: self.removed.emit(self.code))
        layout = hbox(text, place, close, spacing=6)
        layout.setContentsMargins(10, 3, 4, 3)
        self.setLayout(layout)


class AirportInput(QLineEdit):
    """Line edit that turns Enter / a picked suggestion into a chip."""

    picked = Signal(str)
    backspaceEmpty = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Backspace and not self.text():
            self.backspaceEmpty.emit()
        super().keyPressEvent(event)


class AirportField(QWidget):
    """Chips for the chosen airports plus an autocomplete input."""

    changed = Signal()

    def __init__(self, placeholder: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.codes: list[str] = []
        self.input = AirportInput()
        self.input.setPlaceholderText(placeholder)
        self.input.setClearButtonEnabled(True)
        self._model = QStringListModel(self)
        self.completer = QCompleter(self._model, self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setMaxVisibleItems(8)
        self._popup().setObjectName("completerPopup")
        self.completer.setWidget(self.input)
        self.completer.activated.connect(self._on_activated)
        self.input.textEdited.connect(self._on_edited)
        self.input.returnPressed.connect(self._on_return)
        self.input.backspaceEmpty.connect(self._remove_last)
        self.hint = label("", "caption")
        self._chips_box = QWidget()
        self._chips = FlowLayout(self._chips_box, spacing=6)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.input)
        layout.addWidget(self._chips_box)
        layout.addWidget(self.hint)
        self._render()

    def _popup(self) -> QAbstractItemView:
        popup = self.completer.popup()
        assert popup is not None  # QCompleter always has one
        return popup

    def set_codes(self, codes: list[str]) -> None:
        self.codes = [c.upper() for c in codes]
        self._render()

    def add(self, code: str) -> bool:
        code = code.strip().upper()
        if len(code) != 3 or not code.isalpha():
            return False
        if code not in self.codes:
            self.codes.append(code)
            self._render()
            self.changed.emit()
        return True

    def remove(self, code: str) -> None:
        if code in self.codes:
            self.codes.remove(code)
            self._render()
            self.changed.emit()

    def suggestions(self) -> list[str]:
        return self._model.stringList()

    def _render(self) -> None:
        while self._chips.count():
            item = self._chips.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        for code in self.codes:
            chip = Chip(code)
            chip.removed.connect(self.remove)
            self._chips.addWidget(chip)
        self._chips_box.setVisible(bool(self.codes))
        unknown = [c for c in self.codes if airports.by_code(c) is None]
        self.hint.setText(
            f"{', '.join(unknown)}: not in the bundled list. "
            "It still works if Google Flights knows it."
            if unknown
            else ""
        )
        self.hint.setVisible(bool(unknown))
        self._chips_box.updateGeometry()

    def _on_edited(self, text: str) -> None:
        results = airports.search(text, limit=8)
        self._model.setStringList([a.label for a in results])
        if results:
            self.completer.complete()

    def _on_activated(self, text: str) -> None:
        if self.add(text[:3]):
            self.input.clear()
            self._model.setStringList([])

    def _on_return(self) -> None:
        text = self.input.text().strip()
        if not text:
            return
        codes = [c for c in airports.parse_codes(text) if airports.by_code(c)]
        if len(text) == 3 and text.isalpha():
            codes = [text.upper()]
        if not codes:
            results = airports.search(text, limit=1)
            codes = [results[0].iata] if results else []
        added = [c for c in codes if self.add(c)]
        if added:
            self.input.clear()
            self._popup().hide()

    def _remove_last(self) -> None:
        if self.codes:
            self.remove(self.codes[-1])


# --- date pairs ---------------------------------------------------------------------------


class PairRow(QWidget):
    removed = Signal(object)
    toggled = Signal()

    def __init__(self, pair: db.DatePair, today: date, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.pair = pair
        self.check = QCheckBox()
        self.check.setChecked(pair.enabled)
        self.check.setToolTip("Check these dates")
        self.check.toggled.connect(self._on_toggle)
        text = label(pair_dates(pair.outbound, pair.return_date))
        past = pair.outbound < today
        if past:
            note = label("in the past", "caption")
            theme.set_prop(note, "tone", "bad")
        else:
            note = label(stay_text(pair.outbound, pair.return_date), "caption")
        remove = QToolButton()
        remove.setObjectName("iconButton")
        remove.setProperty("variant", "ghost")
        remove.setIcon(icons.icon("close", theme.current().text_muted, 14))
        remove.setToolTip("Remove")
        remove.setCursor(Qt.CursorShape.PointingHandCursor)
        remove.clicked.connect(lambda: self.removed.emit(self.pair))
        layout = hbox(self.check, text, None, note, remove, spacing=SPACE)
        layout.setContentsMargins(SPACE, 0, 4, 0)
        self.setLayout(layout)

    def _on_toggle(self, on: bool) -> None:
        self.pair.enabled = on
        self.toggled.emit()


def pair_dates(outbound: date, return_date: date | None) -> str:
    """The dates part of ``datepairs.label`` (without the stay)."""
    return datepairs.label(outbound, return_date).split(" · ")[0]


def stay_text(outbound: date, return_date: date | None) -> str:
    if return_date is None:
        return "one way"
    nights = (return_date - outbound).days
    return "1 night" if nights == 1 else f"{nights} nights"


def field(caption: str | QLabel, widget: QWidget) -> QWidget:
    """A small caption above an input, as one widget so both hide together."""
    box = QWidget()
    col = QVBoxLayout(box)
    col.setContentsMargins(0, 0, 0, 0)
    col.setSpacing(4)
    col.addWidget(caption if isinstance(caption, QLabel) else label(caption, "caption"))
    col.addWidget(widget)
    return box


class StepButton(QPushButton):
    """A step in the rail: its number, or a tick once it is filled in."""

    def __init__(self, number: int, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("stepButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.number = number
        self.done = False

    def set_done(self, done: bool) -> None:
        if done != self.done:
            self.done = done
            self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)  # the text, with room for the mark on its left
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        disc = QRectF(10.5, (self.height() - 21) / 2, 21, 21)
        if self.isChecked():
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(p.accent))
        else:
            painter.setPen(QPen(QColor(p.border_strong), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(disc)
        if self.done and not self.isChecked():
            painter.drawPixmap(disc.topLeft() + QPointF(4, 4.5), icons.pixmap("check", p.good, 13))
        else:
            font = QFont(self.font())
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor(p.on_accent if self.isChecked() else p.text_faint))
            painter.drawText(disc, int(Qt.AlignmentFlag.AlignCenter), str(self.number))
        painter.end()


# --- dialog -------------------------------------------------------------------------------


class WatchDialog(QDialog):
    """Create a new watch (``watch`` None) or edit one. ``result_watch()`` after accept."""

    def __init__(
        self,
        store: Store,
        watch: db.Watch | None = None,
        parent: QWidget | None = None,
        *,
        today: date | None = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.editing = watch
        self.today = today or store.now().date()
        self.setWindowTitle("Edit watch" if watch else "New watch")
        self.setModal(True)
        self.resize(920, 660)
        self.setMinimumSize(760, 560)
        self.pairs: list[db.DatePair] = [replace(p) for p in watch.date_pairs] if watch else []

        # step rail
        rail = QFrame()
        rail.setObjectName("stepRail")
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rail.setFixedWidth(200)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(2 * SPACE, 3 * SPACE, 2 * SPACE, 2 * SPACE)
        rail_layout.setSpacing(4)
        rail_layout.addWidget(label("Edit watch" if watch else "New watch", "h2"))
        rail_layout.addSpacing(2 * SPACE)
        self._mark = QFrame(rail)
        self._mark.setObjectName("navMark")
        self._glide = motion.Glide(self._mark)
        self._step_buttons: list[StepButton] = []
        for i, name in enumerate(STEPS):
            btn = StepButton(i + 1, name)
            btn.clicked.connect(lambda _=False, i=i: self.go(i))
            self._step_buttons.append(btn)
            rail_layout.addWidget(btn)
        rail_layout.addStretch(1)

        self.stack = PageStack()
        self.stack.addWidget(self._route_page())
        self.stack.addWidget(self._dates_page())
        self.stack.addWidget(self._travel_page())
        self.stack.addWidget(self._rules_page())

        # footer
        footer = QFrame()
        footer.setObjectName("dialogFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.clock = label()
        self.estimate = label("", "caption", wrap=True)
        self.back_button = button("Back", "ghost")
        # Editing is done from any step, so there "Save changes" is the main button.
        self.next_button = button("Next", None if watch else "primary")
        self.save_button = button("Save watch" if not watch else "Save changes", "primary")
        self.cancel_button = button("Cancel", "ghost")
        f = hbox(
            self.clock,
            self.estimate,
            self.cancel_button,
            self.back_button,
            self.next_button,
            self.save_button,
        )
        f.setStretch(1, 1)
        f.setContentsMargins(3 * SPACE, 2 * SPACE, 3 * SPACE, 2 * SPACE)
        footer.setLayout(f)
        self.back_button.clicked.connect(lambda: self.go(self.stack.currentIndex() - 1))
        self.next_button.clicked.connect(lambda: self.go(self.stack.currentIndex() + 1))
        self.save_button.clicked.connect(self._save)
        self.cancel_button.clicked.connect(self.reject)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        right.addWidget(self.stack, 1)
        right.addWidget(footer)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(rail)
        root.addLayout(right, 1)

        self._load(watch)
        self.go(0)

    # --- pages ------------------------------------------------------------------

    @staticmethod
    def _page(title: str, text: str) -> tuple[QWidget, QVBoxLayout]:
        """A step page inside a scroll area, so small windows never squeeze the text."""
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        page = QWidget()
        page.setObjectName("scrollBody")
        scroll.setWidget(page)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4 * SPACE, 3 * SPACE, 4 * SPACE, 2 * SPACE)
        layout.setSpacing(2 * SPACE)
        layout.addWidget(label(title, "title"))
        layout.addWidget(label(text, "muted", wrap=True))
        return scroll, layout

    def _route_page(self) -> QWidget:
        page, layout = self._page(
            "Where to?",
            "Type a city, airport name or code and pick from the list. "
            "Add several airports to search them all at once.",
        )
        self.origins = AirportField("From, e.g. Zurich or ZRH")
        self.destinations = AirportField("To, e.g. Quito or UIO")
        self.trip = Segmented([("Round trip", TripType.ROUND_TRIP), ("One way", TripType.ONE_WAY)])
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Optional, e.g. Summer in Ecuador")
        self.route_error = label("", "error")
        grid = QGridLayout()
        grid.setHorizontalSpacing(2 * SPACE)
        grid.setVerticalSpacing(2 * SPACE)
        for row, (text, widget) in enumerate(
            [
                ("From", self.origins),
                ("To", self.destinations),
                ("Trip", self.trip),
                ("Name", self.name_edit),
            ]
        ):
            caption = label(text, "h3")
            caption.setFixedHeight(34)  # level with the first line of its field
            grid.addWidget(caption, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(widget, row, 1)
        grid.setColumnMinimumWidth(0, 64)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addWidget(self.route_error)
        layout.addStretch(1)
        self.origins.changed.connect(self._validate)
        self.destinations.changed.connect(self._validate)
        self.trip.changed.connect(self._on_trip_changed)
        return page

    def _dates_page(self) -> QWidget:
        page, layout = self._page(
            "When?",
            "Each date pair costs one search per check. Fewer pairs are checked more often.",
        )
        start = self.today + timedelta(days=30)

        # One card, two ways to add dates: a single pair or a weekly series.
        add = Card()
        add.body.setSpacing(2 * SPACE)
        self.date_mode = Segmented([("Specific dates", "single"), ("Every week", "weekly")])
        add.body.addWidget(self.date_mode)

        self.out_edit = date_edit(start, self.today)
        self.ret_edit = date_edit(start + timedelta(days=14), self.today)
        self.ret_field = field("Return", self.ret_edit)
        single = QWidget()
        single.setLayout(hbox(field("Outbound", self.out_edit), self.ret_field, None))

        self.gen_weekday = QComboBox()
        self.gen_weekday.addItems(datepairs.WEEKDAYS)
        self.gen_weekday.setCurrentIndex(5)
        self.gen_from = date_edit(start, self.today)
        self.gen_to = date_edit(start + timedelta(days=30), self.today)
        self.gen_stay = QSpinBox()
        self.gen_stay.setRange(1, 365)
        self.gen_stay.setValue(2)
        self.gen_unit = QComboBox()
        self.gen_unit.addItems(["weeks", "days"])
        stay = QWidget()
        stay.setLayout(hbox(self.gen_stay, self.gen_unit, spacing=4))
        self.stay_field = field("Stay", stay)
        weekly = QWidget()
        grid = QGridLayout(weekly)  # two rows: four fields do not fit beside each other
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.addWidget(field("Every", self.gen_weekday), 0, 0)
        grid.addWidget(self.stay_field, 0, 1)
        grid.addWidget(field("From", self.gen_from), 1, 0)
        grid.addWidget(field("Until", self.gen_to), 1, 1)
        grid.setColumnStretch(2, 1)
        self.date_inputs = QStackedWidget()
        self.date_inputs.addWidget(single)
        self.date_inputs.addWidget(weekly)
        self.date_inputs.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._fit_date_inputs()
        add.body.addWidget(self.date_inputs)

        # What the button will add, then the button itself.
        self.add_preview = label("", "caption", wrap=True)
        self.add_pair_button = button("Add", None, "plus")
        self.gen_button = self.add_pair_button  # one button for both modes
        footer = QHBoxLayout()
        footer.setSpacing(2 * SPACE)
        footer.addWidget(self.add_preview, 1)
        footer.addWidget(self.add_pair_button)
        add.body.addLayout(footer)
        layout.addWidget(add)

        self.pair_list = QListWidget()
        self.pair_list.setObjectName("pairList")
        self.pair_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.pair_list.setMinimumHeight(200)
        self.pair_count = label("", "caption")
        self.pairs_empty = label(
            "No dates yet. Pick a pair above, or add a weekly series.", "muted", wrap=True
        )
        self.pairs_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dates_error = label("", "error", wrap=True)
        self.clear_button = button("Remove all", "ghost")
        self.clear_button.clicked.connect(self._clear_pairs)
        layout.addSpacing(SPACE)
        layout.addLayout(hbox(label("Date pairs", "h3"), self.pair_count, None, self.clear_button))
        layout.addWidget(self.pair_list, 1)
        layout.addWidget(self.pairs_empty, 1)
        layout.addWidget(self.dates_error)

        self.date_mode.changed.connect(self._on_date_mode)
        self.add_pair_button.clicked.connect(self._add_clicked)
        self.out_edit.dateChanged.connect(self._out_changed)
        for edit in (self.ret_edit, self.gen_from, self.gen_to):
            edit.dateChanged.connect(self._update_add_preview)
        self.gen_weekday.currentIndexChanged.connect(self._update_add_preview)
        self.gen_stay.valueChanged.connect(self._update_add_preview)
        self.gen_unit.currentIndexChanged.connect(self._update_add_preview)
        return page

    def _travel_page(self) -> QWidget:
        page, layout = self._page("Who is flying?", "Prices are for all travellers together.")
        self.adults = QSpinBox()
        self.adults.setRange(1, 9)
        self.adults.setSuffix(" adult")  # setValue(1) on load emits nothing: start singular
        self.adults.valueChanged.connect(
            lambda n: self.adults.setSuffix(" adult" if n == 1 else " adults")
        )
        self.cabin = QComboBox()
        for value, text in CABIN_LABELS.items():
            self.cabin.addItem(text, value)
        self.stops = QComboBox()
        for value, text in STOPS_LABELS.items():
            self.stops.addItem(text, value)
        self.currency = QComboBox()
        self.currency.setEditable(True)
        self.currency.addItems(CURRENCIES)
        self.currency.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        panel = RowPanel()
        for title, widget, hint in (
            ("Travellers", self.adults, ""),
            ("Cabin", self.cabin, ""),
            ("Stops", self.stops, ""),
            ("Currency", self.currency, "For the prices and the alert amounts."),
        ):
            widget.setFixedWidth(220)
            panel.add(title, widget, hint=hint)
        layout.addWidget(panel)
        layout.addStretch(1)
        self.currency.currentTextChanged.connect(self._update_currency_labels)
        return page

    @staticmethod
    def _rule_row(panel: RowPanel, title: str, text: str, *fields: QWidget) -> Toggle:
        toggle = Toggle()
        for f in fields:
            f.setAccessibleName(f"{title}: amount")
            toggle.toggled.connect(f.setEnabled)
        panel.add(title, *fields, toggle, hint=text)
        return toggle

    def _money_spin(self, maximum: int = 100_000) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(1, maximum)
        spin.setSingleStep(10)
        spin.setFixedWidth(124)
        spin.setProperty("money", True)
        return spin

    def _rules_page(self) -> QWidget:
        page, layout = self._page(
            "When should we alert you?",
            "Sensible defaults are on. The same alert for the same price never comes twice.",
        )
        self.target_price = self._money_spin()
        self.drop_amount = self._money_spin()
        self.drop_percent = QSpinBox()
        self.drop_percent.setRange(1, 90)
        self.drop_percent.setSuffix(" %")
        self.drop_percent.setFixedWidth(72)
        self.rise_amount = self._money_spin()
        panel = RowPanel()
        self.target_toggle = self._rule_row(
            panel,
            "Target price",
            "Alert when the price is at or below this, and again if it drops further.",
            self.target_price,
        )
        self.drop_toggle = self._rule_row(
            panel,
            "Price drop",
            "A drop of at least this much since the last check, or this far below "
            "the lowest price seen.",
            self.drop_amount,
            self.drop_percent,
        )
        self.low_toggle = self._rule_row(
            panel,
            "Google says low",
            "When Google's price rating changes to low.",
        )
        self.atl_toggle = self._rule_row(
            panel,
            "New all-time low",
            "The cheapest price this watch has seen.",
        )
        self.rise_toggle = self._rule_row(
            panel,
            "Price rise",
            'A "book soon" warning when the price goes up by at least this much.',
            self.rise_amount,
        )
        self.errors_toggle = self._rule_row(
            panel,
            "Problems",
            "Budget almost used up, invalid API key, or three failed checks in a row.",
        )
        layout.addWidget(panel)
        layout.addStretch(1)
        return page

    # --- state ------------------------------------------------------------------

    def _load(self, watch: db.Watch | None) -> None:
        rules = watch.rules if watch else AlertRules()
        if watch:
            self.origins.set_codes(watch.origins)
            self.destinations.set_codes(watch.destinations)
            self.trip.set_value(watch.trip_type)
            self.name_edit.setText(watch.name)
            self.adults.setValue(watch.adults)
            self.cabin.setCurrentIndex(max(0, self.cabin.findData(int(watch.travel_class))))
            self.stops.setCurrentIndex(max(0, self.stops.findData(int(watch.max_stops))))
            currency = watch.currency
        else:
            currency = self.store.settings.default_currency
        if self.currency.findText(currency) < 0:
            self.currency.addItem(currency)
        self.currency.setCurrentText(currency)
        for toggle, on in (
            (self.target_toggle, rules.target_enabled),
            (self.drop_toggle, rules.drop_enabled),
            (self.low_toggle, rules.low_level_enabled),
            (self.atl_toggle, rules.all_time_low_enabled),
            (self.rise_toggle, rules.rise_enabled),
            (self.errors_toggle, rules.errors_enabled),
        ):
            toggle.setChecked(on)
        self.target_price.setValue(rules.target_price or 500)
        self.drop_amount.setValue(rules.drop_amount or 50)
        self.drop_percent.setValue(round(rules.drop_percent or 5))
        self.rise_amount.setValue(rules.rise_amount or 50)
        for toggle, fields in (
            (self.target_toggle, [self.target_price]),
            (self.drop_toggle, [self.drop_amount, self.drop_percent]),
            (self.rise_toggle, [self.rise_amount]),
        ):
            for f in fields:
                f.setEnabled(toggle.isChecked())
        self._on_trip_changed(self.trip.value(), validate=False)
        self._update_currency_labels(currency)
        self._render_pairs()

    @property
    def round_trip(self) -> bool:
        return self.trip.value() == TripType.ROUND_TRIP

    def _update_currency_labels(self, currency: str) -> None:
        cur = currency.strip().upper() or "CHF"
        for spin in (self.target_price, self.drop_amount, self.rise_amount):
            spin.setPrefix(f"{cur} ")

    def _on_trip_changed(self, _value: object = None, validate: bool = True) -> None:
        rt = self.round_trip
        for w in (self.ret_field, self.stay_field):
            w.setVisible(rt)
        self._update_add_preview()
        if validate:
            self._render_pairs()

    def _out_changed(self, value: QDate) -> None:
        if self.ret_edit.date() < value:
            self.ret_edit.setDate(value.addDays(7))
        self._update_add_preview()

    @property
    def weekly_mode(self) -> bool:
        return self.date_mode.value() == "weekly"

    def _fit_date_inputs(self) -> None:
        """As tall as the fields showing, not as the taller of the two sets."""
        for i in range(self.date_inputs.count()):
            page = self.date_inputs.widget(i)
            if page is not None:
                shown = i == self.date_inputs.currentIndex()
                page.setSizePolicy(
                    QSizePolicy.Policy.Preferred,
                    QSizePolicy.Policy.Preferred if shown else QSizePolicy.Policy.Ignored,
                )

    def _on_date_mode(self, _value: object = None) -> None:
        self.date_inputs.setCurrentIndex(1 if self.weekly_mode else 0)
        self._fit_date_inputs()
        self._update_add_preview()

    def _add_clicked(self) -> None:
        if self.weekly_mode:
            self._generate()
        else:
            self._add_pair()

    def _weekly_pairs(self) -> list[datepairs.Pair]:
        stay: int | None = None
        if self.round_trip:
            stay = self.gen_stay.value() * (7 if self.gen_unit.currentText() == "weeks" else 1)
        return datepairs.every_weekday(
            self.gen_weekday.currentIndex(),
            pydate(self.gen_from.date()),
            pydate(self.gen_to.date()),
            stay,
            today=self.today,
        )

    def _update_add_preview(self, _value: object = None) -> None:
        """Say what the Add button will add, so nothing surprises."""
        if self.weekly_mode:
            pairs = self._weekly_pairs()
            day = self.gen_weekday.currentText()
            if not pairs:
                text = f"No {day} between these dates."
            else:
                first, last = pairs[0][0], pairs[-1][0]
                span = f"{first.day} {first:%b} – {last.day} {last:%b} {last.year}"
                stay = f", {stay_text(*pairs[0])} each" if self.round_trip else ""
                count = "1 " + day if len(pairs) == 1 else f"{len(pairs)} {day}s"
                text = f"{count}, {span}{stay}"
            self.add_pair_button.setText(
                "Add 1 pair" if len(pairs) == 1 else f"Add {len(pairs)} pairs"
            )
            self.add_pair_button.setEnabled(bool(pairs))
        else:
            out = pydate(self.out_edit.date())
            ret = pydate(self.ret_edit.date()) if self.round_trip else None
            error = datepairs.validate(out, ret, round_trip=self.round_trip, today=self.today)
            text = error or f"{pair_dates(out, ret)} · {stay_text(out, ret)}"
            self.add_pair_button.setText("Add pair")
            self.add_pair_button.setEnabled(not error)
        self.add_preview.setText(text)

    def _add_pair(self) -> None:
        out = pydate(self.out_edit.date())
        ret = pydate(self.ret_edit.date()) if self.round_trip else None
        error = datepairs.validate(out, ret, round_trip=self.round_trip, today=self.today)
        if error:
            self.dates_error.setText(error)
            return
        self._merge([(out, ret)])

    def _generate(self) -> None:
        new = self._weekly_pairs()
        if not new:
            self.dates_error.setText("No such weekday in that range.")
            return
        self._merge(new)

    def _merge(self, new: list[datepairs.Pair]) -> None:
        existing = [(p.outbound, p.return_date) for p in self.pairs]
        _, added = datepairs.merge(existing, new)
        known = set(existing)
        for out, ret in new:
            if (out, ret) not in known:
                known.add((out, ret))
                self.pairs.append(db.DatePair(outbound=out, return_date=ret))
        self.pairs.sort(key=lambda p: (p.outbound, p.return_date or p.outbound))
        self._render_pairs()
        if not added:
            self.dates_error.setText("Those dates are already in the list.")

    def _remove_pair(self, pair: db.DatePair) -> None:
        self.pairs = [p for p in self.pairs if p is not pair]
        self._render_pairs()

    def _clear_pairs(self) -> None:
        self.pairs = []
        self._render_pairs()

    def _render_pairs(self) -> None:
        self.pair_list.clear()
        for pair in self.pairs:
            row = PairRow(pair, self.today)
            row.removed.connect(self._remove_pair)
            row.toggled.connect(self._validate)
            item = QListWidgetItem(self.pair_list)
            item.setSizeHint(QSize(0, 40))
            self.pair_list.addItem(item)
            self.pair_list.setItemWidget(item, row)
        has_pairs = bool(self.pairs)
        self.pair_list.setVisible(has_pairs)
        self.pairs_empty.setVisible(not has_pairs)
        self.clear_button.setVisible(has_pairs)
        # Adding is the thing to do until there is a date; then it is going on.
        self.add_pair_button.setProperty("variant", None if has_pairs else "primary")
        theme.repolish(self.add_pair_button)
        refresh_icon(self.add_pair_button)
        self._validate()

    def active_pairs(self) -> list[db.DatePair]:
        return [p for p in self.pairs if p.enabled and p.outbound >= self.today]

    # --- validation and navigation --------------------------------------------------

    def route_error_text(self) -> str:
        if not self.origins.codes:
            return "Add at least one departure airport."
        if not self.destinations.codes:
            return "Add at least one destination."
        if set(self.origins.codes) & set(self.destinations.codes):
            return "An airport cannot be both departure and destination."
        return ""

    def dates_error_text(self) -> str:
        if not self.pairs:
            return "Add at least one date pair."
        if self.round_trip and any(p.return_date is None for p in self.pairs):
            return "Round trips need a return date: remove the one-way dates or switch to one way."
        if not self.round_trip and any(p.return_date is not None for p in self.pairs):
            return "One-way watches only use the outbound date; return dates will be dropped."
        if not self.active_pairs():
            return "No date pair is switched on and in the future, so nothing will be checked."
        return ""

    def _validate(self) -> None:
        self.route_error.setText(self.route_error_text())
        # With no pairs the empty-list hint already says what to do.
        self.dates_error.setText(self.dates_error_text() if self.pairs else "")
        n = len(self.pairs)
        self.pair_count.setText(
            f"{n} pair{'s' if n != 1 else ''}, {len(self.active_pairs())} active" if n else ""
        )
        exclude = self.editing.id if self.editing else None
        enabled = self.editing.enabled if self.editing else True
        est = self.store.estimate(len(self.active_pairs()) if enabled else 0, exclude)
        text = est.text()
        if not enabled:
            text = "This watch is paused, so its dates are not checked. " + text
        self.estimate.setText(text)
        self.clock.setPixmap(icons.pixmap("clock", theme.current().text_muted, 16))
        self._update_buttons()

    def step_valid(self, step: int) -> bool:
        if step == 0:
            return not self.route_error_text()
        if step == 1:
            error = self.dates_error_text()
            return not error or error.startswith("One-way watches")
        return True

    def can_save(self) -> bool:
        return self.step_valid(0) and self.step_valid(1)

    def go(self, step: int) -> None:
        step = max(0, min(len(STEPS) - 1, step))
        current = self.stack.currentIndex()
        if step > current and not all(self.step_valid(s) for s in range(current, step)):
            self._validate()
            return
        self.stack.show_step(step)
        self._update_buttons()
        first = [self.origins.input, self.date_mode, self.adults, self.target_toggle][step]
        first.setFocus()

    def _update_buttons(self) -> None:
        step = self.stack.currentIndex()
        for i, btn in enumerate(self._step_buttons):
            btn.setChecked(i == step)
            reachable = all(self.step_valid(s) for s in range(0, i))
            btn.setEnabled(reachable)
            # A new watch has not been through the later steps yet.
            btn.set_done(reachable and self.step_valid(i) and (i < step or bool(self.editing)))
        self._place_mark(animate=True)
        self.back_button.setVisible(step > 0)
        last = step == len(STEPS) - 1
        self.next_button.setVisible(not last)
        self.next_button.setEnabled(self.step_valid(step))
        self.save_button.setVisible(last or self.editing is not None)
        self.save_button.setEnabled(self.can_save())

    def _place_mark(self, *, animate: bool) -> None:
        button_ = self._step_buttons[self.stack.currentIndex()]
        if self.isVisible():
            self._mark.lower()
            self._glide.to(button_.geometry(), animate=animate)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._place_mark(animate=False)

    # --- result -------------------------------------------------------------------

    def rules(self) -> AlertRules:
        return AlertRules(
            target_enabled=self.target_toggle.isChecked(),
            target_price=self.target_price.value(),
            drop_enabled=self.drop_toggle.isChecked(),
            drop_amount=self.drop_amount.value(),
            drop_percent=float(self.drop_percent.value()),
            low_level_enabled=self.low_toggle.isChecked(),
            all_time_low_enabled=self.atl_toggle.isChecked(),
            rise_enabled=self.rise_toggle.isChecked(),
            rise_amount=self.rise_amount.value(),
            errors_enabled=self.errors_toggle.isChecked(),
        )

    def result_watch(self) -> db.Watch:
        """The watch as entered (not saved). Unchanged date pairs keep their id and history."""
        rt = self.round_trip
        pairs = []
        seen: set[tuple[date, date | None]] = set()
        for p in self.pairs:
            ret = p.return_date if rt else None
            if (p.outbound, ret) in seen:
                continue
            seen.add((p.outbound, ret))
            if not rt and p.return_date is not None:
                pairs.append(db.DatePair(outbound=p.outbound, enabled=p.enabled))  # a new pair
            else:
                pairs.append(p)
        name = self.name_edit.text().strip() or (
            f"{'/'.join(self.origins.codes)} → {'/'.join(self.destinations.codes)}"
        )
        currency = self.currency.currentText().strip().upper()[:3] or "CHF"
        base = self.editing
        return db.Watch(
            id=base.id if base else None,
            created_at=base.created_at if base else None,
            enabled=base.enabled if base else True,
            name=name,
            origins=list(self.origins.codes),
            destinations=list(self.destinations.codes),
            trip_type=TripType.ROUND_TRIP if rt else TripType.ONE_WAY,
            adults=self.adults.value(),
            travel_class=TravelClass(self.cabin.currentData()),
            max_stops=MaxStops(self.stops.currentData()),
            currency=currency,
            rules=self.rules(),
            date_pairs=pairs,
        )

    def _save(self) -> None:
        if not self.can_save():
            self._validate()
            self.go(0 if not self.step_valid(0) else 1)
            return
        self.saved = self.store.save_watch(self.result_watch())
        self.accept()
