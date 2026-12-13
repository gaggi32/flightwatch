"""Start FlightWatch with the system (SPEC 8), in one module for all platforms.

- Windows: a value in the HKCU Run key.
- macOS: a LaunchAgent plist in ~/Library/LaunchAgents.
- Linux: a .desktop file in ~/.config/autostart (or $XDG_CONFIG_HOME).

The app is started with ``--minimized`` so it goes straight to the tray. No Qt
here. Paths and the registry can be injected for tests.
"""

from __future__ import annotations

import os
import plistlib
import sys
from pathlib import Path
from typing import Protocol

APP_NAME = "FlightWatch"
MINIMIZED_FLAG = "--minimized"
WINDOWS_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
MAC_LABEL = "io.github.flightwatch"
LINUX_FILE = "flightwatch.desktop"


def launch_command() -> list[str]:
    """How the system should start the app: the frozen exe, or the windowless Python."""
    if getattr(sys, "frozen", False):  # PyInstaller build
        # Inside an AppImage the exe sits in a temporary mount that changes each
        # run; $APPIMAGE is the path of the .AppImage file itself.
        appimage = os.environ.get("APPIMAGE")
        if appimage and sys.platform.startswith("linux"):
            return [appimage, MINIMIZED_FLAG]
        return [sys.executable, MINIMIZED_FLAG]
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    if sys.platform == "win32" and pythonw.exists():
        python = pythonw  # no console window at login
    return [str(python), "-m", "flightwatch", MINIMIZED_FLAG]


class Autostart(Protocol):
    def is_enabled(self) -> bool: ...

    def enable(self, command: list[str]) -> None: ...

    def disable(self) -> None: ...


# --- Windows ---------------------------------------------------------------------


class RunKey(Protocol):
    """The HKCU Run key (a fake in tests)."""

    def get(self, name: str) -> str | None: ...

    def set(self, name: str, value: str) -> None: ...

    def delete(self, name: str) -> None: ...


class WinRegRunKey:
    """HKCU Run key. The bodies sit under a platform check so mypy on Linux and
    macOS (where winreg has no attributes) skips them."""

    def __init__(self, key_path: str = WINDOWS_RUN_KEY) -> None:
        self.key_path = key_path

    def get(self, name: str) -> str | None:
        if sys.platform != "win32":
            raise OSError("the registry exists only on Windows")
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key_path) as key:
                value, _ = winreg.QueryValueEx(key, name)
        except OSError:
            return None
        return str(value)

    def set(self, name: str, value: str) -> None:
        if sys.platform != "win32":
            raise OSError("the registry exists only on Windows")
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self.key_path) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def delete(self, name: str) -> None:
        if sys.platform != "win32":
            raise OSError("the registry exists only on Windows")
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, self.key_path, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


def windows_command_line(command: list[str]) -> str:
    """Quote each part for the Run key (Windows command-line rules for plain paths)."""
    return " ".join(f'"{part}"' if " " in part or not part else part for part in command)


class WindowsAutostart:
    def __init__(self, run_key: RunKey | None = None, name: str = APP_NAME) -> None:
        self.run_key = run_key or WinRegRunKey()
        self.name = name

    def is_enabled(self) -> bool:
        return self.run_key.get(self.name) is not None

    def enable(self, command: list[str]) -> None:
        self.run_key.set(self.name, windows_command_line(command))

    def disable(self) -> None:
        self.run_key.delete(self.name)


# --- macOS -----------------------------------------------------------------------


class MacAutostart:
    def __init__(self, home: Path | None = None, label: str = MAC_LABEL) -> None:
        self.label = label
        self.path = (home or Path.home()) / "Library" / "LaunchAgents" / f"{label}.plist"

    def is_enabled(self) -> bool:
        return self.path.exists()

    def enable(self, command: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        plist = {
            "Label": self.label,
            "ProgramArguments": command,
            "RunAtLoad": True,
            "ProcessType": "Interactive",
        }
        self.path.write_bytes(plistlib.dumps(plist))

    def disable(self) -> None:
        self.path.unlink(missing_ok=True)


# --- Linux -----------------------------------------------------------------------


def desktop_exec(command: list[str]) -> str:
    """The Exec= value: quote arguments per the Desktop Entry spec."""

    def quote(arg: str) -> str:
        if arg and not any(c in arg for c in " \t\n\"'\\><~|&;$*?#()`"):
            return arg
        escaped = "".join("\\" + c if c in '"`$\\' else c for c in arg)
        return f'"{escaped}"'

    # In a desktop file, a literal backslash in a string value is itself escaped.
    return " ".join(quote(arg) for arg in command).replace("\\", "\\\\")


class LinuxAutostart:
    def __init__(self, config_home: Path | None = None) -> None:
        if config_home is None:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            config_home = Path(xdg) if xdg else Path.home() / ".config"
        self.path = config_home / "autostart" / LINUX_FILE

    def is_enabled(self) -> bool:
        return self.path.exists()

    def enable(self, command: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "[Desktop Entry]\n"
            "Type=Application\n"
            f"Name={APP_NAME}\n"
            "Comment=Watches Google Flights prices\n"
            f"Exec={desktop_exec(command)}\n"
            "Terminal=false\n"
            "X-GNOME-Autostart-enabled=true\n",
            encoding="utf-8",
        )

    def disable(self) -> None:
        self.path.unlink(missing_ok=True)


# --- entry points ----------------------------------------------------------------


def for_platform(platform: str | None = None) -> Autostart:
    platform = platform or sys.platform
    if platform == "win32":
        return WindowsAutostart()
    if platform == "darwin":
        return MacAutostart()
    return LinuxAutostart()


def apply(enabled: bool, backend: Autostart | None = None) -> None:
    """Make the system match the "Start with system" setting.

    Enabling rewrites the entry each time, so a moved or updated app keeps working.
    """
    backend = backend or for_platform()
    if enabled:
        backend.enable(launch_command())
    elif backend.is_enabled():
        backend.disable()
