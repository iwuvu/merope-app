"""Merope's brand in code: palette, the sparkle star, stardust sprites and the app icon (see BRAND.md).

Pure drawing helpers (QPainter only). Imported by merope.fx; must never import merope.fx itself, because fx runs
as __main__ in the overlay process.
"""
import math
import random
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

# ---------------------------------------------------------------------------------------------- palette
NIGHT = "#09090B"          # the ground: near-black (CLAUDE.md 0.8), the sky around the Pleiades
INDIGO = "#18181B"         # raised night surfaces (bubbles, pills, chart panels, card title bars)
INDIGO_2 = "#27272A"       # lit edge of a raised surface
STARLIGHT = "#9DB8FF"      # primary: Merope's own light (a B6 star, ~14 000 K)
STAR_CORE = "#F4F8FF"      # the white-hot core
NEBULA_VIOLET = "#8B6CFF"  # accent: the outer veil of NGC 1435
NEBULA_CYAN = "#52D6FF"    # accent: the bright reflection wisps
GOLD = "#FFC95C"           # highlights only: the user's highlighter, chosen buttons, the best bar
HIGHLIGHTER = "#FFB52E"   # the user's highlighter trail: gold pushed deep enough to read on white
MIST = "#C9D6F5"           # secondary text on night
INK = "#1C1E24"            # text on paper

DEFAULT_COLOR = STARLIGHT

# ---------------------------------------------------------------------------------------------- flat bubble
# One flat style for every bubble, caption plate, card and rail row in the overlay process: a solid fill, a 1 px
# hairline, radius 10. No gradients, no glow, no drop shadows. (QML: Theme.qml bubble*.)
BUBBLE_FILL = "#111113"
BUBBLE_ALPHA = 0.96                  # overlays sit on anything: almost opaque
BUBBLE_BORDER = (255, 255, 255, 26)  # rgba(255,255,255,0.10)
BUBBLE_RADIUS = 10.0
BUBBLE_TEXT = "#E9E9EC"


def bubble_fill(alpha=1.0) -> QColor:
    return qc(BUBBLE_FILL, BUBBLE_ALPHA * alpha)


def bubble_border(alpha=1.0) -> QColor:
    c = QColor(*BUBBLE_BORDER)
    c.setAlphaF(c.alphaF() * max(0.0, min(1.0, alpha)))
    return c


def draw_bubble(p: QPainter, rect: QRectF, alpha=1.0, radius=None):
    """The flat bubble: solid #111113 fill and a 1 px hairline, radius 10 (or the given radius)."""
    r = BUBBLE_RADIUS if radius is None else radius
    p.save()
    p.setPen(QPen(bubble_border(alpha), 1))
    p.setBrush(bubble_fill(alpha))
    p.drawRoundedRect(QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5), r, r)
    p.restore()


def qc(hex_or_color, alpha=None) -> QColor:
    c = QColor(hex_or_color)
    if alpha is not None:
        c.setAlphaF(max(0.0, min(1.0, alpha)))
    return c


def mix(a: QColor, b: QColor, t: float) -> QColor:
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


# ---------------------------------------------------------------------------------------------- the star
def sparkle_path(R=8.0, minor=3.6, waist=1.05) -> QPainterPath:
    """Merope's mark: a four-point sparkle (tips at 0/90/180/270 deg) with four short diagonal rays, every edge
    a concave curve. R=8 gives the 16 DIP footprint of HeyClicky's cursor."""
    tips = []
    for i in range(8):
        a = math.radians(-90 + i * 45)
        r = R if i % 2 == 0 else minor
        tips.append(QPointF(r * math.cos(a), r * math.sin(a)))
    path = QPainterPath(tips[0])
    for i in range(8):
        a = math.radians(-90 + i * 45 + 22.5)
        ctrl = QPointF(waist * math.cos(a), waist * math.sin(a))
        path.quadTo(ctrl, tips[(i + 1) % 8])
    path.closeSubpath()
    return path


