"""Where on the screen is calm? For a card the model didn't place ("card" mark without x/y): the spot where it
covers the least text, controls and pictures.

Like HeyClicky's stage placement (findings/10: a figure floats on calm screen, or stands on a card when the area is
busy, measured as the share of busy 64-px tiles): the screenshot is cut into tiles, each tile's edge energy says
how busy it is, and a summed-area table finds the card-sized window with the fewest busy tiles. The notch strip at
the top and the caption band at the bottom are kept free.
"""
import base64
import io

import numpy as np

TILE = 32            # px of the downscaled screenshot (it is ~1280 wide, so ~64 screen px on a 2560 display)
BUSY = 9.0           # mean |gradient| above this = busy tile
TOP_KEEP, BOTTOM_KEEP = 0.06, 0.14


def busy_map(gray: np.ndarray) -> np.ndarray:
    g = gray.astype(np.float32)
    gx = np.abs(np.diff(g, axis=1, prepend=g[:, :1]))
    gy = np.abs(np.diff(g, axis=0, prepend=g[:1, :]))
    e = gx + gy
    th, tw = e.shape[0] // TILE, e.shape[1] // TILE
    e = e[:th * TILE, :tw * TILE].reshape(th, TILE, tw, TILE).mean(axis=(1, 3))
    return (e > BUSY).astype(np.float32)


def calm_spot(gray: np.ndarray, w_frac: float, h_frac: float, prefer_right=True, avoid=()) -> tuple[float, float, float]:
    """(x, y, busy share) on the 0-1000 grid for a window of w_frac x h_frac of the screen.
    avoid: (x, y, w, h) 0-1000 rects already taken this turn (earlier cards): treated as fully busy, so a second
    topic's card never lands on the first one (2026-11-29: G6PD and aminoglycoside cards got the same spot)."""
    b = busy_map(gray)
    th, tw = b.shape
    if th == 0 or tw == 0:
        return 520.0, 120.0, 1.0
    if avoid:
        b = np.array(b, dtype=float, copy=True)
        for ax, ay, aw, ah in avoid:
            x0, y0 = max(0, int(ax / 1000 * tw)), max(0, int(ay / 1000 * th))
            x1, y1 = min(tw, int(np.ceil((ax + aw) / 1000 * tw))), min(th, int(np.ceil((ay + ah) / 1000 * th)))
            b[y0:y1, x0:x1] = 4.0
    ww, wh = max(1, round(w_frac * tw)), max(1, round(h_frac * th))
    top, bottom = int(np.ceil(TOP_KEEP * th)), th - int(np.ceil(BOTTOM_KEEP * th))
    wh = min(wh, max(1, bottom - top))
    ww = min(ww, tw)
    S = np.pad(b, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    best = None
    for y in range(top, max(top, bottom - wh) + 1):
        for x in range(0, tw - ww + 1):
            s = S[y + wh, x + ww] - S[y, x + ww] - S[y + wh, x] + S[y, x]
            share = s / (ww * wh)
            # nearer the right edge wins ties (the user's work is usually on the left), then higher up
            score = share + (0.04 * (1 - x / max(1, tw - ww)) if prefer_right else 0) + 0.01 * (y - top) / max(1, th)
            if best is None or score < best[0]:
                best = (score, x, y, share)
    _, x, y, share = best
    return x / tw * 1000, y / th * 1000, float(share)


def gray_from_shot(shot) -> np.ndarray | None:
    try:
        from PIL import Image
        b64 = shot.images[0][0]
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("L")
        return np.asarray(img)
    except Exception:  # noqa: BLE001
        return None


def place_card(mark: dict, shot, avoid=()) -> dict:
    """A card mark with no x/y (or "x": "auto") gets the calmest spot. w/h (0-1000) default to 44% x 64%.
    avoid: rects of cards already placed this turn."""
    if mark.get("type") != "card" or (isinstance(mark.get("x"), (int, float)) and isinstance(mark.get("y"), (int, float))):
        return mark
    m = dict(mark)
    w, h = float(m.get("w") or 440), float(m.get("h") or 640)
    gray = gray_from_shot(shot)
    if gray is None:
        x = 1000 - w - 20 if not avoid else 20
        m.update(x=x, y=80, w=w, h=h)
        return m
    x, y, _share = calm_spot(gray, w / 1000, h / 1000, avoid=avoid)
    m.update(x=round(x, 1), y=round(y, 1), w=w, h=h)
    return m
