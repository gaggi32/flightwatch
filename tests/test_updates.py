"""The update notice: GitHub's answer, when to check, and what the screens show."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from flightwatch import app as app_module
from flightwatch import autostart, config, updates
from flightwatch.config import Settings
from flightwatch.ui import updater as updater_module
from flightwatch.ui.dashboard import DashboardPage
from flightwatch.ui.settings_view import SettingsPage
from flightwatch.ui.updater import Updater
from flightwatch.updates import Release, UpdateError

PAGE = "https://github.com/michi-121/flightwatch/releases/tag/v1.2.0"
NEW = Release("1.2.0", PAGE)


def answer(**changes: Any) -> dict[str, Any]:
    names = [f"FlightWatch-v1.2.0{end}" for end in updates.INSTALLERS.values()]
    assets = [{"name": name, "state": "uploaded"} for name in names]
    return {"tag_name": "v1.2.0", "html_url": PAGE, "assets": assets, **changes}


def fetch(response: httpx.Response, platform: str = "win32") -> Release | None:
    return updates.fetch_latest(
        platform=platform, transport=httpx.MockTransport(lambda _request: response)
    )


# --- GitHub's answer ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "running", "newer"),
    [
        ("1.2.0", "1.1.0", True),
        ("1.10.0", "1.9.0", True),
        ("1.1.0", "1.1.0", False),
        ("1.0.3", "1.1.0", False),
        ("1.2.0", "1.2.0-beta.1", True),
        ("1.2.0-beta.1", "1.2.0", False),
        ("nonsense", "1.1.0", False),
    ],
)
def test_is_newer(version: str, running: str, newer: bool) -> None:
    assert updates.is_newer(version, running) is newer


def test_only_release_builds_can_compare() -> None:
    assert updates.is_release_build("1.1.0")
    assert updates.is_release_build("1.2.0-beta.1")
    assert not updates.is_release_build("0.0.0.dev0")
    assert not updates.is_release_build("0.0.0-test")


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_fetch_finds_the_release_for_every_system(platform: str) -> None:
    assert fetch(httpx.Response(200, json=answer()), platform) == NEW


def test_a_release_without_this_systems_installer_is_not_ready() -> None:
    mac_only = [{"name": "FlightWatch-v1.2.0-macos.dmg", "state": "uploaded"}]
    uploading = [{"name": "FlightWatch-v1.2.0-windows-setup.exe", "state": "starter"}]
    checksum = [{"name": "FlightWatch-v1.2.0-windows-setup.exe.sha256", "state": "uploaded"}]
    for assets in ([], mac_only, uploading, checksum):
        assert fetch(httpx.Response(200, json=answer(assets=assets))) is None


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(403),
        httpx.Response(404),
        httpx.Response(500),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"tag_name": "v1.2.0"}),
        httpx.Response(200, json=answer(tag_name="latest")),
        httpx.Response(200, json=answer(html_url="https://example.com/FlightWatch")),
    ],
)
def test_bad_answers_are_update_errors(response: httpx.Response) -> None:
    with pytest.raises(UpdateError):
        fetch(response)


def test_no_network_is_an_update_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(UpdateError, match="internet"):
        updates.fetch_latest(transport=httpx.MockTransport(down))


def test_follows_a_renamed_repository_and_says_nothing_about_the_user() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if len(seen) == 1:
            return httpx.Response(
                301, headers={"Location": "https://api.github.com/repositories/1"}
            )
        return httpx.Response(200, json=answer())

    found = updates.fetch_latest(platform="win32", transport=httpx.MockTransport(handler))
    assert found == NEW
    assert str(seen[0].url) == updates.LATEST_URL  # no query
    assert seen[0].headers["User-Agent"] == "FlightWatch"
    assert not seen[0].content


def test_names_match_the_installers_and_the_repository() -> None:
    root = Path(__file__).resolve().parents[1]
    package = (root / "scripts" / "package.py").read_text(encoding="utf-8")
    workflow = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for end in updates.INSTALLERS.values():
        assert end in package or end in workflow
    assert f"github.com/{updates.REPO}" in (root / "installer" / "windows.iss").read_text("utf-8")


# --- when to check ------------------------------------------------------------------


class Source:
    """Stands in for GitHub."""

    def __init__(self) -> None:
        self.calls = 0
        self.result: Release | Exception | None = NEW

    def __call__(self) -> Release | None:
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def with_updater(store: Any, source: Source, running: str = "1.1.0") -> Updater:
    store.updates = Updater(store, running=running, fetch=source)
    return store.updates


def run_check(qtbot: QtBot, up: Updater) -> None:
    up.check()
    qtbot.waitUntil(lambda: not up.busy)


def test_checks_once_a_day_and_retries_after_a_failure(qtbot: QtBot, ui_store: Any) -> None:
    now = datetime(2026, 12, 14, 12, tzinfo=UTC)
    ui_store.clock = lambda: now
    source = Source()
    source.result = UpdateError("offline")
    up = with_updater(ui_store, source)

    up.tick()
    qtbot.waitUntil(lambda: not up.busy)
    assert (source.calls, up.error, up.release) == (1, "offline", None)

    source.result = NEW
    now += timedelta(hours=1)
    up.tick()
    qtbot.waitUntil(lambda: not up.busy)
    assert (source.calls, up.error, up.release) == (2, "", NEW)

    now += timedelta(hours=5)
    up.tick()
    assert source.calls == 2
    now += timedelta(hours=19)
    up.tick()
    qtbot.waitUntil(lambda: not up.busy)
    assert source.calls == 3


def test_no_request_when_switched_off_or_run_from_source(qtbot: QtBot, ui_store: Any) -> None:
    source = Source()
    ui_store.settings.check_updates = False
    with_updater(ui_store, source).tick()
    ui_store.settings.check_updates = True
    from_source = with_updater(ui_store, source, running="0.0.0.dev0")
    from_source.tick()
    from_source.check()
    assert not from_source.busy
    assert source.calls == 0


@pytest.mark.parametrize("latest", [None, Release("1.1.0", PAGE), Release("1.0.3", PAGE)])
def test_nothing_newer(qtbot: QtBot, ui_store: Any, latest: Release | None) -> None:
    source = Source()
    source.result = latest
    up = with_updater(ui_store, source)
    run_check(qtbot, up)
    assert up.release is None
    assert up.notice() is None


# --- what the user sees -------------------------------------------------------------


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    urls: list[str] = []
    monkeypatch.setattr(
        updater_module.QDesktopServices, "openUrl", lambda url: urls.append(url.toString())
    )
    return urls


def test_dashboard_notice_opens_the_page_and_can_be_skipped(
    qtbot: QtBot, ui_store: Any, opened: list[str]
) -> None:
    source = Source()
    up = with_updater(ui_store, source)
    page = DashboardPage(ui_store)
    qtbot.addWidget(page)
    page.refresh()
    assert not page.update_fold.is_open()
    run_check(qtbot, up)
    assert page.update_fold.is_open()
    assert "1.2.0" in page.update_banner.text.text()
    page.update_banner.action.click()
    assert opened == [PAGE]

    page.update_banner.dismiss.click()
    assert not page.update_fold.is_open()
    assert ui_store.settings.update_skipped == "1.2.0"
    run_check(qtbot, up)
    assert not page.update_fold.is_open()
    source.result = Release("1.3.0", PAGE)
    run_check(qtbot, up)
    assert page.update_fold.is_open()


def test_settings_check_now_works_with_the_notice_off(
    qtbot: QtBot, ui_store: Any, opened: list[str]
) -> None:
    source = Source()
    source.result = None
    ui_store.settings.check_updates = False
    up = with_updater(ui_store, source)
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    assert not page.updates_toggle.isChecked()
    page.update_button.click()
    qtbot.waitUntil(lambda: not up.busy)
    assert page.update_result.text() == "This is the newest version."

    source.result = UpdateError("offline")
    page.update_button.click()
    qtbot.waitUntil(lambda: not up.busy)
    assert page.update_result.text() == "offline"

    source.result = NEW
    page.update_button.click()
    qtbot.waitUntil(lambda: not up.busy)
    assert page.update_button.text() == "Download 1.2.0"
    page.update_button.click()
    assert opened == [PAGE]
    assert up.notice() is None  # still off: the dashboard stays quiet


def test_settings_toggle_is_saved(qtbot: QtBot, ui_store: Any) -> None:
    page = SettingsPage(ui_store)
    qtbot.addWidget(page)
    assert not page.update_button.isEnabled()  # tests run from source
    page.updates_toggle.setChecked(False)
    with qtbot.waitSignal(ui_store.settingsChanged) as blocker:
        page.save()
    assert blocker.args[0].check_updates is False


class FakeTray:
    def __init__(self) -> None:
        self.toasts: list[str] = []

    def show_alert(self, title: str, message: str, watch_id: int | None = None) -> None:
        self.toasts.append(title)


def test_one_toast_per_version_and_none_in_quiet_hours(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_keyring: Any
) -> None:
    monkeypatch.setattr(autostart, "apply", lambda enabled, backend=None: None)
    monkeypatch.setattr(config, "save_settings", lambda settings, path=None: None)
    settings = Settings(first_run_done=True, quiet_hours_enabled=True)  # 22:00 to 07:00
    ctl = app_module.Controller(qapp, settings, tmp_path / "fw.db")
    tray = FakeTray()
    ctl.tray = tray  # type: ignore[assignment]
    now = datetime(2026, 12, 14, 23, 0, tzinfo=UTC)
    ctl.store.clock = lambda: now
    ctl.store.updates.release = NEW
    ctl.announce_update()
    assert tray.toasts == []
    now = datetime(2026, 12, 15, 8, 0, tzinfo=UTC)
    ctl.announce_update()
    ctl.announce_update()
    assert tray.toasts == ["FlightWatch 1.2.0 is out"]
    assert ctl.settings.update_told == "1.2.0"
    ctl.runner.shutdown()
    ctl.store.close()
