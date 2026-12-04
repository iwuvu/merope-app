"""Merope's cursor form: while she acts (clicks, types, draws, points) the star morphs into an arrow pointer.

Idle, listening and thinking keep the star with its Milky Way glow (merope/brand.py draw_star, unchanged). This
module holds the pure rules (CursorForm: which form, morph progress, press and ripple timing) and the paint code
(draw_cursor). Pure Qt painting, nothing OS-specific, so the Mac port draws the same pointer.

The arrow's hotspot is its tip, drawn at the painter origin: the Buddy puts the origin at the pen point (or at
the target it points at), never at the star's centre.
"""
import math
import sys

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient

from . import brand
from .brand import mix, qc

# timing and size (seconds, logical px)
CUR = dict(
    morph=0.22,            # star <-> cursor cross-fade
    tail=0.6,              # back to the star this long after the last action ends
    press_in=0.03, press_hold=0.09, press_out=0.07, press_scale=0.9,   # a click: quick press to 0.9 for 90 ms
    ripple_dur=0.48, ripple_r=(3.0, 21.0),
    tilt_k=0.011, tilt_max=13.0, tilt_rate=12.0,                      # degrees per px/s, clamp, smoothing 1/s
    hotspot=(-8.0, -12.0),  # tip relative to the star centre (= -K["pen_off"]): the tip sits on the pen point
    size=1.12,
    session_max=900.0,     # an "act on" never followed by "off" (a crashed main process) lapses after 15 min
)
# states that always show the star, even mid-action (the user is talking)
STAR_STATES = ("listening", "transcribing", "dictation")

# the classic arrow, tip at (0, 0): (x, y, corner radius)
_ARROW = [(0.0, 0.0, 0.7), (0.0, 16.2, 1.3), (4.0, 12.5, 0.9), (6.75, 18.6, 1.1), (9.35, 17.45, 1.1),
          (6.65, 11.45, 0.9), (11.75, 11.45, 1.3)]


def _rounded(points, scale=1.0) -> QPainterPath:
    """Closed polygon with each corner rounded by a quadratic arc of its own radius."""
    pts = [(x * scale, y * scale, r * scale) for x, y, r in points]
    n = len(pts)
    path = QPainterPath()
    for i in range(n):
        px, py, r = pts[i]
        ax, ay, _ = pts[i - 1]
        bx, by, _ = pts[(i + 1) % n]
        da, db = math.hypot(ax - px, ay - py), math.hypot(bx - px, by - py)
        ka, kb = min(r / da, 0.45) if da else 0, min(r / db, 0.45) if db else 0
        s = QPointF(px + (ax - px) * ka, py + (ay - py) * ka)
        e = QPointF(px + (bx - px) * kb, py + (by - py) * kb)
        if i == 0:
            path.moveTo(s)
        else:
            path.lineTo(s)
        path.quadTo(QPointF(px, py), e)
    path.closeSubpath()
    return path


ARROW = _rounded(_ARROW, CUR["size"])
ARROW_CENTRE = QPointF(5.4 * CUR["size"], 11.0 * CUR["size"])   # optical centre of the arrow (glow, morph pivot)


def system_reduced_motion() -> bool:
    """The OS 'reduce motion' setting (Windows: client-area animations off; macOS: Accessibility)."""
    try:
        if sys.platform == "darwin":
            from .plat import mac
            return bool(mac.reduce_motion())
        if sys.platform == "win32":
            import ctypes
            v = ctypes.c_int(1)
            ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)
            return not v.value
    except Exception:  # noqa: BLE001
        pass
    return False


def ease_in_out(u):
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def back_out(u, s=1.6):
    u = min(max(u, 0.0), 1.0) - 1
    return u * u * ((s + 1) * u + s) + 1


