"""Settings (SPEC 7): SerpApi key, budget, quiet hours, ntfy, theme, system options.

The key field is masked and "Test key" calls SerpApi's free Account API in
a worker thread. Changes are applied with "Save changes"; the theme switches
(and is saved) at once so it can be previewed.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QTime, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QTimeEdit,
    QVBoxLayout,
    QWidget,
)

from flightwatch import alerts, config
from flightwatch.config import Settings
from flightwatch.serpapi_client import AccountInfo, SerpApiClient, SerpApiError
from flightwatch.ui import icons, tasks, theme
from flightwatch.ui.store import Store
from flightwatch.ui.theme import SPACE
from flightwatch.ui.widgets import Card, Segmented, Toggle, button, hbox, label, refresh_icon

SERPAPI_SIGNUP = "https://serpapi.com/users/sign_up"
NTFY_HELP = "https://docs.ntfy.sh/subscribe/phone/"
CURRENCIES = ["CHF", "EUR", "USD", "GBP", "CAD", "AUD", "SEK", "NOK", "DKK", "PLN", "JPY"]


class _NoSearches:
    """Budget for a client that only checks the account: never allows a search."""

    def reserve(self, watch_id: int | None) -> int | None:
        return None

    def release(self, token: int) -> None:
        return None


def test_key(key: str) -> AccountInfo:
    """Free Account API call (no search spent). Raises SerpApiError."""
    client = SerpApiClient(key, _NoSearches())
    try:
        return client.account()
    finally:
        client.close()


def account_text(info: AccountInfo) -> str:
    parts = ["Key works."]
    if info.plan_name:
        parts.append(f"Plan: {info.plan_name}.")
    if info.searches_left is not None:
        parts.append(f"{info.searches_left} searches left this month.")
    return " ".join(parts)


def section(title: str, text: str = "") -> tuple[Card, QGridLayout]:
    card = Card("section")
    card.body.setContentsMargins(3 * SPACE, 2 * SPACE + 4, 3 * SPACE, 3 * SPACE)
    card.body.setSpacing(SPACE)
    card.body.addWidget(label(title, "h2"))
    if text:
        card.body.addWidget(label(text, "caption", wrap=True))
    card.body.addSpacing(4)
    grid = QGridLayout()
    grid.setHorizontalSpacing(3 * SPACE)
    grid.setVerticalSpacing(12)
    grid.setColumnMinimumWidth(0, 180)
    grid.setColumnStretch(2, 1)
    card.body.addLayout(grid)
    return card, grid


def add_row(grid: QGridLayout, text: str, widget: QWidget, note: str | QWidget = "") -> None:
    row = grid.rowCount()
    grid.addWidget(label(text), row, 0)
    grid.addWidget(widget, row, 1)
    if isinstance(note, QWidget):
        holder = QWidget()
        # A wrapping note gets the whole column; a button keeps its size.
        holder.setLayout(hbox(note) if isinstance(note, QLabel) else hbox(note, None))
        grid.addWidget(holder, row, 2)
    elif note:
        grid.addWidget(label(note, "caption", wrap=True), row, 2)


class SettingsPage(QWidget):
    testDesktopRequested = Signal()

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.store = store
        self._loading = False
        self._stored_key = ""

        # SerpApi
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Paste your SerpApi API key")
        self.key_edit.setMinimumWidth(320)
        self._eye = QAction(self.key_edit)
        self._eye.setToolTip("Show or hide the key")
        self._eye.triggered.connect(self._toggle_key_visible)
        self.key_edit.addAction(self._eye, QLineEdit.ActionPosition.TrailingPosition)
        self.test_key_button = button("Test key", None, "key")
        self.key_result = label("", "caption", wrap=True)
        self.signup = button("Get a free SerpApi key", "link")
        self.signup.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SERPAPI_SIGNUP)))
        api, g = section(
            "SerpApi",
            "FlightWatch gets Google Flights prices through SerpApi. The key is kept in your "
            "system keyring, never in a file.",
        )
        add_row(g, "API key", self.key_edit, self.test_key_button)
        g.addWidget(self.key_result, g.rowCount(), 1, 1, 2)
        g.addWidget(self.signup, g.rowCount(), 1, 1, 2)

        # budget
        self.plan_size = QSpinBox()
        self.plan_size.setRange(1, 1_000_000)
        self.plan_size.setSuffix(" searches")
        self.budget_spin = QSpinBox()
        self.budget_spin.setRange(0, 1_000_000)
        self.budget_spin.setSuffix(" searches")
        self.billing_day = QSpinBox()
        self.billing_day.setRange(1, 31)
        self.billing_day.setPrefix("Day ")
        self.min_interval = QSpinBox()
        self.min_interval.setRange(5, 24 * 60)
        self.min_interval.setSingleStep(5)
        self.min_interval.setSuffix(" min")
        self.budget_note = label("", "caption", wrap=True)
        budget, g = section(
            "Search budget",
            "Checks are spread over the month so the budget lasts until it resets.",
        )
        add_row(
            g, "SerpApi plan size", self.plan_size, "Searches per month in your plan (free: 250)."
        )
        add_row(g, "FlightWatch may use", self.budget_spin, self.budget_note)
        add_row(g, "Billing day", self.billing_day, "Day of the month your SerpApi quota resets.")
        add_row(
            g,
            "Shortest interval",
            self.min_interval,
            "Never check a date pair more often than this.",
        )

        # quiet hours
        self.quiet_toggle = Toggle()
        self.quiet_start = QTimeEdit()
        self.quiet_end = QTimeEdit()
        for edit in (self.quiet_start, self.quiet_end):
            edit.setDisplayFormat("HH:mm")
            edit.setMinimumWidth(90)
        quiet, g = section(
            "Quiet hours",
            "Checks keep running, but alerts are held and sent as one summary when quiet "
            "hours end.",
        )
        add_row(g, "Hold alerts at night", self.quiet_toggle)
        times = self._quiet_times = QWidget()
        times.setLayout(hbox(self.quiet_start, label("to", "muted"), self.quiet_end, None))
        add_row(g, "Hours", times)
        self.quiet_toggle.toggled.connect(times.setEnabled)

        # notifications
        self.ntfy_topic = QLineEdit()
        self.ntfy_topic.setPlaceholderText("e.g. flightwatch-k3x9q2 (hard to guess)")
        self.ntfy_server = QLineEdit()
        self.ntfy_server.setPlaceholderText(config.DEFAULT_NTFY_SERVER)
        self.test_phone = button("Send test to phone", None, "phone")
        self.test_desktop = button("Show test desktop alert", None, "bell")
        self.ntfy_result = label("", "caption", wrap=True)
        ntfy_help = button("How to get alerts on your phone", "link")
        ntfy_help.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(NTFY_HELP)))
        notify, g = section(
            "Notifications",
            "Desktop alerts come from the tray icon. Phone alerts use ntfy: install the ntfy app "
            "and subscribe to the same topic. Anyone who knows the topic can read it.",
        )
        add_row(g, "ntfy topic", self.ntfy_topic)
        add_row(g, "ntfy server", self.ntfy_server, "Leave as is unless you run your own.")
        buttons = QWidget()
        buttons.setLayout(hbox(self.test_phone, self.test_desktop, None))
        g.addWidget(buttons, g.rowCount(), 1, 1, 2)
        g.addWidget(self.ntfy_result, g.rowCount(), 1, 1, 2)
        g.addWidget(ntfy_help, g.rowCount(), 1, 1, 2)

        # appearance and system
        self.theme_switch = Segmented([("Dark", "dark"), ("Light", "light")])
        self.language = QComboBox()
        self.language.addItem("English", "en")
        self.currency = QComboBox()
        self.currency.setEditable(True)
        self.currency.addItems(CURRENCIES)
        self.autostart = Toggle()
        self.tray_toggle = Toggle()
        app_card, g = section("App")
        add_row(g, "Theme", self.theme_switch, "Applied right away.")
        add_row(g, "Language", self.language, "More languages may come later.")
        add_row(g, "Default currency", self.currency, "For new watches.")
        add_row(g, "Start with the system", self.autostart, "Starts in the tray when you log in.")
        add_row(
            g,
            "Minimise to tray on close",
            self.tray_toggle,
            "Closing the window keeps checks running.",
        )

        # footer
        self.dirty_label = label("", "caption")
        self.save_button = button("Save changes", "primary", "check")
        self.discard_button = button("Discard", "ghost")
        footer = QFrame()
        footer.setObjectName("dialogFooter")
        f = hbox(self.dirty_label, None, self.discard_button, self.save_button)
        f.setContentsMargins(4 * SPACE, 12, 4 * SPACE, 12)
        footer.setLayout(f)

        body = QWidget()
        body.setObjectName("scrollBody")
        layout = QVBoxLayout(body)
        layout.setContentsMargins(4 * SPACE, 3 * SPACE, 4 * SPACE, 4 * SPACE)
        layout.setSpacing(2 * SPACE)
        layout.addWidget(label("Settings", "title"))
        for card in (api, budget, quiet, notify, app_card):
            card.setMaximumWidth(920)
            layout.addWidget(card)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(body)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(scroll, 1)
        outer.addWidget(footer)

        # wiring
        self.test_key_button.clicked.connect(self._test_key)
        self.test_phone.clicked.connect(self._test_phone)
        self.test_desktop.clicked.connect(self.testDesktopRequested)
        self.save_button.clicked.connect(self.save)
        self.discard_button.clicked.connect(self.load)
        self.theme_switch.changed.connect(self._on_theme)
        for line_edit in (self.key_edit, self.ntfy_topic, self.ntfy_server):
            line_edit.textChanged.connect(self._mark)
        for spin in (self.plan_size, self.budget_spin, self.billing_day, self.min_interval):
            spin.valueChanged.connect(self._mark)
        for t in (self.quiet_start, self.quiet_end):
            t.timeChanged.connect(self._mark)
        for tog in (self.quiet_toggle, self.autostart, self.tray_toggle):
            tog.toggled.connect(self._mark)
        self.currency.currentTextChanged.connect(self._mark)
        self.load()

    # --- form <-> settings -------------------------------------------------------

    def load(self) -> None:
        self._loading = True
        s = self.store.settings
        self._stored_key = config.get_api_key() or ""
        self.key_edit.setText(self._stored_key)
        self.plan_size.setValue(s.plan_size)
        self.budget_spin.setValue(s.monthly_budget)
        self.billing_day.setValue(s.billing_day)
        self.min_interval.setValue(s.min_interval_minutes)
        self.quiet_toggle.setChecked(s.quiet_hours_enabled)
        self.quiet_start.setTime(QTime(s.quiet_start_time.hour, s.quiet_start_time.minute))
        self.quiet_end.setTime(QTime(s.quiet_end_time.hour, s.quiet_end_time.minute))
        self._quiet_times.setEnabled(s.quiet_hours_enabled)
        self.ntfy_topic.setText(s.ntfy_topic)
        self.ntfy_server.setText(s.ntfy_server)
        self.theme_switch.set_value(s.theme)
        if self.currency.findText(s.default_currency) < 0:
            self.currency.addItem(s.default_currency)
        self.currency.setCurrentText(s.default_currency)
        self.autostart.setChecked(s.start_with_system)
        self.tray_toggle.setChecked(s.minimize_to_tray)
        self.key_result.setText(
            "Key saved in the system keyring." if self._stored_key else "No key saved yet."
        )
        self.ntfy_result.setText("")
        self._loading = False
        self._mark()
        self.apply_theme_icons()

    def form_settings(self) -> Settings:
        return replace(
            self.store.settings,
            plan_size=self.plan_size.value(),
            monthly_budget=self.budget_spin.value(),
            billing_day=self.billing_day.value(),
            min_interval_minutes=self.min_interval.value(),
            quiet_hours_enabled=self.quiet_toggle.isChecked(),
            quiet_start=self.quiet_start.time().toString("HH:mm"),
            quiet_end=self.quiet_end.time().toString("HH:mm"),
            ntfy_topic=self.ntfy_topic.text().strip(),
            ntfy_server=self.ntfy_server.text().strip() or config.DEFAULT_NTFY_SERVER,
            default_currency=(self.currency.currentText().strip().upper() or "CHF")[:3],
            start_with_system=self.autostart.isChecked(),
            minimize_to_tray=self.tray_toggle.isChecked(),
        )

    def is_dirty(self) -> bool:
        form = Settings.from_dict(self.form_settings().to_dict())  # normalised like a saved file
        return form != self.store.settings or self.key_edit.text().strip() != self._stored_key

    def validation_error(self) -> str:
        topic = self.ntfy_topic.text().strip()
        if topic and not alerts.valid_topic(topic):
            return "The ntfy topic may only use letters, digits, - and _ (max 64)."
        server = self.ntfy_server.text().strip()
        if server and not server.startswith(("https://", "http://")):
            return "The ntfy server must start with https://"
        return ""

    def _mark(self) -> None:
        if self._loading:
            return
        dirty = self.is_dirty()
        error = self.validation_error()
        self.save_button.setEnabled(dirty and not error)
        self.discard_button.setEnabled(dirty)
        self.dirty_label.setText(error or ("You have unsaved changes." if dirty else ""))
        theme.set_prop(self.dirty_label, "role", "error" if error else "caption")
        plan, budget = self.plan_size.value(), self.budget_spin.value()
        self.budget_note.setText(
            "More than your plan has: SerpApi will refuse searches once the plan is used up."
            if budget > plan
            else f"Keeps {plan - budget} searches spare for other uses."
            if budget < plan
            else "Uses the whole plan."
        )

    def save(self) -> bool:
        if self.validation_error():
            return False
        key = self.key_edit.text().strip()
        if key != self._stored_key:
            try:
                config.set_api_key(key)
            except Exception as exc:  # keyring backends raise their own errors
                self.key_result.setText(f"Could not save the key in the system keyring: {exc}")
                theme.set_prop(self.key_result, "role", "error")
                return False
            self._stored_key = key
        new = Settings.from_dict(self.form_settings().to_dict())
        self.store.settingsChanged.emit(new)
        self._mark()
        return True

    # --- actions ------------------------------------------------------------------

    def _toggle_key_visible(self) -> None:
        hidden = self.key_edit.echoMode() == QLineEdit.EchoMode.Password
        self.key_edit.setEchoMode(
            QLineEdit.EchoMode.Normal if hidden else QLineEdit.EchoMode.Password
        )

    def _test_key(self) -> None:
        key = self.key_edit.text().strip()
        if not key:
            self._show_result(self.key_result, "Paste a key first.", error=True)
            return
        self.test_key_button.setEnabled(False)
        self.test_key_button.setText("Testing…")

        def done(info: AccountInfo) -> None:
            self._show_result(self.key_result, account_text(info), error=False)
            self._key_test_finished()

        def failed(exc: Exception) -> None:
            text = exc.message if isinstance(exc, SerpApiError) else "Could not test the key."
            self._show_result(self.key_result, text, error=True)
            self._key_test_finished()

        tasks.run(lambda: test_key(key), done, failed)

    def _key_test_finished(self) -> None:
        self.test_key_button.setEnabled(True)
        self.test_key_button.setText("Test key")

    def _test_phone(self) -> None:
        error = self.validation_error()
        topic = self.ntfy_topic.text().strip()
        if not topic:
            self._show_result(self.ntfy_result, "Enter an ntfy topic first.", error=True)
            return
        if error:
            self._show_result(self.ntfy_result, error, error=True)
            return
        settings = self.form_settings()
        self.test_phone.setEnabled(False)

        def done(_result: object) -> None:
            self.test_phone.setEnabled(True)
            self._show_result(
                self.ntfy_result, f"Sent to topic {topic}. Check your phone.", error=False
            )

        def failed(exc: Exception) -> None:
            self.test_phone.setEnabled(True)
            self._show_result(self.ntfy_result, str(exc) or "Sending failed.", error=True)

        tasks.run(lambda: alerts.send_test_ntfy(settings), done, failed)

    def _show_result(self, widget: QWidget, text: str, *, error: bool) -> None:
        widget.setText(text)  # type: ignore[attr-defined]
        theme.set_prop(widget, "role", "error" if error else "caption")
        theme.set_prop(widget, "tone", None if error else "good")

    def _on_theme(self, value: object) -> None:
        if self._loading:
            return
        self.store.themeChanged.emit(str(value))

    def apply_theme_icons(self) -> None:
        self._eye.setIcon(icons.icon("eye", theme.current().text_muted, 16))
        for b in (self.test_key_button, self.test_phone, self.test_desktop, self.save_button):
            refresh_icon(b)
