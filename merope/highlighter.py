"""Highlighter: hold push-to-talk, drag with the left mouse button over something, and ask about it.

The overlay (merope.fx) draws the gold trail and, when push-to-talk is released, sends
{"event":"highlight","strokes":[[[x,y],...],...],"bbox":[l,t,r,b]} in physical screen pixels. This plugin keeps
the latest strokes for the next turn, paints them onto that turn's screenshot, and adds a line of context with
the bounds and the text Windows UI Automation finds under the strokes.
"""
import math
import sys
import threading
import time

FRESH_S = 20.0      # highlights older than this are ignored
WAIT_S = 0.15       # how long the screenshot hook waits for a highlight that is still on its way
MAX_TEXT = 1500
COLOR = (255, 181, 46)  # brand HIGHLIGHTER gold
ALPHA = 0.55            # HeyClicky's highlighter alpha
WIDTH_DIP = 8.0

_lock = threading.Lock()
_arrived = threading.Event()
_state = {"latest": None, "pending": None, "turn": None}
_app = None


def setup(app):
    global _app
    _app = app
    app.on_fx_event(_on_event)
    app.add_shot_hook(_shot_hook)
    app.add_context(_context, label="Read what you highlighted")


# ---------------------------------------------------------------------------------------------- events
def _on_event(ev):
    kind = ev.get("event")
    if kind == "highlight_pending":
        with _lock:
            _state["pending"] = time.time()
            _arrived.clear()
    elif kind == "highlight":
        strokes = [[(float(x), float(y)) for x, y in s] for s in ev.get("strokes") or [] if len(s) >= 2]
        if not strokes:
            return
        with _lock:
            _state["latest"] = {"strokes": strokes, "bbox": ev.get("bbox") or _bbox(strokes), "t": time.time()}
            _state["pending"] = None
        _arrived.set()


def _bbox(strokes):
    xs = [p[0] for s in strokes for p in s]
    ys = [p[1] for s in strokes for p in s]
    return [min(xs), min(ys), max(xs), max(ys)]


def _take():
    """The highlight for this turn (waits up to WAIT_S if push-to-talk was just released mid-highlight)."""
    with _lock:
        waiting = _state["pending"] is not None and time.time() - _state["pending"] < 60
    if waiting:
        _arrived.wait(WAIT_S)
        with _lock:
            _state["pending"] = None
    with _lock:
        h = _state["latest"]
        if h and time.time() - h["t"] <= FRESH_S:
            _state["latest"] = None  # one highlight belongs to one turn
            _state["turn"] = dict(h, used_at=time.time())
            return _state["turn"]
        _state["latest"] = None
        return None


# ---------------------------------------------------------------------------------------------- screenshot
def _dpi_scale():
    try:
        from .snap import _scale
        return _scale()
    except Exception:  # noqa: BLE001
        return 1.0


def _shot_hook(img, mon):
    h = _take()
    if not h:
        return img
    try:
        from PIL import Image, ImageDraw
        sx = img.width / float(mon["width"])
        sy = img.height / float(mon["height"])
        width = max(2, int(round(WIDTH_DIP * _dpi_scale() * sx)))
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        fill = COLOR + (int(255 * ALPHA),)
        for s in h["strokes"]:
            pts = [((x - mon["left"]) * sx, (y - mon["top"]) * sy) for x, y in s]
            d.line(pts, fill=fill, width=width, joint="curve")
            r = width / 2
            for x, y in (pts[0], pts[-1]):  # round caps
                d.ellipse((x - r, y - r, x + r, y + r), fill=fill)
        base = img.convert("RGBA")
        base.alpha_composite(layer)  # one layer, so crossings don't double the alpha
        return base.convert(img.mode) if img.mode != "RGBA" else base
    except Exception as e:  # noqa: BLE001
        print(f"[highlighter] draw: {e}", flush=True)
        return img


# ---------------------------------------------------------------------------------------------- context
def _context(text, shot):
    with _lock:
        h = _state["turn"]
        _state["turn"] = None
    if h is None:
        h = _take()  # text-only turns may skip the screenshot hook
        with _lock:
            _state["turn"] = None
    if not h or time.time() - h["t"] > FRESH_S + 5:
        return None
    l, t, r, b = h["bbox"]
    bounds = _bounds_for_model(l, t, r, b, shot)
    found = ""
    try:
        found = _text_under(h["strokes"])
    except Exception as e:  # noqa: BLE001
        print(f"[highlighter] uia: {e}", flush=True)
    line = f"The user highlighted an area ({bounds}) while asking"
    if found:
        return f"{line}; text under the highlight: {found}"
    return f"{line}. The highlight is drawn on the screenshot in gold."


