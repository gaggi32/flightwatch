"""QApplication setup, tray icon and background running.

``run`` starts the app: main window, tray icon, the background check loop
and the start-with-system entry. ``--minimized`` (used by autostart) starts
in the tray. The hidden ``--debug-check [FILE]`` runs one check against a
fake SerpApi response without spending searches (see ``debug.py``). On the
first start the first-run wizard opens over the main window.
"""

from __future__ import annotations

import argparse
import logging
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QLocale, QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from flightwatch import __version__, alerts, autostart, changelog, config, db, debug, scheduler
from flightwatch.background import BatchOutcome, CheckRunner, describe
from flightwatch.ui import motion, theme
from flightwatch.ui.main_window import MainWindow
from flightwatch.ui.store import Store
from flightwatch.ui.tray import TrayIcon, app_icon

APP_NAME = "FlightWatch"
DEBUG_LINGER_MS = 8_000  # keep the debug run alive so its toast can be seen
WIZARD_DELAY_MS = 300  # let the main window paint before the wizard opens over it

log = logging.getLogger(__name__)


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="flightwatch", description="FlightWatch")
    parser.add_argument(
        autostart.MINIMIZED_FLAG, action="store_true", help="start in the system tray"
    )
    parser.add_argument(
        "--debug-check",
        nargs="?",
        const="",
        default=None,
        metavar="FILE",
        help=argparse.SUPPRESS,  # hidden debug command
    )
    args, _qt_args = parser.parse_known_args(list(argv))
    return args


def setup_logging() -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles are cp1252: never crash on →
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="replace")
    # httpx logs every request URL at INFO, and SerpApi URLs carry the API key:
    # keep it (and httpcore's DEBUG chatter) out of the log file.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    root = logging.getLogger()
    if root.handlers:
        return
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        handler: logging.Handler = RotatingFileHandler(
            config.data_dir() / "flightwatch.log",
            maxBytes=1_000_000,
            backupCount=3,
            encoding="utf-8",
        )
    except OSError:
        handler = logging.StreamHandler()
    handler.setFormatter(fmt)
    root.addHandler(handler)
    if sys.stderr is not None:  # pythonw has no console
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        root.addHandler(console)


def create_app(argv: Sequence[str]) -> QApplication:
    """Return the running QApplication, creating it if needed."""
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    # Fractional Windows scaling (125 %, 150 %) is used as is, not rounded.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(list(argv))
    # The UI is English (SPEC 7: English first), so dates and weekdays are too.
    QLocale.setDefault(QLocale(QLocale.Language.English, QLocale.Country.UnitedKingdom))
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    # The tray keeps the app alive; quitting is explicit (tray menu, or closing
    # the window when "minimise to tray" is off).
    app.setQuitOnLastWindowClosed(False)
    return app


class Controller(QObject):
    """Wires the window, the tray icon and the background runner together."""

    def __init__(self, app: QApplication, settings: config.Settings, db_path: Path) -> None:
        super().__init__()
        self.app = app
        self.settings = settings
        motion.set_level(settings.motion)
        theme.apply(app, settings.theme, settings.eye_comfort)
        self.runner = CheckRunner(db_path, settings, parent=self)
        self.store = Store(db_path, settings, self.runner, parent=self)
        self.window = MainWindow(self.store)
        self.tray: TrayIcon | None = None
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = TrayIcon(self.window)
        self.runner.desktop = self.tray
        self._told_about_tray = False

        self.window.close_to_tray = self.tray is not None and settings.minimize_to_tray
        self.window.quitRequested.connect(self.quit)
        self.window.hiddenToTray.connect(self._on_hidden_to_tray)
        self.runner.batchFinished.connect(self._on_batch)
        self.runner.planChanged.connect(self._refresh_tray)
        self.runner.busyChanged.connect(lambda _busy: self._refresh_tray())
        self.runner.pausedChanged.connect(self._on_paused)
        self.runner.statusChanged.connect(self._on_status)
        self.store.settingsChanged.connect(self.apply_settings)
        self.store.themeChanged.connect(self.set_theme)
        self.store.prefsChanged.connect(self.save_prefs)
        self.store.updates.ticked.connect(self.announce_update)
        self.window.testDesktopRequested.connect(self.test_desktop_alert)
        if self.tray is not None:
            self.tray.openRequested.connect(self.window.bring_to_front)
            self.tray.openWatchRequested.connect(self.window.show_watch)
            self.tray.checkAllRequested.connect(self.check_all_now)
            self.tray.pauseToggled.connect(self.runner.set_paused)
            self.tray.quitRequested.connect(self.quit)
            self.tray.menu.aboutToShow.connect(self._refresh_tray)
            self.tray.set_paused(settings.paused)

    def start(self, *, show_window: bool = True) -> None:
        try:
            autostart.apply(self.settings.start_with_system)
        except OSError:
            log.exception("could not update the start-with-system entry")
        if self.tray is not None:
            self.tray.show()
        if show_window or self.tray is None:
            self.window.show()
            if not self.settings.first_run_done:
                QTimer.singleShot(WIZARD_DELAY_MS, self.window.show_wizard)
        self.runner.start()
        self.store.updates.start()

    def apply_settings(self, new: config.Settings) -> None:
        """The user saved settings (or finished the wizard): save and apply everywhere."""
        old = self.settings
        new.paused = self.runner.settings.paused
        self.settings = new
        self.store.settings = new
        try:
            config.save_settings(new)
        except OSError:
            log.exception("could not save the settings")
        if new.start_with_system != old.start_with_system:
            try:
                autostart.apply(new.start_with_system)
            except OSError:
                log.exception("could not update the start-with-system entry")
        self.window.close_to_tray = self.tray is not None and new.minimize_to_tray
        if new.theme != theme.current().name:
            self.set_theme(new.theme)
        self.runner.update_settings(new)
        if new.check_updates and not old.check_updates:
            self.store.updates.tick()
        self.store.changed.emit()

    def set_theme(self, name: str) -> None:
        theme.apply(self.app, name, self.settings.eye_comfort)
        if self.settings.theme != name:
            self.settings.theme = name
            self.save_prefs()
        self.window.apply_theme()

    def save_prefs(self) -> None:
        motion.set_level(self.settings.motion)
        try:
            config.save_settings(self.settings)
        except OSError:
            log.exception("could not save the settings")

    def test_desktop_alert(self) -> None:
        title = "FlightWatch test alert"
        message = "Desktop alerts work. Price alerts will look like this."
        if self.tray is not None:
            self.tray.show_alert(title, message)
        else:
            log.info("test alert (no tray available): %s", message)

    def announce_update(self) -> None:
        """One toast per new version, as the window is often closed; not in quiet hours."""
        release = self.store.updates.notice()
        if release is None or self.tray is None or self.settings.update_told == release.version:
            return
        s = self.settings
        if s.quiet_hours_enabled and scheduler.in_quiet_hours(
            self.store.now(), s.quiet_start_time, s.quiet_end_time
        ):
            return  # the next hourly tick tries again
        if not self.window.isActiveWindow():  # else the dashboard says it
            self.tray.show_alert(
                f"FlightWatch {release.version} is out",
                "Click to open FlightWatch, where you can download it.",
            )
        self.store.update_prefs(update_told=release.version)

    def check_all_now(self) -> None:
        cost = self.runner.check_now()
        log.info("check all now: %d searches", cost)

    def quit(self) -> None:
        self.window.allow_quit()
        self.window.shutdown()
        self.runner.shutdown()
        self.store.close()
        if self.tray is not None:
            self.tray.hide()
        self.app.quit()

    def _on_status(self, text: str) -> None:
        if text:
            log.info("status: %s", text)

    def _on_paused(self, paused: bool) -> None:
        if self.tray is not None:
            self.tray.set_paused(paused)
        config.save_settings(self.settings)

    def _on_hidden_to_tray(self) -> None:
        if self.tray is not None and not self._told_about_tray:
            self._told_about_tray = True
            self.tray.show_alert(
                "FlightWatch is still running",
                "Checks continue in the background. Use the tray icon to open or quit.",
            )

    def _on_batch(self, outcome: BatchOutcome) -> None:
        for line in describe(outcome):
            log.info("batch: %s", line)
        self._refresh_tray()

    def _refresh_tray(self) -> None:
        if self.tray is None:
            return
        self.tray.set_prices(self.runner.current_prices())
        self.tray.set_check_cost(self.runner.check_now_cost(), busy=self.runner.busy)


