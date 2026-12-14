"""The screens: theme, dashboard, watch detail, alerts, settings, watch dialog, wizard."""

from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from flightwatch import config, db
from flightwatch.config import Settings
from flightwatch.serpapi_client import AccountInfo, ErrorKind, SerpApiError, TripType
from flightwatch.ui import icons, settings_view, theme, wizard
from flightwatch.ui.alerts_view import AlertsPage
from flightwatch.ui.dashboard import DashboardPage, change_text
from flightwatch.ui.main_window import MainWindow
from flightwatch.ui.settings_view import SettingsPage
from flightwatch.ui.watch_detail import ALL_PAIRS, WatchDetailPage
from flightwatch.ui.watch_dialog import WatchDialog
from flightwatch.ui.widgets import PageStack, Sparkline, Toggle
from flightwatch.ui.wizard import FirstRunWizard
from ui_helpers import seed_watch

# --- theme ------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["dark", "light"])
def test_stylesheet_fills_every_token(name: str) -> None:
    qss = theme.stylesheet(theme.palette_for(name))
    assert "@" not in qss
    assert theme.palette_for(name).accent in qss


def test_apply_switches_the_palette(qapp: QApplication) -> None:
    assert theme.apply(qapp, "light").name == "light"
    assert theme.current() is theme.LIGHT
    assert theme.apply(qapp, "nonsense").name == "dark"


def test_icons_render(qapp: QApplication) -> None:
    for name in ("dashboard", "bell", "settings", "plane", "check", "eye"):
        assert not icons.pixmap(name, "#14b8a6", 18).isNull()
    assert Path(icons.icon_file("check", "#ffffff")).read_text(encoding="utf-8").startswith("<svg")


def test_sparkline_and_toggle_paint(qtbot: QtBot) -> None:
    spark = Sparkline()
    qtbot.addWidget(spark)
    spark.resize(200, 44)
    for values in ([], [5], [5, 5], [3, 9, 4]):
        spark.set_values(values)
        assert not spark.grab().isNull()
    toggle = Toggle()
    qtbot.addWidget(toggle)
    toggle.setChecked(True)
    assert toggle.isChecked()
    assert not toggle.grab().isNull()


def test_page_stack_animation_cleans_up(qtbot: QtBot) -> None:
    from PySide6.QtWidgets import QLabel

    stack = PageStack()
    qtbot.addWidget(stack)
    a, b = QLabel("a"), QLabel("b")
    stack.addWidget(a)
    stack.addWidget(b)
    stack.show()
    qtbot.waitExposed(stack)
    stack.show_page(b)
    assert stack.currentWidget() is b
    qtbot.waitUntil(lambda: b.graphicsEffect() is None, timeout=2000)


# --- dashboard ---------------------------------------------------------------------------


def test_dashboard_cards_show_price_change_and_sparkline(qtbot: QtBot, ui_store: Any) -> None:
    seed_watch(ui_store, prices=(900, 880, 850))
    seed_watch(ui_store, prices=(), name="Empty", destinations=["LIS"])
    page = DashboardPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    cards = page.cards()
    assert len(cards) == 2
    first = cards[0]
    assert first.price.text() == "CHF 850"
    assert first.change.text() == "−CHF 30"
    assert first.badge.text() == "Low price"
    assert first.sparkline.values() == [900, 880, 850]
    assert "2 searches" not in first.check_button.toolTip()
    assert "1 search" in first.check_button.toolTip()
    assert cards[1].price.text() == "No price yet"
    assert page.empty.isHidden()
    assert "2 watches" in page.subtitle.text()


def test_dashboard_budget_bar_and_empty_state(qtbot: QtBot, ui_store: Any) -> None:
    for _ in range(3):
        db.record_search(ui_store.conn, datetime.now(UTC))
    page = DashboardPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    assert page.budget.used.text() == "3 of 240"
    assert page.budget.caption.text() == "237 left"
    assert not page.empty.isHidden()
    assert page.grid.isHidden()


def test_dashboard_pause_button_pauses_the_runner(qtbot: QtBot, ui_store: Any) -> None:
    page = DashboardPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    page.budget.pause_button.click()
    assert ui_store.runner.paused
    page.refresh()
    assert page.budget.pause_button.text() == "Resume checks"


def test_dashboard_shows_runner_errors(qtbot: QtBot, ui_store: Any) -> None:
    page = DashboardPage(ui_store)
    qtbot.addWidget(page)
    ui_store.runner._set_status("Add your SerpApi key in Settings to start checking.")
    page.refresh()
    assert not page.banner.isHidden()
    assert page.banner.action.text() == "Open settings"
    with qtbot.waitSignal(page.openSettings):
        page.banner.action.click()


