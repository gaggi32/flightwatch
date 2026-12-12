"""Main window: sidebar navigation and the screens from SPEC 7.

Pages: dashboard, watch detail, alerts and settings, plus the add/edit
watch dialog and the first-run wizard. The window closes to the tray when
the app says so and can be brought back to a given watch (toast click).
"""

from __future__ import annotations

from PySide6.QtCore import QSize, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QMainWindow, QWidget

from flightwatch import db, summary
from flightwatch.ui import theme
from flightwatch.ui.alerts_view import AlertsPage
from flightwatch.ui.dashboard import DashboardPage
from flightwatch.ui.settings_view import SettingsPage
from flightwatch.ui.sidebar import Sidebar
from flightwatch.ui.store import Store
from flightwatch.ui.watch_detail import WatchDetailPage
from flightwatch.ui.watch_dialog import WatchDialog
from flightwatch.ui.widgets import PageStack, refresh_icon
from flightwatch.ui.wizard import FirstRunWizard

WINDOW_TITLE = "FlightWatch"
REFRESH_DELAY_MS = 30  # several signals in a row cause one refresh


class MainWindow(QMainWindow):
    """Top-level window of the app."""

    hiddenToTray = Signal()
    quitRequested = Signal()
    testDesktopRequested = Signal()

    def __init__(self, store: Store, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.store = store
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(1200, 800)
        self.setMinimumSize(QSize(960, 640))
        self.close_to_tray = False  # set by the app: tray available and setting on
        self.requested_watch_id: int | None = None
        self._quitting = False
        self.dialog: WatchDialog | None = None
        self.wizard: FirstRunWizard | None = None

        self.sidebar = Sidebar()
        self.pages = PageStack()
        self.dashboard = DashboardPage(store)
        self.detail = WatchDetailPage(store)
        self.alerts = AlertsPage(store)
        self.settings_page = SettingsPage(store)
        for page in (self.dashboard, self.detail, self.alerts, self.settings_page):
            self.pages.addWidget(page)
        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.pages, 1)
        self.setCentralWidget(central)

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(REFRESH_DELAY_MS)
        self._refresh_timer.timeout.connect(self.refresh)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(15_000)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start()

        self.sidebar.navigate.connect(self.navigate)
        self.sidebar.openWatch.connect(self.show_watch)
        self.sidebar.themeToggled.connect(self._toggle_theme)
        self.dashboard.openWatch.connect(self.show_watch)
        self.dashboard.addWatch.connect(self.add_watch)
        self.dashboard.openSettings.connect(lambda: self.navigate("settings"))
        self.detail.back.connect(lambda: self.navigate("dashboard"))
        self.detail.editRequested.connect(self.edit_watch)
        self.alerts.openWatch.connect(self.show_watch)
        self.settings_page.testDesktopRequested.connect(self.testDesktopRequested)

        store.changed.connect(self.schedule_refresh)
        runner = store.runner
        for signal in (
            runner.planChanged,
            runner.statusChanged,
            runner.pausedChanged,
            runner.busyChanged,
        ):
            signal.connect(self.schedule_refresh)

        self.navigate("dashboard")

    # --- navigation ---------------------------------------------------------------

    def current_page(self) -> QWidget | None:
        return self.pages.currentWidget()

    def navigate(self, key: str) -> None:
        page = {"dashboard": self.dashboard, "alerts": self.alerts, "settings": self.settings_page}[
            key
        ]
        if key == "settings":
            self.settings_page.load()
        self.sidebar.select(key)
        self.pages.show_page(page)
        self.refresh()

    def show_watch(self, watch_id: int | None) -> None:
        """Open the window at a watch (toast click, card click, sidebar)."""
        self.requested_watch_id = watch_id
        if watch_id is not None and self.detail.show_watch(watch_id):
            self.sidebar.select(None, watch_id)
            self.pages.show_page(self.detail)
            self.refresh()
        else:
            self.navigate("dashboard")
        self.bring_to_front()

    def add_watch(self) -> None:
        self._open_dialog(None)

    def edit_watch(self, watch_id: int) -> None:
        watch = self.store.watch(watch_id)
        if watch is not None:
            self._open_dialog(watch)

    def _open_dialog(self, watch: db.Watch | None) -> None:
        dialog = WatchDialog(self.store, watch, self)
        self.dialog = dialog

        def finished(result: int) -> None:
            saved = getattr(dialog, "saved", None)
            self.dialog = None
            dialog.deleteLater()
            if result and saved is not None and saved.id is not None:
                self.show_watch(saved.id)

        dialog.finished.connect(finished)
        dialog.open()

    def show_wizard(self) -> None:
        wizard = FirstRunWizard(self.store, self)
        self.wizard = wizard

        def finished(_result: int) -> None:
            self.wizard = None
            wizard.deleteLater()
            if wizard.create_watch:
                self.add_watch()

        wizard.finished.connect(finished)
        wizard.open()

    # --- refresh ------------------------------------------------------------------

    def schedule_refresh(self, *_args: object) -> None:
        self._refresh_timer.start()

    def shutdown(self) -> None:
        """Stop timers before the app closes the database."""
        self._refresh_timer.stop()
        self._status_timer.stop()
        self.dashboard.stop()

    def refresh(self) -> None:
        if self.store.closed:
            return
        page = self.current_page()
        if page is self.dashboard:
            self.dashboard.refresh()
        elif page is self.detail:
            self.detail.refresh()
        elif page is self.alerts:
            self.alerts.refresh()
        current = self.detail.watch_id if page is self.detail else None
        self.sidebar.set_watches(self.store.summaries(), current)
        self._update_status()

    def _update_status(self) -> None:
        if self.store.closed:
            return
        runner = self.store.runner
        now = self.store.now()
        if runner.busy:
            self.sidebar.set_status("Checking prices…", "busy")
        elif self.store.settings.paused:
            self.sidebar.set_status("Checks paused", "warn")
        elif runner.status:
            self.sidebar.set_status(runner.status, "bad")
        else:
            nxt = runner.next_check_at()
            if nxt is None:
                self.sidebar.set_status("Nothing scheduled", "")
            else:
                text = summary.countdown_text(nxt, now)
                self.sidebar.set_status(
                    "Next check now" if text == "Due now" else f"Next check {text}", "good"
                )

    def apply_theme(self) -> None:
        self.sidebar.apply_theme()
        self.detail.apply_theme()
        self.settings_page.apply_theme_icons()
        self.settings_page.theme_switch.set_value(theme.current().name)
        for w in self.findChildren(QWidget):
            if isinstance(w, QAbstractButton) and w.property("iconName"):
                refresh_icon(w)
        self.refresh()
        self.update()

    def _toggle_theme(self) -> None:
        self.store.themeChanged.emit("light" if theme.current().name == "dark" else "dark")

    # --- tray behaviour -------------------------------------------------------------

    def allow_quit(self) -> None:
        """The next close really closes (Quit from the tray menu)."""
        self._quitting = True

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.close_to_tray and not self._quitting:
            event.ignore()
            self.hide()
            self.hiddenToTray.emit()
            return
        event.accept()
        if not self._quitting:
            self.quitRequested.emit()