class _PrintSink:
    """Desktop sink when there is no tray (e.g. offscreen): prints the toast."""

    def show_alert(self, title: str, message: str, watch_id: int | None = None) -> None:
        _say(f"[toast] {title}: {message.replace(chr(10), ' | ')}")


def _say(text: str) -> None:
    if sys.stdout is not None:
        print(text, flush=True)


def run_debug_check(app: QApplication, settings: config.Settings, fixture: Path | None) -> int:
    """One check against a fake response in a throw-away database; real toast and ntfy."""
    try:
        data = debug.load_fixture(fixture)
    except (OSError, ValueError) as exc:
        _say(f"debug check: cannot read fixture: {exc}")
        return 2
    problem = debug.network_problem()
    if problem:
        _say(f"debug check: real checks would fail, the HTTP client cannot start: {problem}")
        return 3
    if not changelog.load():  # the "What's new" card would stay silent for ever
        _say("debug check: CHANGELOG.md is missing from this build")
        return 4
    with tempfile.TemporaryDirectory(prefix="flightwatch-debug-") as tmp:
        path = Path(tmp) / "debug.db"
        conn = db.connect(path)
        watch = debug.prepare_db(conn, data, scheduler.local_now())
        conn.close()
        _say(f"debug check: {watch.route} {watch.date_pairs[0].label} (fake data, no search spent)")
        if settings.ntfy_topic and alerts.valid_topic(settings.ntfy_topic):
            _say(f"debug check: phone alerts go to ntfy topic {settings.ntfy_topic!r}")
        else:
            _say("debug check: no ntfy topic set, desktop toast only")

        tray: TrayIcon | None = None
        sink: alerts.DesktopSink = _PrintSink()
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray = TrayIcon()
            tray.show()
            sink = tray
        run_settings = replace(settings, paused=False, quiet_hours_enabled=False, monthly_budget=10)
        runner = CheckRunner(
            path,
            run_settings,
            client_factory=lambda budget: debug.FixtureClient(data, budget),
            desktop=sink,
        )
        failed = False

        def finished(outcome: BatchOutcome) -> None:
            nonlocal failed
            for line in describe(outcome):
                _say(f"debug check: {line}")
            failed = bool(outcome.error) or not outcome.reports
            QTimer.singleShot(DEBUG_LINGER_MS if tray else 0, app.quit)

        runner.batchFinished.connect(finished)
        runner.check_now()
        app.exec()
        runner.shutdown()
        if tray is not None:
            tray.hide()
    return 1 if failed else 0


def run(argv: Sequence[str]) -> int:
    """Create the app and run the Qt event loop."""
    args = parse_args(argv[1:])
    setup_logging()
    app = create_app(argv)
    settings = config.load_settings()
    if args.debug_check is not None:
        theme.apply(app, settings.theme)
        return run_debug_check(app, settings, Path(args.debug_check) if args.debug_check else None)
    controller = Controller(app, settings, config.default_db_path())
    controller.start(show_window=not args.minimized)
    return app.exec()
