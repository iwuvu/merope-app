"""The "svg" card piece: a schematic the model writes as SVG (a cell membrane with its channels, a nephron, a
mechanism with labelled parts and arrows, a pathway), drawn live by Merope's pen in step with her voice.

The model already writes clean textbook SVG when asked for a diagram; this piece reads a safe subset of it and
redraws it by hand, the way HeyClicky's engine draws its model's primitives (work/engine/Engine/
clicky-draw-engine.js `paint`, findings/5):
- every shape becomes pen strokes in document order; a path with several "M" pieces is drawn piece by piece
- straight edges bow once a little to one side (handSegments), curves stay smooth, ellipses breathe in radius
  and overshoot their start (ellipsePts), a closed box is closed by hand (the pen runs a little past its start)
- a fill is a soft wash that fades in after its outline starts; a filled shape with no stroke of its own gets a
  thin edge in a deeper shade of its fill (never a black one)
- marker-end / marker-start become hand-drawn arrowheads (head max(9, 3 x width), half-opening 0.5 rad), drawn
  right after their shaft
- words are Merope's handwriting at the SVG's position, size and anchor, with a knockout halo in the colour of
  the ground they sit on, and a short label that would land on another label steps clear of it (placeLabel)
- pen time per stroke is penDur(len) = clamp(len / per, min, max); a layer is fitted to its spoken line

Layers: several svg marks with the same "id" build one drawing. The first sets the box and the viewBox; later
ones (one per spoken line) are drawn into that same mapping, so their coordinates line up exactly.

Safety: parsed with xml.etree (defusedxml when installed), DOCTYPE/ENTITY refused, nothing is fetched, script /
foreignObject / image / style sheets and anything unknown are ignored, at most MAX_ELEMENTS elements and
MAX_CHARS characters. A drawing that can't be read becomes a small "couldn't draw" note, never an error.
"""
import math
import random
import re
import zlib

try:  # pragma: no cover - optional
    from defusedxml import ElementTree as ET   # type: ignore
except Exception:  # noqa: BLE001
    import xml.etree.ElementTree as ET

MAX_CHARS = 20_000
MAX_ELEMENTS = 400
MAX_POINTS = 60_000
MAX_DEPTH = 24

# HeyClicky's paper pen (engine PEN default {per 600, base 0, min 0.14, max 0.7}), in Merope's pixels
PEN_PER, PEN_MIN, PEN_MAX = 650.0, 0.14, 0.7
TEXT_BASE, TEXT_PER = 0.3, 0.015       # HeyClicky's write: 0.4 + 0.015 s/char (a little brisker here)
LAYER_MAX_S = 9.0                      # a layer never takes longer than this unpaced
FIT_FAST = 0.35                        # a layer may be sped up to this fraction to fit its spoken line


def penDur(L):
    return max(PEN_MIN, min(PEN_MAX, L / PEN_PER))


# ============================================================================================ affine matrices
def mat_mul(a, b):
    """a then... (a * b): apply b first, then a. Matrices are (a, b, c, d, e, f) like SVG's matrix()."""
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1], a[0] * b[2] + a[2] * b[3],
            a[1] * b[2] + a[3] * b[3], a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def apply(m, p):
    return (m[0] * p[0] + m[2] * p[1] + m[4], m[1] * p[0] + m[3] * p[1] + m[5])


def mat_scale(m):
    return math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1e-9


_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TF = re.compile(r"(matrix|translate|scale|rotate|skewX|skewY)\s*\(([^)]*)\)", re.I)


def parse_transform(s):
    m = IDENT
    for name, args in _TF.findall(str(s or "")):
        v = [float(x) for x in _NUM.findall(args)]
        name = name.lower()
        t = IDENT
        if name == "matrix" and len(v) >= 6:
            t = tuple(v[:6])
        elif name == "translate" and v:
            t = (1, 0, 0, 1, v[0], v[1] if len(v) > 1 else 0.0)
        elif name == "scale" and v:
            t = (v[0], 0, 0, v[1] if len(v) > 1 else v[0], 0, 0)
        elif name == "rotate" and v:
            a = math.radians(v[0])
            r = (math.cos(a), math.sin(a), -math.sin(a), math.cos(a), 0, 0)
            if len(v) >= 3:
                t = mat_mul(mat_mul((1, 0, 0, 1, v[1], v[2]), r), (1, 0, 0, 1, -v[1], -v[2]))
            else:
                t = r
        elif name == "skewx" and v:
            t = (1, 0, math.tan(math.radians(v[0])), 1, 0, 0)
        elif name == "skewy" and v:
            t = (1, math.tan(math.radians(v[0])), 0, 1, 0, 0)
        m = mat_mul(m, t)
    return m


# ============================================================================================ path data
class _Scan:
    def __init__(self, d):
        self.s, self.i = d, 0

    def skip(self):
        while self.i < len(self.s) and self.s[self.i] in " \t\r\n,":
            self.i += 1

    def cmd(self):
        self.skip()
        if self.i < len(self.s) and self.s[self.i].isalpha():
            c = self.s[self.i]
            self.i += 1
            return c
        return None

    def has_num(self):
        self.skip()
        return self.i < len(self.s) and (self.s[self.i].isdigit() or self.s[self.i] in "+-.")

    def num(self):
        self.skip()
        m = _NUM.match(self.s, self.i)
        if not m:
            raise ValueError(f"number expected at {self.i}")
        self.i = m.end()
        return float(m.group(0))

    def flag(self):
        self.skip()
        if self.i < len(self.s) and self.s[self.i] in "01":
            c = self.s[self.i]
            self.i += 1
            return c == "1"
        raise ValueError(f"arc flag expected at {self.i}")


