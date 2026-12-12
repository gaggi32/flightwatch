"""Dashboard: budget bar and one card per watch (SPEC 7).

Top bar: searches used / budget with a progress bar, days until the reset,
the current check interval and global pause/resume. Cards: route, best
current price, change since the last check, Google price level, next check
countdown, a sparkline of the last 30 checks and "Open in Google Flights".
"""

from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from flightwatch import datepairs, scheduler, summary
from flightwatch.summary import WatchSummary
from flightwatch.ui import icons, theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import (
    Badge,
    Banner,
    Card,
    CardGrid,
    EmptyState,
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
    """One watch on the dashboard. Clicking it opens the watch detail page."""

    openRequested = Signal(int)
    checkRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("watchCard", parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.watch_id = 0
        self.summary: WatchSummary | None = None
        self.route = label("", "route")
        self.badge = Badge()
        self.paused_badge = Badge("Paused", "warn")
        self.name = label("", "caption")
        self.dates = label("", "caption")
        self.price = label("", "price")
        self.change_icon = QLabel()
        self.change = label("", "caption")
        self.sparkline = Sparkline()
        self.error = label("", "error", wrap=True)
        self.error.setProperty("role", "caption")
        self.clock_icon = QLabel()
        self.next_check = label("", "caption")
        self.check_button = icon_button("refresh", "Check now")
        self.open_button = button("Google Flights", "ghost", "external")
        self.open_button.setToolTip("Open this search in Google Flights")

        top = hbox(self.route, self.paused_badge, self.badge)
        top.setStretch(0, 1)
        for text in (self.route, self.name, self.dates):
            text.setMinimumWidth(1)  # long names never force the card wider
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        change_row = hbox(self.change_icon, self.change, None, spacing=4)
        price_box = QVBoxLayout()
        price_box.setSpacing(0)
        price_box.addWidget(self.price)
        price_box.addLayout(change_row)
        footer = hbox(
            self.clock_icon, self.next_check, None, self.check_button, self.open_button, spacing=4
        )
        self.body.addLayout(top)
        self.body.addWidget(self.name)
        self.body.addWidget(self.dates)
        self.body.addSpacing(4)
        self.body.addLayout(price_box)
        self.body.addWidget(self.sparkline)
        self.body.addWidget(self.error)
        self.body.addStretch(1)
        self.body.addLayout(footer)

        self.clicked.connect(lambda: self.openRequested.emit(self.watch_id))
        self.check_button.clicked.connect(lambda: self.checkRequested.emit(self.watch_id))
        self.open_button.clicked.connect(self._open_google)

    def set_summary(self, s: WatchSummary, cost: int, now: datetime, busy: bool) -> None:
        self.summary = s
        watch = s.watch
        self.watch_id = watch.id or 0
        p = theme.current()
        self.route.setText(watch.route)
        self.name.setText(watch.name)
        self.paused_badge.setVisible(not watch.enabled)
        theme.set_prop(self, "disabledWatch", not watch.enabled)
        text, tone = level_badge_text(s.level)
        self.badge.set(text, tone)
        if s.pair is not None:
            self.dates.setText(datepairs.label(s.pair.outbound, s.pair.return_date))
        else:
            n = len(watch.date_pairs)
            self.dates.setText(f"{n} date pair{'s' if n != 1 else ''}")
        self.price.setText(
            summary.money(s.currency, s.price) if s.price is not None else "No price yet"
        )
        theme.set_prop(self.price, "role", "price" if s.price is not None else "priceSmall")
        text, tone, arrow = change_text(s)
        self.change.setText(text)
        theme.set_prop(self.change, "tone", tone)
        if arrow:
            colour = p.good if tone == "good" else p.bad
            self.change_icon.setPixmap(icons.pixmap(arrow, colour, 14))
        self.change_icon.setVisible(arrow is not None)
        self.sparkline.set_values(s.sparkline)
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


class BudgetBar(Card):
    """Searches used this cycle, days until the reset, interval, pause/resume."""

    pauseToggled = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("card", parent)
        self.used = label("", "h3")
        self.caption = label("", "caption")
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.reset = label("", "caption")
        self.interval = label("", "caption")
        self.pause_button = button("Pause checks", None, "pause")
        self.pause_button.setCheckable(True)
        self.pause_button.toggled.connect(self.pauseToggled)

        left = QVBoxLayout()
        left.setSpacing(6)
        left.addLayout(hbox(label("Searches this cycle", "overline"), None))
        left.addLayout(hbox(self.used, self.caption, None, spacing=SPACE))
        left.addWidget(self.progress)
        left.addLayout(hbox(self.reset, None, self.interval))
        row = QHBoxLayout()
        row.setSpacing(3 * SPACE)
        row.addLayout(left, 1)
        row.addWidget(self.pause_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.body.addLayout(row)

    def set_state(
        self, budget: scheduler.BudgetStatus, interval_text: str, paused: bool, now: datetime
    ) -> None:
        self.used.setText(f"{budget.used} of {budget.total}")
        if budget.account_limited:
            self.caption.setText(f"{budget.remaining} left on your SerpApi account")
            self.caption.setToolTip(
                "SerpApi says your account has fewer searches left than this app's budget "
                "(the key may be used elsewhere). Checks are spread over what is really left."
            )
        else:
            self.caption.setText(f"{budget.remaining} left")
            self.caption.setToolTip("")
        self.progress.setMaximum(max(1, budget.total))
        self.progress.setValue(min(budget.used, budget.total))
        tone = "bad" if budget.remaining == 0 else "warn" if budget.low else ""
        theme.set_prop(self.progress, "tone", tone)
        days = max(0, -int(-(budget.cycle_end - now).total_seconds() // 86400))
        when = budget.cycle_end.strftime("%d %b")
        self.reset.setText(
            f"Resets in {days} day{'s' if days != 1 else ''} ({when})"
            if days
            else f"Resets today ({when})"
        )
        self.interval.setText(interval_text)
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

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setObjectName("page")
        self.title = label("Dashboard", "title")
        self.subtitle = label("", "muted")
        self.add_button = button("Add watch", "primary", "plus")
        self.add_button.clicked.connect(self.addWatch)
        self.budget = BudgetBar()
        self.budget.pauseToggled.connect(self._on_pause)
        self.banner = Banner()
        self.banner.actionClicked.connect(self.openSettings)
        self.grid = CardGrid(280)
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
        layout.addWidget(self.banner)
        layout.addWidget(self.budget)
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
        interval = self.store.interval()
        budget = self.store.budget()
        active = sum(len(s.watch.active_pairs) for s in summaries)
        if settings.paused:
            interval_text = "Scheduled checks are paused"
        elif not active:
            interval_text = "No active date pairs"
        elif interval is None:
            interval_text = "Budget used up: checks resume after the reset"
        else:
            interval_text = f"Each date pair is checked every {summary.span_text(interval)}"
        self.budget.set_state(budget, interval_text, settings.paused, now)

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
        else:
            self.banner.show_message("")

        cards: list[WatchCard] = []
        seen: set[int] = set()
        for s in summaries:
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
        self.empty.setVisible(not cards)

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
