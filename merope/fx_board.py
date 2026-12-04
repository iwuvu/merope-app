"""Merope's explaining pieces: cards to draw on, name pills, step badges, graphs, timelines, flow diagrams, lists,
and the marks that teach on the real screen (frame, connect, check, cross, strike, spotlight, legend, write).

What makes HeyClicky's drawings neat is not the model, it's the pieces (REA of its engine JS, findings/5 and
work/engine/Engine/clicky-draw-pieces.js comments): the model says WHAT (a card titled X, a graph of these values,
these events in order, name this thing) and the pieces do the layout: one look for every mark, names in pills that
never sit on each other, explanations on a card on calm space, graphs and timelines placed by value with their own
labels kept clear, everything drawn stroke by stroke in reading order while its line is spoken. Same idea here,
in Merope's own look and code (no HeyClicky code or assets).

Every piece compiles to Ops (stroke / fill / text / pill) that one BoardMark draws in order with a pen reveal:
strokes grow along their length, words write out letter by letter, fills fade in, pills pop. Two pens:
- screen pen (marks on the real screen): Merope's accent colour with a soft glow, like the existing ring/arrow
- paper pen (anything on a card): a felt pen in ink tones, no glow

Coordinates: like every mark, 0-1000 over the screen. A mark with "in": "<card id>" uses 0-1000 over that card's
writing area instead, so the model can place things on a card it let Merope position ("x" left out -> calm space).
"""
import math
import os
import random
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPainterPath, QPen

TYPES = {"card", "label", "num", "frame", "connect", "check", "cross", "strike", "spotlight", "legend", "write",
         "graph", "plot", "timeline", "flow", "steps", "pill", "sketch", "svg"}

# Merope's ink tones on paper (named the common way so any model gets them right)
TONES = {
    "ink": "#2B2F3A", "grey": "#7D8494", "white": "#FFFFFF", "red": "#E0504F", "coral": "#F07A6A",
    "orange": "#F2913D", "yellow": "#F5C33B", "butter": "#F7D86A", "green": "#3FA866", "mint": "#6FD3A0",
    "teal": "#2AA7A5", "sky": "#5AA8F5", "blue": "#2F6BD8", "violet": "#6E5BD8", "purple": "#8B5CF6",
    "lilac": "#A897F5", "pink": "#EE7FAE", "brown": "#A0673D", "tan": "#D2A777", "starlight": "#9DB8FF",
}
SERIES = ["blue", "red", "green", "orange", "violet", "teal", "pink", "brown"]
PAPER = QColor("#F5F7FC")        # matte cool paper (Merope's starlight, whispered)
PAPER_GRID = QColor(110, 130, 180, 34)
TITLE_BAR = QColor("#E4E9F6")
FRAME = QColor(20, 24, 48, 70)
SCREEN_PEN_W = 3.5
PAPER_PEN_W = 2.6
CARD_PAD = 22.0
TITLE_H = 30.0
CORNER = 12.0

_fonts = {"loaded": False, "hand": "Segoe Print"}


def load_fonts():
    if _fonts["loaded"]:
        return
    _fonts["loaded"] = True
    f = Path(__file__).resolve().parent / "assets" / "fonts" / "PatrickHand-Regular.ttf"
    try:
        fid = QFontDatabase.addApplicationFont(str(f))
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        if fams:
            _fonts["hand"] = fams[0]
    except Exception:  # noqa: BLE001
        pass


def hand(px, bold=False):
    load_fonts()
    f = QFont(_fonts["hand"])
    f.setPixelSize(int(px))
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


def ui(px, weight=QFont.DemiBold):
    f = QFont("Segoe UI Variable Text")
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


def tone(name, default="ink") -> QColor:
    if isinstance(name, QColor):
        return QColor(name)
    s = str(name or default).strip()
    c = QColor(TONES.get(s.lower(), s))
    return c if c.isValid() else QColor(TONES.get(default, default))


def mix(a: QColor, b: QColor, k: float) -> QColor:
    return QColor(round(a.red() + (b.red() - a.red()) * k), round(a.green() + (b.green() - a.green()) * k),
                  round(a.blue() + (b.blue() - a.blue()) * k), round(a.alpha() + (b.alpha() - a.alpha()) * k))


def ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


# ============================================================================================ ops + the mark
class Op:
    __slots__ = ("kind", "t0", "dur", "d")

    def __init__(self, kind, dur, **d):
        self.kind, self.dur, self.d, self.t0 = kind, dur, d, 0.0


def stroke(pts, color, width=PAPER_PEN_W, glow=False, dash=None, rate=1.0):
    pts = [(float(x), float(y)) for x, y in pts]
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    L = cum[-1] or 1.0
    return Op("stroke", min(max(0.16 + L / 1100.0, 0.18), 0.8) * rate, pts=pts, cum=cum, L=L, color=QColor(color),
              width=width, glow=glow, dash=dash)


def fill(path: QPainterPath, color, dur=0.22, outline=None, ow=1.0):
    return Op("fill", dur, path=path, color=QColor(color), outline=QColor(outline) if outline else None, ow=ow)


def text(x, y, words, font, color, anchor="start", outline=None, max_w=None):
    words = str(words)
    fm = QFontMetricsF(font)
    if max_w and fm.horizontalAdvance(words) > max_w:
        words = fm.elidedText(words, Qt.ElideRight, max_w)
    w = fm.horizontalAdvance(words)
    x0 = x - w / 2 if anchor == "middle" else x - w if anchor == "end" else x
    return Op("text", min(0.12 + 0.022 * len(words), 0.8), x=x0, y=y, words=words, font=font, color=QColor(color),
              outline=QColor(outline) if outline else None, w=w)


text_op = text


def pill_op(rect: QRectF, base: QColor, words: str, font=None):
    return Op("pill", 0.24, rect=QRectF(rect), base=QColor(base), words=words, font=font or ui(13))


def schedule(ops, gap=0.0, overlap=0.18):
    """Lay ops out in time one after another (each starts a little before the last ends). Returns total length."""
    t = 0.0
    for op in ops:
        op.t0 = t
        t += op.dur * (1 - overlap) + gap
    return max((op.t0 + op.dur for op in ops), default=0.0)


class BoardMark:
    """A piece: ops drawn in order from `start`. Duck-types fx.Mark (box, progress, erase, gone, animating...)."""
    interactive = False

    def __init__(self, ops, start, box: QRectF | None = None, under=False, sound=True):
        from .fx import Mark  # the canvas expects Mark's scroll-follow fields
        self._mark = Mark(start, schedule(ops) or 0.2)
        self.ops = ops
        self.rect = QRectF(box) if box is not None else _ops_box(ops)
        self.under = under          # drawn before other marks (spotlight, cards)
        self.sound = sound
        # the star cursor rides the pen tip in the colour of the ink being drawn
        self.color = next((QColor(op.d["color"]) for op in ops if op.kind == "stroke"), QColor("#9DB8FF"))

    def __getattr__(self, name):    # start, dur, erase_at, off, group, ... live on the inner Mark
        return getattr(self._mark, name)

    def __setattr__(self, name, value):
        if name in ("_mark", "ops", "rect", "under", "sound", "color"):
            object.__setattr__(self, name, value)
        else:
            setattr(self._mark, name, value)

    def box(self):
        return QRectF(self.rect) if self.rect is not None else None

    def bounds(self):
        return self.rect.adjusted(-24, -24, 24, 24) if self.rect is not None else None

    def tip(self, now):
        # the pen tip of the stroke being drawn (the star cursor rides it)
        if self.erase_at is not None:
            return None
        t = now - self.start
        for op in self.ops:
            if op.kind == "stroke" and op.t0 <= t < op.t0 + op.dur:
                return _partial(op, ease((t - op.t0) / op.dur))[1]
        return None

    def paint(self, p: QPainter, now, dpr):
        t = now - self.start
        if t < 0:
            return
        alpha = self.erase_alpha(now)
        if alpha <= 0.003:
            return
        p.save()
        p.setOpacity(p.opacity() * alpha)
        for op in self.ops:
            f = (t - op.t0) / op.dur if op.dur > 0 else 1.0
            if f <= 0:
                continue
            _paint_op(p, op, min(1.0, f))
        p.restore()


def _ops_box(ops):
    r = None
    for op in ops:
        d = op.d
        if op.kind == "stroke":
            xs, ys = [q[0] for q in d["pts"]], [q[1] for q in d["pts"]]
            b = QRectF(min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1)
        elif op.kind == "fill":
            b = d["path"].boundingRect()
        elif op.kind == "text":
            fm = QFontMetricsF(d["font"])
            b = QRectF(d["x"], d["y"] - fm.ascent(), d["w"], fm.height())
        elif op.kind == "pill":
            b = d["rect"]
        else:
            continue
        r = b if r is None else r.united(b)
    return r


def _partial(op, f):
    d = op.d
    pts, cum, L = d["pts"], d["cum"], d["L"]
    target = L * f
    path = QPainterPath(QPointF(*pts[0]))
    tip = pts[0]
    for i in range(1, len(pts)):
        if cum[i] <= target:
            path.lineTo(QPointF(*pts[i]))
            tip = pts[i]
        else:
            a, b = pts[i - 1], pts[i]
            seg = cum[i] - cum[i - 1]
            k = (target - cum[i - 1]) / seg if seg else 0
            tip = (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)
            path.lineTo(QPointF(*tip))
            break
    return path, tip


