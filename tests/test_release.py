"""Release tooling: version from the tag, icons and the PyInstaller spec (SPEC 9)."""

from __future__ import annotations

import importlib.util
import struct
from importlib import resources
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


write_version = load_script("write_version")


@pytest.mark.parametrize(
    ("tag", "version"),
    [
        ("v1.2.0", "1.2.0"),
        ("1.2.0", "1.2.0"),
        ("v0.1.0-beta.1", "0.1.0-beta.1"),
        ("v2.0.0rc1", "2.0.0rc1"),
        (" v1.0.10\n", "1.0.10"),
    ],
)
def test_version_from_tag(tag: str, version: str) -> None:
    assert write_version.version_from_tag(tag) == version


@pytest.mark.parametrize("tag", ["", "latest", "v1.2", "v1.2.0 beta", 'v1.0.0"'])
def test_bad_tags_are_refused(tag: str) -> None:
    with pytest.raises(ValueError):
        write_version.version_from_tag(tag)


def test_written_file_sets_the_version(tmp_path: Path) -> None:
    target = tmp_path / "_version.py"
    assert write_version.write("v3.4.5", target) == "3.4.5"
    namespace: dict[str, object] = {}
    exec(target.read_text(encoding="utf-8"), namespace)
    assert namespace["__version__"] == "3.4.5"


def test_bad_tag_exits_non_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert write_version.main(["nightly"]) == 1
    assert "not a version" in capsys.readouterr().err


def test_icon_files_are_bundled() -> None:
    folder = resources.files("flightwatch.resources")
    png = folder.joinpath("icon.png").read_bytes()
    assert png.startswith(b"\x89PNG") and struct.unpack(">II", png[16:24]) == (512, 512)
    ico = folder.joinpath("icon.ico").read_bytes()
    assert ico[:4] == b"\x00\x00\x01\x00" and struct.unpack("<H", ico[4:6])[0] == 7
    icns = folder.joinpath("icon.icns").read_bytes()
    assert icns[:4] == b"icns" and struct.unpack(">I", icns[4:8])[0] == len(icns)


def test_spec_bundles_the_runtime_resources() -> None:
    spec = (ROOT / "flightwatch.spec").read_text(encoding="utf-8")
    assert 'collect_data_files("flightwatch", subdir="resources")' in spec
    assert '(str(ROOT / "CHANGELOG.md"), "flightwatch/resources")' in spec
    assert 'hiddenimports=["flightwatch.resources"]' in spec
    folder = resources.files("flightwatch.resources")
    for name in ("theme.qss", "airports.json", "icon.png", "icon.ico", "icon.icns"):
        assert folder.joinpath(name).is_file(), name
    for weight in ("Regular", "Medium", "SemiBold"):
        assert folder.joinpath("fonts", f"IBMPlexSans-{weight}.ttf").is_file()
    assert folder.joinpath("fonts", "OFL.txt").is_file()  # the licence travels with the fonts


package = load_script("package")


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        ("win32", "FlightWatch-v1.2.0-windows-setup.exe"),
        ("darwin", "FlightWatch-v1.2.0-macos.dmg"),
        ("linux", "FlightWatch-v1.2.0-linux-x86_64.AppImage"),
    ],
)
def test_installer_names(platform: str, name: str) -> None:
    assert package.asset_name("v1.2.0", platform) == name


@pytest.mark.parametrize(
    ("tag", "numeric"),
    [("v1.2.0", "1.2.0.0"), ("v1.2.0-beta.1", "1.2.0.0"), ("2.10.3", "2.10.3.0")],
)
def test_numeric_version(tag: str, numeric: str) -> None:
    assert package.numeric_version(tag) == numeric


def test_appdir_layout(tmp_path: Path) -> None:
    dist = tmp_path / "dist"
    (dist / "FlightWatch" / "_internal").mkdir(parents=True)
    (dist / "FlightWatch" / "FlightWatch").write_text("exe")
    appdir = tmp_path / "FlightWatch.AppDir"
    package.build_appdir(appdir, dist)
    assert (appdir / "usr" / "lib" / "flightwatch" / "FlightWatch").read_text() == "exe"
    assert (appdir / "usr" / "lib" / "flightwatch" / "_internal").is_dir()
    apprun = (appdir / "AppRun").read_bytes()
    assert apprun.startswith(b"#!/bin/sh\n") and b"\r" not in apprun
    assert b'usr/lib/flightwatch/FlightWatch" "$@"' in apprun
    desktop = (appdir / "flightwatch.desktop").read_text()
    assert "Icon=flightwatch\n" in desktop and "Exec=FlightWatch\n" in desktop
    assert (appdir / "flightwatch.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_inno_script_keeps_its_app_id() -> None:
    """Changing the AppId would install a second copy instead of upgrading."""
    iss = (ROOT / "installer" / "windows.iss").read_text(encoding="utf-8")
    assert "AppId={{5FCF716C-F9AD-4780-8340-608E39FF14BD}" in iss
    assert "PrivilegesRequired=lowest" in iss
