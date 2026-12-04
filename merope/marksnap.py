"""Snap a mark onto the text it names: poinky's MarkSnapper (tomyud1/poinky, MIT, Sources/Poinky/MarkSnapper.swift),
ported. The model says what it means ("find": the exact visible words, optional "to": where a block ends); OCR
(merope/ocr.py) finds those words on screen and the mark is fitted to their real box, so a circle is never too big,
too small or a line off.

Matching (as poinky): words are equal, or for 4+ letters within edit distance 1 (2 for 8+ letters), so one misread
letter is fine; a query of 1-2 words needs every word, 3 words two of them, 4+ three quarters; a match may span at
most 4 lines; the best score wins, ties go to the match nearest the model's own point.

snap(mark, lines, size) works in the OCR image's pixels; snap_grid() takes a 0-1000 grid mark and the monitor image.
"""
import math
import re

PAD = {"box": (6, 5), "ring": (2, 2), "highlight": (2, 2)}


def tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[^\w]+", str(s or "").lower()) if t]


def edit_distance(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[len(b)]


def similar(a: str, b: str) -> bool:
    if a == b:
        return True
    n = max(len(a), len(b))
    if n < 4:
        return False
    return edit_distance(a, b) <= (2 if n >= 8 else 1)


def _union(rs):
    x0 = min(r[0] for r in rs)
    y0 = min(r[1] for r in rs)
    x1 = max(r[0] + r[2] for r in rs)
    y1 = max(r[1] + r[3] for r in rs)
    return (x0, y0, x1 - x0, y1 - y0)


def hits(query: str, lines: list[dict], from_line: int = 0) -> list[dict]:
    q = tokens(query)
    if not q:
        return []
    flat = [(t, rect, i) for i, ln in enumerate(lines) for text, rect in ln.get("words", []) for t in tokens(text)]
    need = 1.0 if len(q) <= 2 else (0.66 if len(q) == 3 else 0.75)
    out = []
    for i in range(0, len(flat) - len(q) + 1):
        if flat[i][2] < from_line:
            continue
        span = flat[i:i + len(q)]
        if span[-1][2] - span[0][2] > 4:
            continue
        matched = [s for k, s in enumerate(span) if similar(s[0], q[k])]
        score = len(matched) / len(q)
        if score >= need and matched and (similar(span[0][0], q[0]) or len(q) >= 4):
            out.append({"rect": _union([m[1] for m in matched]), "line": matched[0][2], "end": matched[-1][2],
                        "score": score})
    return out


def locate(find: str, lines: list[dict], hint=None, to: str | None = None):
    """(x, y, w, h) of `find` on screen (with `to`: the block from find to to), or None."""
    starts = hits(find, lines)
    if not starts:
        return None

    def dist(r):
        if hint is None:
            return 0.0
        return math.hypot(r[0] + r[2] / 2 - hint[0], r[1] + r[3] / 2 - hint[1])
    best = max(starts, key=lambda h: (h["score"], -dist(h["rect"])))
    if not to:
        return best["rect"]
    reach = best["rect"][1] + best["rect"][3] + max(best["rect"][3], 12) * 14
    ends = [h for h in hits(to, lines, best["line"]) if h["end"] >= best["end"] and h["rect"][1] <= reach]
    if not ends:
        return best["rect"]
    end = min(ends, key=lambda h: (h["line"], h["rect"][0]))
    rs = [best["rect"], end["rect"]]
    left = min(best["rect"][0], end["rect"][0])
    for i in range(best["line"], end["end"] + 1):
        r = lines[i]["rect"]
        if abs(r[0] - left) <= max(r[3], 12) * 1.5:
            rs.append(r)
    return _union(rs)


def hint_of(m: dict):
    t = m.get("type")
    try:
        if t in ("box", "highlight", "ring", "frame") and "w" in m:
            return float(m["x"]) + float(m["w"]) / 2, float(m["y"]) + float(m["h"]) / 2
        if t in ("ring", "point", "target"):
            return float(m["x"]), float(m["y"])
        if t == "underline":
            return (float(m["x1"]) + float(m["x2"])) / 2, float(m["y"]) - 10
        if t == "arrow":
            return float(m["x2"]), float(m["y2"])
    except (KeyError, TypeError, ValueError):
        pass
    return None


def place(m: dict, r) -> dict:
    """Fit mark m onto box r (same units as m)."""
    x, y, w, h = r
    t = m.get("type")
    out = dict(m, snapped="text")
    if t in ("box", "ring", "highlight", "frame"):
        px, py = PAD.get(t, (2, 2))
        out.pop("r", None)
        out.update(x=x - px, y=y - py, w=w + 2 * px, h=h + 2 * py)
    elif t == "underline":
        out.update(x1=x, x2=x + w, y=y + h + 3)
    elif t == "arrow":
        try:
            x1, y1 = float(m["x1"]), float(m["y1"])
        except (KeyError, TypeError, ValueError):
            out.update(x2=x - 8, y2=y + h / 2)
            return out
        qx, qy = min(max(x1, x), x + w), min(max(y1, y), y + h)
        d = max(1.0, math.hypot(qx - x1, qy - y1))
        out.update(x2=qx - (qx - x1) / d * 8, y2=qy - (qy - y1) / d * 8)
    elif t in ("point", "target"):
        out.update(x=x + w / 2, y=y + h / 2)
    return out


def snap_grid(m: dict, img, lines: list[dict] | None = None):
    """m on the 0-1000 grid of the monitor shown in img (PIL, native pixels). Returns (mark, lines); the mark is
    unchanged when it names nothing or the text isn't on screen. lines: OCR of img, read once per turn and reused."""
    find = str(m.get("find") or "").strip()
    if not find or img is None:
        return m, lines
    if lines is None:
        from . import ocr
        lines = ocr.read(img)
    if not lines:
        return m, lines
    W, H = img.width, img.height
    hint = hint_of(m)
    hint_px = (hint[0] / 1000 * W, hint[1] / 1000 * H) if hint else None
    r = locate(find, lines, hint_px, str(m.get("to") or "") or None)
    if r is None:
        return m, lines
    out = place(_to_px(m, W, H), r)
    return _to_grid(out, W, H), lines


_XK = ("x", "x1", "x2", "w")
_YK = ("y", "y1", "y2", "h")


def _to_px(m, W, H):
    o = dict(m)
    for k in _XK:
        if isinstance(o.get(k), (int, float)):
            o[k] = float(o[k]) * W / 1000
    for k in _YK:
        if isinstance(o.get(k), (int, float)):
            o[k] = float(o[k]) * H / 1000
    return o


def _to_grid(m, W, H):
    o = dict(m)
    for k in _XK:
        if isinstance(o.get(k), (int, float)):
            o[k] = round(float(o[k]) * 1000 / W, 2)
    for k in _YK:
        if isinstance(o.get(k), (int, float)):
            o[k] = round(float(o[k]) * 1000 / H, 2)
    return o
