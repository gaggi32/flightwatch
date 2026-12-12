"""Dark and light theme: colour tokens, the QSS stylesheet and the app font (SPEC 7).

One accent colour (teal), calm surfaces, rounded cards, an 8 px spacing
grid. The stylesheet lives in ``resources/theme.qss`` with ``@token``
placeholders that are filled from the palette here. Widgets pick variants
through dynamic properties (``variant="primary"``, ``role="title"``...).
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from importlib import resources

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget

SPACE = 8  # the spacing grid
RADIUS = 12

FONT_FAMILIES = [
    "Inter",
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
    name: str
    window: str
    sidebar: str
    surface: str  # cards
    surface_alt: str  # inputs, hovered rows
    surface_hover: str
    border: str
    border_strong: str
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


DARK = Palette(
    name="dark",
    window="#0f1518",
    sidebar="#0b1013",
    surface="#151d21",
    surface_alt="#1b252a",
    surface_hover="#202c32",
    border="#232f35",
    border_strong="#31414a",
    text="#e7eef1",
    text_muted="#93a4ad",
    text_faint="#64757e",
    accent="#14b8a6",
    accent_hover="#2dd4bf",
    accent_pressed="#0f9e8f",
    accent_soft="#123a37",
    on_accent="#04211e",
    good="#34d399",
    good_soft="#12352b",
    bad="#f87171",
    bad_soft="#3b1d1f",
    warn="#fbbf24",
    warn_soft="#3a2e12",
    chart_grid="#1f2a30",
)

LIGHT = Palette(
    name="light",
    window="#f4f7f8",
    sidebar="#eaf0f1",
    surface="#ffffff",
    surface_alt="#f1f5f6",
    surface_hover="#e8eff1",
    border="#dde5e8",
    border_strong="#c5d1d6",
    text="#131c20",
    text_muted="#56676f",
    text_faint="#86959c",
    accent="#0d9488",
    accent_hover="#0f766e",
    accent_pressed="#115e59",
    accent_soft="#d5f2ee",
    on_accent="#ffffff",
    good="#059669",
    good_soft="#d9f5ea",
    bad="#dc2626",
    bad_soft="#fde4e4",
    warn="#b45309",
    warn_soft="#fdf0d5",
    chart_grid="#e6ecee",
)

PALETTES = {"dark": DARK, "light": LIGHT}
_current: Palette = DARK


def current() -> Palette:
    return _current


def palette_for(name: str) -> Palette:
    return PALETTES.get(name, DARK)


def stylesheet(palette: Palette) -> str:
    """The QSS template with every ``@token`` replaced by the palette colour."""
    from flightwatch.ui import icons  # icons needs QtSvg; keep theme importable on its own

    template = resources.files("flightwatch.resources").joinpath("theme.qss").read_text("utf-8")
    values: dict[str, object] = asdict(palette)
    values["arrow_icon"] = icons.icon_file("chevron_down", palette.text_muted)
    values["check_icon"] = icons.icon_file("check", palette.on_accent, stroke=3)

    def fill(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            raise KeyError(f"theme.qss uses unknown token @{key}")
        return str(values[key])

    return re.sub(r"@([a-z_]+)", fill, template)


def app_font() -> QFont:
    font = QFont()
    font.setFamilies(FONT_FAMILIES)
    font.setPointSizeF(10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def apply(app: QApplication, name: str) -> Palette:
    """Switch the whole app to the dark or light theme."""
    global _current
    _current = palette_for(name)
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
        (QPalette.ColorRole.Base, p.surface_alt),
        (QPalette.ColorRole.AlternateBase, p.surface),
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