class CursorForm:
    """Which form the buddy shows and how far the morph has gone (f: 0 = star, 1 = cursor)."""

    def __init__(self):
        self.f = 0.0
        self.want = False
        self.depth, self.session_t = 0, 0.0          # op "act" on/off (drive, macros)
        self.last_act = -1e9
        self.click_t0 = -1e9
        self.type_until = -1e9
        self.tilt = 0.0

    # ---- events --------------------------------------------------------------------------------------
    def session(self, on, now):
        self.depth = self.depth + 1 if on else max(0, self.depth - 1)
        self.session_t = now
        self.last_act = now

    def click(self, now):
        self.click_t0 = self.last_act = now

    def typing(self, now, dur=0.6):
        self.type_until = max(self.type_until, now + max(0.2, min(float(dur or 0.6), 20.0)))
        self.last_act = now

    def in_session(self, now):
        if self.depth and now - self.session_t > CUR["session_max"]:
            self.depth = 0
        return self.depth > 0

    # ---- rules ---------------------------------------------------------------------------------------
    def step(self, now, dt, raw, state="idle", enabled=True, reduced=False):
        """raw: something is acting this frame (the pen draws, a pointing flight, a drive or macro runs).
        Returns the morph progress f."""
        if not enabled or state in STAR_STATES:
            self.last_act, self.type_until = -1e9, -1e9
            want = False
        else:
            busy = raw or self.in_session(now) or now < self.type_until
            if busy:
                self.last_act = now
            want = now - self.last_act < CUR["tail"]
        self.want = want
        goal = 1.0 if want else 0.0
        if reduced:
            self.f = goal
        elif self.f != goal:
            d = dt / CUR["morph"]
            self.f = min(goal, self.f + d) if goal > self.f else max(goal, self.f - d)
        return self.f

    def eased(self):
        return ease_in_out(self.f)

    def steer(self, vx, dt, reduced=False):
        """Lean into horizontal motion (degrees, clockwise when moving right)."""
        goal = 0.0 if reduced else max(-CUR["tilt_max"], min(CUR["tilt_max"], vx * CUR["tilt_k"]))
        self.tilt += (goal - self.tilt) * (1 - math.exp(-CUR["tilt_rate"] * max(dt, 0.0)))
        return self.tilt

    def press(self, now, reduced=False):
        """Scale of the arrow from the last click: 1 -> 0.9 quickly, held, then back."""
        if reduced:
            return 1.0
        u = now - self.click_t0
        a, h, o, s = CUR["press_in"], CUR["press_hold"], CUR["press_out"], CUR["press_scale"]
        if u < 0:
            return 1.0
        if u < a:
            return 1 - (1 - s) * u / a
        if u < h:
            return s
        if u < h + o:
            return s + (1 - s) * ease_in_out((u - h) / o)
        return 1.0

    def ripple(self, now, reduced=False):
        """0..1 progress of the click ripple ring, or None."""
        if reduced:
            return None
        u = (now - self.click_t0) / CUR["ripple_dur"]
        return u if 0 <= u < 1 else None

    def typing_on(self, now):
        return now < self.type_until


# ---------------------------------------------------------------------------------------------- paint
def _blur_cached():
    from .fx import blurred   # lazy: fx imports this module
    return blurred


