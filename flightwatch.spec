# PyInstaller build for FlightWatch: one-folder, windowed (SPEC 9).
#
#     pip install -e ".[build]"
#     python scripts/write_version.py v1.2.0   # optional: version from the tag
#     pyinstaller flightwatch.spec --noconfirm
#
# Output: dist/FlightWatch/ (Windows, Linux) or dist/FlightWatch.app (macOS).
# See CONTRIBUTING.md for the release steps.

import re
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH)
PACKAGE = ROOT / "src" / "flightwatch"
RESOURCES = PACKAGE / "resources"
APP_NAME = "FlightWatch"


def read_version():
    """The version written from the release tag, or the dev fallback."""
    path = PACKAGE / "_version.py"
    if path.exists():
        match = re.search(r'__version__ = "([^"]+)"', path.read_text(encoding="utf-8"))
        if match:
            return match.group(1)
    return "0.0.0.dev0"


VERSION = read_version()
NUMBERS = tuple(int(n) for n in re.findall(r"\d+", VERSION)[:3]) + (0,)  # (1, 2, 0, 0)


def windows_version_info():
    from PyInstaller.utils.win32 import versioninfo as vi

    strings = [
        vi.StringStruct("CompanyName", "FlightWatch contributors"),
        vi.StringStruct("FileDescription", APP_NAME),
        vi.StringStruct("FileVersion", VERSION),
        vi.StringStruct("InternalName", APP_NAME),
        vi.StringStruct("LegalCopyright", "MIT License"),
        vi.StringStruct("OriginalFilename", f"{APP_NAME}.exe"),
        vi.StringStruct("ProductName", APP_NAME),
        vi.StringStruct("ProductVersion", VERSION),
    ]
    return vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=NUMBERS, prodvers=NUMBERS),
        kids=[
            vi.StringFileInfo([vi.StringTable("040904B0", strings)]),
            vi.VarFileInfo([vi.VarStruct("Translation", [0x0409, 1200])]),
        ],
    )


# theme.qss, airports.json, the fonts, the debug fixture and the icons, at the
# paths importlib.resources expects (flightwatch/resources/...). The changelog
# goes along for the "What's new" card.
datas = collect_data_files("flightwatch", subdir="resources")
datas += [(str(ROOT / "CHANGELOG.md"), "flightwatch/resources")]

a = Analysis(
    [str(PACKAGE / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    # Loaded by name through importlib.resources, so not seen by the analysis.
    hiddenimports=["flightwatch.resources"],
    excludes=[
        # pyqtgraph supports other bindings and optional extras we do not use.
        "PyQt5",
        "PyQt6",
        "tkinter",
        "matplotlib",
        "scipy",
        "IPython",
        "pytest",
        "PySide6.QtTest",  # pyqtgraph imports it optionally
    ],
    noarchive=False,
)

# Qt parts the PySide6 hooks pull in that a Widgets-only, English-only app
# never loads: PDF and virtual keyboard plugins (and the Qml/Quick libraries
# the keyboard needs), Qt's translations and the software OpenGL fallback.
UNUSED_QT = (
    "qt6pdf",
    "qtpdf",
    "qpdf",
    "virtualkeyboard",
    "qt6quick",
    "qtquick",
    "qt6qml",
    "qtqml",
    "opengl32sw",
    "pyside6/translations/",
    "pyside6/qt/translations/",
)


# Linux: Qt's GTK platform theme plugin drags in the whole GTK 3 stack (about
# 15-20 MB). The app draws itself with Fusion + QSS, so it is not needed; the
# libraries below are the ones only that plugin uses (measured with readelf on
# an Ubuntu 24.04 build). Matched on the file name's start.
LINUX_GTK_ONLY = (
    "libqgtk3",
    "libgtk-3",
    "libgdk-3",
    "libgdk_pixbuf",
    "libglycin",
    "libcairo",
    "libpango",
    "libatk",
    "libatspi",
    "libepoxy",
    "libharfbuzz",
    "libpixman",
    "libjpeg",
    "libgraphite2",
    "libfribidi",
    "libthai",
    "libdatrie",
    "libbsd",
    "libmd.",
    "libXi.",
    "libXext",
    "libXrandr",
    "libXrender",
    "libXcursor",
    "libXfixes",
    "libXdmcp",
    "libXau",
    "libXinerama",
    "libXdamage",
    "libXcomposite",
)


def wanted(entry):
    dest = entry[0].replace("\\", "/")
    if any(part in dest.lower() for part in UNUSED_QT):
        return False
    if sys.platform.startswith("linux"):
        return not dest.rsplit("/", 1)[-1].startswith(LINUX_GTK_ONLY)
    return True


a.binaries = [entry for entry in a.binaries if wanted(entry)]
a.datas = [entry for entry in a.datas if wanted(entry)]

pyz = PYZ(a.pure)

if sys.platform == "win32":
    icon = str(RESOURCES / "icon.ico")
elif sys.platform == "darwin":
    icon = str(RESOURCES / "icon.icns")
else:
    icon = None  # Linux executables carry no icon; the app sets its window icon itself

# Linux: strip debug symbols from the bundled libraries (libpython alone shrinks
# from about 29 MB to 4 MB). Windows binaries carry none; on macOS stripping
# would break the code signatures.
STRIP = sys.platform.startswith("linux")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    strip=STRIP,
    upx=False,
    icon=icon,
    version=windows_version_info() if sys.platform == "win32" else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name=APP_NAME,
    strip=STRIP,
    upx=False,
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=icon,
        bundle_identifier="io.github.flightwatch",
        version=VERSION,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "11.0",
        },
    )