def test_change_text() -> None:
    from flightwatch.summary import WatchSummary

    watch = db.Watch(name="x", origins=["A"], destinations=["B"])
    assert change_text(WatchSummary(watch=watch))[0] == ""
    assert change_text(WatchSummary(watch=watch, price=5))[0] == "First price"
    assert change_text(WatchSummary(watch=watch, price=5, change=0))[0] == "No change"
    assert change_text(WatchSummary(watch=watch, price=5, change=7))[1] == "bad"


# --- watch detail ------------------------------------------------------------------------


def test_detail_shows_chart_table_and_exports(qtbot: QtBot, ui_store: Any, tmp_path: Path) -> None:
    watch = seed_watch(
        ui_store,
        prices=(900, 950, 850),
        pairs=2,
        rules=config.AlertRules(target_enabled=True, target_price=860),
    )
    page = WatchDetailPage(ui_store)
    qtbot.addWidget(page)
    assert page.show_watch(watch.id)
    assert page.title.text() == watch.route
    assert page.chart.has_points()
    assert page.pair_combo.count() == 3  # all + 2 pairs
    assert page.pair_combo.currentData() == watch.date_pairs[0].id
    assert page.best.value.text() == "CHF 850"
    assert page.low.value.text() == "CHF 850"
    assert page.typical.value.text() == "800–1'000"
    assert page.model.rowCount() == 3
    assert "Target" not in page.legend.text() or "target" in page.legend.text()
    assert page.check_button.text() == "Check now (2 searches)"

    page.table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
    first = page.proxy.index(0, 2).data()
    assert first == "CHF 850"

    out = tmp_path / "checks.csv"
    assert page.export_csv(out) == 3
    text = out.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0].startswith("checked_at,outbound,return,price")

    page.pair_combo.setCurrentIndex(page.pair_combo.findData(watch.date_pairs[1].id))
    assert page.model.rowCount() == 0
    assert not page.chart.has_points()
    page.pair_combo.setCurrentIndex(page.pair_combo.findData(ALL_PAIRS))
    assert page.model.rowCount() == 3


def test_detail_toggle_disables_the_watch(qtbot: QtBot, ui_store: Any) -> None:
    watch = seed_watch(ui_store)
    page = WatchDetailPage(ui_store)
    qtbot.addWidget(page)
    page.show_watch(watch.id)
    page.enabled_toggle.click()
    assert ui_store.watch(watch.id).enabled is False
    page.refresh()
    assert page.enabled_label.text() == "Paused"
    assert page.check_button.isEnabled() is False


def test_detail_goes_back_when_the_watch_is_deleted(qtbot: QtBot, ui_store: Any) -> None:
    watch = seed_watch(ui_store)
    page = WatchDetailPage(ui_store)
    qtbot.addWidget(page)
    page.show_watch(watch.id)
    ui_store.delete_watch(watch.id)
    with qtbot.waitSignal(page.back):
        page.refresh()
    assert page.show_watch(watch.id) is False


def test_chart_hover_shows_the_nearest_check(qtbot: QtBot, ui_store: Any) -> None:
    watch = seed_watch(ui_store, prices=(900, 880))
    page = WatchDetailPage(ui_store)
    qtbot.addWidget(page)
    page.resize(1000, 900)
    page.show()
    page.show_watch(watch.id)
    qtbot.waitExposed(page)
    chart = page.chart
    item = chart.getPlotItem()
    x, y, _ = chart._points[-1]
    chart._on_mouse(item.vb.mapViewToScene(QPointF(x, y)))
    assert chart._tip.isVisible()
    assert "CHF 880" in chart._tip.textItem.toHtml()


@pytest.mark.parametrize("width", [1000, 620])
def test_chart_tooltip_stays_inside_the_plot(qtbot: QtBot, ui_store: Any, width: int) -> None:
    """High, low, first and last points: the box is never clipped by the plot's edge."""
    watch = seed_watch(ui_store, prices=(900, 1400, 880, 1600, 1600))
    page = WatchDetailPage(ui_store)
    qtbot.addWidget(page)
    page.resize(width, 900)
    page.show()
    page.show_watch(watch.id)
    qtbot.waitExposed(page)
    chart = page.chart
    vb = chart.getPlotItem().vb
    qtbot.wait(50)  # the axis sizes settle after the first paint
    assert len(chart._points) == 5
    for x, y, _ in chart._points:
        chart._on_mouse(vb.mapViewToScene(QPointF(x, y)))
        qtbot.wait(50)  # pyqtgraph rescales the box when it repaints
        tip = chart._tip.textItem
        box = tip.mapRectToScene(tip.boundingRect())
        assert vb.sceneBoundingRect().contains(box), (x, y, box, vb.sceneBoundingRect())