def _paint_op(p: QPainter, op, f):
    d = op.d
    if op.kind == "stroke":
        path = _partial(op, ease(f))[0]
        w, col = d["width"], d["color"]
        if d["glow"]:   # the screen pen: a night under-shadow, a glow in its own colour, the line
            sh = QPen(QColor(9, 12, 36, 70), w + 3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
            p.setPen(sh)
            p.drawPath(path.translated(0, 1))
            halo = QColor(col)
            halo.setAlpha(80)
            p.setPen(QPen(halo, w + 7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        pen = QPen(col, w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        if d["dash"]:
            pen.setDashPattern([x / max(w, 0.5) for x in d["dash"]])
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    elif op.kind == "fill":
        c = QColor(d["color"])
        c.setAlphaF(c.alphaF() * ease(f))
        p.setPen(Qt.NoPen if d["outline"] is None else QPen(d["outline"], d["ow"]))
        p.setBrush(c)
        p.drawPath(d["path"])
        p.setBrush(Qt.NoBrush)
    elif op.kind == "text":
        n = max(1, int(round(len(d["words"]) * f)))
        path = QPainterPath()
        path.addText(d["x"], d["y"], d["font"], d["words"][:n])
        if d["outline"] is not None:
            p.setPen(QPen(d["outline"], 4.5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(d["color"])
        p.drawPath(path)
        p.setBrush(Qt.NoBrush)
    elif op.kind == "pill":
        _paint_pill(p, d["rect"], d["base"], d["words"], d["font"], ease(f))


def _paint_pill(p, rect: QRectF, base: QColor, words, font, k):
    """Merope's gel pill: a pastel plate of the accent, lighter at the top, a gloss, a darker rim, dark words."""
    s = 0.85 + 0.15 * k
    c = rect.center()
    r = QRectF(c.x() - rect.width() * s / 2, c.y() - rect.height() * s / 2, rect.width() * s, rect.height() * s)
    rad = r.height() / 2
    p.save()
    p.setOpacity(p.opacity() * min(1.0, k * 1.6))
    sh = QColor(9, 12, 36, 60)
    p.setPen(Qt.NoPen)
    p.setBrush(sh)
    p.drawRoundedRect(r.translated(0, 1.5), rad, rad)
    pastel = mix(base, QColor("#FFFFFF"), 0.62)
    p.setBrush(pastel)
    p.setPen(QPen(mix(base, QColor("#0B1030"), 0.35), 1.2))
    p.drawRoundedRect(r, rad, rad)
    gloss = QColor(255, 255, 255, 120)
    p.setPen(Qt.NoPen)
    p.setBrush(gloss)
    g = QRectF(r.left() + rad * 0.6, r.top() + 2, r.width() - rad * 1.2, r.height() * 0.36)
    p.drawRoundedRect(g, g.height() / 2, g.height() / 2)
    p.setPen(QColor("#141833"))
    p.setFont(font)
    p.drawText(r, Qt.AlignCenter, words)
    p.restore()


# ============================================================================================ shape helpers
def wobble(pts, rng, amt=0.8, step=18.0):
    """Subdivide and add a gentle low-frequency wobble so pen lines look drawn, not ruled."""
    out = []
    ph, fr = rng.uniform(0, 6.28), rng.uniform(0.6, 1.2)
    acc = 0.0
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        n = max(1, int(L / step))
        nx, ny = (-(b[1] - a[1]) / (L or 1), (b[0] - a[0]) / (L or 1))
        for i in range(n):
            t = i / n
            off = amt * math.sin(ph + (acc + L * t) / 60.0 * fr)
            out.append((a[0] + (b[0] - a[0]) * t + nx * off, a[1] + (b[1] - a[1]) * t + ny * off))
        acc += L
    out.append(pts[-1])
    return out


def rounded_rect_pts(r: QRectF, rad, n=6):
    rad = min(rad, r.width() / 2, r.height() / 2)
    pts = []
    corners = [(r.right() - rad, r.top() + rad, -90), (r.right() - rad, r.bottom() - rad, 0),
               (r.left() + rad, r.bottom() - rad, 90), (r.left() + rad, r.top() + rad, 180)]
    pts.append((r.left() + rad, r.top()))
    for cx, cy, a0 in corners:
        for i in range(n + 1):
            a = math.radians(a0 + 90 * i / n)
            pts.append((cx + rad * math.cos(a), cy + rad * math.sin(a)))
    pts.append((r.left() + rad, r.top()))
    return pts


def arrow_head(tip, frm, size=14.0, spread=math.pi / 7):
    ang = math.atan2(tip[1] - frm[1], tip[0] - frm[0])
    return [(tip[0] - size * math.cos(ang - spread), tip[1] - size * math.sin(ang - spread)), tip,
            (tip[0] - size * math.cos(ang + spread), tip[1] - size * math.sin(ang + spread))]


def bow(a, b, k=0.18, n=24):
    """A gentle curve from a to b, bowed to one side by k of its length."""
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    L = math.dist(a, b) or 1
    nx, ny = -(b[1] - a[1]) / L, (b[0] - a[0]) / L
    c = (mx + nx * L * k, my + ny * L * k)
    return [((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * c[0] + t * t * b[0],
             (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * c[1] + t * t * b[1]) for t in (i / n for i in range(n + 1))]


def nice_ticks(lo, hi, n=5):
    span = (hi - lo) or 1.0
    raw = span / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw), default=raw)
    first = math.ceil(lo / step) * step
    out, v = [], first
    while v <= hi + step * 1e-6 and len(out) < 20:
        out.append(round(v, 10))
        v += step
    return out


def fmt(v):
    if abs(v - round(v)) < 1e-9:
        return f"{int(round(v))}"
    return f"{v:.2f}".rstrip("0").rstrip(".")


def wrap(words, font, max_w, max_lines=3):
    fm = QFontMetricsF(font)
    lines, cur = [], ""
    toks = []
    for w in str(words).split():   # a word longer than the line is broken (with a hyphen) instead of overflowing
        while fm.horizontalAdvance(w) > max_w and len(w) > 4:
            k = len(w) - 1
            while k > 2 and fm.horizontalAdvance(w[:k] + "-") > max_w:
                k -= 1
            toks.append(w[:k] + "-")
            w = w[k:]
        toks.append(w)
    for w in toks:
        t = (cur + " " + w).strip()
        if cur and fm.horizontalAdvance(t) > max_w:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = fm.elidedText(lines[-1] + " …", Qt.ElideRight, max_w)
    return lines


# ============================================================================================ context
class Ctx:
    """What a piece needs from the canvas: size, the 0-1000 mapping, cards on it, pills placed, the accent."""

    def __init__(self, canvas, m, rng):
        self.c, self.m, self.rng = canvas, m, rng
        self.W, self.H = float(canvas.width()), float(canvas.height())
        self.accent = QColor(m.get("color") or canvas.fx.color.name())
        if not self.accent.isValid():
            self.accent = QColor(canvas.fx.color)
        reg = canvas.__dict__.setdefault("_board", {"cards": {}, "graphs": {}, "pills": [], "rings": [], "solid": []})
        reg.setdefault("solid", [])
        self.cards, self.graphs, self.pills, self.rings = reg["cards"], reg["graphs"], reg["pills"], reg["rings"]
        self.solid = reg["solid"]   # graphs, flows, timelines: free words step clear of them
        self.area = self.cards.get(str(m.get("in") or "")) if m.get("in") else None
        self.on_paper = self.area is not None

    # map a 0-1000 point (screen, or the card's writing area when "in" names a card)
    def xy(self, x, y):
        if self.area is not None:
            a = self.area
            return a.left() + float(x) / 1000 * a.width(), a.top() + float(y) / 1000 * a.height()
        return float(x) / 1000 * self.W, float(y) / 1000 * self.H

    def rect(self, x, y, w, h):
        x0, y0 = self.xy(x, y)
        x1, y1 = self.xy(float(x) + float(w), float(y) + float(h))
        return QRectF(x0, y0, x1 - x0, y1 - y0)

    def mrect(self, m=None, default=(250, 200, 500, 500)):
        m = m or self.m
        dx, dy, dw, dh = default
        return self.rect(m.get("x", dx), m.get("y", dy), m.get("w", dw), m.get("h", dh))

    def pen(self, color=None):
        """(colour, width, glow) of the pen for this mark: felt pen on paper, glowing screen pen elsewhere."""
        if self.on_paper:
            return tone(color or "ink"), PAPER_PEN_W, False
        return (tone(color) if color else QColor(self.accent)), SCREEN_PEN_W, True

    def words_color(self):
        return (tone("ink"), None) if self.on_paper else (QColor("#FFFFFF"), QColor(9, 12, 36, 220))


# ============================================================================================ pill placement
def place_pill(ctx: Ctx, target: QRectF, words: str, font=None, prefer=None):
    """A name pill beside target: above, below, right, left (first that fits on screen without touching another
    pill or another ring); the plain spot above when nothing fits."""
    font = font or ui(13)
    fm = QFontMetricsF(font)
    w, h = fm.horizontalAdvance(words) + 22, fm.height() + 9
    gap = 8.0
    c = target.center()
    cands = {"above": QRectF(c.x() - w / 2, target.top() - gap - h, w, h),
             "below": QRectF(c.x() - w / 2, target.bottom() + gap, w, h),
             "right": QRectF(target.right() + gap, c.y() - h / 2, w, h),
             "left": QRectF(target.left() - gap - w, c.y() - h / 2, w, h)}
    order = ([prefer] if prefer in cands else []) + [k for k in ("above", "below", "right", "left") if k != prefer]
    bounds = QRectF(6, 6, ctx.W - 12, ctx.H - 12)
    for k in order:
        r = cands[k]
        if not bounds.contains(r):
            continue
        if any(r.adjusted(-4, -4, 4, 4).intersects(q) for q in ctx.pills):
            continue
        if any(r.intersects(q) for q in ctx.rings if q != target):
            continue
        if any(r.intersects(q) for q in ctx.solid) or any(r.intersects(q) for k, q in ctx.cards.items() if k != "_last"):
            continue
        ctx.pills.append(r)
        return r
    r = cands["above"]
    r.moveLeft(min(max(r.left(), 6), ctx.W - w - 6))
    r.moveTop(max(6, r.top()))
    while any(r.intersects(q) for q in ctx.pills) and r.bottom() < ctx.H - 10:
        r.translate(0, h + 4)
    ctx.pills.append(r)
    return r


# ============================================================================================ the pieces
def build(canvas, m: dict, start: float, rng: random.Random) -> list:
    """The BoardMarks for mark m (empty when it can't be drawn)."""
    ctx = Ctx(canvas, m, rng)
    fn = _PIECES.get(m.get("type"))
    if fn is None:
        return []
    out = fn(ctx, m, start)
    out = [x for x in (out if isinstance(out, list) else [out]) if x is not None]
    pace(out, start, m.get("pace_s"), faster=m.get("type") != "svg")   # svg fits itself (fx_svg FIT_FAST)
    return out


PACE_MAX = 4.0   # never slower than 4x the natural pen speed (a long sentence over one small label)
PACE_MIN = 0.4   # never faster than 2.5x it (a big piece on a few quick words still reads as drawn, not popped)


def pace(marks, start, pace_s, faster=True):
    """Fit the pen time of a piece's BoardMarks to pace_s seconds (the time until the next word it waits for, see
    merope/wordsync.py), so the drawing grows in step with the voice: slower down to PACE_MAX, faster down to
    PACE_MIN of the natural speed; within 10% it's left alone."""
    try:
        target = float(pace_s or 0)
    except (TypeError, ValueError):
        return
    if target <= 0 or not marks:
        return
    end = max(bm.start + bm.dur for bm in marks)
    natural = end - start
    if natural <= 0.05 or natural * 0.9 <= target <= natural * 1.1 or (target < natural and not faster):
        return
    k = max(PACE_MIN, min(PACE_MAX, target / natural))
    retime(marks, start, k)


def retime(marks, start, k):
    """Scale the timing of marks (anything with start/dur, BoardMarks with their ops) by k around `start`."""
    seen = set()
    for bm in marks:
        bm.start = start + (bm.start - start) * k
        bm.dur = bm.dur * k
        for op in getattr(bm, "ops", ()):
            if id(op) in seen:
                continue
            seen.add(id(op))
            op.t0 *= k
            op.dur *= k


def label_for(ctx: Ctx, target: QRectF, words, start, prefer=None):
    """The pill that names a mark (used by ring/box/frame/point "label")."""
    if not str(words or "").strip():
        return None
    words = str(words).strip()[:40]
    ctx.rings.append(QRectF(target))
    r = place_pill(ctx, target, words, prefer=prefer)
    return BoardMark([pill_op(r, ctx.accent, words)], start, r)


def p_label(ctx, m, start):
    words = str(m.get("text") or m.get("label") or "").strip()[:40]
    if not words:
        return None
    if isinstance(m.get("for"), list) and len(m["for"]) == 4:
        tgt = ctx.rect(*m["for"])
        return label_for(ctx, tgt, words, start, m.get("side"))
    x, y = ctx.xy(m.get("x", 500), m.get("y", 500))
    font = ui(13)
    fm = QFontMetricsF(font)
    w, h = fm.horizontalAdvance(words) + 22, fm.height() + 9
    r = QRectF(x - w / 2 if m.get("anchor", "middle") == "middle" else x, y - h / 2, w, h)
    while any(r.adjusted(-3, -3, 3, 3).intersects(q) for q in ctx.pills) and r.bottom() < ctx.H:
        r.translate(0, h + 4)
    ctx.pills.append(r)
    return BoardMark([pill_op(r, tone(m.get("color")) if m.get("color") else ctx.accent, words)], start, r)


p_pill = p_label


def p_num(ctx, m, start):
    x, y = ctx.xy(m.get("x", 500), m.get("y", 500))
    n = str(m.get("n", m.get("text", "1")))[:3]
    r = 13.0 if len(n) == 1 else 15.0
    base = tone(m.get("color")) if m.get("color") else ctx.accent
    disc = QPainterPath()
    disc.addEllipse(QPointF(x, y), r, r)
    rim = mix(base, QColor("#0B1030"), 0.35)
    ops = [fill(disc, base, 0.2, outline=rim, ow=1.4)]
    gl = QPainterPath()
    gl.addEllipse(QRectF(x - r * 0.62, y - r * 0.86, r * 1.24, r * 0.7))
    ops.append(fill(gl, QColor(255, 255, 255, 90), 0.1))
    ops.append(text(x, y + 5.5, n, ui(15, QFont.Bold), QColor("#FFFFFF"), "middle"))
    return BoardMark(ops, start, QRectF(x - r, y - r, 2 * r, 2 * r))


def p_frame(ctx, m, start):
    r = ctx.mrect(m)
    col, w, glow = ctx.pen(m.get("color"))
    rad = float(m.get("r", 10))
    tint = QColor(col)
    tint.setAlpha(18)
    path = QPainterPath()
    path.addRoundedRect(r, rad, rad)
    ops = [fill(path, tint, 0.3), stroke(rounded_rect_pts(r, rad), col, 2.4, glow, dash=[9, 7], rate=1.2)]
    out = [BoardMark(ops, start, r)]
    lab = label_for(ctx, r, m.get("label"), start + out[0].dur * 0.8, "above") if m.get("label") else None
    return out + ([lab] if lab else [])


def p_connect(ctx, m, start):
    a = ctx.xy(*m.get("from", [400, 500]))
    b = ctx.xy(*m.get("to", [600, 500]))
    col, w, glow = ctx.pen(m.get("color"))
    pts = bow(a, b, float(m.get("bend", 0.16)))
    head = arrow_head(pts[-1], pts[-4], 15.0 if not ctx.on_paper else 12.0)
    ops = [stroke(pts, col, w, glow), stroke(head, col, w, glow, rate=0.5)]
    out = [BoardMark(ops, start)]
    if m.get("label"):
        mid = pts[len(pts) // 2]
        if ctx.on_paper:
            out.append(BoardMark([text(mid[0], mid[1] - 8, str(m["label"])[:30], hand(20), tone(m.get("color") or "ink"),
                                       "middle")], start + out[0].dur * 0.7))
        else:
            out.append(label_for(ctx, QRectF(mid[0] - 2, mid[1] - 2, 4, 4), m["label"], start + out[0].dur * 0.7))
    return out


def p_check(ctx, m, start):
    x, y = ctx.xy(m.get("x", 500), m.get("y", 500))
    s = float(m.get("size", 14))
    col = tone(m.get("color") or "green")
    _, w, glow = ctx.pen()
    pts = wobble([(x - s, y), (x - s * 0.3, y + s * 0.75), (x + s, y - s * 0.9)], ctx.rng, 0.4, 6)
    return BoardMark([stroke(pts, col, w + 0.6, glow)], start)


def p_cross(ctx, m, start):
    x, y = ctx.xy(m.get("x", 500), m.get("y", 500))
    s = float(m.get("size", 12))
    col = tone(m.get("color") or "red")
    _, w, glow = ctx.pen()
    return BoardMark([stroke([(x - s, y - s), (x + s, y + s)], col, w + 0.6, glow),
                      stroke([(x + s, y - s), (x - s, y + s)], col, w + 0.6, glow)], start)


def p_strike(ctx, m, start):
    a = ctx.xy(m.get("x1", m.get("x", 400)), m.get("y", 500))
    b = ctx.xy(m.get("x2", float(m.get("x", 400)) + float(m.get("w", 200))), m.get("y", 500))
    col = tone(m.get("color") or "red")
    _, w, glow = ctx.pen()
    return BoardMark([stroke(wobble([a, b], ctx.rng, 0.9), col, w, glow)], start)


def p_spotlight(ctx, m, start):
    whole = QPainterPath()
    whole.addRect(QRectF(0, 0, ctx.W, ctx.H))
    if all(k in m for k in ("x", "y", "w", "h")):
        r = ctx.mrect(m).adjusted(-10, -10, 10, 10)
        hole = QPainterPath()
        hole.addRoundedRect(r, 14, 14)
        whole = whole.subtracted(hole)
    mk = BoardMark([fill(whole, QColor(6, 8, 22, 150), 0.45)], start, QRectF(0, 0, ctx.W, ctx.H), under=True,
                   sound=False)
    return mk


def p_legend(ctx, m, start):
    x, y = ctx.xy(m.get("x", 100), m.get("y", 900))
    items = [i for i in (m.get("items") or []) if isinstance(i, (list, tuple)) and len(i) >= 2][:8]
    font = hand(18) if ctx.on_paper else ui(13)
    col, _ = ctx.words_color()
    if ctx.on_paper:
        col = tone("grey")
    ops, cx = [], x
    fm = QFontMetricsF(font)
    for t, words in items:
        d = QPainterPath()
        d.addEllipse(QPointF(cx + 6, y - fm.ascent() * 0.35), 6, 6)
        ops.append(fill(d, tone(t), 0.12))
        ops.append(text(cx + 18, y, str(words)[:24], font, col, outline=None if ctx.on_paper else QColor(9, 12, 36, 200)))
        cx += 18 + fm.horizontalAdvance(str(words)[:24]) + 22
    return BoardMark(ops, start) if ops else None


def p_write(ctx, m, start):
    x, y = ctx.xy(m.get("x", 500), m.get("y", 500))
    size = float(m.get("size", 26 if not ctx.on_paper else 24))
    font = hand(size, bool(m.get("bold")))
    col, outline = ctx.words_color()
    if m.get("color"):
        col = tone(m["color"])
    max_w = float(m.get("max_w", 0)) / 1000 * (ctx.area.width() if ctx.area else ctx.W) if m.get("max_w") else None
    lines = wrap(m.get("text", ""), font, max_w or 10_000, 4)
    lh = QFontMetricsF(font).height() * 1.05
    y = _clear_of(ctx, x, y, font, lines, lh, m.get("anchor", "start"))
    if ctx.area is None:   # on the screen: stay above the caption band at the bottom
        y = min(y, ctx.H * 0.84 - (len(lines) - 1) * lh - QFontMetricsF(font).descent())
    ops = [text(x, y + i * lh, ln, font, col, m.get("anchor", "start"), outline) for i, ln in enumerate(lines)]
    if m.get("highlight"):
        fm = QFontMetricsF(font)
        w = max(fm.horizontalAdvance(ln) for ln in lines) if lines else 0
        x0 = x - w / 2 if m.get("anchor") == "middle" else x - w if m.get("anchor") == "end" else x
        hp = QPainterPath()
        hp.addRoundedRect(QRectF(x0 - 6, y - fm.ascent() * 0.7, w + 12, fm.ascent() * 0.9 + (len(lines) - 1) * lh), 4, 4)
        hc = tone(m["highlight"] if isinstance(m["highlight"], str) else "yellow")
        hc.setAlpha(110)
        ops.insert(0, fill(hp, hc, 0.25))
    return BoardMark(ops, start)


# ---------------------------------------------------------------------------------------------- card
def _clear_of(ctx, x, y, font, lines, lh, anchor):
    """Free words that would land on a graph, flow or timeline move just below it (or above, if below is off
    the card / screen): HeyClicky's layout check nudges piled-up boxes the same way."""
    fm = QFontMetricsF(font)
    w = max((fm.horizontalAdvance(ln) for ln in lines), default=0)
    x0 = x - w / 2 if anchor == "middle" else x - w if anchor == "end" else x
    limit = ctx.area if ctx.area is not None else QRectF(0, 0, ctx.W, ctx.H)
    for _ in range(4):
        r = QRectF(x0 - 4, y - fm.ascent() - 4, w + 8, fm.height() + (len(lines) - 1) * lh + 8)
        hit = next((q for q in ctx.solid if q.intersects(r)), None)
        if hit is None:
            return y
        below = hit.bottom() + fm.ascent() + 10
        if below + (len(lines) - 1) * lh < limit.bottom() + 30:
            y = below
        else:
            y = hit.top() - 10 - (len(lines) - 1) * lh - fm.descent()
    return y


def p_card(ctx, m, start):
    r = ctx.mrect(m, default=(520, 120, 440, 640))
    r = QRectF(max(8, r.left()), max(8, r.top()), min(r.width(), ctx.W - 16), min(r.height(), ctx.H - 16))
    if r.right() > ctx.W - 8:
        r.moveRight(ctx.W - 8)
    if r.bottom() > ctx.H - 8:
        r.moveBottom(ctx.H - 8)
    ops = []
    # shadow, frame, title bar, board
    for i, a in enumerate((26, 18, 10)):
        sh = QPainterPath()
        sh.addRoundedRect(r.adjusted(-2 - i * 2, 2 + i * 2, 2 + i * 2, 6 + i * 3), CORNER + i * 2, CORNER + i * 2)
        ops.append(fill(sh, QColor(0, 0, 0, a), 0.18))
    body = QPainterPath()
    body.addRoundedRect(r, CORNER, CORNER)
    paper = mix(PAPER, QColor(ctx.accent), 0.05)
    ops.append(fill(body, paper, 0.25, outline=FRAME, ow=1.0))
    bar = QPainterPath()
    bar.addRoundedRect(QRectF(r.left(), r.top(), r.width(), TITLE_H + CORNER), CORNER, CORNER)
    bar = bar.intersected(_rect_path(QRectF(r.left(), r.top(), r.width(), TITLE_H)))
    ops.append(fill(bar, mix(TITLE_BAR, QColor(ctx.accent), 0.12), 0.18))
    for i, c in enumerate(("#F26B5E", "#F5BE4F", "#5DC861")):
        dot = QPainterPath()
        dot.addEllipse(QPointF(r.left() + 16 + i * 17, r.top() + TITLE_H / 2), 5.5, 5.5)
        ops.append(fill(dot, mix(QColor(c), QColor("#FFFFFF"), 0.15), 0.06))
    title = str(m.get("title") or m.get("heading") or "")[:48]
    if title:
        ops.append(text(r.center().x(), r.top() + TITLE_H / 2 + 5, title, ui(12, QFont.Medium), tone("grey"), "middle",
                        max_w=r.width() - 120))
    board = str(m.get("board", "grid"))
    inner = QRectF(r.left() + 1, r.top() + TITLE_H, r.width() - 2, r.height() - TITLE_H - 1)
    if board in ("grid", "dots"):
        step = 24.0
        gx = inner.left() + step
        grid = []
        while gx < inner.right() - 4:
            if board == "grid":
                grid.append([(gx, inner.top() + 2), (gx, inner.bottom() - 4)])
            gx += step
        gy = inner.top() + step
        while gy < inner.bottom() - 4 and board == "grid":
            grid.append([(inner.left() + 2, gy), (inner.right() - 2, gy)])
            gy += step
        path = QPainterPath()
        for a, b in grid:
            path.moveTo(*a)
            path.lineTo(*b)
        if board == "dots":
            for xx in range(int(inner.left() + step), int(inner.right()), int(step)):
                for yy in range(int(inner.top() + step), int(inner.bottom()), int(step)):
                    path.addEllipse(QPointF(xx, yy), 1.1, 1.1)
        gop = Op("fill", 0.2, path=path, color=QColor(0, 0, 0, 0), outline=PAPER_GRID, ow=1.0)
        ops.append(gop)
    y = inner.top() + CARD_PAD
    heading = str(m.get("heading") or "")
    if heading:
        y += 26
        ops.append(text(inner.left() + CARD_PAD, y, heading, hand(32), tone("ink"), max_w=inner.width() - 2 * CARD_PAD))
        y += 8
    sub = str(m.get("subtitle") or "")
    if sub:
        y += 20
        ops.append(text(inner.left() + CARD_PAD, y, sub, hand(20), tone("grey"), max_w=inner.width() - 2 * CARD_PAD))
        y += 4
    area = QRectF(inner.left() + CARD_PAD, y + (14 if heading or sub else 0), inner.width() - 2 * CARD_PAD,
                  inner.bottom() - CARD_PAD - (y + (14 if heading or sub else 0)))
    cid = str(m.get("id") or "card")
    ctx.cards[cid] = area
    ctx.cards["_last"] = area
    return BoardMark(ops, start, r, under=True)


def _rect_path(r):
    p = QPainterPath()
    p.addRect(r)
    return p


# ---------------------------------------------------------------------------------------------- graph
class Graph:
    def __init__(self, box: QRectF, xr, yr, cats=None):
        self.box, self.xr, self.yr, self.cats = box, xr, yr, cats

    def X(self, v):
        if self.cats:
            n = len(self.cats)
            return self.box.left() + (float(v) + 0.5) / n * self.box.width()
        return self.box.left() + (float(v) - self.xr[0]) / ((self.xr[1] - self.xr[0]) or 1) * self.box.width()

    def Y(self, v):
        return self.box.bottom() - (float(v) - self.yr[0]) / ((self.yr[1] - self.yr[0]) or 1) * self.box.height()

    def at(self, x, y):
        return self.X(x), self.Y(y)


def _num_range(v, default):
    try:
        a, b = float(v[0]), float(v[1])
        return (a, b) if b != a else default
    except (TypeError, ValueError, IndexError):
        return default


def p_graph(ctx, m, start):
    """Axes in data units with nice ticks, then any series/bars/lines/dots it carries (more later via "plot")."""
    outer = ctx.mrect(m, default=(60, 80, 880, 820))
    cats = [str(c)[:32] for c in (m.get("labels") or m.get("categories") or [])][:16] or None
    vals = [v for s in (m.get("series") or []) for v in _series_points(s, cats)]
    bars = m.get("bars")
    bar_vals = [float(v) for v in (bars or []) if isinstance(v, (int, float))]
    lo_y = min([0.0] + [p[1] for p in vals] + bar_vals)
    hi_y = max([1.0] + [p[1] for p in vals] + bar_vals)
    xr = _num_range(m.get("xr"), (min([p[0] for p in vals], default=0.0), max([p[0] for p in vals], default=10.0)))
    if m.get("yr") is None:   # round the range out to nice ticks, so the top tick sits on the axis end
        tk = nice_ticks(lo_y, hi_y * 1.04 if hi_y > 0 else 1.0)
        step = (tk[1] - tk[0]) if len(tk) > 1 else 1.0
        top = tk[-1] if tk and tk[-1] >= hi_y else (tk[-1] + step if tk else 1.0)
        bot = tk[0] if tk and tk[0] <= lo_y else (tk[0] - step if tk else 0.0)
        yr = (min(bot, lo_y), top)
    else:
        yr = _num_range(m.get("yr"), (lo_y, hi_y))
    ink = tone("ink") if ctx.on_paper else QColor("#FFFFFF")
    outline = None if ctx.on_paper else QColor(9, 12, 36, 220)
    small = outer.height() < 220   # a short graph (small screen, short card): tighter type and margins
    tick_f = (hand(14) if small else hand(17)) if ctx.on_paper else ui(11 if small else 12)
    lab_f = (hand(17) if small else hand(21)) if ctx.on_paper else ui(12 if small else 13)
    # leave room for tick numbers (left), the x labels (bottom) and the y label (top)
    tfm = QFontMetricsF(tick_f)
    left = max(tfm.horizontalAdvance(fmt(v)) for v in nice_ticks(*yr)) + 14
    cat_lines = 1
    if cats:   # long category names wrap to two lines in their slot
        slot = (outer.width() - left - 16) / max(1, len(cats))
        cat_lines = max(len(wrap(c, tick_f, max(slot - 6, 30), 2)) for c in cats)
    bottom = (22 if small else 30) + tfm.height() * cat_lines + ((16 if small else 24) if m.get("xlabel") else 0)
    lab_w = max([QFontMetricsF(lab_f).horizontalAdvance(str(sr.get("label"))[:24]) + 14
                 for sr in (m.get("series") or []) if isinstance(sr, dict) and sr.get("label")] + [16])
    box = outer.adjusted(left, (24 if small else 34) if m.get("ylabel") else 14, -lab_w, -bottom)
    if box.height() < 50:   # never a flat line
        box.setTop(box.bottom() - 50)
    g = Graph(box, xr, yr, cats)
    gid = str(m.get("id") or "graph")
    ctx.graphs[gid] = g
    ctx.graphs["_last"] = g
    w = PAPER_PEN_W if ctx.on_paper else 2.4
    ops = []
    if m.get("grid", True):
        gp = QPainterPath()
        for v in nice_ticks(*yr):
            gp.moveTo(box.left(), g.Y(v))
            gp.lineTo(box.right(), g.Y(v))
        ops.append(Op("fill", 0.15, path=gp, color=QColor(0, 0, 0, 0),
                      outline=QColor(120, 130, 160, 60) if ctx.on_paper else QColor(255, 255, 255, 50), ow=1.0))
    y0 = g.Y(0) if yr[0] < 0 < yr[1] else box.bottom()
    wob = (lambda pts: wobble(pts, ctx.rng, 0.45, 20)) if ctx.on_paper else (lambda pts: pts)
    ops.append(stroke(wob([(box.left() - 6, y0), (box.right() + 10, y0)]), ink, w))
    ops.append(stroke(arrow_head((box.right() + 10, y0), (box.left(), y0), 9), ink, w, rate=0.4))
    ops.append(stroke(wob([(box.left(), box.bottom() + 6), (box.left(), box.top() - 10)]), ink, w))
    ops.append(stroke(arrow_head((box.left(), box.top() - 10), (box.left(), box.bottom()), 9), ink, w, rate=0.4))
    for v in nice_ticks(*yr):
        ops.append(text(box.left() - 8, g.Y(v) + 5, fmt(v), tick_f, tone("grey") if ctx.on_paper else ink, "end", outline))
    if cats:
        slot = box.width() / max(1, len(cats))
        for i, c in enumerate(cats):
            for k, ln in enumerate(wrap(c, tick_f, max(slot - 6, 30), 2)):
                ops.append(text(g.X(i), box.bottom() + 22 + k * tfm.height(), ln, tick_f,
                                tone("grey") if ctx.on_paper else ink, "middle", outline))
    else:
        for v in nice_ticks(*xr, n=6):
            ops.append(text(g.X(v), box.bottom() + 22, fmt(v), tick_f, tone("grey") if ctx.on_paper else ink, "middle",
                            outline))
    if m.get("xlabel"):
        ops.append(text(box.right() + 8, box.bottom() + 26 + tfm.height() * cat_lines + 12, str(m["xlabel"])[:30],
                        lab_f, ink, "end", outline, max_w=box.width()))
    if m.get("ylabel"):   # beside the axis arrow, not on it
        ops.append(text(box.left() + 12, box.top() - 12, str(m["ylabel"])[:30], lab_f, ink, "start", outline,
                        max_w=box.width() - 12))
    ctx.solid.append(QRectF(outer))
    out = [BoardMark(ops, start, outer)]
    t = out[0].start + out[0].dur
    more = _plot_ops(ctx, g, m, cats)
    if more:
        out.append(BoardMark(more, t, outer))
    return out


def _series_points(s, cats):
    pts = s.get("points") if isinstance(s, dict) else s
    out = []
    for i, p in enumerate(pts or []):
        try:
            if isinstance(p, (list, tuple)) and len(p) >= 2:
                out.append((float(p[0]), float(p[1])))
            else:
                out.append((float(i), float(p)))
        except (TypeError, ValueError):
            continue
    return out


def _plot_ops(ctx, g: Graph, m, cats):
    ops = []
    ends = []
    pen_w = 3.0 if ctx.on_paper else 3.4
    glow = not ctx.on_paper
    words_out = None if ctx.on_paper else QColor(9, 12, 36, 220)
    lab_f = hand(19) if ctx.on_paper else ui(13)
    for k, s in enumerate(m.get("series") or []):
        pts = _series_points(s, cats)
        if len(pts) < 1:
            continue
        col = tone((s.get("color") if isinstance(s, dict) else None) or SERIES[k % len(SERIES)])
        screen = [g.at(x, y) for x, y in pts]
        if isinstance(s, dict) and s.get("area"):
            ap = QPainterPath(QPointF(screen[0][0], g.box.bottom()))
            for q in screen:
                ap.lineTo(*q)
            ap.lineTo(screen[-1][0], g.box.bottom())
            ap.closeSubpath()
            fc = QColor(col)
            fc.setAlpha(60)
            ops.append(fill(ap, fc, 0.3))
        if len(screen) > 1:
            ops.append(stroke(screen, col, pen_w, glow, rate=1.4))
        if isinstance(s, dict) and (s.get("dots") or len(screen) == 1):
            for q in screen:
                d = QPainterPath()
                d.addEllipse(QPointF(*q), 4.5, 4.5)
                ops.append(fill(d, col, 0.06))
        if isinstance(s, dict) and s.get("label"):
            ends.append((screen[-1], str(s["label"])[:24], col))
    if ends:   # line labels at their ends, pushed apart vertically and kept inside the graph
        lfm = QFontMetricsF(lab_f)
        ends.sort(key=lambda e: e[0][1])
        ys = []
        for (q, words, col) in ends:
            y = q[1] - 6
            if ys and y < ys[-1] + lfm.height():
                y = ys[-1] + lfm.height()
            ys.append(y)
        for (q, words, col), y in zip(ends, ys):
            ops.append(text(max(q[0], g.box.right()) + 8, y + 5, words, lab_f, col, "start", words_out))
    bars = m.get("bars")
    if bars:
        n = len(cats or bars)
        bw = g.box.width() / max(n, 1) * 0.58
        colors = m.get("colors") or []
        for i, v in enumerate(bars):
            try:
                v = float(v)
            except (TypeError, ValueError):
                continue
            x = g.X(i) if cats else g.box.left() + (i + 0.5) / n * g.box.width()
            top, base = g.Y(v), g.Y(max(g.yr[0], 0))
            col = tone(colors[i] if i < len(colors) else (m.get("color") or SERIES[0]))
            bp = QPainterPath()
            bp.addRoundedRect(QRectF(x - bw / 2, min(top, base), bw, abs(base - top)), 4, 4)
            fc = QColor(col)
            fc.setAlpha(190)
            ops.append(fill(bp, fc, 0.22, outline=mix(col, QColor("#000000"), 0.25), ow=1.2))
            if m.get("values", True):
                ops.append(text(x, min(top, base) - 6, fmt(v), lab_f, tone("ink") if ctx.on_paper else QColor("#FFFFFF"),
                                "middle", words_out))
    for h in m.get("hlines") or []:
        try:
            v, words = float(h[0]), str(h[1] if len(h) > 1 else "")
        except (TypeError, ValueError, IndexError):
            continue
        col = tone(h[2] if len(h) > 2 else "grey")
        y = g.Y(v)
        ops.append(stroke([(g.box.left(), y), (g.box.right(), y)], col, 2.0, False, dash=[8, 6]))
        if words:   # at the left end: series usually end on the right, where their own labels go
            ops.append(text(g.box.left() + 8, y - 7, words[:30], lab_f, col, "start", words_out))
    for d in m.get("dots") or []:
        try:
            x, y = float(d[0]), float(d[1])
        except (TypeError, ValueError, IndexError):
            continue
        col = tone(d[3] if len(d) > 3 else "red")
        q = g.at(x, y)
        dp = QPainterPath()
        dp.addEllipse(QPointF(*q), 6, 6)
        ops.append(fill(dp, col, 0.12, outline=QColor("#FFFFFF"), ow=1.5))
        if len(d) > 2 and d[2]:
            ops.append(text(q[0] + 10, q[1] - 10, str(d[2])[:30], lab_f, col, "start", words_out))
    return ops


def p_plot(ctx, m, start):
    """More on a graph already drawn ("graph": its id): series, bars, hlines, dots, beat by beat."""
    g = ctx.graphs.get(str(m.get("graph") or "_last")) or ctx.graphs.get("_last")
    if g is None:
        return None
    ops = _plot_ops(ctx, g, m, g.cats)
    return BoardMark(ops, start, g.box) if ops else None


# ---------------------------------------------------------------------------------------------- timeline
def p_timeline(ctx, m, start):
    """A line of dated events: dots on the line, dates and words alternating above and below, never colliding."""
    x0, y = ctx.xy(m.get("x", 60), m.get("y", 500))
    x1, _ = ctx.xy(float(m.get("x", 60)) + float(m.get("w", 880)), m.get("y", 500))
    evs = []
    for i, e in enumerate(m.get("events") or []):
        if isinstance(e, (list, tuple)) and e:
            evs.append((e[0], str(e[1]) if len(e) > 1 else "", tone(e[2]) if len(e) > 2 else tone("coral")))
        elif isinstance(e, dict):
            evs.append((e.get("date", i), str(e.get("label", "")), tone(e.get("color") or "coral")))
    evs = evs[:14]
    ink = tone("ink") if ctx.on_paper else QColor("#FFFFFF")
    out_c = None if ctx.on_paper else QColor(9, 12, 36, 220)
    date_f = hand(21, True) if ctx.on_paper else ui(14, QFont.Bold)
    word_f = hand(19) if ctx.on_paper else ui(13, QFont.Medium)
    w = PAPER_PEN_W if ctx.on_paper else 3.0
    line = wobble([(x0, y), (x1, y)], ctx.rng, 0.45, 20) if ctx.on_paper else [(x0, y), (x1, y)]
    ops = [stroke(line, ink, w), stroke(arrow_head((x1, y), (x0, y), 10), ink, w, rate=0.4)]
    wfm, dfm = QFontMetricsF(word_f), QFontMetricsF(date_f)

    def inside(x, words, f):   # centred on its mark, but never past the timeline's ends
        half = f.horizontalAdvance(words) / 2
        return min(max(x, x0 + half), x1 - half)
    n = len(evs)
    if n:
        nums = all(isinstance(e[0], (int, float)) for e in evs)
        inset = min(50.0, (x1 - x0) / (2 * n))
        span = (x1 - x0) - 2 * inset - 12
        if nums and n > 1:
            lo, hi = min(e[0] for e in evs), max(e[0] for e in evs)
            xs = [x0 + inset + (e[0] - lo) / ((hi - lo) or 1) * span for e in evs]
        else:
            xs = [x0 + inset + (i * span / (n - 1) if n > 1 else span / 2) for i in range(n)]
        gap = min(90.0, span / max(1, n - 1))
        order = sorted(range(n), key=lambda i: xs[i])
        for k in range(1, n):
            xs[order[k]] = max(xs[order[k]], xs[order[k - 1]] + gap)
        for k in range(n - 2, -1, -1):
            xs[order[k]] = min(xs[order[k]], xs[order[k + 1]] - gap)
        room = (gap * 1.9) if n > 1 else 220
        for i, (date, words, col) in enumerate(evs):
            x = xs[i]
            above = (i % 2 == 0) if m.get("slots", "alternate") == "alternate" else m.get("slots") == "above"
            stem = 34.0
            ops.append(stroke([(x, y), (x, y - stem if above else y + stem)], col, 2.0, False))
            dp = QPainterPath()
            dp.addEllipse(QPointF(x, y), 6, 6)
            ops.append(fill(dp, col, 0.08, outline=QColor("#FFFFFF"), ow=1.5))
            ds = fmt(date) if isinstance(date, (int, float)) else str(date)
            lines = wrap(words, word_f, room, 2)
            fm = QFontMetricsF(word_f)
            if above:
                yy = y - stem - 8
                for ln in reversed(lines):
                    ops.append(text(inside(x, ln, wfm), yy, ln, word_f, ink, "middle", out_c))
                    yy -= fm.height()
                ops.append(text(inside(x, ds, dfm), yy - 2, ds, date_f, col, "middle", out_c))
            else:
                yy = y + stem + 22
                ops.append(text(inside(x, ds, dfm), yy, ds, date_f, col, "middle", out_c))
                for ln in lines:
                    yy += fm.height()
                    ops.append(text(inside(x, ln, wfm), yy, ln, word_f, ink, "middle", out_c))
    mk = BoardMark(ops, start)
    if mk.rect is not None:
        ctx.solid.append(QRectF(mk.rect))
    return mk


# ---------------------------------------------------------------------------------------------- flow diagram
def p_flow(ctx, m, start):
    """Boxes and arrows laid out by merope/flow_layout.py: nodes [{id, text, color, shape box|pill|diamond}],
    edges [[from, to, label?]], dir down|right. Text shrinks until the diagram fits its area; arrows have their
    own ports, travel only through the gaps between layers (back edges round the outside), never through a box."""
    from . import flow_layout as FL
    area = ctx.mrect(m, default=(40, 40, 920, 920))
    nodes = [n for n in (m.get("nodes") or []) if isinstance(n, dict) and n.get("id") is not None][:16]
    if not nodes:
        return None
    ids = [str(n["id"]) for n in nodes]
    by_id = {str(n["id"]): n for n in nodes}
    edges = [(str(e[0]), str(e[1]), str(e[2]) if len(e) > 2 else "") for e in (m.get("edges") or [])
             if isinstance(e, (list, tuple)) and len(e) >= 2 and str(e[0]) in ids and str(e[1]) in ids][:30]
    down = m.get("dir", "down") != "right"
    base_px = 21 if ctx.on_paper else 14
    res, font, fm, wrapped = None, None, None, {}
    best = None
    for px in list(range(int(base_px * 1.6), base_px, -2)) + list(range(base_px, 11, -1)):
        font = hand(px) if ctx.on_paper else ui(px, QFont.DemiBold)
        fm = QFontMetricsF(font)
        max_w = max(90.0, min(210.0 * px / base_px, (area.width() if down else area.width() * 0.3) - 10))
        wrapped = {}

        def measure(text, shape, fm=fm, max_w=max_w, wrapped=wrapped, font=font):
            lines = wrap(text, font, max_w - 24, 3)
            wrapped[text] = lines
            w = max([fm.horizontalAdvance(ln) for ln in lines] + [40.0]) + 28
            h = len(lines) * fm.height() + 16
            if shape == "diamond":     # text sits in the inner half of the rhombus
                return w * 1.45, h * 1.6
            if shape == "pill":
                return w + h * 0.5, h
            return w, h
        res = FL.layout([(i, str(by_id[i].get("text") or i)[:60], str(by_id[i].get("shape") or "box")) for i in ids],
                        edges, measure, area.width(), area.height(), down,
                        gap_u=max(12.0, 18.0 * px / base_px), gap_v=max(22.0, 36.0 * px / base_px))
        if res["fits"]:
            best = (res, font, fm, dict(wrapped))
            break
    if best is not None:
        res, font, fm, wrapped = best
    ox, oy = area.left(), area.top()
    boxes = {i: QRectF(ox + b[0], oy + b[1], b[2], b[3]) for i, b in res["boxes"].items()}
    pen_c = tone("ink") if ctx.on_paper else QColor(ctx.accent)
    glow = not ctx.on_paper
    label_f = hand(max(14, int(font.pixelSize() * 0.85))) if ctx.on_paper else ui(max(11, font.pixelSize() - 2))
    lfm = QFontMetricsF(label_f)
    taken = [QRectF(b) for b in boxes.values()]
    all_segs = [((ox + a[0], oy + a[1]), (ox + b[0], oy + b[1])) for e in res["edges"]
                for a, b in zip(e["pts"], e["pts"][1:])]

    def box_ops(i):
        n, r = by_id[i], boxes[i]
        text = str(n.get("text") or i)[:60]
        col = tone(n.get("color") or ("sky" if ctx.on_paper else "starlight"))
        fc = mix(col, QColor("#FFFFFF"), 0.74 if ctx.on_paper else 0.45)
        fc.setAlpha(240)
        edge_c = mix(col, QColor("#000000"), 0.32)
        shape = n.get("shape", "box")
        path = QPainterPath()
        if shape == "pill":
            path.addRoundedRect(r, r.height() / 2, r.height() / 2)
            outline = rounded_rect_pts(r, r.height() / 2, 8)
        elif shape == "diamond":
            c = r.center()
            pts = [(c.x(), r.top()), (r.right(), c.y()), (c.x(), r.bottom()), (r.left(), c.y()), (c.x(), r.top())]
            path.moveTo(*pts[0])
            for q in pts[1:]:
                path.lineTo(*q)
            outline = pts
        else:
            path.addRoundedRect(r, 9, 9)
            outline = rounded_rect_pts(r, 9, 5)
        ops = [fill(path, fc, 0.16)]
        ops.append(stroke(wobble(outline, ctx.rng, 0.5, 14) if ctx.on_paper else outline, edge_c, 1.8, False, rate=0.6))
        lines = wrapped.get(text) or wrap(text, font, r.width() - 24, 3)
        ty = r.center().y() - (len(lines) * fm.height()) / 2 + fm.ascent()
        for ln in lines:
            ops.append(text_op(r.center().x(), ty, ln, font, QColor("#1C2030"), "middle"))
            ty += fm.height()
        return ops

    def edge_ops(e):
        pts = [(ox + x, oy + y) for x, y in e["pts"]]
        curve = FL.smooth(pts, 12.0)
        if ctx.on_paper:
            curve = wobble(curve, ctx.rng, 0.45, 16)
        tip = curve[-1]
        prev = next((q for q in reversed(curve[:-1]) if math.dist(q, tip) > 4), curve[0])
        ops = [stroke(curve, pen_c, 2.2, glow), stroke(arrow_head(tip, prev, 10), pen_c, 2.2, glow, rate=0.4)]
        if e["label"]:
            words = e["label"][:24]
            w, h = lfm.horizontalAdvance(words) + 6, lfm.height()
            # the clearest spot along the arrow: right of it, else left of it
            L = [0.0]
            for a, b in zip(pts, pts[1:]):
                L.append(L[-1] + math.dist(a, b))
            cands = []
            for frac in (0.5, 0.4, 0.6, 0.3, 0.7, 0.2, 0.8):
                d = L[-1] * frac
                j = next((k for k in range(1, len(L)) if L[k] >= d), len(L) - 1)
                a, b = pts[j - 1], pts[j]
                t = (d - L[j - 1]) / max(L[j] - L[j - 1], 1e-6)
                px_, py_ = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                for dx, dy in ((7, 0), (-7 - w, 0), (16, 0), (-16 - w, 0), (-w / 2, -h - 4), (-w / 2, 6)):
                    cands.append(QRectF(px_ + dx, py_ - h / 2 + (dy if dy else 0) + (h / 2 if dy else 0), w, h))
            # the first spot clear of boxes, labels and arrows; else the one touching the fewest arrows (never a box)
            best_r, best_n = None, 1e9
            for rr in cands:
                if any(rr.intersects(q) for q in taken):
                    continue
                rt = (rr.left(), rr.top(), rr.width(), rr.height())
                n = sum(1 for sa, sb in all_segs if FL.seg_hits_rect(sa, sb, rt, shrink=-1))
                if n < best_n:
                    best_r, best_n = rr, n
                    if n == 0:
                        break
            if best_r is not None:
                taken.append(best_r)
                if best_n and ctx.on_paper:   # on an arrow: a paper-coloured backing keeps it readable
                    bp = QPainterPath()
                    bp.addRoundedRect(best_r.adjusted(-2, 0, 2, 0), 4, 4)
                    ops.append(fill(bp, mix(PAPER, QColor(ctx.accent), 0.05), 0.08))
                ops.append(text_op(best_r.left() + 3, best_r.top() + lfm.ascent(), words, label_f,
                                   tone("grey") if ctx.on_paper else QColor("#FFFFFF"), "start",
                                   None if ctx.on_paper else QColor(9, 12, 36, 220)))
        return ops

    # reading order: each box, then the arrows leaving it
    order = sorted(ids, key=lambda i: ((boxes[i].top(), boxes[i].left()) if down else (boxes[i].left(), boxes[i].top())))
    ops = []
    for i in order:
        ops += box_ops(i)
        for e in res["edges"]:
            if e["a"] == i:
                ops += edge_ops(e)
    mk = BoardMark(ops, start)
    if mk.rect is not None:
        ctx.solid.append(QRectF(mk.rect))
    return mk


# ---------------------------------------------------------------------------------------------- numbered steps
def p_steps(ctx, m, start):
    x, y = ctx.xy(m.get("x", 40), m.get("y", 60))
    items = [str(s) for s in (m.get("items") or [])][:8]
    width = (ctx.area.width() if ctx.area else ctx.W * 0.4) - (x - (ctx.area.left() if ctx.area else 0)) - 40
    limit = (ctx.area.bottom() if ctx.area is not None else ctx.H - 40) - y
    for px in range(23 if ctx.on_paper else 15, 12, -1):   # the whole list fits the card
        font = hand(px) if ctx.on_paper else ui(px, QFont.DemiBold)
        fm = QFontMetricsF(font)
        need = sum(len(wrap(s, font, max(120.0, width), 2)) * fm.height() + 12 for s in items)
        if need <= limit:
            break
    col, outline = ctx.words_color()
    ops = []
    yy = y
    for i, s in enumerate(items):
        lines = wrap(s, font, max(120.0, width), 2)
        cy = yy + fm.ascent() * 0.5
        disc = QPainterPath()
        disc.addEllipse(QPointF(x + 12, cy - 4), 12, 12)
        base = QColor(ctx.accent) if not ctx.on_paper else tone(m.get("color") or "blue")
        ops.append(fill(disc, base, 0.12, outline=mix(base, QColor("#000000"), 0.3), ow=1.2))
        ops.append(text(x + 12, cy + 1, str(i + 1), ui(13, QFont.Bold), QColor("#FFFFFF"), "middle"))
        ty = yy + fm.ascent() * 0.5 + 4
        for ln in lines:
            ops.append(text(x + 34, ty, ln, font, col, "start", outline))
            ty += fm.height()
        yy = ty + 8
    mk = BoardMark(ops, start)
    if mk.rect is not None:
        ctx.solid.append(QRectF(mk.rect))
    return mk


# ---------------------------------------------------------------------------------------------- sketch (a doodle)
SKETCH_GAP = 24.0      # px between sketches placed in a row on their own ("x" left out)


def _sketch_box(ctx, m):
    """The sketch's box: as given, or (x left out) the next slot right of the last sketch, wrapping to a new row
    under it when the card / screen runs out."""
    reg = ctx.c.__dict__["_board"].setdefault("sketches", [])
    on = ctx.area if ctx.area is not None else QRectF(0, 0, ctx.W, ctx.H)
    if "x" in m and "y" in m:
        r = ctx.mrect(m, default=(0, 0, 240, 420))
    else:
        w = float(m.get("w", 230 if ctx.on_paper else 110))
        h = float(m.get("h", 420 if ctx.on_paper else 200))
        r = ctx.rect(0, 0, w, h)
        mine = [q for q in reg if on.contains(q.center())]
        if mine:
            last = mine[-1]
            r.moveTopLeft(QPointF(last.right() + SKETCH_GAP, last.top()))
            if r.right() > on.right() + 1:
                r.moveTopLeft(QPointF(on.left(), max(q.bottom() for q in mine) + SKETCH_GAP))
        else:
            x0, y0 = ctx.xy(m.get("x", 0 if ctx.on_paper else 380), m.get("y", 0 if ctx.on_paper else 300))
            r.moveTopLeft(QPointF(x0, y0))
    reg.append(QRectF(r))
    return r


def _sketch_label(ctx, box: QRectF, words, col):
    """Words under a sketch: handwriting on paper (shrunk, then wrapped to 2 lines, to fit the box's width), a
    name pill on the screen. Returns (ops, height used)."""
    if ctx.on_paper:
        for px in range(int(min(26, max(16, box.height() * 0.11))), 12, -1):
            font = hand(px)
            fm = QFontMetricsF(font)
            if fm.horizontalAdvance(words) <= box.width() - 4:
                lines = [words]
                break
            lines = wrap(words, font, box.width() - 4, 2)
            if len(lines) <= 2 and all(fm.horizontalAdvance(ln) <= box.width() - 4 for ln in lines) and px <= 20:
                break
        fm = QFontMetricsF(font)
        lh = fm.height() * 0.95
        used = lh * len(lines) + 4
        y = box.bottom() - used + fm.ascent()
        ops = [text(box.center().x(), y + i * lh, ln, font, col, "middle", max_w=box.width()) for i, ln in enumerate(lines)]
        return ops, used
    font = ui(13)
    fm = QFontMetricsF(font)
    words = fm.elidedText(words, Qt.ElideRight, max(40.0, box.width() + 60))
    w, h = fm.horizontalAdvance(words) + 22, fm.height() + 9
    r = QRectF(box.center().x() - w / 2, box.bottom() - h, w, h)
    ctx.pills.append(r)
    return [pill_op(r, col, words)], h + 6


def _harm_mark(kind, art: QRectF, col, w, glow, rng):
    """A small symbol over the sketch's top-right corner: cross (a red X), warn (a triangle with !), zap (a bolt),
    drop (a falling drop), arrow (down: less of it), up (more of it), check."""
    s = max(14.0, min(art.width(), art.height()) * 0.30)
    cx, cy = art.right() - s * 0.55, art.top() + s * 0.55
    hs = s / 2
    pw = w + 0.8
    if kind == "cross":
        return [stroke(wobble([(cx - hs, cy - hs), (cx + hs, cy + hs)], rng, 0.5, 8), col, pw + 0.6, glow),
                stroke(wobble([(cx + hs, cy - hs), (cx - hs, cy + hs)], rng, 0.5, 8), col, pw + 0.6, glow)]
    if kind == "warn":
        tri = [(cx, cy - hs), (cx + hs * 1.1, cy + hs * 0.85), (cx - hs * 1.1, cy + hs * 0.85), (cx, cy - hs)]
        tint = QColor(col)
        tint.setAlpha(60)
        path = QPainterPath(QPointF(*tri[0]))
        for q in tri[1:]:
            path.lineTo(QPointF(*q))
        dot = QPainterPath()
        dot.addEllipse(QPointF(cx, cy + hs * 0.55), pw * 0.7, pw * 0.7)
        return [stroke(wobble(tri, rng, 0.4, 8), col, pw, glow), fill(path, tint, 0.12),
                stroke([(cx, cy - hs * 0.4), (cx, cy + hs * 0.25)], col, pw + 0.4, glow, rate=0.5), fill(dot, col, 0.06)]
    if kind == "zap":
        z = [(cx + hs * 0.2, cy - hs), (cx - hs * 0.55, cy + hs * 0.1), (cx + hs * 0.05, cy + hs * 0.1),
             (cx - hs * 0.25, cy + hs), (cx + hs * 0.6, cy - hs * 0.2), (cx, cy - hs * 0.2), (cx + hs * 0.2, cy - hs)]
        tint = QColor(col)
        tint.setAlpha(90)
        path = QPainterPath(QPointF(*z[0]))
        for q in z[1:]:
            path.lineTo(QPointF(*q))
        return [stroke(z, col, pw, glow), fill(path, tint, 0.12)]
    if kind == "drop":
        from . import doodles as DD
        parts = DD.render("blood", (cx - hs, cy - hs, s, s), seed="mark")
        ops = []
        for pt in parts:
            if pt["kind"] == "line":
                ops.append(stroke(pt["pts"], col, pw * pt["w"], glow))
                if pt["wash"]:
                    ops.append(fill(_poly_path(pt["pts"]), _tint(col, 90), 0.12))
        return ops
    if kind in ("arrow", "down", "up"):
        up = kind == "up"
        a, b = ((cx, cy + hs), (cx, cy - hs)) if up else ((cx, cy - hs), (cx, cy + hs))
        return [stroke(wobble([a, b], rng, 0.4, 8), col, pw + 0.4, glow),
                stroke(arrow_head(b, a, hs * 0.8), col, pw + 0.4, glow, rate=0.5)]
    if kind == "check":
        return [stroke(wobble([(cx - hs, cy), (cx - hs * 0.3, cy + hs * 0.75), (cx + hs, cy - hs * 0.9)], rng, 0.4, 6),
                       col, pw + 0.6, glow)]
    return []


def _tint(col, alpha):
    c = QColor(col)
    c.setAlpha(alpha)
    return c


def _poly_path(pts):
    path = QPainterPath(QPointF(*pts[0]))
    for q in pts[1:]:
        path.lineTo(QPointF(*q))
    path.closeSubpath()
    return path


def p_sketch(ctx, m, start):
    """A rough hand-drawn doodle from merope/doodles.py ("of": kidney, ear, fetus, nmj, rbc, ribosome ...), or
    the model's own "paths" (0-1000 inside the box), fitted into the box and drawn stroke by stroke with the pen;
    a label under it and an optional harm "mark" (cross|warn|zap|drop|arrow|up|check) over its corner. A name the
    library doesn't know becomes a labelled rounded box, never an error."""
    from . import doodles as DD
    box = _sketch_box(ctx, m)
    of = str(m.get("of") or m.get("name") or "").strip()[:40]
    label = str(m.get("label") or "").strip()[:40]
    key = DD.resolve(of)
    paths = m.get("paths") if isinstance(m.get("paths"), list) else None
    base = tone(m.get("color") or (DD.D[key][0] if key else "ink"))
    if ctx.on_paper:
        line_c = mix(base, tone("ink"), 0.22) if base != tone("ink") else tone("ink")
        ink_c, glow, pw = tone("ink"), False, PAPER_PEN_W
    else:
        line_c = tone(m["color"]) if m.get("color") else QColor(ctx.accent)
        ink_c, glow, pw = line_c, True, SCREEN_PEN_W - 0.5
    lab_ops, used = _sketch_label(ctx, box, label, mix(base, tone("ink"), 0.5) if ctx.on_paper else base) \
        if label else ([], 0.0)
    art = QRectF(box.left(), box.top(), box.width(), max(20.0, box.height() - used - (6 if label else 0)))
    rect = (art.left(), art.top(), art.width(), art.height())
    seed = int(m.get("seed", 0)) if str(m.get("seed", "0")).lstrip("-").isdigit() else 0
    parts = DD.render(key, rect, seed=seed) if key else None
    ops = []
    if parts is None and paths:
        parts = DD.freehand(paths, rect, seed=seed)
    elif parts is not None and paths:
        parts = parts + DD.freehand(paths, rect, seed=seed)
    if parts is None:   # unknown: a hand-drawn rounded box with the name written in it
        bw, bh = min(art.width(), art.height() * 1.4), min(art.height(), art.width() / 1.4)
        r = QRectF(art.center().x() - bw / 2, art.center().y() - bh / 2, bw, bh).adjusted(3, 3, -3, -3)
        ops.append(stroke(wobble(rounded_rect_pts(r, min(14.0, bh / 4)), ctx.rng, 0.6, 12), line_c, pw, glow))
        ops.append(fill(_rect_path_rounded(r, min(14.0, bh / 4)), _tint(base, 34), 0.15))
        words = of or "?"
        for px in range(int(min(28, max(14, bh * 0.28))), 11, -1):
            font = hand(px)
            lines = wrap(words, font, r.width() - 12, 2)
            if all(QFontMetricsF(font).horizontalAdvance(ln) <= r.width() - 12 for ln in lines):
                break
        fm = QFontMetricsF(font)
        y = r.center().y() - len(lines) * fm.height() / 2 + fm.ascent()
        wc, wo = ctx.words_color()
        for ln in lines:
            ops.append(text(r.center().x(), y, ln, font, wc if not ctx.on_paper else ink_c, "middle", wo))
            y += fm.height()
        parts = []
    for pt in parts:
        c = ink_c if pt.get("ink") else line_c
        if pt["kind"] == "line" and len(pt["pts"]) > 1:
            ops.append(stroke(pt["pts"], c, max(1.2, pw * pt["w"] * (0.9 if pt.get("ink") else 1.0)), glow, rate=0.85))
            if pt.get("wash"):
                ops.append(fill(_poly_path(pt["pts"]), _tint(base, 46 if ctx.on_paper else 40), 0.15))
        elif pt["kind"] == "dot":
            d = QPainterPath()
            d.addEllipse(QPointF(*pt["c"]), pt["r"], pt["r"])
            ops.append(fill(d, c, 0.06))
        elif pt["kind"] == "text":
            wc, wo = ctx.words_color()
            ops.append(text(pt["at"][0], pt["at"][1] + pt["px"] * 0.35, pt["s"], hand(pt["px"]),
                            ink_c if ctx.on_paper else wc, "middle", wo))
    mk_kind = str(m.get("mark") or "").strip().lower()
    if mk_kind:
        mc = tone(m.get("mark_color") or ("orange" if mk_kind == "zap" else "green" if mk_kind == "check" else "red"))
        ops += _harm_mark(mk_kind, art, mc, pw, glow, ctx.rng)
    ops += lab_ops
    ctx.solid.append(QRectF(box))
    return BoardMark(ops, start, box) if ops else None


def _rect_path_rounded(r, rad):
    p = QPainterPath()
    p.addRoundedRect(r, rad, rad)
    return p


_PIECES = {"card": p_card, "label": p_label, "pill": p_pill, "num": p_num, "frame": p_frame, "connect": p_connect,
           "check": p_check, "cross": p_cross, "strike": p_strike, "spotlight": p_spotlight, "legend": p_legend,
           "write": p_write, "graph": p_graph, "plot": p_plot, "timeline": p_timeline, "flow": p_flow,
           "steps": p_steps, "sketch": p_sketch, "svg": lambda ctx, m, start: _svg_piece(ctx, m, start)}


def _svg_piece(ctx, m, start):
    """A schematic the model writes as SVG, drawn by hand (merope/fx_svg.py)."""
    from . import fx_svg
    return fx_svg.p_svg(ctx, m, start)


def reset(canvas):
    """A new picture: forget cards, graphs and pills."""
    canvas.__dict__["_board"] = {"cards": {}, "graphs": {}, "pills": [], "rings": [], "solid": [], "sketches": [], "svgs": {}}
