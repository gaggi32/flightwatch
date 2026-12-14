"""Dashboard: the search budget at a glance and one ticket per watch (SPEC 7).

Overview: searches left, time between checks, days until the reset, how many
watches are low right now, a meter with the even pace marked, and global
pause/resume. Each watch is drawn as a boarding pass: route, dates and the
last 30 prices on the left, the best current price on the stub. The cards can
be sorted and glide to their new order. After an update the "What's new" card
lies on top.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QEnterEvent,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from flightwatch import changelog, datepairs, scheduler, summary
from flightwatch.serpapi_client import TripType
from flightwatch.summary import WatchSummary
from flightwatch.ui import icons, theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.whats_new import WhatsNewCard
from flightwatch.ui.widgets import (
    Badge,
    Banner,
    BudgetMeter,
    Card,
    CardGrid,
    CountLabel,
    ElidedLabel,
    EmptyState,
    Fold,
    RouteLine,
    Sparkline,
    button,
    hbox,
    icon_button,
    label,
    level_badge_text,
    refresh_icon,
)

GOOGLE_FLIGHTS = "https://www.google.com/travel/flights"
COUNTDOWN_MS = 15_000


def change_text(s: WatchSummary) -> tuple[str, str, str | None]:
    """(text, tone, arrow icon) for the change since the last check."""
    if s.price is None:
        return ("", "muted", None)
    if s.change is None:
        return ("First price", "muted", None)
    if s.change == 0:
        return ("No change", "muted", None)
    tone = "good" if s.change < 0 else "bad"
    return (
        summary.signed_money(s.currency, s.change),
        tone,
        "arrow_down" if s.change < 0 else "arrow_up",
    )


class WatchCard(Card):
    """One watch as a boarding pass. Clicking it (or Enter) opens the watch detail page."""

    openRequested = Signal(int)
    checkRequested = Signal(int)

    NOTCH = 7  # radius of the half circles where the stub tears off
    STUB = 164

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("watchCard", parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.watch_id = 0
        self.summary: WatchSummary | None = None
        self._hover = False

        # the pass
        self.name = ElidedLabel("caption")
        self.paused_badge = Badge("Paused", "warn")
        self.origin = label("", "code")
        self.line = RouteLine()
        self.destination = label("", "code")
        self.origin_place = ElidedLabel("caption")
        self.destination_place = ElidedLabel("caption")
        self.destination_place.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.dates = ElidedLabel("caption")
        self.sparkline = Sparkline()
        self.error = label("", "error", wrap=True)
        self.clock_icon = QLabel()
        self.next_check = ElidedLabel("hint")

        top = hbox(self.name, self.paused_badge)
        top.setStretch(0, 1)
        route = hbox(self.origin, self.line, self.destination, spacing=10)
        route.setStretch(1, 1)
        places = hbox(self.origin_place, self.destination_place, spacing=2 * SPACE)
        places.setStretch(0, 1)
        places.setStretch(1, 1)
        footer = hbox(self.clock_icon, self.next_check, spacing=6)
        footer.setStretch(1, 1)
        left = QVBoxLayout()
        left.setContentsMargins(20, 2 * SPACE, 18, 14)
        left.setSpacing(2)
        left.addLayout(top)
        left.addSpacing(6)
        left.addLayout(route)
        left.addLayout(places)
        left.addSpacing(10)
        left.addWidget(self.dates)
        left.addSpacing(4)
        left.addWidget(self.sparkline)
        left.addWidget(self.error)
        left.addStretch(1)
        left.addSpacing(4)
        left.addLayout(footer)

        # the stub
        self.badge = Badge()
        self.price = CountLabel("price")
        self.change_icon = QLabel()
        self.change = label("", "caption")
        self.usual = label("", "hint", wrap=True)
        self.check_button = icon_button("refresh", "Check now")
        self.open_button = icon_button("external", "Open this search in Google Flights")
        self.stub = QWidget()
        self.stub.setMinimumWidth(self.STUB)
        right = QVBoxLayout(self.stub)
        right.setContentsMargins(18, 2 * SPACE, 12, 10)
        right.setSpacing(2)
        right.addLayout(hbox(self.badge, None))
        right.addSpacing(8)
        right.addWidget(self.price)
        right.addLayout(hbox(self.change_icon, self.change, None, spacing=4))
        right.addSpacing(4)
        right.addWidget(self.usual)
        right.addStretch(1)
        right.addLayout(hbox(None, self.check_button, self.open_button, spacing=2))

        self.body.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(0)
        row.addLayout(left, 1)
        row.addWidget(self.stub)
        self.body.addLayout(row)

        self.clicked.connect(lambda: self.openRequested.emit(self.watch_id))
        self.check_button.clicked.connect(lambda: self.checkRequested.emit(self.watch_id))
        self.open_button.clicked.connect(self._open_google)

    # --- the ticket shape -------------------------------------------------------------

    def _shape(self) -> tuple[QPainterPath, float]:
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        outline = QPainterPath()
        outline.addRoundedRect(rect, theme.RADIUS, theme.RADIUS)
        x = float(self.stub.x())
        holes = QPainterPath()
        for y in (rect.top(), rect.bottom()):
            holes.addEllipse(QPointF(x, y), self.NOTCH, self.NOTCH)
        return outline.subtracted(holes), x

    def paintEvent(self, event: QPaintEvent) -> None:
        p = theme.current()
        shape, x = self._shape()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        edge = p.accent if self.hasFocus() else p.text_faint if self._hover else p.border_strong
        painter.setPen(QPen(QColor(edge), 1))
        painter.setBrush(QColor(p.surface))
        painter.drawPath(shape)
        perforation = QPen(QColor(p.border_strong), 1.5)
        perforation.setDashPattern([2.0, 3.0])
        painter.setPen(perforation)
        inset = self.NOTCH + 5
        painter.drawLine(QPointF(x, inset), QPointF(x, self.height() - inset))
        painter.end()

    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event: object) -> None:
        self._hover = False
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.openRequested.emit(self.watch_id)
            return
        super().keyPressEvent(event)

    # --- content ----------------------------------------------------------------------

    def set_summary(self, s: WatchSummary, cost: int, now: datetime, busy: bool) -> None:
        self.summary = s
        watch = s.watch
        self.watch_id = watch.id or 0
        p = theme.current()
        self.setAccessibleName(f"{watch.name}, {watch.route}")
        self.name.setText(watch.name if watch.name != watch.route else "Watch")
        self.origin.setText("/".join(watch.origins[:2]) + ("+" if len(watch.origins) > 2 else ""))
        self.destination.setText(
            "/".join(watch.destinations[:2]) + ("+" if len(watch.destinations) > 2 else "")
        )
        for code in (self.origin, self.destination):
            theme.set_prop(code, "role", "codeLong" if len(code.text()) > 7 else "code")
        self.origin_place.setText(summary.places(watch.origins))
        self.destination_place.setText(summary.places(watch.destinations))
        self.paused_badge.setVisible(not watch.enabled)
        theme.set_prop(self, "disabledWatch", not watch.enabled)
        text, tone = level_badge_text(s.level)
        self.badge.set(text, tone)
        n = len(watch.date_pairs)
        if s.pair is not None:
            dates = datepairs.short_label(s.pair.outbound, s.pair.return_date)
            if n > 1:
                dates += f", best of {n}"
        else:
            trip = "round trip" if watch.trip_type == TripType.ROUND_TRIP else "one way"
            dates = f"{n} date pair{'s' if n != 1 else ''}, {trip}"
        self.dates.setText(dates)
        if s.price is not None:
            currency = s.currency
            long = len(summary.money(currency, s.price)) > 10  # COP 12'500'000
            theme.set_prop(self.price, "role", "priceLong" if long else "price")
            self.price.set_number(s.price, lambda v: summary.money(currency, v))
        else:
            theme.set_prop(self.price, "role", "priceSmall")
            self.price.set_text("No price yet")
        text, tone, arrow = change_text(s)
        self.change.setText(text)
        self.change.setToolTip("Since the last check" if arrow else "")
        theme.set_prop(self.change, "tone", tone)
        if arrow:
            colour = p.good if tone == "good" else p.bad
            self.change_icon.setPixmap(icons.pixmap(arrow, colour, 14))
        self.change_icon.setVisible(arrow is not None)
        text, _tone = summary.usual_text(s.currency, s.price, s.usual_range)
        self.usual.setText(text)
        self.usual.setVisible(bool(text))
        self.sparkline.set_values(s.sparkline, s.usual_range, s.target)
        self.error.setText(s.last_error or "")
        self.error.setVisible(bool(s.last_error))
        self.clock_icon.setPixmap(icons.pixmap("clock", p.text_faint, 14))
        self.update_countdown(now)
        self.check_button.setEnabled(cost > 0 and not busy)
        self.check_button.setToolTip(
            "Checking…"
            if busy
            else f"Check now: costs {cost} search{'es' if cost != 1 else ''}"
            if cost
            else "No active date pairs to check"
        )
        refresh_icon(self.check_button)
        refresh_icon(self.open_button)
        self.update()

    def update_countdown(self, now: datetime) -> None:
        s = self.summary
        if s is None:
            return
        if not s.watch.enabled:
            text = "Watch paused"
        elif not s.watch.active_pairs:
            text = "No active dates"
        elif s.next_check is None:
            text = "Next check: not scheduled"
        else:
            text = f"Next check {summary.countdown_text(s.next_check, now).lower()}"
        self.next_check.setText(text)

    def _open_google(self) -> None:
        url = (self.summary.booking_url if self.summary else None) or GOOGLE_FLIGHTS
        QDesktopServices.openUrl(QUrl(url))


class Stat(QWidget):
    """A number with its meaning under it, and a dot when the number has a colour."""

    def __init__(self, caption: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.value = CountLabel("stat")
        self.caption = label(caption, "caption")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.value)
        layout.addWidget(self.caption)


def short_span(delta: timedelta) -> str:
    """The rough length for a big number: "10 h", "45 min", "2 d"."""
    return " ".join(summary.span_text(delta).split(" ")[:2])


class Overview(Card):
    """The search budget at a glance, and pause/resume."""

    pauseToggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("card", parent)
        self.low = Stat("low right now")
        self.left = Stat("searches left")
        self.every = Stat("between checks")
        self.reset = Stat("until the reset")
        self.meter = BudgetMeter()
        self.used = label("", "hint")
        self.interval = label("", "hint")
        self.pause_button = button("Pause checks", None, "pause")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self.pauseToggled)
        self.body.setContentsMargins(20, 2 * SPACE, 2 * SPACE, 14)
        row = QHBoxLayout()
        row.setSpacing(4 * SPACE)
        for stat in (self.low, self.left, self.every, self.reset):
            row.addWidget(stat)
        row.addStretch(1)
        row.addWidget(self.pause_button, 0, Qt.AlignmentFlag.AlignTop)
        self.body.addLayout(row)
        self.body.addSpacing(4)
        self.body.addWidget(self.meter)
        self.body.addLayout(hbox(self.used, None, self.interval))

    def set_state(
        self,
        budget: scheduler.BudgetStatus,
        interval: timedelta | None,
        active_pairs: int,
        low: int,
        paused: bool,
        now: datetime,
    ) -> None:
        self.low.value.set_number(low)
        theme.set_prop(self.low.value, "tone", "good" if low else None)
        self.left.value.set_number(budget.remaining)
        tone = "bad" if budget.remaining == 0 else "warn" if budget.low else ""
        theme.set_prop(self.left.value, "tone", tone or None)
        self.every.value.set_text(
            "–" if interval is None or not active_pairs else short_span(interval)
        )
        days = max(0, -int(-(budget.cycle_end - now).total_seconds() // 86400))
        self.reset.value.set_text(f"{days} d" if days else "Today")
        when = f"{budget.cycle_end.day} {budget.cycle_end:%b}"
        self.reset.setToolTip(f"The search budget resets on {when}")

        cycle = (budget.cycle_end - budget.cycle_start).total_seconds()
        pace = (now - budget.cycle_start).total_seconds() / cycle if cycle > 0 else 0
        self.meter.set(budget.used / max(1, budget.total), pace, tone)
        self.meter.setToolTip("The mark shows where an even pace over the month would be.")
        self.used.setText(f"{budget.used} of {budget.total} searches used, resets on {when}")
        self.used.setToolTip("")
        if budget.account_limited:
            self.used.setText(
                f"{budget.used} of {budget.total} used, "
                f"but only {budget.remaining} left on your SerpApi account"
            )
            self.used.setToolTip(
                "SerpApi says your account has fewer searches left than this app's budget "
                "(the key may be used elsewhere). Checks are spread over what is really left."
            )
        if paused:
            text = "Scheduled checks are paused"
        elif not active_pairs:
            text = "No active date pairs"
        elif interval is None:
            text = "Budget used up: checks resume after the reset"
        else:
            text = f"Each date pair is checked every {summary.span_text(interval)}"
        self.interval.setText(text)

        self.pause_button.blockSignals(True)
        self.pause_button.setChecked(paused)
        self.pause_button.blockSignals(False)
        self.pause_button.setText("Resume checks" if paused else "Pause checks")
        self.pause_button.setProperty("iconName", "play" if paused else "pause")
        theme.set_prop(self.pause_button, "variant", "primary" if paused else None)
        refresh_icon(self.pause_button)


class DashboardPage(QWidget):
    openWatch = Signal(int)
    addWatch = Signal()
    openSettings = Signal()
    whatsNewRead = Signal()

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setObjectName("page")
        self.title = label("Dashboard", "title")
        self.subtitle = label("", "muted")
        self.add_button = button("Add watch", "primary", "plus")
        self.add_button.clicked.connect(self.addWatch)
        self.add_button.setToolTip("New watch (Ctrl+N)")
        self.budget = Overview()
        self.budget.pauseToggled.connect(self._on_pause)
        self.banner = Banner()
        self.banner.actionClicked.connect(self.openSettings)
        self.banner_fold = Fold(self.banner)
        self.update_banner = Banner()
        self.update_banner.actionClicked.connect(store.updates.open_page)
        self.update_banner.dismissed.connect(store.updates.skip)
        self.update_fold = Fold(self.update_banner)
        store.updates.changed.connect(self._show_update)
        self.whats_new = WhatsNewCard()
        self.whats_new.dismissed.connect(self._dismiss_whats_new)
        self.whats_new_fold = Fold(self.whats_new)
        self.watches_title = label("Watches", "section")
        self.sort_button = button("", "ghost", "sort", "Sort the watches")
        self.sort_menu = QMenu(self.sort_button)
        self.sort_menu.setObjectName("sortMenu")
        group = QActionGroup(self.sort_menu)
        self.sort_actions: dict[str, QAction] = {}
        for key, text in summary.SORTS.items():
            action = QAction(text, self.sort_menu)
            action.setCheckable(True)
            action.triggered.connect(lambda _=False, k=key: self._sort_by(k))
            group.addAction(action)
            self.sort_menu.addAction(action)
            self.sort_actions[key] = action
        self.sort_button.setMenu(self.sort_menu)
        self.grid = CardGrid(430)
        add_first = button("Add your first watch", "primary", "plus")
        add_first.clicked.connect(self.addWatch)
        self.empty = EmptyState(
            "No watches yet",
            "A watch follows one route on the dates you choose and alerts you when the "
            "price is worth booking.",
            add_first,
        )

        body = QWidget()
        body.setObjectName("scrollBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4 * SPACE, 3 * SPACE, 4 * SPACE, 4 * SPACE)
        layout.setSpacing(2 * SPACE)
        head_text = QVBoxLayout()
        head_text.setSpacing(2)
        head_text.addWidget(self.title)
        head_text.addWidget(self.subtitle)
        head = QHBoxLayout()
        head.addLayout(head_text, 1)
        head.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(head)
        layout.addWidget(self.banner_fold)
        layout.addWidget(self.update_fold)
        layout.addWidget(self.whats_new_fold)
        layout.addWidget(self.budget)
        self.list_head = QWidget()
        self.list_head.setLayout(hbox(self.watches_title, None, self.sort_button))
        layout.addWidget(self.list_head)
        layout.addWidget(self.grid)
        layout.addWidget(self.empty)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

        self._cards: dict[int, WatchCard] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(COUNTDOWN_MS)
        self._timer.timeout.connect(self._tick_countdowns)
        self._timer.start()

    def sizeHint(self) -> QSize:
        return QSize(960, 640)

    def refresh(self) -> None:
        now = self.store.now()
        runner = self.store.runner
        summaries = self.store.summaries()
        settings = self.store.settings
        budget = self.store.budget()
        active = sum(len(s.watch.active_pairs) for s in summaries)
        low = sum(1 for s in summaries if s.level == "low" and s.watch.enabled)
        self.budget.set_state(budget, self.store.interval(), active, low, settings.paused, now)

        n = len(summaries)
        parts = [
            f"{n} watch{'es' if n != 1 else ''}",
            f"{active} active date pair{'s' if active != 1 else ''}",
        ]
        if runner.busy:
            parts.append("checking now…")
        self.subtitle.setText(" · ".join(parts))

        status = runner.status
        if status and status != "Paused":
            needs_settings = "key" in status.lower() or "settings" in status.lower()
            self.banner.show_message(status, "bad", "Open settings" if needs_settings else "")
            self.banner_fold.set_open(True)
        else:
            self.banner_fold.set_open(False)
        self._show_update()

        cards: list[WatchCard] = []
        seen: set[int] = set()
        sort = settings.watch_sort if settings.watch_sort in summary.SORTS else "added"
        self.sort_button.setText(summary.SORTS[sort])
        refresh_icon(self.sort_button)
        self.sort_actions[sort].setChecked(True)
        for s in summary.sort_summaries(summaries, sort):
            wid = s.watch.id or 0
            seen.add(wid)
            card = self._cards.get(wid)
            if card is None:
                card = WatchCard()
                card.openRequested.connect(self.openWatch)
                card.checkRequested.connect(self._check_now)
                self._cards[wid] = card
            card.set_summary(s, self.store.check_cost(wid), now, runner.busy)
            cards.append(card)
        for wid in list(self._cards):
            if wid not in seen:
                del self._cards[wid]
        self.grid.set_cards(cards)
        self.grid.setVisible(bool(cards))
        self.list_head.setVisible(bool(cards))
        self.sort_button.setVisible(len(cards) > 1)
        self.empty.setVisible(not cards)

    def _show_update(self) -> None:
        release = self.store.updates.notice()
        if release is not None:  # else keep the text while the notice folds away
            self.update_banner.show_message(
                f"FlightWatch {release.version} is out. You have {self.store.updates.running}. "
                "Installing it keeps your watches and settings.",
                "info",
                "Download",
                "Skip this version",
            )
        self.update_fold.set_open(release is not None)

    def show_whats_new(self, entries: list[changelog.Entry]) -> None:
        self.whats_new.set_entries(entries)
        self.whats_new_fold.set_open(True)

    def _dismiss_whats_new(self) -> None:
        self.whats_new_fold.set_open(False)
        self.whatsNewRead.emit()

    def _sort_by(self, key: str) -> None:
        self.store.update_prefs(watch_sort=key)
        self.refresh()

    def stop(self) -> None:
        self._timer.stop()

    def cards(self) -> list[WatchCard]:
        return [c for c in self.grid.cards() if isinstance(c, WatchCard)]

    def _tick_countdowns(self) -> None:
        if not self.isVisible():
            return
        now = self.store.now()
        for card in self._cards.values():
            card.update_countdown(now)

    def _check_now(self, watch_id: int) -> None:
        self.store.check_now(watch_id)

    def _on_pause(self, paused: bool) -> None:
        self.store.runner.set_paused(paused)
