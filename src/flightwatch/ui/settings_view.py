"""Settings (SPEC 7): SerpApi key, budget, quiet hours, ntfy, look, system options.

Each group is a panel of rows: what it is and a hint on the left, the control
on the right. The key field is masked and "Test key" calls SerpApi's free
Account API in a worker thread. Changes are applied with "Save changes"; the
look (theme, eye comfort, motion) changes and is saved at once, to try it out.
"""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, QTime, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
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
from flightwatch.ui.widgets import (
    RowPanel,
    Segmented,
    Toggle,
    button,
    capped,
    hbox,
    label,
    refresh_icon,
)

SERPAPI_SIGNUP = "https://serpapi.com/users/sign_up"
NTFY_HELP = "https://docs.ntfy.sh/subscribe/phone/"
COLUMN_WIDTH = 760
FIELD_WIDTH = 300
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


class Section(QWidget):
    """A group: its name, what it is about, and a panel of rows split by hairlines."""

    def __init__(self, title: str, text: str = "") -> None:
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(2)
        outer.addWidget(label(title, "h2"))
        if text:
            outer.addWidget(label(text, "caption", wrap=True))
        outer.addSpacing(SPACE)
        self.panel = RowPanel()
        outer.addWidget(self.panel)

    def add(self, title: str, control: QWidget, hint: str | QLabel = "") -> None:
        self.panel.add(title, control, hint=hint)

    def add_foot(self, *widgets: QWidget) -> None:
        self.panel.add_foot(*widgets)


def _line(*widgets: QWidget) -> QWidget:
    holder = QWidget()
    holder.setLayout(hbox(*widgets, None, spacing=12))
    return holder


