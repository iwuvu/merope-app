"""Highlights that hug the words: a "highlight" mark the model drew as a loose box over some text becomes one wash
per line of the words actually under it, from Windows UI Automation TextPattern ranges (GetBoundingRectangles).

HeyClicky's highlighter washes the text itself, not the model's guess of a box. Same idea: find the text control
under the box (UIA ElementFromPoint, walking up a few levels to the element with a TextPattern), take the range
from the word at the box's top-left to the word at its bottom-right, and use the line rectangles of that range
that fall inside the box. When there is no text pattern, nothing agrees, or it takes too long, the model's box is
kept (like snap.py). The result is `lines` [[x, y, w, h], ...] on the 0-1000 grid (fx.py draws a wash per line)
and the mark's own box becomes their union, so scroll following and colours still use one box.
"""
import sys
import time

TEXT_PATTERN = 10014
TEXTUNIT_WORD = 2
END = 1
MAX_LINES = 8
LEVELS = 5


def _ranges_rects(rng) -> list:
    """[(l, t, r, b)] from IUIAutomationTextRange.GetBoundingRectangles (a flat [l, t, w, h, ...] array)."""
    flat = list(rng.GetBoundingRectangles() or ())
    out = []
    for i in range(0, len(flat) - 3, 4):
        l, t, w, h = (float(v) for v in flat[i:i + 4])
        if w > 0 and h > 0:
            out.append((l, t, l + w, t + h))
    return out


def pick_lines(rects, box, max_lines=MAX_LINES):
    """The line rectangles that belong to the model's box (l, t, r, b), clipped to it widened a little, or None
    when they don't agree with it (too many lines, far too small or too big, tiny rects). Pure (tests)."""
    l, t, r, b = box
    bw, bh = max(r - l, 1.0), max(b - t, 1.0)
    pad_x, pad_y = max(12.0, 0.15 * bw), max(6.0, 0.25 * bh)
    out = []
    for (x0, y0, x1, y1) in rects:
        if y1 - y0 < 6 or x1 - x0 < 4:
            continue
        cy = (y0 + y1) / 2
        if not (t - pad_y <= cy <= b + pad_y) or x1 < l - pad_x or x0 > r + pad_x:
            continue
        out.append((max(x0, l - pad_x), y0, min(x1, r + pad_x), y1))
    if not out or len(out) > max_lines:
        return None
    # one rect per visual line: merge pieces whose vertical middles are within half a line
    out.sort(key=lambda q: ((q[1] + q[3]) / 2, q[0]))
    merged = [list(out[0])]
    for q in out[1:]:
        m = merged[-1]
        if abs((q[1] + q[3]) / 2 - (m[1] + m[3]) / 2) < 0.5 * (m[3] - m[1]):
            m[0], m[1], m[2], m[3] = min(m[0], q[0]), min(m[1], q[1]), max(m[2], q[2]), max(m[3], q[3])
        else:
            merged.append(list(q))
    area = sum((q[2] - q[0]) * (q[3] - q[1]) for q in merged)
    if not 0.15 <= area / (bw * bh) <= 4.0:
        return None
    return [tuple(q) for q in merged]


def text_lines(box, deadline_s=0.25):
    """Line rectangles (physical px) of the text under box (l, t, r, b), or None."""
    if sys.platform == "darwin":   # AXRangeForPosition / AXBoundsForRange through plat.mac
        try:
            from . import plat
            rects = plat.get().ax_text_lines(box, deadline_s)
            if not rects:
                return None
            return pick_lines([(x, y, x + w, y + h) for x, y, w, h in rects], box)
        except Exception:  # noqa: BLE001
            return None
    t0 = time.perf_counter()
    try:
        from comtypes.gen import UIAutomationClient as UIA

        from . import snap
        uia = snap._uia()
        l, t, r, b = box
        cx, cy = (l + r) / 2, (t + b) / 2
        el = uia.ElementFromPoint(UIA.tagPOINT(int(cx), int(cy)))
        walker = uia.ControlViewWalker
        tp = None
        for _ in range(LEVELS):
            if el is None or time.perf_counter() - t0 > deadline_s or el.CurrentProcessId in snap.skip_pids:
                return None
            p = el.GetCurrentPattern(TEXT_PATTERN)
            if p:
                tp = p.QueryInterface(UIA.IUIAutomationTextPattern)
                break
            el = walker.GetParentElement(el)
        if tp is None:
            return None
        inset_x, inset_y = min(4.0, (r - l) / 4), min(4.0, (b - t) / 4)
        a = tp.RangeFromPoint(UIA.tagPOINT(int(l + inset_x), int(t + inset_y)))
        z = tp.RangeFromPoint(UIA.tagPOINT(int(r - inset_x), int(b - inset_y)))
        a.ExpandToEnclosingUnit(TEXTUNIT_WORD)
        z.ExpandToEnclosingUnit(TEXTUNIT_WORD)
        a.MoveEndpointByRange(END, z, END)
        if not str(a.GetText(2000) or "").strip() or time.perf_counter() - t0 > deadline_s:
            return None
        return pick_lines(_ranges_rects(a), box)
    except Exception:  # noqa: BLE001 - no UIA, no text pattern, a provider that throws: keep the model's box
        return None


def hug_mark(mark: dict, mon) -> dict:
    """A "highlight" mark on the 0-1000 grid of monitor mon=(left, top, w, h) -> a copy with `lines` when the
    words under it were found, else the mark as it was."""
    if mark.get("type") != "highlight" or mark.get("lines"):
        return mark
    left, top, w, h = mon
    try:
        x, y, mw, mh = (float(mark[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError):
        return mark
    if w <= 0 or h <= 0 or mw <= 0 or mh <= 0:
        return mark
    box = (left + x / 1000 * w, top + y / 1000 * h, left + (x + mw) / 1000 * w, top + (y + mh) / 1000 * h)
    lines = text_lines(box)
    if not lines:
        return mark
    g = [[(q[0] - left) * 1000 / w, (q[1] - top) * 1000 / h, (q[2] - q[0]) * 1000 / w, (q[3] - q[1]) * 1000 / h]
         for q in lines]
    x0, y0 = min(q[0] for q in g), min(q[1] for q in g)
    x1, y1 = max(q[0] + q[2] for q in g), max(q[1] + q[3] for q in g)
    return dict(mark, lines=[[round(v, 2) for v in q] for q in g], x=x0, y=y0, w=x1 - x0, h=y1 - y0, hugged=True)
