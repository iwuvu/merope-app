"""The control halo (CLAUDE.md §0.8): while Merope drives or runs a recipe, a soft glowing border (about 3 px, the
accent colour, a gentle pulse) round the window she works in, or round the cursor's screen when there is no window,
and a small flat pill at its top centre: "Merope is working · Step 3 · Esc to stop". When the user takes over the
pill says "You're leading — I'm watching". One Qt path for Windows and the Mac; click-through and hidden from
capture through fx.native_setup like the other overlay windows.

    {"op":"halo","on":true,"rect":[x,y,w,h]|null,"label":str,"step":int}    rect in physical px
    {"op":"halo","on":false}
"""
import math
import time

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QWidget

GLOW = 14            # room round the border for the glow (logical px)
LINE_W = 3.0
PULSE_S = 2.4        # one breath
PILL_H = 26
PILL_BG = (17, 17, 19, 236)    # #111113
FRAME_MS = 33


def pill_text(label: str = "", step: int = 0) -> str:
    parts = [label or "Merope is working"]
    if step and step > 0 and not label:
        parts.append(f"Step {int(step)}")
    elif step and step > 0 and label and "leading" not in label:
        parts.append(f"Step {int(step)}")
    if "esc" not in str(label or "").lower():      # "Watching and learning — say done or press Esc"
        parts.append("Esc to stop")
    return " · ".join(parts)


def to_logical(rect, screens, mac=False):
    """Physical px (x, y, w, h) -> a logical QRect on the screen that holds its centre. screens: [(QRect geometry,
    devicePixelRatio)]. Windows: each screen keeps its native origin; macOS: the pixel origin is the point origin x
    the largest scale (same maths as fx.to_physical)."""
    x, y, w, h = (float(v) for v in rect)
    cx, cy = x + w / 2, y + h / 2
    kmax = max((r for _, r in screens), default=1.0) or 1.0
    best = None
    for g, r in screens:
        ox, oy = (g.x() * kmax, g.y() * kmax) if mac else (g.x(), g.y())
        if ox <= cx < ox + g.width() * r and oy <= cy < oy + g.height() * r:
            best = (g, r, ox, oy)
            break
    if best is None:
        if not screens:
            return QRect(int(x), int(y), int(w), int(h)), None
        g, r = screens[0]
        best = (g, r, g.x() * (kmax if mac else 1), g.y() * (kmax if mac else 1))
    g, r, ox, oy = best
    out = QRect(int(round(g.x() + (x - ox) / r)), int(round(g.y() + (y - oy) / r)), int(round(w / r)),
                int(round(h / r)))
    return out.intersected(g), g


class Halo(QWidget):
    def __init__(self, flags, native_setup, color=lambda: QColor("#9DB8FF"), mac=False):
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self._native = native_setup
        self._color = color
        self._mac = mac
        self.on = False
        self.rect_px = None
        self.label = ""
        self.step = 0
        self.t0 = time.perf_counter()
        self.target = QRect()
        self.font = QFont("Segoe UI Variable Text")
        self.font.setPixelSize(12)
        self.font.setWeight(QFont.DemiBold)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update)

    # ---- commands
    def apply(self, cmd: dict):
        if not cmd.get("on"):
            self.off()
            return
        r = cmd.get("rect")
        self.rect_px = list(r) if isinstance(r, (list, tuple)) and len(r) == 4 else None
        self.label = str(cmd.get("label") or "")
        try:
            self.step = int(cmd.get("step") or 0)
        except (TypeError, ValueError):
            self.step = 0
        if not self.on:
            self.t0 = time.perf_counter()
        self.on = True
        self._place()
        if not self.isVisible():
            self.show()
            self._native(self)          # click-through + hidden from capture (again after a hide on the Mac)
        if not self.timer.isActive():
            self.timer.start(FRAME_MS)
        self.update()

    def off(self):
        self.on = False
        self.timer.stop()
        if self.isVisible():
            self.hide()

    def text(self) -> str:
        return pill_text(self.label, self.step)

    def _place(self):
        target = None
        if self.rect_px:
            screens = [(s.geometry(), s.devicePixelRatio()) for s in QGuiApplication.screens()]
            target, _ = to_logical(self.rect_px, screens, self._mac)
            if target.width() < 40 or target.height() < 40:
                target = None
        if target is None:
            scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            target = scr.geometry()
        self.target = target
        g = target.adjusted(-GLOW, -GLOW, GLOW, GLOW)
        if g != self.geometry():
            self.setGeometry(g)

    # ---- paint
    def paintEvent(self, _e):
        if not self.on:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QColor(self._color())
        breath = 0.5 + 0.5 * math.sin((time.perf_counter() - self.t0) * 2 * math.pi / PULSE_S)
        r = QRectF(GLOW, GLOW, self.width() - 2 * GLOW, self.height() - 2 * GLOW)
        for width, alpha in ((14.0, 16), (9.0, 30), (5.0, 60)):      # the soft glow, widest first
            cc = QColor(c)
            cc.setAlpha(int(alpha * (0.7 + 0.3 * breath)))
            p.setPen(QPen(cc, width))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r, 10, 10)
        cc = QColor(c)
        cc.setAlpha(int(150 + 90 * breath))
        p.setPen(QPen(cc, LINE_W))
        p.drawRoundedRect(r, 10, 10)
        # the pill, top centre
        p.setFont(self.font)
        fm = QFontMetricsF(self.font)
        t = self.text()
        w = fm.horizontalAdvance(t) + 28
        pill = QRectF(r.center().x() - w / 2, r.top() + 10, w, PILL_H)
        p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 110), 1.0))
        p.setBrush(QColor(*PILL_BG))
        p.drawRoundedRect(pill, PILL_H / 2, PILL_H / 2)
        dot = QColor(c)
        dot.setAlpha(int(160 + 95 * breath))
        p.setPen(Qt.NoPen)
        p.setBrush(dot)
        p.drawEllipse(QRectF(pill.left() + 10, pill.center().y() - 3, 6, 6))
        p.setPen(QColor(236, 236, 240))
        p.drawText(pill.adjusted(20, 0, -6, 0), Qt.AlignVCenter | Qt.AlignHCenter, t)
        p.end()
