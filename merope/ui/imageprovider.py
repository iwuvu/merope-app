"""image://merope/... — brand images painted with merope/brand.py (cached by Qt's pixmap cache per URL).

    image://merope/star/<hex without #>/<px>          the sparkle with its bloom (e.g. star/9DB8FF/64)
    image://merope/icon/<px>                          the app icon tile
    image://merope/sprite/<hex>/<kind>                16-DIP stardust sprite (kind 0 mote, 1 twinkle), 2x
    image://merope/starfield/<px>/<seed>[/<density>]  a seamless tile of faint pinpoints (for Image.Tile fills)
"""
import random

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtQuick import QQuickImageProvider

from .. import brand


def _hex(s: str) -> str:
    s = (s or "").strip().lstrip("#")
    return "#" + (s if len(s) in (6, 8) else brand.STARLIGHT.lstrip("#"))


def _star(color: str, px: int) -> QImage:
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(px / 2, px / 2)
    brand.draw_star(p, QColor(color), scale=px / 36.0, glow=1.0)  # bloom radius 17*scale ~ half the image
    p.end()
    return img


def _starfield(px: int, seed: int, density: float) -> QImage:
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    rng = random.Random(seed)
    n = int(px * px / 2600 * density)
    star, core = QColor(brand.STARLIGHT), QColor(brand.STAR_CORE)
    for _ in range(n):
        x, y = rng.uniform(2, px - 2), rng.uniform(2, px - 2)
        r = rng.choice((0.35, 0.45, 0.5, 0.6, 0.7))
        a = rng.uniform(0.18, 0.55)
        brand.draw_pinpoint(p, x, y, r, star if rng.random() < 0.7 else core, a)
    for _ in range(max(1, n // 40)):  # a few brighter ones
        brand.draw_pinpoint(p, rng.uniform(8, px - 8), rng.uniform(8, px - 8), 0.9, star, 0.7, cross=True)
    p.end()
    return img


class MeropeImages(QQuickImageProvider):
    def __init__(self):
        super().__init__(QQuickImageProvider.Image)

    def requestImage(self, ident: str, size: QSize, requested: QSize) -> QImage:  # noqa: N802
        parts = [x for x in ident.split("/") if x]
        kind = parts[0] if parts else "star"
        try:
            if kind == "star":
                img = _star(_hex(parts[1] if len(parts) > 1 else ""), int(parts[2]) if len(parts) > 2 else 64)
            elif kind == "icon":
                img = brand.render_icon(int(parts[1]) if len(parts) > 1 else 64)
            elif kind == "sprite":
                img = brand.sprite(_hex(parts[1] if len(parts) > 1 else ""), 2.0,
                                   int(parts[2]) if len(parts) > 2 else 0).copy()
                img.setDevicePixelRatio(1.0)
            elif kind == "starfield":
                img = _starfield(int(parts[1]) if len(parts) > 1 else 256, int(parts[2]) if len(parts) > 2 else 23,
                                 float(parts[3]) if len(parts) > 3 else 1.0)
            else:
                img = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
                img.fill(0)
        except (ValueError, IndexError):
            img = QImage(1, 1, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
        if size is not None:
            size.setWidth(img.width())
            size.setHeight(img.height())
        return img

