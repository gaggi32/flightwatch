"""The look: colour tokens, the QSS stylesheet and the app font (SPEC 7).

Made by the same hand as the sibling apps (Flashcards, Prep, Dash, Lingo):
warm paper and ink, hairlines, flat surfaces, IBM Plex Sans. Colour is kept
for things that mean something:

- ``accent`` (petrol): the main action, progress, what is selected
- ``good`` (olive): a price went down or is low
- ``bad`` (rust): a price went up, errors, deleting
- ``warn`` (gold): your target price, the budget running low

Dark and light each have an "eye comfort" variant with almost no blue light.
The stylesheet lives in ``resources/theme.qss`` with ``@token`` placeholders
that are filled from the palette here. Widgets pick variants through dynamic
properties (``variant="primary"``, ``role="title"``...).
"""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from functools import cache
from importlib import resources

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QWidget

log = logging.getLogger(__name__)

SPACE = 8  # the spacing grid
RADIUS = 14  # cards; controls inside them use 10 and 8 (theme.qss)

BUNDLED_FONTS = ("IBMPlexSans-Regular", "IBMPlexSans-Medium", "IBMPlexSans-SemiBold")
FONT_FAMILIES = [
    "IBM Plex Sans",
    "Segoe UI Variable Text",
    "Segoe UI",
    "SF Pro Text",
    ".AppleSystemUIFont",
    "Helvetica Neue",
    "Cantarell",
    "Ubuntu",
    "Noto Sans",
    "Arial",
]


@dataclass(frozen=True)
class Palette:
    name: str  # "dark" or "light"
    window: str  # the paper everything lies on
    sidebar: str
    surface: str  # cards and panels
    surface_alt: str  # tracks, hovered rows
    surface_hover: str
    border: str  # hairlines
    border_strong: str  # edges of controls
    text: str
    text_muted: str
    text_faint: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_soft: str  # accent tint for selected items and badges
    on_accent: str
    good: str  # price went down
    good_soft: str
    bad: str  # price went up, errors
    bad_soft: str
    warn: str
    warn_soft: str
    chart_grid: str
    # Lines of several date pairs in one chart, in this fixed order. Checked for
    # colour-blind separation and contrast against ``surface``.
    series: tuple[str, ...]


DARK = Palette(
    name="dark",
    window="#131210",
    sidebar="#171613",
    surface="#1b1a17",
    surface_alt="#25231f",
    surface_hover="#2c2a25",
    border="#2e2c28",
    border_strong="#44413a",
    text="#ece7dd",
    text_muted="#aba498",
    text_faint="#8c867b",
    accent="#86bcc8",
    accent_hover="#9accd7",
    accent_pressed="#74a9b5",
    accent_soft="#1e2d31",
    on_accent="#131210",
    good="#8fb594",
    good_soft="#1f2a1d",
    bad="#e07b59",
    bad_soft="#2f1d16",
    warn="#d6a64c",
    warn_soft="#2a2315",
    chart_grid="#2a2823",
    series=("#2ba0bf", "#cf7444", "#8d82d6", "#ad8a2a", "#c9698f"),
)

LIGHT = Palette(
    name="light",
    window="#f6f4ef",
    sidebar="#f0ede6",
    surface="#fffefb",
    surface_alt="#f3f0ea",
    surface_hover="#ebe7df",
    border="#e7e4de",
    border_strong="#d4d0c8",
    text="#1c1a17",
    text_muted="#5d5850",
    text_faint="#7a7368",
    accent="#2a6a78",
    accent_hover="#235a66",
    accent_pressed="#1d4c57",
    accent_soft="#e1ebed",
    on_accent="#fffefb",
    good="#4a6f53",
    good_soft="#e6ede2",
    bad="#b5482b",
    bad_soft="#f7e9e3",
    warn="#8a671b",
    warn_soft="#f6efdf",
    chart_grid="#eeebe4",
    series=("#0f80a0", "#c4632f", "#6d62b8", "#a07d12", "#b5507f"),
)

# Eye comfort: warm paper and brown ink, and a bronze accent instead of petrol.
DARK_EYE = Palette(
    name="dark",
    window="#17140f",
    sidebar="#1b1812",
    surface="#1f1b16",
    surface_alt="#28231c",
    surface_hover="#302a21",
    border="#322c23",
    border_strong="#4a4236",
    text="#dccfb8",
    text_muted="#a99c87",
    text_faint="#8b806e",
    accent="#cf9d5c",
    accent_hover="#dcae72",
    accent_pressed="#ba8b4e",
    accent_soft="#2d2519",
    on_accent="#17140f",
    good="#9cb48e",
    good_soft="#1d2319",
    bad="#d68a63",
    bad_soft="#2a1b14",
    warn="#d9b469",
    warn_soft="#282012",
    chart_grid="#2d271f",
    series=("#2b9cb8", "#cb7040", "#8f80cc", "#a98527", "#c2658a"),
)