def arc_to_cubics(p0, rx, ry, phi_deg, large, sweep, p1):
    """An SVG elliptical arc as a list of cubic Beziers [(c1, c2, end)] (endpoint to centre parameterisation,
    split into pieces of at most 90 degrees)."""
    x1, y1 = p0
    x2, y2 = p1
    if (x1, y1) == (x2, y2):
        return []
    rx, ry = abs(rx), abs(ry)
    if rx < 1e-9 or ry < 1e-9:
        return [((x1 + (x2 - x1) / 3, y1 + (y2 - y1) / 3), (x1 + 2 * (x2 - x1) / 3, y1 + 2 * (y2 - y1) / 3), (x2, y2))]
    phi = math.radians(phi_deg)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1:
        k = math.sqrt(lam)
        rx, ry = rx * k, ry * k
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    co = math.sqrt(max(0.0, num / den)) if den else 0.0
    if large == sweep:
        co = -co
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2

    def ang(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a
    t1 = ang(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = ang((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(1, int(math.ceil(abs(dt) / (math.pi / 2) - 1e-9)))
    step = dt / n
    k = 4 / 3 * math.tan(step / 4)
    out = []

    def pt(t):
        return (cx + rx * math.cos(t) * cp - ry * math.sin(t) * sp, cy + rx * math.cos(t) * sp + ry * math.sin(t) * cp)

    def der(t):
        return (-rx * math.sin(t) * cp - ry * math.cos(t) * sp, -rx * math.sin(t) * sp + ry * math.cos(t) * cp)
    t = t1
    for _ in range(n):
        a, b = t, t + step
        pa, pb = pt(a), pt(b)
        da, db = der(a), der(b)
        out.append(((pa[0] + k * da[0], pa[1] + k * da[1]), (pb[0] - k * db[0], pb[1] - k * db[1]), pb))
        t = b
    out[-1] = (out[-1][0], out[-1][1], (x2, y2))
    return out


def _cubic_pts(p0, c1, c2, p3, n):
    out = []
    for i in range(1, n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * c1[0] + 3 * u * t * t * c2[0] + t ** 3 * p3[0],
                    u ** 3 * p0[1] + 3 * u * u * t * c1[1] + 3 * u * t * t * c2[1] + t ** 3 * p3[1]))
    return out


def parse_path(d, max_cmds=4000):
    """SVG path data -> subpaths in its own coordinates: [{"segs": [("L", p0, p1) | ("C", p0, c1, c2, p1)],
    "closed": bool}]. Every command (M L H V C S Q T A Z, absolute and relative) is reduced to lines and cubics;
    quadratics are raised to cubics and arcs converted to cubics. Raises ValueError on bad data."""
    sc = _Scan(str(d or ""))
    subs, cur = [], None
    x = y = sx = sy = 0.0
    last_c = last_q = None
    prev = None
    count = 0
    while True:
        c = sc.cmd()
        if c is None:
            sc.skip()
            if sc.i < len(sc.s):
                if prev is None or not sc.has_num():
                    raise ValueError(f"bad path data at {sc.i}")
                c = prev   # implicit repeat
            else:
                break
        elif prev is None and c not in "Mm":
            raise ValueError("path must start with M")
        count += 1
        if count > max_cmds:
            break
        rel = c.islower()
        C = c.upper()
        if C == "Z":
            if cur is not None:
                if math.dist((x, y), (sx, sy)) > 1e-9:
                    cur["segs"].append(("L", (x, y), (sx, sy)))
                cur["closed"] = True
            x, y = sx, sy
            cur = None
            last_c = last_q = None
            prev = c
            continue
        first = True
        while first or sc.has_num():
            if C == "M":
                nx, ny = sc.num(), sc.num()
                if rel:
                    nx, ny = x + nx, y + ny
                if first:
                    cur = {"segs": [], "closed": False, "start": (nx, ny)}
                    subs.append(cur)
                    sx, sy = nx, ny
                else:   # extra pairs after M are lines
                    cur["segs"].append(("L", (x, y), (nx, ny)))
                x, y = nx, ny
                last_c = last_q = None
            else:
                if cur is None:   # drawing after Z starts a new subpath at the current point
                    cur = {"segs": [], "closed": False, "start": (x, y)}
                    subs.append(cur)
                    sx, sy = x, y
                if C == "L":
                    nx, ny = sc.num(), sc.num()
                    if rel:
                        nx, ny = x + nx, y + ny
                    cur["segs"].append(("L", (x, y), (nx, ny)))
                    x, y = nx, ny
                    last_c = last_q = None
                elif C == "H":
                    nx = sc.num() + (x if rel else 0)
                    cur["segs"].append(("L", (x, y), (nx, y)))
                    x = nx
                    last_c = last_q = None
                elif C == "V":
                    ny = sc.num() + (y if rel else 0)
                    cur["segs"].append(("L", (x, y), (x, ny)))
                    y = ny
                    last_c = last_q = None
                elif C in "CS":
                    if C == "C":
                        c1 = (sc.num(), sc.num())
                        if rel:
                            c1 = (x + c1[0], y + c1[1])
                    else:
                        c1 = (2 * x - last_c[0], 2 * y - last_c[1]) if last_c else (x, y)
                    c2 = (sc.num(), sc.num())
                    p = (sc.num(), sc.num())
                    if rel:
                        c2, p = (x + c2[0], y + c2[1]), (x + p[0], y + p[1])
                    cur["segs"].append(("C", (x, y), c1, c2, p))
                    last_c, last_q = c2, None
                    x, y = p
                elif C in "QT":
                    if C == "Q":
                        q = (sc.num(), sc.num())
                        if rel:
                            q = (x + q[0], y + q[1])
                    else:
                        q = (2 * x - last_q[0], 2 * y - last_q[1]) if last_q else (x, y)
                    p = (sc.num(), sc.num())
                    if rel:
                        p = (x + p[0], y + p[1])
                    c1 = (x + 2 / 3 * (q[0] - x), y + 2 / 3 * (q[1] - y))
                    c2 = (p[0] + 2 / 3 * (q[0] - p[0]), p[1] + 2 / 3 * (q[1] - p[1]))
                    cur["segs"].append(("C", (x, y), c1, c2, p))
                    last_q, last_c = q, None
                    x, y = p
                elif C == "A":
                    rx, ry, phi = sc.num(), sc.num(), sc.num()
                    large, sweep = sc.flag(), sc.flag()
                    p = (sc.num(), sc.num())
                    if rel:
                        p = (x + p[0], y + p[1])
                    for c1, c2, e in arc_to_cubics((x, y), rx, ry, phi, large, sweep, p):
                        cur["segs"].append(("C", (x, y), c1, c2, e))
                        x, y = e
                    x, y = p
                    last_c = last_q = None
                else:
                    raise ValueError(f"unknown path command {c}")
            first = False
        prev = c
        if C == "M":
            prev = "l" if rel else "L"
    return subs


def flatten(subs, m, unit_px):
    """Subpaths -> transformed points: [{"pts", "straight" (per segment), "closed"}]. Cubics are sampled about
    every 3 px of the final drawing."""
    k = mat_scale(m) * unit_px
    out = []
    for sp in subs:
        start = apply(m, sp["start"])
        pts, straight = [start], []
        for s in sp["segs"]:
            if s[0] == "L":
                pts.append(apply(m, s[2]))
                straight.append(True)
            else:
                p0, c1, c2, p3 = s[1], s[2], s[3], s[4]
                L = math.dist(p0, c1) + math.dist(c1, c2) + math.dist(c2, p3)
                n = max(3, min(64, int(math.ceil(L * k / 3.0))))
                for q in _cubic_pts(p0, c1, c2, p3, n):
                    pts.append(apply(m, q))
                    straight.append(False)
        out.append({"pts": pts, "straight": straight, "closed": sp["closed"]})
    return out


# ============================================================================================ the SVG document
_INHERIT = ("fill", "stroke", "stroke-width", "stroke-dasharray", "fill-opacity", "stroke-opacity", "font-size",
            "font-weight", "text-anchor", "dominant-baseline", "marker-start", "marker-end", "color", "font-style")
_SKIP = {"script", "foreignobject", "image", "style", "defs", "clippath", "mask", "pattern", "lineargradient",
         "radialgradient", "filter", "marker", "symbol", "metadata", "title", "desc", "a", "switch", "animate",
         "animatetransform", "set", "audio", "video", "iframe"}


def _local(tag):
    return str(tag).rsplit("}", 1)[-1].lower()


def _length(v, ref=100.0, default=0.0):
    if v is None:
        return default
    s = str(v).strip()
    try:
        if s.endswith("%"):
            return float(s[:-1]) / 100 * ref
        m = _NUM.match(s)
        return float(m.group(0)) if m else default
    except (TypeError, ValueError):
        return default


def _style(el):
    out = dict(el.attrib)
    out = {_local(k): v for k, v in out.items()}
    for decl in str(out.pop("style", "") or "").split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def _points(s):
    v = [float(x) for x in _NUM.findall(str(s or ""))]
    return [(v[i], v[i + 1]) for i in range(0, len(v) - 1, 2)]


class Doc:
    """A parsed SVG: viewBox and the drawable items in document order."""

    def __init__(self):
        self.viewbox = None
        self.items = []
        self.elements = 0
        self.points = 0
        self.truncated = False
        self.gradients = {}
        self.markers = {}
        self.ids = {}


def parse(svg, unit_px=1.0, rng=None, viewbox=None):
    """Parse an svg string into a Doc. unit_px: roughly how many pixels one viewBox unit becomes (sets curve
    sampling). viewbox: a later layer's mapping, used when its own root has none. Raises ValueError on SVG that
    can't be read."""
    rng = rng or random.Random(0)
    s = str(svg or "").strip()
    if not s:
        raise ValueError("empty svg")
    if len(s) > MAX_CHARS:
        raise ValueError(f"svg longer than {MAX_CHARS} characters")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", s, re.I):
        raise ValueError("DOCTYPE / ENTITY not allowed")
    if not re.match(r"^(<\?xml[^>]*>\s*)?<svg[\s>]", s, re.I):   # a later layer may send bare shapes
        s = "<svg>" + s + "</svg>"
    if "xmlns" not in s[:400]:
        s = re.sub(r"^(\s*(?:<\?xml[^>]*>\s*)?)<svg", r'\1<svg xmlns="http://www.w3.org/2000/svg"', s, count=1)
    s = re.sub(r"\s(xlink:href)=", " href=", s)
    try:
        root = ET.fromstring(s)
    except Exception as e:  # noqa: BLE001 - ParseError, defusedxml's errors ...
        raise ValueError(f"bad svg: {e}") from None
    if _local(root.tag) != "svg":
        raise ValueError("root is not <svg>")
    doc = Doc()
    ra = _style(root)
    vb = [float(x) for x in _NUM.findall(ra.get("viewbox", ""))]
    if len(vb) == 4 and vb[2] > 0 and vb[3] > 0:
        doc.viewbox = tuple(vb)
    elif viewbox:
        doc.viewbox = tuple(viewbox)
    elif ra.get("width") and ra.get("height"):
        w, h = _length(ra.get("width")), _length(ra.get("height"))
        if w > 0 and h > 0:
            doc.viewbox = (0.0, 0.0, w, h)
    ref = doc.viewbox or (0, 0, 100, 100)
    # definitions that drawing refers to: gradients (their first colour), markers (arrow or dot), ids (for <use>)
    for el in root.iter():
        t = _local(el.tag)
        i = el.attrib.get("id")
        if i:
            doc.ids[i] = el
        if t in ("lineargradient", "radialgradient") and i:
            for st in el:
                if _local(st.tag) == "stop":
                    a = _style(st)
                    if a.get("stop-color"):
                        doc.gradients[i] = a["stop-color"]
                        break
        elif t == "marker" and i:
            kinds = {_local(c.tag) for c in el.iter()}
            doc.markers[i] = "dot" if ("circle" in kinds or "ellipse" in kinds) and "path" not in kinds \
                and "polygon" not in kinds else "arrow"
    _walk(doc, root, IDENT, {}, 1.0, unit_px, ref, rng, 0)
    return doc


def _paint(doc, v):
    """A fill/stroke value: a colour string, or None for none."""
    if v is None:
        return None
    s = str(v).strip()
    if not s or s.lower() in ("none", "transparent"):
        return None
    m = re.match(r"url\(\s*#([^)\s]+)\s*\)", s)
    if m:
        return doc.gradients.get(m.group(1), "grey")
    return s


def _marker(doc, v):
    if not v or str(v).strip().lower() == "none":
        return None
    m = re.match(r"url\(\s*#([^)\s]+)\s*\)", str(v).strip())
    return doc.markers.get(m.group(1), "arrow") if m else None


def _walk(doc, el, M, inh, op, unit_px, ref, rng, depth):
    if depth > MAX_DEPTH:
        return
    for ch in list(el):
        if doc.elements >= MAX_ELEMENTS or doc.points >= MAX_POINTS:
            doc.truncated = True
            return
        if not isinstance(ch.tag, str):
            continue   # comments, processing instructions
        t = _local(ch.tag)
        if t in _SKIP:
            continue
        a = _style(ch)
        if a.get("display") == "none" or a.get("visibility") == "hidden":
            continue
        st = dict(inh)
        for k in _INHERIT:
            if k in a:
                st[k] = a[k]
        cm = mat_mul(M, parse_transform(a.get("transform"))) if a.get("transform") else M
        o = op * _length(a.get("opacity"), 1.0, 1.0) if "opacity" in a else op
        if t == "g" or t == "svg":
            if t == "svg" and ("x" in a or "y" in a):
                cm = mat_mul(cm, (1, 0, 0, 1, _length(a.get("x")), _length(a.get("y"))))
            _walk(doc, ch, cm, st, o, unit_px, ref, rng, depth + 1)
            continue
        if t == "use":
            href = str(a.get("href") or "")
            tgt = doc.ids.get(href[1:]) if href.startswith("#") else None   # internal references only
            if tgt is not None and tgt is not ch:
                um = mat_mul(cm, (1, 0, 0, 1, _length(a.get("x")), _length(a.get("y"))))
                holder = ET.Element("g")
                holder.append(tgt)
                _walk(doc, holder, um, st, o, unit_px, ref, rng, depth + 3)
            continue
        if t == "text":
            doc.elements += 1
            _text(doc, ch, a, st, cm, o, ref)
            continue
        subs = _shape(t, a, ref, rng)
        if subs is None:
            continue
        doc.elements += 1
        if subs and "segs" in subs[0]:
            fl = flatten(subs, cm, unit_px)
        else:
            fl = [dict(sp, pts=[apply(cm, p) for p in sp["pts"]], over=sp.get("over", 0.0) * mat_scale(cm)) for sp in subs]
        fl = [sp for sp in fl if len(sp["pts"]) >= 1]
        if not fl:
            continue
        doc.points += sum(len(sp["pts"]) for sp in fl)
        fill = _paint(doc, st.get("fill", "black"))
        if t == "line" or (t in ("polyline", "path") and "fill" not in st and not any(sp["closed"] for sp in fl)):
            fill = None   # a line, or an open path given no fill: just the pen line
        stroke = _paint(doc, st.get("stroke"))
        if stroke and stroke.lower() == "currentcolor":
            stroke = st.get("color", "ink")
        if fill and fill.lower() == "currentcolor":
            fill = st.get("color", "ink")
        dash = [float(x) for x in _NUM.findall(str(st.get("stroke-dasharray", "")))] or None
        doc.items.append({
            "kind": "shape", "tag": t, "subs": fl, "fill": fill, "stroke": stroke,
            "sw": _length(st.get("stroke-width"), 1.0, 1.0) * mat_scale(cm),
            "dash": [v * mat_scale(cm) for v in dash] if dash and sum(dash) > 0 else None,
            "opacity": max(0.0, min(1.0, o)),
            "fill_opacity": max(0.0, min(1.0, _length(st.get("fill-opacity"), 1.0, 1.0))),
            "stroke_opacity": max(0.0, min(1.0, _length(st.get("stroke-opacity"), 1.0, 1.0))),
            "marker_start": _marker(doc, st.get("marker-start")), "marker_end": _marker(doc, st.get("marker-end")),
        })


def _ellipse_raw(cx, cy, rx, ry, rng, breathe=True):
    """A hand-drawn ellipse in its own coordinates (HeyClicky ellipsePts: the radius breathes a little and the pen
    overshoots its start by 6%)."""
    start = rng.random() * 2 * math.pi
    span = 2 * math.pi * 1.06
    p1, p2 = rng.random() * 6, rng.random() * 6
    n = 72
    pts = []
    for i in range(n + 1):
        a = start + span * i / n
        k = 1 + ((0.018 * math.sin(a * 2 + p1) + 0.012 * math.sin(a * 3 + p2)) * 0.6 + 0.012 * i / n if breathe else 0)
        pts.append((cx + math.cos(a) * rx * k, cy + math.sin(a) * ry * k))
    return [{"pts": pts, "straight": [False] * n, "closed": False, "ring": True}]


def _shape(t, a, ref, rng):
    """Subpaths of a basic shape (raw points in its own coordinates), path subpaths (segments), or None."""
    W, H = ref[2], ref[3]
    if t == "path":
        return parse_path(a.get("d", ""))
    if t == "line":
        p0 = (_length(a.get("x1"), W), _length(a.get("y1"), H))
        p1 = (_length(a.get("x2"), W), _length(a.get("y2"), H))
        return [{"pts": [p0, p1], "straight": [True], "closed": False}]
    if t in ("polyline", "polygon"):
        pts = _points(a.get("points"))
        if len(pts) < 2:
            return None
        closed = t == "polygon"
        if closed and pts[0] != pts[-1]:
            pts = pts + [pts[0]]
        return [{"pts": pts, "straight": [True] * (len(pts) - 1), "closed": closed}]
    if t == "rect":
        x, y = _length(a.get("x"), W), _length(a.get("y"), H)
        w, h = _length(a.get("width"), W), _length(a.get("height"), H)
        if w <= 0 or h <= 0:
            return None
        rx = a.get("rx", a.get("ry"))
        ry = a.get("ry", a.get("rx"))
        rx = min(_length(rx, W), w / 2) if rx is not None else 0.0
        ry = min(_length(ry, H), h / 2) if ry is not None else 0.0
        if rx > 0 and ry > 0:
            pts, straight = [], []

            def corner(cx, cy, a0):
                for k in range(17):   # 16 steps a corner: a big radius stays round, not faceted
                    ang = a0 + k * math.pi / 32
                    pts.append((cx + math.cos(ang) * rx, cy + math.sin(ang) * ry))
                    straight.append(k == 0)
            corner(x + w - rx, y + ry, -math.pi / 2)
            corner(x + w - rx, y + h - ry, 0)
            corner(x + rx, y + h - ry, math.pi / 2)
            corner(x + rx, y + ry, math.pi)
            pts.append(pts[0])
            straight.append(True)
            return [{"pts": pts, "straight": straight[1:], "closed": True}]
        # a sharp box is closed by hand: the pen runs a little past where it started (HeyClicky rect)
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
        return [{"pts": pts, "straight": [True] * 4, "closed": True, "over": min(6.0, w * 0.06)}]
    if t in ("circle", "ellipse"):
        cx, cy = _length(a.get("cx"), W), _length(a.get("cy"), H)
        if t == "circle":
            rx = ry = _length(a.get("r"), min(W, H))
        else:
            rx, ry = _length(a.get("rx"), W), _length(a.get("ry"), H)
        if rx <= 0 or ry <= 0:
            return None
        subs = _ellipse_raw(cx, cy, rx, ry, rng)
        subs[0]["closed"] = True
        return subs
    return None


def _text(doc, el, a, st, M, op, ref):
    """A <text> with its <tspan>s: lines [(x, y, words)] in viewBox coordinates."""
    W, H = ref[2], ref[3]
    x = _length(a.get("x"), W)
    y = _length(a.get("y"), H) + _length(a.get("dy"), H)
    runs = [[x, y, (el.text or "")]]
    for sp in el:
        if _local(sp.tag) != "tspan":
            if sp.tail:
                runs[-1][2] += sp.tail
            continue
        sa = _style(sp)
        if any(k in sa for k in ("x", "y", "dy")):
            nx = _length(sa.get("x"), W) if "x" in sa else runs[-1][0]
            ny = _length(sa.get("y"), H) if "y" in sa else runs[-1][1]
            ny += _length(sa.get("dy"), H) if "dy" in sa else 0.0
            runs.append([nx, ny, "".join(sp.itertext())])
        else:
            runs[-1][2] += "".join(sp.itertext())
        if sp.tail:
            runs[-1][2] += sp.tail
    lines = [(apply(M, (rx, ry)), " ".join(w.split())) for rx, ry, w in runs if w and w.strip()]
    if not lines:
        return
    size = _length(st.get("font-size"), 16.0, 16.0) * mat_scale(M)
    fill = _paint(doc, st.get("fill", "black")) or "ink"
    doc.items.append({"kind": "text", "lines": lines[:8], "size": size, "fill": fill,
                      "anchor": str(st.get("text-anchor", "start")).strip().lower(),
                      "baseline": str(st.get("dominant-baseline", "")).strip().lower(),
                      "bold": str(st.get("font-weight", "")).strip().lower() in ("bold", "bolder", "600", "700", "800", "900"),
                      "opacity": max(0.0, min(1.0, op))})


def bounds(doc):
    xs, ys = [], []
    for it in doc.items:
        if it["kind"] == "shape":
            for sp in it["subs"]:
                for p in sp["pts"]:
                    xs.append(p[0])
                    ys.append(p[1])
        else:
            for (p, _w) in it["lines"]:
                xs.append(p[0])
                ys.append(p[1])
    if not xs:
        return None
    return (min(xs), min(ys), max(xs) - min(xs) or 1.0, max(ys) - min(ys) or 1.0)


def fit(vb, box):
    """(scale, ox, oy) mapping viewBox vb (x, y, w, h) into box (x, y, w, h), aspect kept, centred."""
    s = min(box[2] / vb[2], box[3] / vb[3])
    ox = box[0] + (box[2] - vb[2] * s) / 2 - vb[0] * s
    oy = box[1] + (box[3] - vb[3] * s) / 2 - vb[1] * s
    return s, ox, oy


def seed_of(*parts):
    return zlib.crc32("|".join(str(p) for p in parts).encode())


# ============================================================================================ drawing it (Qt)
NOTE = "(couldn't draw that diagram)"


def _hand_line(pts, straight, rng, amt, over=0.0, wob=0.0, ring=False):
    """Pixel points redrawn by hand: each straight edge bows once a little to one side (HeyClicky handSegments:
    (r - 0.5) * min(3.2, 3% of its length)); curves keep their shape with a slow sideways drift of at most `wob`
    px that is pinned to zero at the ends (so arrows still meet what they point at); a sharp closed box runs
    `over` px past its start."""
    if len(pts) < 2:
        return list(pts)
    out = [pts[0]]
    for i, (a, b) in enumerate(zip(pts, pts[1:])):
        if i < len(straight) and straight[i]:
            L = math.dist(a, b)
            n = max(2, int(math.ceil(L / 5)))
            bow = (rng.random() - 0.5) * min(3.2, L * 0.03) * amt
            nx, ny = -(b[1] - a[1]) / (L or 1), (b[0] - a[0]) / (L or 1)
            for s in range(1, n + 1):
                t = s / n
                k = math.sin(math.pi * t) * bow
                out.append((a[0] + (b[0] - a[0]) * t + nx * k, a[1] + (b[1] - a[1]) * t + ny * k))
        else:
            out.append(b)
    if wob > 0 and not ring and not all(straight):
        cum = [0.0]
        for a, b in zip(out, out[1:]):
            cum.append(cum[-1] + math.dist(a, b))
        L = cum[-1] or 1.0
        ph, fr = rng.uniform(0, 6.28), rng.uniform(0.7, 1.3)
        res = []
        for j, p in enumerate(out):
            a, b = out[max(0, j - 1)], out[min(len(out) - 1, j + 1)]
            d = math.dist(a, b) or 1.0
            nx, ny = -(b[1] - a[1]) / d, (b[0] - a[0]) / d
            pin = min(1.0, cum[j] / 24.0, (L - cum[j]) / 24.0)
            off = wob * math.sin(ph + cum[j] / 70.0 * fr) * max(0.0, pin)
            res.append((p[0] + nx * off, p[1] + ny * off))
        out = res
    if over > 0.5:   # the pen runs a little past where it started
        acc, j = 0.0, 1
        while j < len(out) and acc < over:
            acc += math.dist(out[j - 1], out[j])
            out.append(out[j])
            j += 1
    return out


def _back(pts, d):
    """The point d px back along the line from its end (for an arrowhead's direction)."""
    acc = 0.0
    for j in range(len(pts) - 1, 0, -1):
        acc += math.dist(pts[j], pts[j - 1])
        if acc >= d:
            return pts[j - 1]
    return pts[0]


def p_svg(ctx, m, start):
    """The svg piece (see the module doc). Never raises: a drawing that can't be read becomes a small note."""
    try:
        return _p_svg(ctx, m, start)
    except Exception as e:  # noqa: BLE001 - bad SVG must never crash the overlay
        import sys
        print(f"[svg] couldn't draw: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
        try:
            return _note(ctx, m, start)
        except Exception:  # noqa: BLE001
            return None


def _box(ctx, m):
    from PySide6.QtCore import QRectF
    r = ctx.mrect(m, default=(0, 0, 1000, 1000) if ctx.on_paper else (250, 150, 500, 600))
    lim = ctx.area if ctx.area is not None else QRectF(8, 8, ctx.W - 16, ctx.H - 16)
    r = r.intersected(lim.adjusted(-2, -2, 2, 2)) if r.intersects(lim) else QRectF(lim)
    if r.width() < 40 or r.height() < 40:
        r = QRectF(lim)
    return r


def _note(ctx, m, start):
    from PySide6.QtGui import QColor
    from . import fx_board as B
    reg = ctx.c.__dict__.setdefault("_board", {}).setdefault("svgs", {})
    lay = reg.get(str(m.get("id") or ""))
    box = lay["box"] if lay else _box(ctx, m)
    c = box.center()
    col = B.tone("grey") if ctx.on_paper else QColor("#FFFFFF")
    out = None if ctx.on_paper else QColor(9, 12, 36, 220)
    y = c.y()
    if lay:   # under the drawing so far, one row per failed layer
        n = len(lay.setdefault("notes", []))
        y = min(box.bottom() - 8, box.bottom() - 8 - 22 * (2 - min(n, 2)))
        lay["notes"].append(y)
    return B.BoardMark([B.text(c.x(), y, NOTE, B.hand(20), col, "middle", out)], start, box)


def _colour(ctx, v, B):
    from PySide6.QtGui import QColor
    s = str(v or "ink").strip().lower()
    if s in ("black", "#000", "#000000", "ink", "#333", "#333333", "#222", "#222222"):
        return B.tone("ink") if ctx.on_paper else QColor(ctx.accent)
    return B.tone(v)


def _p_svg(ctx, m, start):
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QColor, QPainterPath
    from . import fx_board as B
    svg = m.get("svg")
    if not isinstance(svg, str) or not svg.strip():
        raise ValueError("no svg")
    reg = ctx.c.__dict__.setdefault("_board", {}).setdefault("svgs", {})
    sid = str(m.get("id") or "")
    lay = reg.get(sid) if sid else None
    n_layer = (lay["layers"] + 1) if lay else 0
    rng = random.Random(seed_of("svg", sid, n_layer, len(svg)))
    if lay:
        box, vb, (s, ox, oy) = lay["box"], lay["vb"], lay["map"]
        doc = parse(svg, s, rng, viewbox=vb)
    else:
        box = _box(ctx, m)
        vbm = re.search(r"viewBox\s*=\s*[\"']([^\"']*)", svg[:800], re.I)
        nums = [float(x) for x in _NUM.findall(vbm.group(1))] if vbm else []
        unit = min(box.width() / nums[2], box.height() / nums[3]) if len(nums) == 4 and nums[2] > 0 and nums[3] > 0 else 1.0
        doc = parse(svg, unit, rng)
        vb = doc.viewbox
        if vb is None:
            b = bounds(doc)
            if b is None:
                raise ValueError("nothing to draw")
            pad = 0.04 * max(b[2], b[3])
            vb = (b[0] - pad, b[1] - pad, b[2] + 2 * pad, b[3] + 2 * pad)
        s, ox, oy = fit(vb, (box.left(), box.top(), box.width(), box.height()))
        lay = {"box": QRectF(box), "vb": vb, "map": (s, ox, oy), "texts": [], "grounds": [], "strokes": [], "layers": -1}
        if sid:
            reg[sid] = lay
        ctx.solid.append(QRectF(box))
    if not doc.items:
        raise ValueError("nothing drawable in the svg")
    lay["layers"] = n_layer

    def P(p):
        return (ox + p[0] * s, oy + p[1] * s)
    glow = not ctx.on_paper
    size = min(box.width(), box.height())
    wob = min(1.1, 0.0018 * size)          # the hand's drift scales with the drawing, never mangles it
    vb_area = vb[2] * vb[3]
    ops, owner = [], []                    # ops in drawing order, and the item each belongs to
    for k, it in enumerate(doc.items):
        if it["kind"] == "text":
            ops += _text_ops(ctx, it, s, P, lay, B)
            owner += [k] * (len(ops) - len(owner))
            continue
        fill_c = _colour(ctx, it["fill"], B) if it["fill"] else None
        stroke_c = _colour(ctx, it["stroke"], B) if it["stroke"] else None
        subs = [dict(sp, px=[P(p) for p in sp["pts"]]) for sp in it["subs"]]
        allpx = [q for sp in subs for q in sp["px"]]
        xs, ys = [q[0] for q in allpx], [q[1] for q in allpx]
        bw, bh = max(xs) - min(xs), max(ys) - min(ys)
        area_px = bw * bh
        if fill_c is not None and stroke_c is None and fill_c.lightnessF() > 0.9 and area_px >= 0.8 * vb_area * s * s:
            continue   # a white background sheet: the card already is the background
        small = fill_c is not None and area_px < 700
        width = max(1.3, min(4.4, 0.55 * it["sw"] * s + 1.1))
        edge_c = stroke_c
        if edge_c is None and fill_c is not None and not small:
            edge_c, width = B.mix(fill_c, QColor("#000000"), 0.32), 1.6   # HeyClicky: a deeper shade of its fill
        mine = []
        if edge_c is not None:
            ec = QColor(edge_c)
            ec.setAlphaF(ec.alphaF() * it["stroke_opacity"] * it["opacity"])
            dash = [max(1.0, v * s) for v in it["dash"]] if it["dash"] else None
            for sp in subs:
                if len(sp["px"]) < 2:
                    continue
                line = _hand_line(sp["px"], sp["straight"], rng, 1.0 if ctx.on_paper else 0.6,
                                  sp.get("over", 0.0) * s, wob, bool(sp.get("ring")))
                op = B.stroke(line, ec, width, glow, dash=dash)
                op.dur = penDur(op.d["L"])
                mine.append(op)
                sp["drawn"] = line
                lay["strokes"].append((B._ops_box([op]), line))
            heads = []
            if it["marker_end"]:
                sp = next((q for q in reversed(subs) if len(q["px"]) >= 2), None)
                if sp:
                    heads.append((it["marker_end"], sp.get("drawn", sp["px"])))
            if it["marker_start"]:
                sp = next((q for q in subs if len(q["px"]) >= 2), None)
                if sp:
                    heads.append((it["marker_start"], list(reversed(sp.get("drawn", sp["px"])))))
            for kind, line in heads:
                tip = line[-1]
                if kind == "dot":
                    d = QPainterPath()
                    r = max(2.5, width * 1.3)
                    d.addEllipse(QPointF(*tip), r, r)
                    mine.append(B.fill(d, ec, 0.1))
                    continue
                hl = max(9.0, width * 3.2)   # HeyClicky: head max(9, 3 x size), half-opening 0.5 rad
                op = B.stroke(B.arrow_head(tip, _back(line, hl), hl, 0.5), ec, width, glow)
                op.dur = 0.14
                mine.append(op)
        if fill_c is not None:
            path = QPainterPath()
            for sp in subs:
                if len(sp["px"]) >= 2:
                    path.moveTo(QPointF(*sp["px"][0]))
                    for q in sp["px"][1:]:
                        path.lineTo(QPointF(*q))
                    path.closeSubpath()
            fc = QColor(fill_c)
            li = fc.lightnessF()
            a = 1.0 if small else 0.9 if li > 0.78 else 0.3 if li < 0.25 else 0.55
            fc.setAlphaF(min(1.0, a * it["fill_opacity"] * it["opacity"]))
            if not path.isEmpty():
                f = B.fill(path, fc, 0.1 if small else 0.3)
                f.d["_fill"] = True
                mine.append(f)
                lay["grounds"].append((path, B.mix(B.PAPER, fill_c, fc.alphaF()) if ctx.on_paper else None))
        ops += mine
        owner += [k] * len(mine)
    if not ops:
        raise ValueError("nothing drawable in the svg")
    bm = B.BoardMark(ops, start, box)
    # paint order: a shape's wash goes under its own outline (in time it still comes after the outline)
    painted = []
    for k in dict.fromkeys(owner):
        grp = [op for op, o in zip(ops, owner) if o == k]
        painted += [op for op in grp if op.d.get("_fill")] + [op for op in grp if not op.d.get("_fill")]
    bm.ops = painted
    # fit the layer to its spoken line: quicker when the line is short (down to FIT_FAST of the natural pen
    # speed), never longer than LAYER_MAX_S; pace() then slows it when the line is longer (fx_board.build)
    try:
        target = float(m.get("pace_s") or 0)
    except (TypeError, ValueError):
        target = 0.0
    natural = bm.dur
    goal = min(LAYER_MAX_S, target) if target > 0 else LAYER_MAX_S
    if natural > goal:
        k = min(max(FIT_FAST, goal / natural), LAYER_MAX_S / natural)
        for op in ops:
            op.t0 *= k
            op.dur *= k
        bm.dur = natural * k
    return bm


def _text_ops(ctx, it, s, P, lay, B):
    """Handwritten words at the SVG's spot, size and anchor, with a halo in the colour of their ground; a short
    label that would land on another label steps clear of it (HeyClicky placeLabel: the nearest free spot,
    vertical moves cost 1.6x)."""
    from PySide6.QtCore import QPointF, QRectF
    from PySide6.QtGui import QColor, QFontMetricsF
    px = max(13.0, min(44.0, it["size"] * s * 1.08))
    font = B.hand(px, it["bold"])
    fm = QFontMetricsF(font)
    col = _colour(ctx, it["fill"], B)
    if not ctx.on_paper and str(it["fill"]).lower() in ("black", "#000", "#000000", "ink", "#333", "#333333"):
        col = QColor("#FFFFFF")
    col.setAlphaF(col.alphaF() * it["opacity"])
    anchor = it["anchor"] if it["anchor"] in ("start", "middle", "end") else "start"
    shift = 0.0
    if it["baseline"] in ("middle", "central"):
        shift = fm.ascent() * 0.36
    elif it["baseline"] in ("hanging", "text-before-edge", "before-edge"):
        shift = fm.ascent() * 0.8
    lim = (ctx.area if ctx.area is not None else QRectF(4, 4, ctx.W - 8, ctx.H - 8)).adjusted(-6, -6, 6, 6)
    ops = []
    one = len(it["lines"]) == 1
    for (p, words) in it["lines"]:
        x, y = P(p)
        y += shift
        words = words[:60]
        runs = _runs(words, font)
        w = sum(QFontMetricsF(f).horizontalAdvance(t) for t, f in runs)
        x0 = x - w / 2 if anchor == "middle" else x - w if anchor == "end" else x
        r = QRectF(x0, y - fm.ascent(), w, fm.ascent() + fm.descent())
        dx = max(0.0, lim.left() - r.left()) - max(0.0, r.right() - lim.right())   # stay on the card / screen
        dy = max(0.0, lim.top() - r.top()) - max(0.0, r.bottom() - lim.bottom())
        r.translate(dx, dy)

        def hits(q):
            """Another label's letters, or a pen line through these letters' middle band (a line that only
            grazes the edge, or a shape around the words, is not in the way)."""
            core = q.adjusted(2, q.height() * 0.2, -2, -q.height() * 0.2)
            if any(core.intersects(o.adjusted(2, o.height() * 0.2, -2, -o.height() * 0.2)) for o in lay["texts"]):
                return True
            band = q.adjusted(3, q.height() * 0.3, -3, -q.height() * 0.25)
            return any(bb.intersects(band) and any(band.contains(QPointF(*pt)) for pt in line)
                       for bb, line in lay["strokes"])
        if one and hits(r):
            step = max(10.0, r.height() * 0.9)
            cands = []
            for k in range(1, 5):
                for ux, uy in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (-1, 1), (1, -1), (-1, -1)):
                    cands.append((ux * k * (r.width() * 0.35 + 6), uy * k * step))
            cands.sort(key=lambda c: math.hypot(c[0], c[1] * 1.6))
            for cx, cy in cands:
                q = r.translated(cx, cy)
                if lim.contains(q) and not hits(q):
                    r = q
                    break
        lay["texts"].append(QRectF(r))
        if ctx.on_paper:   # a knockout halo in the colour of the ground the words sit on (HeyClicky knockoutFor)
            c = QPointF(r.center())
            g = next(((path, g) for path, g in reversed(lay["grounds"]) if g is not None and path.contains(c)), None)
            if g is None:
                halo = B.mix(B.PAPER, QColor(ctx.accent), 0.05)
            else:   # words that run off their ground keep no halo (a band of its colour on the paper looks wrong)
                halo = QColor(g[1]) if g[0].contains(r.adjusted(2, 2, -2, -2)) else None
        else:
            halo = QColor(9, 12, 36, 220)
        x = r.left()
        for k, (run, f) in enumerate(runs):
            op = B.text(x, r.top() + fm.ascent(), run, f, col, "start", halo)
            op.dur = (TEXT_BASE if k == 0 else 0.05) + TEXT_PER * len(run)
            ops.append(op)
            x += QFontMetricsF(f).horizontalAdvance(run)
    return ops


_ASCII = {"→": "->", "←": "<-", "⇒": "=>", "↔": "<->", "↑": "^", "↓": "v",
          "≤": "<=", "≥": ">=", "–": "-", "—": "-", "×": "x"}
_FALLBACK = ("Segoe UI", "Segoe UI Symbol", "Helvetica Neue", "Arial Unicode MS", "DejaVu Sans")


_FALLBACK_FILES = (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\seguisym.ttf",
                   "/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
_fb = {"loaded": False, "families": []}


def _fallback_families():
    """System fonts for symbols, found by name, or (when Qt sees no system fonts, as offscreen) loaded once from
    their usual files."""
    if not _fb["loaded"]:
        _fb["loaded"] = True
        import os
        from PySide6.QtGui import QFontDatabase
        have = set(QFontDatabase.families())
        _fb["families"] = [f for f in _FALLBACK if f in have]
        if not _fb["families"]:
            for path in _FALLBACK_FILES:
                try:
                    if os.path.exists(path):
                        fid = QFontDatabase.addApplicationFont(path)
                        _fb["families"] += QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
                except Exception:  # noqa: BLE001
                    pass
    return _fb["families"]


def _runs(words, font):
    """The words split into runs of one font each: the handwriting, and for characters it has no glyph for
    (arrows, Greek, subscripts) a system font that has them, else a plain ASCII stand-in ("->")."""
    from PySide6.QtGui import QFont, QFontMetricsF
    fm = QFontMetricsF(font)
    out = []
    fb = None
    for ch in words:
        f = font
        if not fm.inFontUcs4(ord(ch)) and not ch.isspace():
            if fb is None:
                fb = font
                for fam in _fallback_families():
                    q = QFont(fam)
                    q.setPixelSize(max(8, int(font.pixelSize() * 0.92)))
                    if QFontMetricsF(q).inFontUcs4(ord(ch)):
                        fb = q
                        break
            if fb is not font and QFontMetricsF(fb).inFontUcs4(ord(ch)):
                f = fb
            else:
                ch = _ASCII.get(ch, "?")
        if out and out[-1][1] is f:
            out[-1][0] += ch
        else:
            out.append([ch, f])
    return [(t, f) for t, f in out]