def _bounds_for_model(l, t, r, b, shot):
    """Bounds in the coordinates the current model uses (screenshot pixels or the 0-1000 grid)."""
    try:
        coords = _app.provider.s.get("coords", "pixels") if _app and _app.provider else "pixels"
        w, h = float(shot.width), float(shot.height)
        x0, y0, x1, y1 = l - shot.left, t - shot.top, r - shot.left, b - shot.top
        if coords == "norm1000":
            f = lambda v, d: int(round(min(max(v / d, 0), 1) * 1000))  # noqa: E731
            return f"x {f(x0, w)}-{f(x1, w)}, y {f(y0, h)}-{f(y1, h)} on the 0-1000 grid"
        kx, ky = shot.img_w / w, shot.img_h / h
        return (f"x {int(x0 * kx)}-{int(x1 * kx)}, y {int(y0 * ky)}-{int(y1 * ky)} "
                f"in screenshot pixels")
    except Exception:  # noqa: BLE001
        return f"screen px {int(l)},{int(t)} to {int(r)},{int(b)}"


def _samples(strokes, step=22.0, cap=32):
    out = []
    for s in strokes:
        acc = step
        for (x0, y0), (x1, y1) in zip(s, s[1:]):
            d = math.hypot(x1 - x0, y1 - y0)
            while acc <= d:
                k = acc / d if d else 0
                out.append((x0 + (x1 - x0) * k, y0 + (y1 - y0) * k))
                acc += step
            acc -= d
        out.append(s[-1])
    if len(out) > cap:
        out = [out[int(i * len(out) / cap)] for i in range(cap)]
    return out


def _text_under_mac(strokes, budget_s=0.35):
    """_text_under through AX (plat.mac): the name and value of the element under each sample point."""
    from . import plat, snap
    p = plat.get()
    t0 = time.perf_counter()
    seen, pieces = set(), []
    total = 0
    for x, y in _samples(strokes):
        if time.perf_counter() - t0 > budget_s or total >= MAX_TEXT:
            break
        try:
            el = p.ax_element_at(int(x), int(y))
        except Exception:  # noqa: BLE001
            continue
        if el is None or el.pid in snap.skip_pids:
            continue
        for s in (el.name, el.value):
            s = " ".join(str(s or "").split())
            if not s or s in seen or total >= MAX_TEXT:
                continue
            seen.add(s)
            s = s[:MAX_TEXT - total]
            pieces.append(s)
            total += len(s) + 3
    return " | ".join(pieces)[:MAX_TEXT]


def _text_under(strokes, budget_s=0.35):
    if sys.platform == "darwin":
        return _text_under_mac(strokes, budget_s)
    from comtypes.gen import UIAutomationClient as UIA

    from . import snap
    uia = snap._uia()
    t0 = time.perf_counter()
    seen, pieces = set(), []
    total = 0

    def add(s):
        nonlocal total
        s = " ".join(str(s or "").split())
        if not s or s in seen or total >= MAX_TEXT:
            return
        seen.add(s)
        s = s[:MAX_TEXT - total]
        pieces.append(s)
        total += len(s) + 3

    for x, y in _samples(strokes):
        if time.perf_counter() - t0 > budget_s or total >= MAX_TEXT:
            break
        pt = UIA.tagPOINT(int(x), int(y))
        try:
            el = uia.ElementFromPoint(pt)
            if el is None or el.CurrentProcessId in snap.skip_pids:
                continue
            rid = tuple(el.GetRuntimeId() or ())
        except Exception:  # noqa: BLE001
            continue
        # text documents: the line under this point, not the whole document
        try:
            tp = el.GetCurrentPattern(UIA.UIA_TextPatternId)
            if tp:
                tp = tp.QueryInterface(UIA.IUIAutomationTextPattern)
                rng = tp.RangeFromPoint(pt)
                rng.ExpandToEnclosingUnit(UIA.TextUnit_Line)
                add(rng.GetText(400))
                continue
        except Exception:  # noqa: BLE001
            pass
        if rid in seen:
            continue
        seen.add(rid)
        try:
            add(el.CurrentName)
        except Exception:  # noqa: BLE001
            pass
        try:
            vp = el.GetCurrentPattern(UIA.UIA_ValuePatternId)
            if vp:
                add(vp.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue)
        except Exception:  # noqa: BLE001
            pass
    text = " | ".join(pieces)
    return text[:MAX_TEXT]
