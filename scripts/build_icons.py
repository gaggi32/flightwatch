"""Draw the FlightWatch app icon and write it in every format the builds need.

Writes into src/flightwatch/resources/:
- icon.png   512 px, used by the app at runtime (window, tray, sidebar) and on Linux
- icon.ico   16-256 px, for the Windows .exe
- icon.icns  16-1024 px, for the macOS .app

The icon is drawn with Qt (no image files, no extra dependency); ICO and ICNS
both hold plain PNG images, so they are assembled here byte by byte. Each size
is drawn on its own so small sizes stay crisp.

Run it again after changing the drawing:
    python scripts/build_icons.py
"""

from __future__ import annotations

import os
import struct
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

OUT = Path(__file__).resolve().parents[1] / "src" / "flightwatch" / "resources"

TEAL_LIGHT = QColor("#2dd4bf")
TEAL_DARK = QColor("#0f766e")
PLANE = QColor("#ffffff")
FOLD = QColor("#99f6e4")

ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
# ICNS chunk type -> pixel size (PNG payloads, macOS 10.7+).
ICNS_TYPES = (
    (b"icp4", 16),
    (b"icp5", 32),
    (b"icp6", 64),
    (b"ic07", 128),
    (b"ic08", 256),
    (b"ic09", 512),
    (b"ic10", 1024),
    (b"ic11", 32),
    (b"ic12", 64),
    (b"ic13", 256),
    (b"ic14", 512),
)


def draw(size: int) -> QImage:
    """A teal rounded square with a white paper plane, on a 64-unit grid."""
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)

    gradient = QLinearGradient(QPointF(0, 0), QPointF(64, 64))
    gradient.setColorAt(0, TEAL_LIGHT)
    gradient.setColorAt(1, TEAL_DARK)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(gradient)
    p.drawRoundedRect(QRectF(0, 0, 64, 64), 14, 14)

    # Paper plane pointing up-right: body, then the darker folded wing.
    body = QPainterPath(QPointF(12, 31))
    for x, y in ((52, 13), (41, 52), (31, 38)):
        body.lineTo(x, y)
    body.closeSubpath()
    p.setBrush(PLANE)
    p.drawPath(body)

    wing = QPainterPath(QPointF(31, 38))
    for x, y in ((52, 13), (29, 46)):
        wing.lineTo(x, y)
    wing.closeSubpath()
    p.setBrush(FOLD)
    p.drawPath(wing)

    if size >= 32:  # the crease line only reads at larger sizes
        p.setPen(QPen(TEAL_DARK, 0.8))
        p.drawLine(QPointF(31, 38), QPointF(50.5, 15))
    p.end()
    return image


def png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    if not image.save(buffer, "PNG"):
        raise RuntimeError("PNG encoding failed")
    buffer.close()
    return bytes(data.data())


def ico(images: dict[int, bytes]) -> bytes:
    """ICO file with PNG-compressed entries (Windows Vista and later)."""
    header = struct.pack("<HHH", 0, 1, len(images))
    entries = b""
    payload = b""
    offset = 6 + 16 * len(images)
    for size, data in images.items():
        dim = 0 if size >= 256 else size  # 0 means 256 in the directory
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset + len(payload))
        payload += data
    return header + entries + payload


def icns(chunks: list[tuple[bytes, bytes]]) -> bytes:
    body = b"".join(kind + struct.pack(">I", 8 + len(data)) + data for kind, data in chunks)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def main() -> int:
    _app = QGuiApplication(sys.argv)
    sizes = {*ICO_SIZES, *(size for _kind, size in ICNS_TYPES)}
    pngs = {size: png_bytes(draw(size)) for size in sorted(sizes)}

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "icon.png").write_bytes(pngs[512])
    (OUT / "icon.ico").write_bytes(ico({size: pngs[size] for size in ICO_SIZES}))
    (OUT / "icon.icns").write_bytes(icns([(kind, pngs[size]) for kind, size in ICNS_TYPES]))
    for name in ("icon.png", "icon.ico", "icon.icns"):
        print(f"wrote {OUT / name} ({(OUT / name).stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