# --- alerts --------------------------------------------------------------------------------


def _alert(store: Any, rule: str, title: str, watch_id: int | None, key: str) -> None:
    db.insert_alert(
        store.conn,
        db.Alert(
            rule=rule,
            title=title,
            message="details",
            dedup_key=key,
            created_at=datetime.now(UTC),
            watch_id=watch_id,
            status="delivered",
        ),
    )


def test_alerts_page_filters(qtbot: QtBot, ui_store: Any) -> None:
    w1 = seed_watch(ui_store)
    w2 = seed_watch(ui_store, destinations=["LIS"])
    _alert(ui_store, "target", "Target reached", w1.id, "a")
    _alert(ui_store, "drop", "Price drop Lisbon", w2.id, "b")
    _alert(ui_store, "quota_low", "Budget low", None, "c")
    page = AlertsPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    assert page.proxy.rowCount() == 3
    assert page.subtitle.text() == "3 alerts"
    page.kind.set_value("error")
    page.kind.changed.emit("error")
    assert page.proxy.rowCount() == 1
    page.kind.changed.emit("price")
    assert page.proxy.rowCount() == 2
    page.watch_combo.setCurrentIndex(page.watch_combo.findData(w2.id))
    assert page.proxy.rowCount() == 1
    page.kind.changed.emit("all")
    page.watch_combo.setCurrentIndex(0)
    page.search.setText("lisbon")
    assert page.proxy.rowCount() == 1
    page.search.setText("nothing like this")
    assert page.proxy.rowCount() == 0
    assert not page.no_match.isHidden()


def test_alerts_empty_state(qtbot: QtBot, ui_store: Any) -> None:
    page = AlertsPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    assert not page.empty.isHidden()
    assert page.table.isHidden()


# --- watch dialog --------------------------------------------------------------------------


def test_dialog_creates_a_watch(qtbot: QtBot, ui_store: Any) -> None:
    dialog = WatchDialog(ui_store, today=date(2027, 1, 10))
    qtbot.addWidget(dialog)
    assert not dialog.next_button.isEnabled()
    dialog.origins.input.setText("zurich")
    dialog.origins._on_return()
    assert dialog.origins.codes == ["ZRH"]
    dialog.destinations.add("UIO")
    dialog.destinations.add("gye")
    assert dialog.destinations.codes == ["UIO", "GYE"]
    assert dialog.next_button.isEnabled()
    dialog.go(1)
    assert dialog.stack.currentIndex() == 1
    assert not dialog.next_button.isEnabled()  # no dates yet
    dialog.gen_weekday.setCurrentIndex(5)
    dialog.gen_from.setDate(dialog.gen_from.date().fromString("2027-07-01", "yyyy-MM-dd"))
    dialog.gen_to.setDate(dialog.gen_to.date().fromString("2027-07-31", "yyyy-MM-dd"))
    dialog.gen_stay.setValue(4)
    dialog.gen_unit.setCurrentText("weeks")
    dialog._generate()
    assert len(dialog.pairs) == 5
    assert dialog.pairs[0].return_date == date(2027, 7, 31)
    assert "5 active date pairs" in dialog.estimate.text()
    dialog._generate()  # the same dates again are not added twice
    assert len(dialog.pairs) == 5
    dialog.go(3)
    dialog.target_toggle.setChecked(True)
    dialog.target_price.setValue(999)
    dialog.name_edit.setText("")
    dialog.save_button.click()
    saved = ui_store.watches()
    assert len(saved) == 1
    watch = saved[0]
    assert watch.name == "ZRH → UIO/GYE"
    assert watch.destinations == ["UIO", "GYE"]
    assert watch.rules.target_enabled and watch.rules.target_price == 999
    assert len(watch.date_pairs) == 5
    assert watch.currency == "CHF"


def test_dialog_validation(qtbot: QtBot, ui_store: Any) -> None:
    dialog = WatchDialog(ui_store, today=date(2027, 1, 10))
    qtbot.addWidget(dialog)
    dialog.origins.add("ZRH")
    dialog.destinations.add("ZRH")
    assert "both" in dialog.route_error_text()
    assert not dialog.can_save()
    dialog.destinations.remove("ZRH")
    dialog.destinations.add("LIS")
    assert dialog.can_save() is False  # no dates yet
    dialog.go(1)
    today = dialog.out_edit.minimumDate()
    dialog.out_edit.setDate(today.addDays(10))
    dialog.ret_edit.setDate(today.addDays(5))
    dialog._add_pair()
    assert dialog.pairs == []
    assert "before" in dialog.dates_error.text()
    dialog.ret_edit.setDate(today.addDays(17))
    dialog._add_pair()
    assert len(dialog.pairs) == 1
    assert dialog.can_save()
    assert dialog.origins.add("not a code") is False