STAR = sparkle_path()
STAR_PLAIN = sparkle_path(8.0, 0.0001, 1.2)  # pure four-point version for tiny sizes


def draw_star(p: QPainter, color: QColor, scale=1.0, glow=1.0, glint=0.0, alpha=1.0, sx=1.0, sy=1.0,
              nebula=True, path=STAR):
    """Draw the star centred on the painter origin. glow ~1 at rest; glint 0..1 adds diffraction spikes."""
    if alpha <= 0.003 or scale <= 0.01:
        return
    p.save()
    p.setOpacity(p.opacity() * alpha)
    p.setPen(Qt.NoPen)
    if nebula and glow > 0:
        rad = 17.0 * scale * glow
        g = QRadialGradient(QPointF(0, 0), rad)
        g.setColorAt(0.0, qc(color, 0.55))
        g.setColorAt(0.28, qc(color, 0.26))
        g.setColorAt(0.6, qc(NEBULA_VIOLET, 0.10))
        g.setColorAt(1.0, qc(NEBULA_VIOLET, 0.0))
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), rad, rad)
    if glint > 0.01:
        L = 24.0 * scale * (0.6 + 0.4 * glint)
        for ang, w, k in ((0, 1.1, 1.0), (90, 1.1, 1.0), (45, 0.8, 0.45), (135, 0.8, 0.45)):
            p.save()
            p.rotate(ang)
            lg = QLinearGradient(QPointF(-L * k, 0), QPointF(L * k, 0))
            lg.setColorAt(0.0, qc(STAR_CORE, 0))
            lg.setColorAt(0.5, qc(STAR_CORE, 0.85 * glint))
            lg.setColorAt(1.0, qc(STAR_CORE, 0))
            p.setBrush(lg)
            p.drawRoundedRect(QRectF(-L * k, -w * scale / 2, 2 * L * k, w * scale), w, w)
            p.restore()
    p.scale(scale * sx, scale * sy)
    body = QRadialGradient(QPointF(0, 0), 8.0)
    body.setColorAt(0.0, QColor(255, 255, 255))
    body.setColorAt(0.3, qc(STAR_CORE))
    body.setColorAt(1.0, mix(qc(color), qc(STAR_CORE), 0.25))
    p.setBrush(body)
    p.drawPath(path)
    p.setBrush(QColor(255, 255, 255))
    p.drawEllipse(QPointF(0, 0), 1.35, 1.35)
    p.restore()


def draw_pinpoint(p: QPainter, x, y, r, color: QColor, alpha=1.0, cross=False):
    """A tiny distant star: soft halo, bright dot, optional hairline cross."""
    if alpha <= 0.01:
        return
    p.save()
    p.setPen(Qt.NoPen)
    g = QRadialGradient(QPointF(x, y), r * 3)
    g.setColorAt(0, qc(color, 0.55 * alpha))
    g.setColorAt(1, qc(color, 0))
    p.setBrush(g)
    p.drawEllipse(QPointF(x, y), r * 3, r * 3)
    p.setBrush(qc(STAR_CORE, alpha))
    p.drawEllipse(QPointF(x, y), r, r)
    if cross:
        p.setPen(QPen(qc(STAR_CORE, 0.6 * alpha), 0.7))
        p.drawLine(QPointF(x - r * 3.2, y), QPointF(x + r * 3.2, y))
        p.drawLine(QPointF(x, y - r * 3.2), QPointF(x, y + r * 3.2))
    p.restore()


# The Pleiades as Merope sees them: relative brightness of the seven sisters + Atlas/Pleione, brightest first.
PLEIADES = [1.0, 0.82, 0.74, 0.68, 0.6, 0.54, 0.5]


# ---------------------------------------------------------------------------------------------- stardust sprites
_sprites: dict = {}