class SettingsPage(QWidget):
    testDesktopRequested = Signal()

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("page")
        self.store = store
        self._loading = False
        self._syncing = False
        self._stored_key = ""

        # SerpApi
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Paste your SerpApi API key")
        self.key_edit.setFixedWidth(FIELD_WIDTH)
        self._eye = QAction(self.key_edit)
        self._eye.setToolTip("Show or hide the key")
        self._eye.triggered.connect(self._toggle_key_visible)
        self.key_edit.addAction(self._eye, QLineEdit.ActionPosition.TrailingPosition)
        self.test_key_button = button("Test key", None, "key")
        self.key_result = label("", "hint", wrap=True)
        self.signup = button("Get a free SerpApi key", "link")
        self.signup.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(SERPAPI_SIGNUP)))
        api = Section(
            "SerpApi",
            "Google Flights prices come through SerpApi. Your key is kept in the system keyring, "
            "never in a file.",
        )
        api.add("API key", self.key_edit, self.key_result)
        api.add_foot(_line(self.test_key_button, self.signup))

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
        for spin in (self.plan_size, self.budget_spin, self.billing_day, self.min_interval):
            spin.setFixedWidth(150)
        self.budget_note = label("", "hint", wrap=True)
        budget = Section(
            "Search budget",
            "Checks are spread over the month so the budget lasts until it resets.",
        )
        budget.add("SerpApi plan", self.plan_size, "Searches per month in your plan. Free: 250.")
        budget.add("FlightWatch may use", self.budget_spin, self.budget_note)
        budget.add("Billing day", self.billing_day, "The day of the month your quota resets.")
        budget.add(
            "Shortest interval",
            self.min_interval,
            "Never check the same dates more often than this.",
        )

        # quiet hours
        self.quiet_toggle = Toggle()
        self.quiet_start = QTimeEdit()
        self.quiet_end = QTimeEdit()
        for edit in (self.quiet_start, self.quiet_end):
            edit.setDisplayFormat("HH:mm")
            edit.setFixedWidth(76)
        quiet = Section(
            "Quiet hours",
            "Checks keep running. Alerts wait and arrive as one summary when quiet hours end.",
        )
        quiet.add("Hold alerts at night", self.quiet_toggle)
        times = self._quiet_times = _line(self.quiet_start, label("to", "muted"), self.quiet_end)
        quiet.add("From and until", times)
        self.quiet_toggle.toggled.connect(times.setEnabled)

        # notifications
        self.ntfy_topic = QLineEdit()
        self.ntfy_topic.setPlaceholderText("e.g. flightwatch-k3x9q2 (hard to guess)")
        self.ntfy_server = QLineEdit()
        self.ntfy_server.setPlaceholderText(config.DEFAULT_NTFY_SERVER)
        self.test_phone = button("Send test to phone", None, "phone")
        self.test_desktop = button("Show test desktop alert", None, "bell")
        self.ntfy_result = label("", "hint", wrap=True)
        for field in (self.ntfy_topic, self.ntfy_server):
            field.setFixedWidth(FIELD_WIDTH)
        ntfy_help = button("How to get alerts on your phone", "link")
        ntfy_help.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(NTFY_HELP)))
        notify = Section(
            "Alerts",
            "On this computer they come from the tray icon. On your phone they come through the "
            "free ntfy app: subscribe there to the topic you enter here.",
        )
        notify.add(
            "ntfy topic", self.ntfy_topic, "Anyone who knows it can read along, so make it odd."
        )
        notify.add("ntfy server", self.ntfy_server, "Leave it unless you run your own.")
        notify.add_foot(
            _line(self.test_phone, self.test_desktop), self.ntfy_result, _line(ntfy_help)
        )

        # appearance and system
        self.theme_switch = Segmented([("Dark", "dark"), ("Light", "light")])
        self.eye_toggle = Toggle()
        self.motion_switch = Segmented([("Full", "full"), ("Calm", "calm"), ("Off", "off")])
        look = Section("Look", "Changes here show at once and need no saving.")
        look.add("Theme", self.theme_switch)
        look.add("Eye comfort", self.eye_toggle, "Warmer and softer colours, for long evenings.")
        look.add(
            "Motion",
            self.motion_switch,
            "Calm fades without sliding. Off shows everything at once.",
        )

        self.currency = QComboBox()
        self.currency.setEditable(True)
        self.currency.setFixedWidth(100)
        self.currency.addItems(CURRENCIES)
        self.autostart = Toggle()
        self.tray_toggle = Toggle()
        app_group = Section("App")
        app_group.add("Currency", self.currency, "For new watches. Existing ones keep theirs.")
        app_group.add("Start with the system", self.autostart, "Opens in the tray when you log in.")
        app_group.add(
            "Keep running when closed",
            self.tray_toggle,
            "Closing the window leaves FlightWatch in the tray, still checking.",
        )
        self.updates_toggle = Toggle()
        app_group.add(
            "Tell me about new versions",
            self.updates_toggle,
            "Asks GitHub once a day. Nothing about you or your watches is sent.",
        )
        self.update_result = label("", "hint", wrap=True)
        self.update_button = button("Check now", None, "refresh")
        app_group.add(
            f"FlightWatch {store.updates.running}", self.update_button, self.update_result
        )

        # footer
        self.dirty_label = label("", "hint")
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
        layout.setContentsMargins(4 * SPACE, 3 * SPACE, 4 * SPACE, 5 * SPACE)
        layout.setSpacing(4 * SPACE)
        layout.addWidget(label("Settings", "title"))
        for group in (look, api, budget, quiet, notify, app_group):
            layout.addLayout(capped(group, COLUMN_WIDTH))
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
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
        self.update_button.clicked.connect(self._on_update_button)
        store.updates.changed.connect(self._show_update)
        self.theme_switch.changed.connect(self._on_theme)
        self.eye_toggle.toggled.connect(self._on_eye_comfort)
        self.motion_switch.changed.connect(self._on_motion)
        for line_edit in (self.key_edit, self.ntfy_topic, self.ntfy_server):
            line_edit.textChanged.connect(self._mark)
        for spin in (self.plan_size, self.budget_spin, self.billing_day, self.min_interval):
            spin.valueChanged.connect(self._mark)
        for t in (self.quiet_start, self.quiet_end):
            t.timeChanged.connect(self._mark)
        for tog in (self.quiet_toggle, self.autostart, self.tray_toggle, self.updates_toggle):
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
        self.sync_look()
        if self.currency.findText(s.default_currency) < 0:
            self.currency.addItem(s.default_currency)
        self.currency.setCurrentText(s.default_currency)
        self.autostart.setChecked(s.start_with_system)
        self.tray_toggle.setChecked(s.minimize_to_tray)
        self.updates_toggle.setChecked(s.check_updates)
        self._show_update()
        self.key_result.setText(
            "Saved in the system keyring." if self._stored_key else "No key saved yet."
        )
        theme.set_prop(self.key_result, "role", "hint")
        theme.set_prop(self.key_result, "tone", None)
        self.ntfy_result.hide()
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
            check_updates=self.updates_toggle.isChecked(),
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
        theme.set_prop(self.dirty_label, "role", "error" if error else "hint")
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

    def _on_update_button(self) -> None:
        updates = self.store.updates
        if updates.release is not None:
            updates.open_page()
        else:
            updates.check()

    def _show_update(self) -> None:
        updates = self.store.updates
        release = updates.release
        if not updates.possible:
            text = "Running from source, so there is no version to compare."
        elif updates.busy:
            text = "Checking…"
        elif updates.error:
            text = updates.error
        elif release is not None:
            text = f"{release.version} is out. Installing it keeps your watches and settings."
        elif updates.checked_at is not None:
            text = "This is the newest version."
        else:
            text = "Not checked since the last start."
        self._show_result(self.update_result, text, error=bool(updates.error))
        theme.set_prop(self.update_result, "tone", "good" if release else None)
        self.update_button.setEnabled(updates.possible and not updates.busy)
        self.update_button.setText(f"Download {release.version}" if release else "Check now")
        self.update_button.setProperty("iconName", "download" if release else "refresh")
        refresh_icon(self.update_button)

    def _show_result(self, widget: QLabel, text: str, *, error: bool) -> None:
        widget.setText(text)
        widget.show()
        theme.set_prop(widget, "role", "error" if error else "hint")
        theme.set_prop(widget, "tone", None if error else "good")

    def _on_theme(self, value: object) -> None:
        if self._loading:
            return
        self.store.themeChanged.emit(str(value))

    def _on_eye_comfort(self, on: bool) -> None:
        if self._syncing:
            return
        self.store.update_prefs(eye_comfort=on)
        self.store.themeChanged.emit(self.store.settings.theme)

    def _on_motion(self, value: object) -> None:
        self.store.update_prefs(motion=str(value))

    def sync_look(self) -> None:
        """The theme can also be switched from the sidebar."""
        self._syncing = True
        s = self.store.settings
        self.theme_switch.set_value(theme.current().name)
        if self.eye_toggle.isChecked() != s.eye_comfort:
            self.eye_toggle.setChecked(s.eye_comfort)
        self.motion_switch.set_value(s.motion)
        self._syncing = False

    def apply_theme_icons(self) -> None:
        self._eye.setIcon(icons.icon("eye", theme.current().text_muted, 16))
        for b in (self.test_key_button, self.test_phone, self.test_desktop, self.save_button):
            refresh_icon(b)
