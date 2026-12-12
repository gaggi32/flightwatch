"""The main window opens, closes to the tray and can be brought back."""

from typing import Any

from pytestqt.qtbot import QtBot

from flightwatch.ui.main_window import WINDOW_TITLE, MainWindow


def test_main_window_shows(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    assert window.isVisible()
    assert window.windowTitle() == WINDOW_TITLE


def test_close_hides_to_tray_when_enabled(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.close_to_tray = True
    window.show()
    quits: list[bool] = []
    window.quitRequested.connect(lambda: quits.append(True))
    with qtbot.waitSignal(window.hiddenToTray):
        window.close()
    assert not window.isVisible()
    assert quits == []
    window.show_watch(7)
    assert window.isVisible()
    assert window.requested_watch_id == 7


def test_close_quits_when_tray_is_off(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.show()
    with qtbot.waitSignal(window.quitRequested):
        window.close()
    assert not window.isVisible()


def test_allow_quit_really_closes(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.close_to_tray = True
    window.show()
    window.allow_quit()
    window.close()
    assert not window.isVisible()
