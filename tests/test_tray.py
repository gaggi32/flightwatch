"""Tray icon: tooltip, menu, check cost and toast clicks (offscreen, nothing shown)."""

from pytestqt.qtbot import QtBot

from flightwatch.db import CurrentPrice
from flightwatch.ui.tray import TOOLTIP_MAX, TrayIcon, app_icon, tooltip_text


def prices(n: int) -> list[CurrentPrice]:
    return [CurrentPrice(i, f"ZRH → AAA{i}", "CHF", 1000 + i) for i in range(n)]


def test_tooltip_lists_lowest_prices_and_fits() -> None:
    assert tooltip_text([]) == "FlightWatch\nNo prices yet"
    text = tooltip_text(prices(1))
    assert text == "FlightWatch\nZRH → AAA0: CHF 1'000"
    long = tooltip_text(prices(20))
    assert len(long) <= TOOLTIP_MAX
    assert long.count("\n") >= 3
    assert tooltip_text(prices(1), paused=True).startswith("FlightWatch (paused)")


def test_app_icon_loads_from_resources() -> None:
    icon = app_icon()
    assert not icon.isNull()
    sizes = {size.width() for size in icon.availableSizes()}
    assert {16, 32, 256, 512} <= sizes  # crisp small sizes from the ICO, 512 from the PNG


def test_menu_actions_emit_signals(qtbot: QtBot) -> None:
    tray = TrayIcon()
    with qtbot.waitSignal(tray.checkAllRequested):
        tray.check_action.trigger()
    with qtbot.waitSignal(tray.pauseToggled) as blocker:
        tray.pause_action.trigger()
    assert blocker.args == [True]
    with qtbot.waitSignal(tray.quitRequested):
        tray.quit_action.trigger()
    with qtbot.waitSignal(tray.openRequested):
        tray.open_action.trigger()


def test_check_cost_is_shown_before_running() -> None:
    tray = TrayIcon()
    tray.set_check_cost(3)
    assert tray.check_action.text() == "Check all now (3 searches)"
    assert tray.check_action.isEnabled()
    tray.set_check_cost(1)
    assert tray.check_action.text() == "Check all now (1 search)"
    tray.set_check_cost(0)
    assert not tray.check_action.isEnabled()
    tray.set_check_cost(3, busy=True)
    assert tray.check_action.text() == "Checking…"
    assert not tray.check_action.isEnabled()


def test_set_paused_does_not_echo_the_signal(qtbot: QtBot) -> None:
    tray = TrayIcon()
    toggles: list[bool] = []
    tray.pauseToggled.connect(toggles.append)
    tray.set_paused(True)
    assert tray.pause_action.isChecked()
    assert toggles == []
    assert tray.toolTip().startswith("FlightWatch (paused)")


def test_toast_click_opens_its_watch(qtbot: QtBot) -> None:
    tray = TrayIcon()
    tray.show_alert("ZRH → UIO: CHF 900", "Down CHF 100", watch_id=4)
    with qtbot.waitSignal(tray.openWatchRequested) as blocker:
        tray.messageClicked.emit()
    assert blocker.args == [4]
