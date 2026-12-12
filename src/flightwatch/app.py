"""QApplication setup, theme and tray icon.

Session 1 only creates the application and shows the main window. Theme
loading and the tray icon come in later sessions (SPEC 6 and 7).
"""

from collections.abc import Sequence

from PySide6.QtWidgets import QApplication

from flightwatch import __version__
from flightwatch.ui.main_window import MainWindow

APP_NAME = "FlightWatch"


def create_app(argv: Sequence[str]) -> QApplication:
    """Return the running QApplication, creating it if needed."""
    existing = QApplication.instance()
    if isinstance(existing, QApplication):
        return existing
    app = QApplication(list(argv))
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setApplicationVersion(__version__)
    return app


def run(argv: Sequence[str]) -> int:
    """Create the app, show the main window and run the Qt event loop."""
    app = create_app(argv)
    window = MainWindow()
    window.show()
    return app.exec()