def test_dialog_edit_keeps_pair_ids_and_switches_to_one_way(qtbot: QtBot, ui_store: Any) -> None:
    watch = seed_watch(ui_store, pairs=2)
    ids = [p.id for p in watch.date_pairs]
    dialog = WatchDialog(ui_store, ui_store.watch(watch.id))
    qtbot.addWidget(dialog)
    assert dialog.save_button.isVisible() or dialog.save_button.isEnabled()
    edited = dialog.result_watch()
    assert [p.id for p in edited.date_pairs] == ids
    assert edited.id == watch.id
    dialog.trip.set_value(TripType.ONE_WAY)
    dialog._on_trip_changed()
    assert "dropped" in dialog.dates_error_text()
    assert dialog.can_save()
    one_way = dialog.result_watch()
    assert one_way.trip_type == TripType.ONE_WAY
    assert all(p.return_date is None and p.id is None for p in one_way.date_pairs)


def test_airport_suggestions(qtbot: QtBot, ui_store: Any) -> None:
    dialog = WatchDialog(ui_store)
    qtbot.addWidget(dialog)
    dialog.destinations._on_edited("quito")
    assert dialog.destinations.suggestions()[0].startswith("UIO")
    dialog.destinations._on_activated(dialog.destinations.suggestions()[0])
    assert dialog.destinations.codes == ["UIO"]
    dialog.destinations.input.setText("")
    dialog.destinations._remove_last()
    assert dialog.destinations.codes == []


# --- settings ------------------------------------------------------------------------------


def test_settings_save_emits_new_settings_and_stores_the_key(
    qtbot: QtBot, ui_store: Any, memory_keyring: Any
) -> None:
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    assert not page.save_button.isEnabled()
    page.budget_spin.setValue(200)
    page.key_edit.setText("secret-key")
    assert page.save_button.isEnabled()
    with qtbot.waitSignal(ui_store.settingsChanged) as blocker:
        page.save_button.click()
    new: Settings = blocker.args[0]
    assert new.monthly_budget == 200
    assert config.get_api_key() == "secret-key"
    assert "secret-key" not in str(new.to_dict())


def test_settings_reject_a_bad_topic(qtbot: QtBot, ui_store: Any) -> None:
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    page.ntfy_topic.setText("bad topic!")
    assert not page.save_button.isEnabled()
    assert "letters" in page.dirty_label.text()
    assert page.save() is False


def test_settings_budget_note(qtbot: QtBot, ui_store: Any) -> None:
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    page.budget_spin.setValue(300)
    assert "More than your plan" in page.budget_note.text()


def test_settings_test_key_runs_in_the_background(
    qtbot: QtBot, ui_store: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings_view, "test_key", lambda key: AccountInfo("Free Plan", 250, 240))
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    page.key_edit.setText("k")
    page.test_key_button.click()
    qtbot.waitUntil(lambda: "Key works" in page.key_result.text(), timeout=3000)
    assert "240 searches left" in page.key_result.text()

    def refuse(key: str) -> AccountInfo:
        raise SerpApiError(ErrorKind.INVALID_KEY, "SerpApi rejected the API key.")

    monkeypatch.setattr(settings_view, "test_key", refuse)
    page.test_key_button.click()
    qtbot.waitUntil(lambda: "rejected" in page.key_result.text(), timeout=3000)


def test_settings_theme_switch_emits_at_once(qtbot: QtBot, ui_store: Any) -> None:
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    with qtbot.waitSignal(ui_store.themeChanged) as blocker:
        page.theme_switch.buttons()[1].click()
    assert blocker.args == ["light"]


# --- wizard ---------------------------------------------------------------------------------