def sprite(color_hex: str, dpr: float, kind: int = 0) -> QImage:
    """Cached 16x16-DIP glitter sprite: 0 = soft round mote, 1 = tiny four-point twinkle."""
    key = (color_hex, round(dpr, 2), kind)
    img = _sprites.get(key)
    if img is not None:
        return img
    n = max(4, int(round(16 * dpr)))
    img = QImage(n, n, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    img.setDevicePixelRatio(dpr)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(8, 8)
    p.setPen(Qt.NoPen)
    g = QRadialGradient(QPointF(0, 0), 8)
    g.setColorAt(0, qc(STAR_CORE, 1.0))
    g.setColorAt(0.18, qc(color_hex, 0.95))
    g.setColorAt(0.5, qc(color_hex, 0.28 if kind == 0 else 0.18))
    g.setColorAt(1, qc(color_hex, 0))
    p.setBrush(g)
    p.drawEllipse(QPointF(0, 0), 8, 8)
    if kind == 1:
        p.setBrush(qc(STAR_CORE, 0.95))
        p.scale(0.85, 0.85)
        p.drawPath(STAR_PLAIN)
    p.end()
    _sprites[key] = img
    return img


# ---------------------------------------------------------------------------------------------- app icon
def render_icon(size: int) -> QImage:
    """Merope's app/tray icon: the sparkle on a night tile with a nebula bloom and two Pleiades siblings."""
    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 64.0
    p.scale(s, s)
    tile = QPainterPath()
    tile.addRoundedRect(QRectF(1, 1, 62, 62), 15, 15)
    bg = QLinearGradient(QPointF(0, 0), QPointF(64, 64))
    bg.setColorAt(0, qc(INDIGO_2))
    bg.setColorAt(0.55, qc(INDIGO))
    bg.setColorAt(1, qc(NIGHT))
    p.fillPath(tile, bg)
    p.save()
    p.setClipPath(tile)
    neb = QRadialGradient(QPointF(30, 34), 34)
    neb.setColorAt(0, qc(NEBULA_CYAN, 0.42))
    neb.setColorAt(0.45, qc(NEBULA_VIOLET, 0.30))
    neb.setColorAt(1, qc(NEBULA_VIOLET, 0))
    p.fillRect(QRectF(0, 0, 64, 64), neb)
    if size >= 32:
        rng = random.Random(23)  # 23 Tauri
        for _ in range(14):
            draw_pinpoint(p, rng.uniform(5, 59), rng.uniform(5, 59), rng.uniform(0.35, 0.6), qc(STARLIGHT),
                          rng.uniform(0.35, 0.8))
    p.restore()
    if size >= 24:
        draw_pinpoint(p, 49, 15, 1.5, qc(STARLIGHT), 1.0)
        draw_pinpoint(p, 14, 50, 1.1, qc(GOLD), 0.9)
    p.translate(31, 33)
    draw_star(p, qc(STARLIGHT), scale=3.1 if size >= 24 else 3.6, glow=0.9, glint=0.0 if size < 32 else 0.35)
    p.end()
    return img


def save_assets(folder: Path) -> list:
    """Write merope.png (256), merope-<n>.png and a multi-size merope.ico. Returns the written paths."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    sizes = (16, 24, 32, 48, 64, 128, 256)
    for n in sizes:
        f = folder / f"merope-{n}.png"
        render_icon(n).save(str(f))
        out.append(f)
    big = folder / "merope.png"
    render_icon(512).save(str(big))
    out.append(big)
    try:
        from PIL import Image
        imgs = [Image.open(folder / f"merope-{n}.png").convert("RGBA") for n in sizes]
        ico = folder / "merope.ico"
        imgs[-1].save(ico, format="ICO", sizes=[(n, n) for n in sizes], append_images=imgs[:-1])
        out.append(ico)
    except Exception:  # noqa: BLE001 - Pillow is optional here; the PNGs are enough
        pass
    return out
