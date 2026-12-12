"""The minimal main window opens."""

from pytestqt.qtbot import QtBot

from flightwatch.ui.main_window import WINDOW_TITLE, MainWindow


def test_main_window_shows(qtbot: QtBot) -> None:
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    assert window.isVisible()
    assert window.windowTitle() == WINDOW_TITLE
