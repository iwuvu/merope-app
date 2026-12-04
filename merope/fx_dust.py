"""Stardust: a small, cheap particle system for Merope's overlay windows.

Particles are plain lists stepped in Python and drawn as cached glitter sprites (no blurs, no paths), capped at
250 live particles. Coordinates are the owning widget's logical (DIP) coordinates.
"""
import math
import random
import time

from PySide6.QtCore import QRectF

from . import brand

CAP = 250
PALETTES = {
    "star": [brand.STAR_CORE, brand.STARLIGHT, brand.STARLIGHT, brand.NEBULA_CYAN],
    "nebula": [brand.STARLIGHT, brand.NEBULA_CYAN, brand.NEBULA_VIOLET],
    "gold": [brand.GOLD, brand.GOLD, brand.STAR_CORE],
    "mixed": [brand.STAR_CORE, brand.STARLIGHT, brand.NEBULA_CYAN, brand.NEBULA_VIOLET, brand.GOLD],
}


class Dust:
    # particle: [x, y, vx, vy, born, life, size, color, kind, twinkle phase, drag]
    def __init__(self):
        self.p: list = []
        self.rng = random.Random()
        self.last = time.perf_counter()
        self.bounds = QRectF()

    def __len__(self):
        return len(self.p)

    def _add(self, x, y, vx, vy, life, size, palette, kind=None, drag=2.5):
        if len(self.p) >= CAP:
            # recycle the oldest so new sparkle always shows
            self.p.pop(0)
        r = self.rng
        pal = palette if isinstance(palette, (list, tuple)) else PALETTES.get(palette, PALETTES["star"])
        col = r.choice(pal)  # a list of hex colours works too (a target's colour in the flight trail)
        if kind is None:
            kind = 1 if r.random() < 0.28 else 0
        self.p.append([x, y, vx, vy, time.perf_counter(), life, size, col, kind, r.uniform(0, 6.28), drag])
        wake = getattr(self, "on_add", None)
        if wake is not None:
            wake()

    # ---- emitters ------------------------------------------------------------------------------------------
    def trail(self, x, y, dx=0.0, dy=0.0, palette="star"):
        """One glitter mote left behind a moving star (dx, dy = its motion this frame)."""
        r = self.rng
        self._add(x + r.uniform(-3, 3), y + r.uniform(-3, 3), -dx * 4 + r.uniform(-18, 18),
                  -dy * 4 + r.uniform(-10, 22), r.uniform(0.5, 1.05), r.uniform(5.0, 10.0), palette)

    def sprinkle(self, x, y, palette="star"):
        """A slower, longer-lived fleck (pen tips, highlighter)."""
        r = self.rng
        self._add(x + r.uniform(-4, 4), y + r.uniform(-4, 4), r.uniform(-14, 14), r.uniform(-22, 8),
                  r.uniform(0.6, 1.2), r.uniform(4, 9), palette)

    def burst(self, x, y, n=28, speed=150.0, palette="mixed", ring=0.0):
        """Radial burst (click ring appears / clicked, button press). ring = start radius."""
        r = self.rng
        for i in range(n):
            a = 2 * math.pi * (i + r.random() * 0.8) / n
            s = speed * r.uniform(0.45, 1.0)
            self._add(x + ring * math.cos(a), y + ring * math.sin(a), s * math.cos(a), s * math.sin(a),
                      r.uniform(0.5, 1.0), r.uniform(5, 11), palette, drag=3.2)

    def puff(self, x, y, n=9, palette="star"):
        """Hop puff: a little fan of dust kicked out sideways and down."""
        r = self.rng
        for i in range(n):
            a = math.radians(r.uniform(15, 165))  # downward half
            s = r.uniform(30, 90)
            side = -1 if i % 2 else 1
            self._add(x + side * r.uniform(2, 6), y, side * abs(s * math.cos(a)), s * math.sin(a) * 0.5,
                      r.uniform(0.35, 0.7), r.uniform(4, 7.5), palette, drag=4.0)

    # ---- step + draw ---------------------------------------------------------------------------------------
    def step(self):
        now = time.perf_counter()
        dt = min(now - self.last, 0.05)
        self.last = now
        keep = []
        l = t = 1e9
        rr = b = -1e9
        for q in self.p:
            if now - q[4] >= q[5]:
                continue
            k = math.exp(-q[10] * dt)
            q[2] *= k
            q[3] = q[3] * k + 38 * dt  # gentle settle downward
            q[0] += q[2] * dt
            q[1] += q[3] * dt
            keep.append(q)
            s = q[6]
            l, t, rr, b = min(l, q[0] - s), min(t, q[1] - s), max(rr, q[0] + s), max(b, q[1] + s)
        self.p = keep
        self.bounds = QRectF(l, t, rr - l, b - t) if keep else QRectF()
        return bool(keep)

    def paint(self, p, dpr, clip: QRectF | None = None):
        if not self.p:
            return
        now = time.perf_counter()
        base = p.opacity()
        for x, y, _vx, _vy, born, life, size, col, kind, ph, _d in self.p:
            u = (now - born) / life
            if u >= 1:
                continue
            a = (1 - u) ** 1.4 * (0.62 + 0.38 * math.sin(ph + now * 17))  # fade + glitter
            if u < 0.08:
                a *= u / 0.08
            s = size * (1 - 0.35 * u)
            r = QRectF(x - s, y - s, 2 * s, 2 * s)
            if clip is not None and not clip.intersects(r):
                continue
            p.setOpacity(base * max(0.0, a))
            p.drawImage(r, brand.sprite(col, dpr, kind))
        p.setOpacity(base)