LIGHT_EYE = Palette(
    name="light",
    window="#f2e8d3",
    sidebar="#ece1c9",
    surface="#f7eedb",
    surface_alt="#ece1c9",
    surface_hover="#e4d8bd",
    border="#e3d7bf",
    border_strong="#cdbfa5",
    text="#3d352b",
    text_muted="#605446",
    text_faint="#76695a",
    accent="#7f5a2c",
    accent_hover="#6d4c24",
    accent_pressed="#5b3f1d",
    accent_soft="#eadbbd",
    on_accent="#f7eedb",
    good="#4a6a50",
    good_soft="#e0e4cf",
    bad="#9e5034",
    bad_soft="#f0dccd",
    warn="#7a5b1c",
    warn_soft="#efe2c3",
    chart_grid="#e9dec7",
    series=("#0f80a0", "#b85a28", "#7560a8", "#96710c", "#a84a72"),
)

PALETTES = {"dark": DARK, "light": LIGHT}
EYE_PALETTES = {"dark": DARK_EYE, "light": LIGHT_EYE}
_current: Palette = DARK


def current() -> Palette:
    return _current


def palette_for(name: str, eye_comfort: bool = False) -> Palette:
    palettes = EYE_PALETTES if eye_comfort else PALETTES
    return palettes.get(name, palettes["dark"])


def stylesheet(palette: Palette) -> str:
    """The QSS template with every ``@token`` replaced by the palette colour."""
    from flightwatch.ui import icons  # icons needs QtSvg; keep theme importable on its own

    template = resources.files("flightwatch.resources").joinpath("theme.qss").read_text("utf-8")
    values: dict[str, object] = asdict(palette)
    values["menu_icon"] = icons.icon_file("check", palette.accent, stroke=2.6)
    values["arrow_icon"] = icons.icon_file("chevron_down", palette.text_muted)
    values["check_icon"] = icons.icon_file("check", palette.on_accent, stroke=3)

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(f"theme.qss uses unknown token @{key}")
        return str(values[key])

    return re.sub(r"@([a-z_]+)", fill, template)


@cache
def load_fonts() -> bool:
    """Register the bundled IBM Plex Sans; the system fonts take over if that fails."""
    ok = True
    folder = resources.files("flightwatch.resources").joinpath("fonts")
    for name in BUNDLED_FONTS:
        data = folder.joinpath(f"{name}.ttf").read_bytes()
        if QFontDatabase.addApplicationFontFromData(data) < 0:
            log.warning("could not load the bundled font %s", name)
            ok = False
    return ok


def app_font() -> QFont:
    load_fonts()
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPointSizeF(10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def apply(app: QApplication, name: str, eye_comfort: bool = False) -> Palette:
    """Switch the whole app to the dark or light theme."""
    global _current
    _current = palette_for(name, eye_comfort)
    # The system's title bar and file dialogs follow the theme too.
    scheme = Qt.ColorScheme.Dark if _current.name == "dark" else Qt.ColorScheme.Light
    QGuiApplication.styleHints().setColorScheme(scheme)
    # Style and font never change between themes, and setting them again
    # re-polishes every widget: only on the first call (switching stays quick).
    if app.property("flightwatchStyled") is not True:
        app.setStyle("Fusion")  # the same base look everywhere; QSS does the rest
        app.setFont(app_font())
        app.setProperty("flightwatchStyled", True)
    qpal = QPalette()
    p = _current
    for role, colour in (
        (QPalette.ColorRole.Window, p.window),
        (QPalette.ColorRole.WindowText, p.text),
        (QPalette.ColorRole.Base, p.surface),
        (QPalette.ColorRole.AlternateBase, p.surface_alt),
        (QPalette.ColorRole.Text, p.text),
        (QPalette.ColorRole.Button, p.surface_alt),
        (QPalette.ColorRole.ButtonText, p.text),
        (QPalette.ColorRole.Highlight, p.accent),
        (QPalette.ColorRole.HighlightedText, p.on_accent),
        (QPalette.ColorRole.ToolTipBase, p.surface_alt),
        (QPalette.ColorRole.ToolTipText, p.text),
        (QPalette.ColorRole.PlaceholderText, p.text_faint),
        (QPalette.ColorRole.Link, p.accent),
    ):
        qpal.setColor(role, QColor(colour))
    app.setPalette(qpal)
    app.setStyleSheet(stylesheet(_current))
    return _current


def repolish(widget: QWidget) -> None:
    """Re-apply the stylesheet after a dynamic property changed."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_prop(widget: QWidget, name: str, value: object) -> None:
    if widget.property(name) != value:
        widget.setProperty(name, value)
        repolish(widget)


def qcolor(hex_colour: str, alpha: float = 1.0) -> QColor:
    colour = QColor(hex_colour)
    colour.setAlphaF(alpha)
    return colour
