"""Main application window.

Session 1 placeholder: a titled window with a single label. The sidebar and
screens from SPEC 7 come in session 4.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QMainWindow, QWidget

WINDOW_TITLE = "FlightWatch"


class MainWindow(QMainWindow):
    """Top-level window of the app."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(1024, 680)
        label = QLabel("FlightWatch")
        label.setObjectName("placeholderLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCentralWidget(label)
