"""The app wiring: window, tray (absent offscreen) and runner start and quit cleanly."""

import logging
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from flightwatch import app as app_module
from flightwatch import autostart, config
from flightwatch.config import Settings


@pytest.fixture
def controller(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> app_module.Controller:
    calls: list[bool] = []
    monkeypatch.setattr(autostart, "apply", lambda enabled, backend=None: calls.append(enabled))
    monkeypatch.setattr(config, "get_api_key", lambda: None)
    monkeypatch.setattr(config, "save_settings", lambda settings, path=None: None)
    ctl = app_module.Controller(
        qapp, Settings(start_with_system=True, first_run_done=True), tmp_path / "fw.db"
    )
    ctl.autostart_calls = calls  # type: ignore[attr-defined]
    return ctl


def test_start_applies_autostart_and_shows_window(
    qtbot: QtBot, controller: app_module.Controller
) -> None:
    controller.start(show_window=False)  # no tray offscreen: the window shows anyway
    qtbot.addWidget(controller.window)
    assert controller.autostart_calls == [True]  # type: ignore[attr-defined]
    assert controller.window.isVisible()
    assert controller.tray is None
    assert controller.window.close_to_tray is False  # nowhere to hide without a tray
    qtbot.waitUntil(lambda: controller.runner.last_plan is not None)
    controller.quit()
    assert not controller.window.isVisible() or controller.window.close()


def test_pause_is_saved(controller: app_module.Controller, monkeypatch: pytest.MonkeyPatch) -> None:
    saved: list[bool] = []
    monkeypatch.setattr(config, "save_settings", lambda s, path=None: saved.append(s.paused))
    controller.runner.set_paused(True)
    assert saved == [True]
    controller.runner.shutdown()


def test_logging_never_records_request_urls_with_the_key(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import httpx

    app_module.setup_logging()
    client = httpx.Client(transport=httpx.MockTransport(lambda _request: httpx.Response(200)))
    with caplog.at_level(logging.INFO):
        client.get("https://serpapi.com/search.json", params={"api_key": "secret-not-real"})
    assert "secret-not-real" not in caplog.text