def test_wizard_finishes_with_topic_and_key(
    qtbot: QtBot, ui_store: Any, memory_keyring: Any
) -> None:
    ui_store.settings.first_run_done = False
    wiz = FirstRunWizard(ui_store)
    qtbot.addWidget(wiz)
    wiz.next_button.click()  # welcome -> key
    assert wiz.stack.currentIndex() == 1
    assert not wiz.next_button.isEnabled()
    wiz.key_edit.setText("my-key")
    wiz.next_button.click()  # key -> ntfy
    assert config.get_api_key() == "my-key"
    assert wiz.topic_edit.text().startswith("flightwatch-")
    wiz.topic_edit.setText("flightwatch-test123")
    wiz.next_button.click()  # ntfy -> done
    with qtbot.waitSignal(ui_store.settingsChanged) as blocker:
        wiz.create_button.click()
    new: Settings = blocker.args[0]
    assert new.first_run_done and new.ntfy_topic == "flightwatch-test123"
    assert wiz.create_watch


def test_wizard_skip_and_close_never_nag_again(qtbot: QtBot, ui_store: Any) -> None:
    wiz = FirstRunWizard(ui_store)
    qtbot.addWidget(wiz)
    wiz.go(2)
    wiz.skip_button.click()
    assert wiz.stack.currentIndex() == 3
    with qtbot.waitSignal(ui_store.settingsChanged) as blocker:
        wiz.reject()
    assert blocker.args[0].first_run_done


def test_wizard_back_from_an_empty_key_page_can_go_on(qtbot: QtBot, ui_store: Any) -> None:
    wiz = FirstRunWizard(ui_store)
    qtbot.addWidget(wiz)
    wiz.next_button.click()  # welcome -> key, Continue disabled without a key
    assert not wiz.next_button.isEnabled()
    wiz.back_button.click()
    assert wiz.stack.currentIndex() == 0
    assert wiz.next_button.isEnabled()  # "Get started" works again


def test_suggested_topic_is_valid() -> None:
    from flightwatch import alerts

    topic = wizard.suggest_topic()
    assert alerts.valid_topic(topic)
    assert topic != wizard.suggest_topic()


# --- main window ------------------------------------------------------------------------------


def test_window_navigation_and_watch_pages(qtbot: QtBot, ui_store: Any) -> None:
    watch = seed_watch(ui_store)
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.pages.animate = False
    window.show()
    assert window.current_page() is window.dashboard
    window.navigate("alerts")
    assert window.current_page() is window.alerts
    assert window.sidebar.nav["alerts"].isChecked()
    window.show_watch(watch.id)
    assert window.current_page() is window.detail
    assert window.sidebar._watch_buttons[watch.id].isChecked()
    window.show_watch(12345)  # unknown: back to the dashboard
    assert window.current_page() is window.dashboard
    window.navigate("settings")
    assert window.current_page() is window.settings_page


def test_window_opens_the_dialog_and_shows_the_saved_watch(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.pages.animate = False
    window.show()
    window.add_watch()
    dialog = window.dialog
    assert dialog is not None and dialog.isVisible()
    dialog.origins.add("ZRH")
    dialog.destinations.add("LIS")
    dialog.go(1)
    dialog._add_pair()
    dialog.go(3)
    dialog.save_button.click()
    qtbot.waitUntil(lambda: window.current_page() is window.detail)
    assert window.detail.watch is not None
    assert window.detail.watch.destinations == ["LIS"]


def test_window_wizard_opens_the_dialog_at_the_end(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.show()
    window.show_wizard()
    wiz = window.wizard
    assert wiz is not None
    wiz.go(3)
    wiz.create_button.click()
    qtbot.waitUntil(lambda: window.dialog is not None)
    window.dialog.reject()  # type: ignore[union-attr]


def test_window_theme_refresh(qtbot: QtBot, ui_store: Any, qapp: QApplication) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    theme.apply(qapp, "light")
    window.apply_theme()
    assert window.settings_page.theme_switch.value() == "light"
    assert "dark theme" in window.sidebar.theme_button.toolTip()


def test_window_status_line(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window._update_status()
    assert window.sidebar.status.text() == "Nothing scheduled"
    ui_store.runner.set_paused(True)
    window._update_status()
    assert window.sidebar.status.text() == "Checks paused"


def test_no_refresh_after_close(qtbot: QtBot, ui_store: Any) -> None:
    window = MainWindow(ui_store)
    qtbot.addWidget(window)
    window.shutdown()
    ui_store.close()
    window.refresh()  # must not touch the closed database
    ui_store.closed = False  # let the fixture close it again harmlessly
    ui_store.conn = db.connect(":memory:")


def test_chart_day_ticks_name_the_month(qapp: QApplication) -> None:
    from flightwatch.ui.watch_detail import DAY, DayAxis

    axis = DayAxis(orientation="bottom")
    noon = datetime(2026, 12, 6, 12, 0).timestamp()
    assert axis.tickStrings([noon], 1.0, DAY) == ["6 Dec"]
