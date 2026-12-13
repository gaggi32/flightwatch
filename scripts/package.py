"""Turn the PyInstaller build into the installer for this system (SPEC 9).

Run after ``pyinstaller flightwatch.spec``:
    python scripts/package.py v1.2.0 [dist folder, default dist/]

- Windows: FlightWatch-v1.2.0-windows-setup.exe (Inno Setup, installer/windows.iss)
- macOS:   FlightWatch-v1.2.0-macos.dmg (drag FlightWatch to Applications)
- Linux:   FlightWatch-v1.2.0-linux-x86_64.AppImage (one file, runs anywhere)

Prints the path of the file it made. Tools it needs: Inno Setup's ISCC.exe
(found on PATH, in its usual folders, or via $ISCC), hdiutil (built into
macOS), appimagetool (via $APPIMAGETOOL or on PATH).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
APP_NAME = "FlightWatch"
ICON_PNG = ROOT / "src" / "flightwatch" / "resources" / "icon.png"
ISS = ROOT / "installer" / "windows.iss"

DESKTOP_ENTRY = """\
[Desktop Entry]
Type=Application
Name=FlightWatch
Comment=Watches Google Flights prices and alerts you
Exec=FlightWatch
Icon=flightwatch
Categories=Utility;Network;
Terminal=false
StartupWMClass=FlightWatch
"""

# The AppImage entry point: start the PyInstaller exe next to its _internal folder.
APPRUN = """\
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/flightwatch/FlightWatch" "$@"
"""


def asset_name(tag: str, platform: str = sys.platform) -> str:
    """The release file name for this system."""
    if platform == "win32":
        return f"{APP_NAME}-{tag}-windows-setup.exe"
    if platform == "darwin":
        return f"{APP_NAME}-{tag}-macos.dmg"
    return f"{APP_NAME}-{tag}-linux-x86_64.AppImage"


def numeric_version(tag: str) -> str:
    """``v1.2.0-beta.1`` -> ``1.2.0.0``: the four numbers Windows file versions take."""
    numbers = re.findall(r"\d+", tag)[:3]
    numbers += ["0"] * (4 - len(numbers))
    return ".".join(numbers)


def find_iscc() -> str:
    candidates = [os.environ.get("ISCC"), shutil.which("iscc")]
    for base in (os.environ.get("PROGRAMFILES(X86)"), os.environ.get("PROGRAMFILES")):
        if base:
            candidates.append(str(Path(base) / "Inno Setup 6" / "ISCC.exe"))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(str(Path(local) / "Programs" / "Inno Setup 6" / "ISCC.exe"))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise SystemExit("Inno Setup's ISCC.exe not found: install Inno Setup 6 or set $ISCC")


def windows(tag: str, out_dir: Path, dist: Path) -> Path:
    name = asset_name(tag, "win32")
    subprocess.run(
        [
            find_iscc(),
            "/Q",
            f"/DAppVersion={tag.lstrip('v')}",
            f"/DNumericVersion={numeric_version(tag)}",
            f"/DSourceDir={dist / APP_NAME}",
            f"/DOutputDir={out_dir}",
            f"/DOutputBase={Path(name).stem}",
            str(ISS),
        ],
        check=True,
    )
    return out_dir / name


def macos(tag: str, out_dir: Path, dist: Path) -> Path:
    target = out_dir / asset_name(tag, "darwin")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / APP_NAME
        stage.mkdir()
        # ditto keeps the symlinks and signatures inside the bundle
        subprocess.run(
            ["ditto", str(dist / f"{APP_NAME}.app"), str(stage / f"{APP_NAME}.app")],
            check=True,
        )
        (stage / "Applications").symlink_to("/Applications")
        target.unlink(missing_ok=True)
        subprocess.run(
            [
                "hdiutil",
                "create",
                "-volname",
                APP_NAME,
                "-srcfolder",
                str(stage),
                "-fs",
                "HFS+",
                "-format",
                "UDZO",
                "-ov",
                str(target),
            ],
            check=True,
        )
    return target


def build_appdir(appdir: Path, dist: Path) -> None:
    """The AppImage's contents: the app under usr/lib, plus AppRun, icon and desktop file."""
    shutil.copytree(dist / APP_NAME, appdir / "usr" / "lib" / "flightwatch", symlinks=True)
    apprun = appdir / "AppRun"
    apprun.write_text(APPRUN, encoding="utf-8", newline="\n")
    apprun.chmod(0o755)
    (appdir / "flightwatch.desktop").write_text(DESKTOP_ENTRY, encoding="utf-8", newline="\n")
    shutil.copyfile(ICON_PNG, appdir / "flightwatch.png")
    shutil.copyfile(ICON_PNG, appdir / ".DirIcon")


def linux(tag: str, out_dir: Path, dist: Path) -> Path:
    tool = os.environ.get("APPIMAGETOOL") or shutil.which("appimagetool")
    if not tool:
        raise SystemExit("appimagetool not found: set $APPIMAGETOOL to its path")
    target = out_dir / asset_name(tag, "linux")
    with tempfile.TemporaryDirectory() as tmp:
        appdir = Path(tmp) / f"{APP_NAME}.AppDir"
        build_appdir(appdir, dist)
        target.unlink(missing_ok=True)
        env = dict(os.environ, ARCH="x86_64", APPIMAGE_EXTRACT_AND_RUN="1")
        subprocess.run([tool, "--no-appstream", str(appdir), str(target)], check=True, env=env)
    return target


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 3):
        print("usage: python scripts/package.py <tag> [dist folder]", file=sys.stderr)
        return 2
    tag = argv[1].strip()
    dist = Path(argv[2]).resolve() if len(argv) == 3 else DIST
    out_dir = Path.cwd()
    if sys.platform == "win32":
        path = windows(tag, out_dir, dist)
    elif sys.platform == "darwin":
        path = macos(tag, out_dir, dist)
    else:
        path = linux(tag, out_dir, dist)
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
