"""Main application window.

Still a placeholder for the screens from SPEC 7 (session 4). It already knows
how to close to the tray and how to be brought back to a given watch.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QLabel, QMainWindow, QWidget

WINDOW_TITLE = "FlightWatch"


class MainWindow(QMainWindow):
    """Top-level window of the app."""

    hiddenToTray = Signal()
    quitRequested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(1024, 680)
        label = QLabel("FlightWatch")
        label.setObjectName("placeholderLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(label)
        self.close_to_tray = False  # set by the app: tray available and setting on
        self.requested_watch_id: int | None = None
        self._quitting = False

    def allow_quit(self) -> None:
        """The next close really closes (Quit from the tray menu)."""
        self._quitting = True

    def bring_to_front(self) -> None:
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_watch(self, watch_id: int | None) -> None:
        """Open the window at a watch (toast click). The watch screen comes in session 4."""
        self.requested_watch_id = watch_id
        self.bring_to_front()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.close_to_tray and not self._quitting:
            event.ignore()
            self.hide()
            self.hiddenToTray.emit()
            return
        event.accept()
        if not self._quitting:
            self.quitRequested.emit()
