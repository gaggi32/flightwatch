"""Line icons drawn from small inline SVGs, tinted to the theme.

Simple 24 px stroke icons (own drawings, no icon font), rendered with
QtSvg so they stay sharp at any DPI. ``icon(name, colour)`` gives a QIcon;
``icon_file`` writes one to disk for use in the stylesheet.
"""

from __future__ import annotations

import tempfile
from functools import cache
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_PATHS: dict[str, str] = {
    "dashboard": '<rect x="3.5" y="3.5" width="7" height="7" rx="1.5"/>'
    '<rect x="13.5" y="3.5" width="7" height="7" rx="1.5"/>'
    '<rect x="3.5" y="13.5" width="7" height="7" rx="1.5"/>'
    '<rect x="13.5" y="13.5" width="7" height="7" rx="1.5"/>',
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/>',
    "settings": '<path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/>'
    '<circle cx="10" cy="17" r="2"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "external": '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7'
    'a1 1 0 0 1 1-1h5"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.5-4.5L4 8"/><path d="M4 4v4h4"/>'
    '<path d="M4 13a8 8 0 0 0 14.5 4.5L20 16"/><path d="M20 20v-4h-4"/>',
    "pause": '<path d="M9 5v14M15 5v14"/>',
    "play": '<path d="M7 5l12 7-12 7z"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13 7l4 4"/>',
    "trash": '<path d="M4 7h16M10 7V4h4v3M6 7l1 13h10l1-13"/>',
    "chevron_down": '<path d="M6 9l6 6 6-6"/>',
    "chevron_left": '<path d="M15 6l-6 6 6 6"/>',
    "chevron_right": '<path d="M9 6l6 6-6 6"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "arrow_up": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "arrow_down": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    # The app's glyph: a paper plane.
    "plane": '<path d="M20.5 4L3.5 10.8l6.2 2.9z"/><path d="M20.5 4l-5.6 15.5-5.2-5.8z"/>',
    # Seen from above, flying right: the middle of a route line.
    "jet": '<path fill="@c" stroke="none" d="M21.5 12c0-.8-.9-1.5-2-1.5h-4.7L10 3H7.6l2.2 7.5H5.6'
    "L3.9 8.2H2.4L3.5 12l-1.1 3.8h1.5l1.7-2.3h4.2L7.6 21H10l4.8-7.5h4.7c1.1 0 2-.7 2-1.5z"
    '"/>',
    "download": '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
    "calendar": '<rect x="4" y="5" width="16" height="15" rx="2"/>'
    '<path d="M4 10h16M9 3v4M15 3v4"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
    "key": '<circle cx="8" cy="15" r="4"/><path d="M11 12l8-8M16 7l3 3"/>',
    "phone": '<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>',
    "clock": '<circle cx="12" cy="12" r="8"/><path d="M12 8v4l3 2"/>',
    "moon": '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M2 12h2M20 12h2M5 5l1.5 1.5'
    'M17.5 17.5L19 19M5 19l1.5-1.5M17.5 6.5L19 5"/>',
    "alert": '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.5"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/>'
    '<circle cx="12" cy="12" r="3"/>',
    "sort": '<path d="M4 7h16M7 12h10M10 17h4"/>',
    "more": '<circle cx="5.5" cy="12" r="1.3" fill="@c"/>'
    '<circle cx="12" cy="12" r="1.3" fill="@c"/>'
    '<circle cx="18.5" cy="12" r="1.3" fill="@c"/>',
    "target": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="4"/>'
    '<circle cx="12" cy="12" r=".8" fill="@c"/>',
    "trend_down": '<path d="M3.5 7l6 6 4-4 7 7.5"/><path d="M20.5 11.5v5h-5"/>',
    "trend_up": '<path d="M3.5 17l6-6 4 4 7-7.5"/><path d="M20.5 12.5v-5h-5"/>',
    "tag": '<path d="M12.5 4H20v7.5l-8.5 8.5L4 12.5z"/><circle cx="16" cy="8" r="1.2"/>',
    "star": '<path d="M12 4l2.4 5.1 5.6.7-4.1 3.8 1.1 5.5L12 16.4 7 19.1l1.1-5.5L4 9.8l5.6-.7z"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11M4.5 6h.5M4.5 12h.5M4.5 18h.5"/>',
}


def svg(name: str, colour: str, stroke: float = 1.8) -> str:
    body = _PATHS[name].replace("@c", colour)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{colour}" stroke-width="{stroke}" stroke-linecap="round" '
        f'stroke-linejoin="round">{body}</svg>'
    )


def pixmap(name: str, colour: str, size: int = 18, ratio: float = 2.0) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg(name, colour).encode("utf-8")))
    px = QPixmap(QSize(round(size * ratio), round(size * ratio)))
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, px.width(), px.height()))
    painter.end()
    px.setDevicePixelRatio(ratio)
    return px


@cache
def icon(name: str, colour: str, size: int = 18) -> QIcon:
    return QIcon(pixmap(name, colour, size))


def icon_file(name: str, colour: str, stroke: float = 2.4) -> str:
    """Write the icon as an SVG file (for ``url()`` in the stylesheet); returns a / path."""
    folder = Path(tempfile.gettempdir()) / "flightwatch-theme"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}-{colour.lstrip('#')}.svg"
    if not path.exists():
        path.write_text(svg(name, colour, stroke), encoding="utf-8")
    return path.as_posix()
