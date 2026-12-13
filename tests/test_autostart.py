"""Start with the system (SPEC 8): one module, three platforms, no real system changes."""

import plistlib
import sys
from pathlib import Path

import pytest

from flightwatch import autostart

COMMAND = ["C:/Program Files/FlightWatch/FlightWatch.exe", "--minimized"]


class FakeRunKey:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, name: str) -> str | None:
        return self.values.get(name)

    def set(self, name: str, value: str) -> None:
        self.values[name] = value

    def delete(self, name: str) -> None:
        self.values.pop(name, None)


def test_launch_command_starts_minimized() -> None:
    command = autostart.launch_command()
    assert command[-1] == autostart.MINIMIZED_FLAG
    assert command[1:3] == ["-m", "flightwatch"]  # from source, not frozen


def test_launch_command_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delenv("APPIMAGE", raising=False)
    assert autostart.launch_command() == [sys.executable, "--minimized"]


def test_launch_command_appimage(monkeypatch: pytest.MonkeyPatch) -> None:
    """The AppImage's mount point changes each run: start the .AppImage file itself."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("APPIMAGE", "/home/me/Apps/FlightWatch.AppImage")
    assert autostart.launch_command() == ["/home/me/Apps/FlightWatch.AppImage", "--minimized"]


def test_launch_command_ignores_appimage_off_linux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPIMAGE", "/somewhere/FlightWatch.AppImage")
    assert autostart.launch_command() == [sys.executable, "--minimized"]


def test_windows_run_key() -> None:
    key = FakeRunKey()
    backend = autostart.WindowsAutostart(key)
    assert not backend.is_enabled()
    backend.enable(COMMAND)
    assert key.values == {
        "FlightWatch": '"C:/Program Files/FlightWatch/FlightWatch.exe" --minimized'
    }
    assert backend.is_enabled()
    backend.disable()
    assert not backend.is_enabled()
    backend.disable()  # disabling twice is fine


def test_mac_launch_agent(tmp_path: Path) -> None:
    backend = autostart.MacAutostart(home=tmp_path)
    backend.enable(COMMAND)
    path = tmp_path / "Library" / "LaunchAgents" / "io.github.flightwatch.plist"
    plist = plistlib.loads(path.read_bytes())
    assert plist["ProgramArguments"] == COMMAND
    assert plist["RunAtLoad"] is True
    assert plist["Label"] == "io.github.flightwatch"
    assert backend.is_enabled()
    backend.disable()
    assert not path.exists()


def test_linux_desktop_file(tmp_path: Path) -> None:
    backend = autostart.LinuxAutostart(config_home=tmp_path)
    backend.enable(["/opt/Flight Watch/flightwatch", "--minimized"])
    text = (tmp_path / "autostart" / "flightwatch.desktop").read_text(encoding="utf-8")
    assert text.startswith("[Desktop Entry]\n")
    assert 'Exec="/opt/Flight Watch/flightwatch" --minimized\n' in text
    assert "Type=Application\n" in text
    backend.disable()
    assert not backend.is_enabled()


def test_linux_uses_xdg_config_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert autostart.LinuxAutostart().path == tmp_path / "autostart" / "flightwatch.desktop"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (["/usr/bin/flightwatch", "--minimized"], "/usr/bin/flightwatch --minimized"),
        (["/a b/c"], '"/a b/c"'),
        (['/a"b$c'], '"/a\\\\"b\\\\$c"'),
    ],
)
def test_desktop_exec_quoting(command: list[str], expected: str) -> None:
    assert autostart.desktop_exec(command) == expected


def test_for_platform() -> None:
    assert isinstance(autostart.for_platform("win32"), autostart.WindowsAutostart)
    assert isinstance(autostart.for_platform("darwin"), autostart.MacAutostart)
    assert isinstance(autostart.for_platform("linux"), autostart.LinuxAutostart)


def test_apply_matches_the_setting() -> None:
    key = FakeRunKey()
    backend = autostart.WindowsAutostart(key)
    autostart.apply(True, backend)
    assert key.values["FlightWatch"].endswith("--minimized")
    autostart.apply(False, backend)
    assert key.values == {}
    autostart.apply(False, backend)  # nothing to remove: no error