def draw_cursor(p: QPainter, color: QColor, *, scale=1.0, tilt=0.0, alpha=1.0, glow=1.0, dpr=1.0,
                ripple=None, typing=None, blink=1.0):
    """The arrow with its tip on the painter origin: glow, drop shadow, star-coloured body, white rim.
    ripple: 0..1 click ring at the tip. typing: None or 0..1 appearance of the caret beside the arrow."""
    if alpha <= 0.003:
        return
    blurred = _blur_cached()
    p.save()
    p.setOpacity(p.opacity() * alpha)
    p.setPen(Qt.NoPen)
    if ripple is not None:   # the ring stays upright and unscaled at the tip
        e = 1 - (1 - ripple) ** 3
        r = CUR["ripple_r"][0] + (CUR["ripple_r"][1] - CUR["ripple_r"][0]) * e
        a = (1 - ripple) ** 1.4
        p.setBrush(qc(color, 0.16 * a))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(qc(mix(QColor(color), qc(brand.NEBULA_VIOLET), 0.3), 0.95 * a), 2.2 * (1 - 0.45 * e)))
        p.drawEllipse(QPointF(0, 0), r, r)
        p.setPen(QPen(qc(brand.STAR_CORE, 0.7 * a), 1.0))
        p.drawEllipse(QPointF(0, 0), r * 0.62, r * 0.62)
        p.setPen(Qt.NoPen)
    p.rotate(tilt)
    p.scale(scale, scale)
    c = ARROW_CENTRE
    if glow > 0:   # the star's nebula palette: colour core, violet veil
        rad = 19.0 * glow
        g = QRadialGradient(c, rad)
        g.setColorAt(0.0, qc(color, 0.42))
        g.setColorAt(0.35, qc(color, 0.18))
        g.setColorAt(0.7, qc(brand.NEBULA_VIOLET, 0.08))
        g.setColorAt(1.0, qc(brand.NEBULA_VIOLET, 0.0))
        p.setBrush(g)
        p.drawEllipse(c, rad, rad)
        img, off = blurred(ARROW, qc(color, 0.55), 3.2, dpr)
        p.drawImage(off, img)
    # drop shadow, a little down and right
    img, off = blurred(ARROW, QColor(8, 10, 30, 120), 1.6, dpr)
    p.drawImage(off + QPointF(0.5, 1.4), img)
    # body: white-hot at the tip, the star colour through the middle, a breath of violet at the tail
    col = QColor(color)
    body = QLinearGradient(QPointF(0, 0), QPointF(8.5, 20.0))
    body.setColorAt(0.0, mix(col, qc(brand.STAR_CORE), 0.45))
    body.setColorAt(0.4, col)
    body.setColorAt(1.0, mix(col, qc(brand.NEBULA_VIOLET), 0.38))
    # a night hairline outside the white rim keeps the edge crisp on white pages
    p.strokePath(ARROW, QPen(qc(brand.NIGHT, 0.42), 2.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(body)
    p.setPen(QPen(qc("#FFFFFF", 0.96), 1.45, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.drawPath(ARROW)
    # a soft inner highlight along the left edge
    p.setPen(QPen(qc("#FFFFFF", 0.35), 0.8, Qt.SolidLine, Qt.RoundCap))
    s = CUR["size"]
    p.drawLine(QPointF(1.35 * s, 3.2 * s), QPointF(1.35 * s, 12.0 * s))
    # her light: a tiny white-hot point at the hotspot
    p.setPen(Qt.NoPen)
    tg = QRadialGradient(QPointF(0.9, 1.6), 2.4)
    tg.setColorAt(0.0, qc("#FFFFFF", 0.95))
    tg.setColorAt(1.0, qc("#FFFFFF", 0.0))
    p.setBrush(tg)
    p.drawEllipse(QPointF(0.9, 1.6), 2.4, 2.4)
    p.restore()
    if typing is not None and typing > 0:
        _caret(p, color, typing * alpha, blink, scale)


def _caret(p, color, a, blink, scale):
    """Typing tick: a small night pill with a blinking I-beam, beside the arrow's tail."""
    p.save()
    p.setOpacity(p.opacity() * a)
    x, y = 15.5 * scale, 13.0 * scale
    pill = QRectF(x, y, 11.0, 17.0)
    p.setPen(QPen(qc(color, 0.75), 1.0))
    p.setBrush(qc(brand.INDIGO, 0.94))
    p.drawRoundedRect(pill, 4.5, 4.5)
    p.setPen(QPen(qc(brand.STAR_CORE, 0.25 + 0.75 * blink), 1.4, Qt.SolidLine, Qt.RoundCap))
    cx = pill.center().x()
    p.drawLine(QPointF(cx, y + 4.0), QPointF(cx, y + 13.0))
    p.setPen(QPen(qc(brand.STAR_CORE, 0.25 + 0.75 * blink), 1.1, Qt.SolidLine, Qt.RoundCap))
    p.drawLine(QPointF(cx - 2.0, y + 3.6), QPointF(cx + 2.0, y + 3.6))
    p.drawLine(QPointF(cx - 2.0, y + 13.4), QPointF(cx + 2.0, y + 13.4))
    p.restore()


def morph_star(e):
    """Star side of the morph at eased progress e: (opacity, scale, rotation degrees). Its points fold in as it
    turns a quarter and shrinks into the arrow."""
    return 1.0 - e, 1.0 - 0.45 * e, 40.0 * e


def morph_cursor(e):
    """Cursor side: (opacity, scale, rotation degrees); it grows out of the star with a small overshoot."""
    return min(1.0, e * 1.25), 0.55 + 0.45 * back_out(e), -18.0 * (1 - e)
