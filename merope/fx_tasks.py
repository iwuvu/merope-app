"""The task rail: what Merope (and her agents) are doing right now, as small cards down the right edge.

One card per running task or job (fx op "task"): a heading (who · title) with a spinner while working, the
agent's live line, its own plan as a checklist, and its latest tool steps. A step spins while it runs, draws a
tick when its result comes back, dims, and folds away a moment later; plan items tick in a short cascade
(HeyClicky PlanCascade.StepDelay 0.09 s). When the task is done the heading turns into a tick, the summary shows
for a few seconds and the card fades and slides out. Needs-you cards stay until answered. Click-through, hidden
from capture like the rest of the overlay.

    {"op":"task","id":"j1","title":"Remove the date","who":"Merope","color":"#9DB8FF","state":"Working",
     "line":"Looking at the bar config","plan":[{"id":"1","text":"Find the config","state":"done"}, ...],
     "steps":[{"id":"toolu_1","label":"Reading …/with-glazewm.html","state":"run"}, ...]}
    {"op":"task_remove","id":"j1"}
"""
import math
import re
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QConicalGradient, QRadialGradient, QRegion
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import brand

W = 340.0             # card width
GAP = 10.0            # between cards
TOP = 64.0            # from the top of the screen's work area
RIGHT = 16.0          # from the screen's right edge
PAD = 12.0
HEAD_H = 22.0
LINE_H = 17.0
ROW_H = 20.0
CORNER = 14.0
PLATE = (9, 12, 36, 244)
BORDER = (255, 255, 255, 30)
DONE_C = "#5BE38A"
FAIL_C = "#FF7A66"
ASK_C = brand.GOLD
T_IN = 0.28           # card slides in
T_TICK = 0.26         # a tick draws itself
STEP_DIM = 1.2        # a done step dims after this ...
STEP_FOLD = 3.2       # ... and folds away after this (seconds since it finished)
CASCADE = 0.09        # plan ticks one after another
HOLD = {"Done": 3.5, "Stopped": 2.5, "Failed": 10.0}   # card stays this long after it ends
T_OUT = 0.45
MAX_STEPS_SHOWN = 5


def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def _font(px, weight=None):
    f = QFont("Segoe UI Variable Text")
    f.setPixelSize(int(px))
    if weight is not None:
        f.setWeight(weight)
    return f


def _plain(t):
    """Keep a tooltip line readable for anyone: no paths, ids or command-like bits."""
    t = re.sub(r"[A-Za-z]:\\[^\s]*|(?:[\w.-]*/){2,}[\w.-]*|\b[0-9a-f]{8,}\b|\bj\d+\b|`[^`]*`", "", t)
    return re.sub(r"\s+", " ", t).strip(" -·:,")


# Fallback star colour per agent name (the colour sent with the task follows the kind of task; soft, calm). Edit here; unknown agents fall back to the colour they send.
AGENT_COLORS = {
    "Merope": "#9DB8FF",    # starlight blue
    "Atlas": "#E8AE92",     # ember orange
    "Electra": "#8FCBE3",   # sky cyan
    "Maia": "#E7AFC8",      # rose pink
    "Alcyone": "#A8B8E6",   # lavender
    "Taygete": "#98D4BF",   # mint
    "Celaeno": "#B9AAE3",   # orchid
    "Asterope": "#BCC8DC",  # silver blue
}


STATUS_TEXT = {"Working": "Working", "Queued": "Waiting", "NeedsYou": "Waiting for you", "Done": "Done",
               "Failed": "Didn't finish", "Stopped": "Stopped"}


class TaskRail(QWidget):
    def __init__(self, flags, native_setup):
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.f_head = _font(13, QFont.DemiBold)
        self.f_line = _font(12)
        self.f_row = _font(12)
        self.f_chip = _font(10, QFont.DemiBold)
        self.fm_head, self.fm_line, self.fm_row = (QFontMetricsF(self.f_head), QFontMetricsF(self.f_line),
                                                    QFontMetricsF(self.f_row))
        self.on_glow = None   # called when a ring's completion glow fires (fx.py plays the chime)
        self.cards: dict[str, dict] = {}
        self.order: list[str] = []
        self._content_h = 0.0
        self._max_h = 600
        self._place()
        self._native = native_setup
        self._tips = []
        self._hits = []     # (job id, rect in widget coords) of every star / bubble, for clicks and the input mask
        self._mask_key = None
        self.setCursor(Qt.PointingHandCursor)
        self._shown = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._frame)

    # ---- placement: right edge of the screen the cursor is on when a card arrives
    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        w = int(W + 40)
        h = int(min(a.height() - TOP - 40, max(40.0, self._content_h + 24)))
        self._max_h = int(a.height() - TOP - 40)
        # side panel: down the right edge (the cards are centred in the widget, which has 20 px spare each side)
        self.setGeometry(QRect(int(a.right() + 1 - w - RIGHT + 20), int(a.top() + TOP), w, h))

    def _ensure_shown(self):
        if not self._shown:
            self._place()
            self.show()
            self._native(self)
            self._shown = True
            self._native_done = True
        if not self.timer.isActive():
            self.timer.start(16)

    # ---- commands
    def set_task(self, cmd: dict):
        jid = str(cmd.get("id") or "")
        if not jid:
            return
        now = time.perf_counter()
        c = self.cards.get(jid)
        if c is None:
            c = {"id": jid, "t_in": now, "rows": {}, "state": "", "t_state": now, "y": None, "out": None}
            self.cards[jid] = c
            self.order.insert(0, jid)
        c["title"] = str(cmd.get("title") or c.get("title") or "Task")
        c["who"] = str(cmd.get("who") or c.get("who") or "Merope")
        col = QColor(str(cmd.get("color") or "") or AGENT_COLORS.get(c["who"], ""))
        c["color"] = col if col.isValid() else QColor(brand.STARLIGHT)
        c["line"] = str(cmd.get("line") or "")
        c["desc"] = _plain(str(cmd.get("desc") or cmd.get("description") or c["title"]))
        c["where"] = _plain(str(cmd.get("where") or cmd.get("destination") or ""))
        prog = cmd.get("progress")
        plan = cmd.get("plan") or []
        try:
            prog = float(prog) if prog is not None else None
            if prog is not None and prog > 1:
                prog /= 100.0
        except (TypeError, ValueError):
            prog = None
        if prog is None and plan:
            prog = sum(1 for it in plan if it.get("state") == "done") / len(plan)
        if prog is None:    # no plan: a gentle estimate from the steps taken so far
            n = len(cmd.get("steps") or [])
            c["_n"] = max(c.get("_n", 0), n)
            prog = min(0.9, 0.08 + 0.1 * c["_n"])
        c["progress"] = max(0.0, min(1.0, prog))
        if str(cmd.get("state") or "Working") == "Done":
            c["progress"] = 1.0
        st = str(cmd.get("state") or "Working")
        if st != c["state"]:
            c["state"], c["t_state"] = st, now
            c["out"] = None
            if st == "Done" and self.on_glow:
                self.on_glow()      # the ring's completion flare starts now: chime with it
        self._merge_rows(c, cmd.get("plan") or [], cmd.get("steps") or [], now)
        self._ensure_shown()

    def remove(self, jid):
        c = self.cards.get(str(jid))
        if c and c["out"] is None:
            c["out"] = time.perf_counter()

    def _merge_rows(self, c, plan, steps, now):
        rows = c["rows"]
        seen = set()
        k_prev_done = 0
        for i, it in enumerate(plan[:8]):
            key = "p" + str(it.get("id") or i)
            seen.add(key)
            r = rows.get(key)
            state = it.get("state") if it.get("state") in ("todo", "run", "done") else "todo"
            if r is None:
                r = rows[key] = {"kind": "plan", "t_in": now + i * CASCADE, "t_change": now, "state": state,
                                 "order": i}
            elif r["state"] != state:
                # several items finishing in one update tick one after another
                r["t_change"] = now + (k_prev_done * CASCADE if state == "done" else 0)
                if state == "done":
                    k_prev_done += 1
                r["state"] = state
            r["text"], r["order"] = str(it.get("text") or ""), i
        for j, it in enumerate(steps):
            key = "s" + str(it.get("id") or j)
            seen.add(key)
            r = rows.get(key)
            state = it.get("state") if it.get("state") in ("run", "done", "fail") else "run"
            if r is None:
                r = rows[key] = {"kind": "step", "t_in": now, "t_change": now, "state": state, "order": 100 + j,
                                 "seq": now}
            elif r["state"] != state:
                r["state"], r["t_change"] = state, now
            r["text"] = str(it.get("label") or "")
        for key in list(rows):  # a plan rewritten by the agent: items it dropped fold away
            if key.startswith("p") and key not in seen and not rows[key].get("gone"):
                rows[key]["gone"] = now

    # ---- animation
    def _frame(self):
        now = time.perf_counter()
        for jid in list(self.order):
            c = self.cards[jid]
            hold = HOLD.get(c["state"])
            if c["out"] is None and hold is not None and now - c["t_state"] > hold:
                c["out"] = now
            if c["out"] is not None and now - c["out"] > T_OUT:
                self.order.remove(jid)
                self.cards.pop(jid, None)
        if not self.order:
            # nothing left to show: close the window so no empty rectangle stays on screen
            self.timer.stop()
            self._content_h = 0.0
            self._shown = False
            self.hide()
            return
        want = int(min(self._max_h, max(100.0, self._content_h + 24)))
        if abs(want - self.height()) > 2:
            self.resize(self.width(), want)
        self._apply_mask()
        self.update()

    def _apply_mask(self):
        """Only the stars and bubbles take clicks; the rest of the strip stays click-through."""
        key = tuple((j, int(r.x()), int(r.y()), int(r.width()), int(r.height())) for j, r in self._hits + self._tips)
        if key == self._mask_key:
            return
        self._mask_key = key
        reg = QRegion()
        for _j, r in self._hits + self._tips:
            reg = reg.united(QRegion(r.toAlignedRect()))
        self.setMask(reg if self._hits else QRegion(0, 0, 1, 1))

    def mousePressEvent(self, e):
        pos = e.position()
        for jid, r in reversed(self._hits):
            if r.contains(pos):
                from .fx import emit   # lazy: fx imports this module
                emit({"event": "job_click", "id": jid})
                return

    def _row_alpha_height(self, r, now, card_done):
        """(opacity, height factor) of a row right now; height 0 = folded away."""
        a_in = ease_out((now - r["t_in"]) / 0.22)
        h = a_in
        op = a_in
        if r["kind"] == "step" and r["state"] in ("done", "fail") and not card_done:
            since = now - r["t_change"]
            if r["state"] == "done":
                if since > STEP_DIM:
                    op *= 0.55
                if since > STEP_FOLD:
                    f = ease_out((since - STEP_FOLD) / 0.35)
                    h *= 1 - f
                    op *= 1 - f
        if r.get("gone"):
            f = ease_out((now - r["gone"]) / 0.3)
            h *= 1 - f
            op *= 1 - f
        if r["kind"] == "plan" and r["state"] == "done":
            op *= 0.78
        return op, h

    def _visible_rows(self, c, now):
        card_done = c["state"] in ("Done", "Failed", "Stopped")
        plan = sorted((r for k, r in c["rows"].items() if r["kind"] == "plan"), key=lambda r: r["order"])
        steps = sorted((r for r in c["rows"].values() if r["kind"] == "step"), key=lambda r: r["seq"])
        if card_done:
            steps = [] if plan else steps[-3:]
        else:
            live = [r for r in steps if self._row_alpha_height(r, now, False)[1] > 0.01]
            steps = live[-(3 if plan else MAX_STEPS_SHOWN):]
        out = []
        for r in plan + steps:
            op, h = self._row_alpha_height(r, now, card_done)
            if h > 0.01:
                out.append((r, op, h))
        return out

    # ---- painting: every job is one of the user's agents, a small star down the right edge. It pulses while it
    # works; when it needs something it pulses harder and extends a speech bubble with the question.
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        now = time.perf_counter()
        y = 0.0
        sx = self.width() - 32.0           # star centre x
        bw = self.width() - 32.0 - 26.0 - 8.0   # bubble width (left of the star)
        hits = []
        tips = []
        cur = self.mapFromGlobal(QCursor.pos())
        hover = None
        for jid in self.order:
            c = self.cards[jid]
            st = c["state"]
            ask = st == "NeedsYou"
            text = (c["line"] or "").strip() if ask else ""
            bh, lines = 0.0, ""
            if ask:
                lines = text or c["title"]
                tw = bw - 24
                br = self.fm_line.boundingRect(QRectF(0, 0, tw, 200), int(Qt.TextWordWrap), lines)
                bh = min(br.height(), LINE_H * 3 + 4) + HEAD_H + 16
            slot = max(60.0, bh)
            c["y"] = y if c["y"] is None else c["y"] + (y - c["y"]) * 0.22
            a_in = ease_out((now - c["t_in"]) / T_IN)
            op, dx = a_in, (1 - a_in) * 28
            if c["out"] is not None:
                f = ease_out((now - c["out"]) / T_OUT)
                op *= 1 - f
                dx += f * 34
            if op > 0.003:
                p.save()
                p.setOpacity(op)
                p.translate(dx, c["y"] + slot / 2)
                accent = QColor(c["color"])
                col = {"Done": QColor(DONE_C), "Failed": QColor(FAIL_C), "NeedsYou": QColor(ASK_C)}.get(st, accent)
                busy = st in ("Working", "Queued")
                rate = 5.5 if ask else 2.4
                pulse = 0.5 + 0.5 * math.sin(now * rate)
                if ask:
                    e = ease_out((now - c["t_state"]) / 0.35)
                    bx = sx - 26 - bw * e
                    br_ = QRectF(bx, -bh / 2, bw * e, bh)
                    p.save()
                    p.setClipRect(br_.adjusted(-2, -2, 2, 2))
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(*PLATE))
                    p.drawRoundedRect(QRectF(sx - 26 - bw, -bh / 2, bw, bh), 22, 22)
                    p.setFont(self.f_head)
                    p.setPen(col.lighter(115))
                    tx = sx - 26 - bw + 12
                    p.drawText(QRectF(tx, -bh / 2 + 6, bw - 24, HEAD_H), Qt.AlignVCenter | Qt.AlignLeft,
                               self.fm_head.elidedText(c["who"] + " · " + c["title"], Qt.ElideRight, bw - 24))
                    p.setFont(self.f_line)
                    p.setPen(QColor(brand.STAR_CORE))
                    p.drawText(QRectF(tx, -bh / 2 + 6 + HEAD_H, bw - 24, bh - HEAD_H - 10),
                               int(Qt.TextWordWrap | Qt.AlignTop | Qt.AlignLeft), lines)
                    p.restore()
                p.translate(sx, 0)
                hits.append((jid, QRectF(sx + dx - 30, c['y'] + slot / 2 - 30, 60, 60).adjusted(-2, -2, 2, 2)))
                if ask:
                    hits.append((jid, QRectF(sx + dx - 26 - bw * e, c['y'] + slot / 2 - bh / 2, bw * e, bh)))
                k = 1.0 + (0.18 * pulse if busy or ask else 0.0)
                glow = (0.6 + 0.9 * pulse) if (busy or ask) else 0.5
                if QRectF(sx + dx - 30, c['y'] + slot / 2 - 30, 60, 60).contains(QPointF(cur)) and c["out"] is None:
                    hover = (c, c["y"] + slot / 2, col)
                self._halo(p, col, now, c, st, busy or ask)
                brand.draw_star(p, col, scale=2.7 * k, glow=glow, nebula=busy or ask)
                if st == "Done":
                    self._tick(p, 0, 0.5, 8.0, QColor("#06101F"), ease_out((now - c["t_state"]) / T_TICK))
                elif st == "Failed":
                    self._cross(p, 0, 0, 7.0, QColor("#06101F"), ring=False)
                if st in ("Working", "Queued", "NeedsYou", "Done"):
                    p.setFont(self.f_chip)
                    pc = QColor(col.lighter(130))
                    pc.setAlphaF(0.95)
                    p.setPen(pc)
                    p.drawText(QRectF(-24, 17, 48, 14), Qt.AlignCenter, "%d%%" % round(c["progress"] * 100))
                p.restore()
            y += (slot + GAP) * (1 if c["out"] is None else max(0.0, 1 - ease_out((now - c["out"]) / T_OUT)))
        self._content_h = max(0.0, y - GAP)
        self._hits = hits
        if hover:
            tips.append(("tip", self._paint_tip(p, hover[0], sx - 30, hover[1], hover[2])))
        self._tips = tips
        p.end()

    def _paint_tip(self, p, c, right, cy, col):
        """Small soft dark tooltip to the left of the hovered star. Returns its rect (for the input mask)."""
        tw, pad = 220.0, 10.0
        lines = [(c["desc"] or c["title"], self.f_line, QColor(brand.STAR_CORE))]
        if c.get("where"):
            lines.append(("In: " + c["where"], self.f_chip, QColor(brand.MIST)))
        prog = c.get("progress")
        st = c["state"]
        if st == "Done":
            prog = None
        fm = self.fm_line
        d_rect = fm.boundingRect(QRectF(0, 0, tw - 2 * pad, 100), int(Qt.TextWordWrap), lines[0][0])
        d_h = min(d_rect.height(), LINE_H * 2 + 2)
        h = pad * 2 + d_h + (16 if c.get("where") else 0) + 18
        r = QRectF(right - tw - 8, max(2.0, min(cy - h / 2, self.height() - h - 2)), tw, h)
        p.save()
        p.setOpacity(1.0)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*PLATE))
        p.drawRoundedRect(r, 20, 20)
        y = r.top() + pad
        p.setFont(self.f_line)
        p.setPen(QColor(brand.STAR_CORE))
        p.drawText(QRectF(r.left() + pad, y, tw - 2 * pad, d_h), int(Qt.TextWordWrap | Qt.AlignTop | Qt.AlignLeft),
                   lines[0][0])
        y += d_h + 2
        if c.get("where"):
            p.setFont(self.f_chip)
            p.setPen(QColor(brand.MIST))
            p.drawText(QRectF(r.left() + pad, y, tw - 2 * pad, 14), Qt.AlignVCenter | Qt.AlignLeft, "In: " + c["where"])
            y += 16
        p.setFont(self.f_chip)
        sc = QColor(DONE_C if st == "Done" else FAIL_C if st == "Failed" else ASK_C if st == "NeedsYou" else brand.MIST)
        if prog is not None and st in ("Working", "Queued"):
            label = "%d%%" % round(prog * 100)
            where_txt = ""
            p.setPen(sc)
            p.drawText(QRectF(r.left() + pad, y, 36, 14), Qt.AlignVCenter | Qt.AlignLeft, label)
            bar = QRectF(r.left() + pad + 40, y + 5.5, tw - 2 * pad - 40, 3)
            tr = QColor(255, 255, 255, 28)
            p.setPen(Qt.NoPen)
            p.setBrush(tr)
            p.drawRoundedRect(bar, 1.5, 1.5)
            fc = QColor(col)
            fc.setAlpha(200)
            p.setBrush(fc)
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(3.0, bar.width() * prog), 3), 1.5, 1.5)
        else:
            p.setPen(sc)
            p.drawText(QRectF(r.left() + pad, y, tw - 2 * pad, 14), Qt.AlignVCenter | Qt.AlignLeft,
                       STATUS_TEXT.get(st, st))
        p.restore()
        return r

    def _halo(self, p, col, now, c, st, lively):
        """Soft pulsing glow on the star itself: no outline, no ring. Done flares once, then settles."""
        since = now - c["t_state"]
        flare = max(0.0, 1.0 - since / 1.4) if st == "Done" else 0.0
        pulse = 0.5 + 0.5 * math.sin(now * (3.2 if st == "NeedsYou" else 2.0))
        a = (0.16 + 0.22 * pulse) if lively else 0.12
        a = min(0.9, a + 0.5 * flare)
        rad = 30.0 + (8.0 * pulse if lively else 0.0) + 14.0 * flare
        g = QRadialGradient(QPointF(0, 0), rad)
        for stop, k in ((0.0, 1.0), (0.4, 0.55), (0.75, 0.18), (1.0, 0.0)):
            gc = QColor(col)
            gc.setAlphaF(a * k)
            g.setColorAt(stop, gc)
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawEllipse(QPointF(0, 0), rad, rad)
        p.restore()

    RING_R = 25.0

    def _ring(self, p, col, now, c, st, lively):
        """Flat game-style ring round a star: smooth hollow circle, soft outer glow, slow idle shimmer. On
        completion (Done) it flares brighter and sends out one expanding burst ring, then settles."""
        R = self.RING_R
        since = now - c["t_state"]
        flare = max(0.0, 1.0 - since / 1.4) if st == "Done" else 0.0     # 1 -> 0 over 1.4 s
        base = 0.55 + (0.2 if lively else 0.0) + 0.45 * flare
        p.save()
        p.setBrush(Qt.NoBrush)
        # soft outer glow: three widening, fading strokes (cheap, no blur)
        for w, a in ((11.0, 0.07), (7.0, 0.11), (4.0, 0.16)):
            gc = QColor(col)
            gc.setAlphaF(min(1.0, a * (1.0 + 2.2 * flare) * (0.8 + 0.2 * base)))
            p.setPen(QPen(gc, w + 3.0 * flare))
            p.drawEllipse(QPointF(0, 0), R, R)
        # the ring itself, with a slowly turning highlight sweeping round it
        g = QConicalGradient(QPointF(0, 0), -(now * 70.0) % 360.0)
        lo, hi = QColor(col), QColor(brand.STAR_CORE)
        lo.setAlphaF(min(1.0, base))
        hi.setAlphaF(min(1.0, base + 0.3))
        g.setColorAt(0.0, hi)
        g.setColorAt(0.18, lo)
        g.setColorAt(0.82, lo)
        g.setColorAt(1.0, hi)
        if flare > 0:
            p.setPen(QPen(QBrush(g), 2.4 * flare))
            p.drawEllipse(QPointF(0, 0), R, R)
        if st == "Done" and since < 0.8:        # burst: one ring races outward and fades
            e = ease_out(since / 0.8)
            bc = QColor(col.lighter(130))
            bc.setAlphaF(0.85 * (1 - e))
            p.setPen(QPen(bc, 3.0 * (1 - e) + 0.8))
            p.drawEllipse(QPointF(0, 0), R + 20.0 * e, R + 20.0 * e)
        p.restore()

    def _paint_card(self, p, c, rows, line, h, now):
        rect = QRectF(0, 0, W, h)
        p.setPen(QPen(QColor(*BORDER), 1))
        p.setBrush(QColor(*PLATE))
        p.drawRoundedRect(rect, CORNER, CORNER)
        accent = QColor(c["color"])
        st = c["state"]
        state_c = {"Done": QColor(DONE_C), "Failed": QColor(FAIL_C), "NeedsYou": QColor(ASK_C)}.get(st, accent)
        # accent edge
        edge = QPainterPath()
        edge.addRoundedRect(QRectF(0, 0, W, h), CORNER, CORNER)
        p.save()
        p.setClipPath(edge)
        g = QColor(state_c)
        g.setAlpha(210)
        p.fillRect(QRectF(0, 0, 3, h), g)
        p.restore()
        # heading icon
        cx, cy = PAD + 9, PAD + HEAD_H / 2
        if st in ("Working", "Queued"):
            self._spinner(p, cx, cy, 8.0, accent, now, slow=st == "Queued")
            p.save()
            p.translate(cx, cy)
            brand.draw_star(p, accent, scale=0.28, glow=0.6, nebula=False)
            p.restore()
        elif st == "Done":
            self._tick_circle(p, cx, cy, 8.5, QColor(DONE_C), ease_out((now - c["t_state"]) / T_TICK))
        elif st == "Failed":
            self._cross(p, cx, cy, 8.5, QColor(FAIL_C))
        elif st == "NeedsYou":
            pulse = 0.6 + 0.4 * math.sin(now * 4)
            q = QColor(ASK_C)
            q.setAlphaF(pulse)
            p.setPen(QPen(q, 1.8))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 8, 8)
            p.setFont(self.f_chip)
            p.drawText(QRectF(cx - 8, cy - 8, 16, 16), Qt.AlignCenter, "?")
        else:
            p.setPen(QPen(QColor(brand.MIST), 1.6))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 7, 7)
        # heading text + chip
        chip = {"Working": "Working", "Queued": "Queued", "Done": "Done", "Failed": "Didn't finish",
                "NeedsYou": "Needs you", "Stopped": "Stopped"}.get(st, st)
        p.setFont(self.f_chip)
        cw = QFontMetricsF(self.f_chip).horizontalAdvance(chip) + 14
        chip_r = QRectF(W - PAD - cw, cy - 9, cw, 18)
        cc = QColor(state_c)
        cc.setAlpha(46)
        p.setPen(Qt.NoPen)
        p.setBrush(cc)
        p.drawRoundedRect(chip_r, 9, 9)
        p.setPen(state_c.lighter(125))
        p.drawText(chip_r, Qt.AlignCenter, chip)
        tx = PAD + 26
        avail = chip_r.left() - tx - 8
        p.setFont(self.f_head)
        who = c["who"]
        who_w = self.fm_head.horizontalAdvance(who + " · ")
        p.setPen(accent.lighter(115))
        p.drawText(QRectF(tx, PAD, avail, HEAD_H), Qt.AlignVCenter | Qt.AlignLeft,
                   self.fm_head.elidedText(who + " · ", Qt.ElideRight, avail))
        p.setPen(QColor(brand.STAR_CORE))
        if avail - who_w > 20:
            p.drawText(QRectF(tx + who_w, PAD, avail - who_w, HEAD_H), Qt.AlignVCenter | Qt.AlignLeft,
                       self.fm_head.elidedText(c["title"], Qt.ElideRight, avail - who_w))
        y = PAD + HEAD_H
        # live line (breathes while working)
        if line:
            q = QColor(brand.MIST)
            if st in ("Working", "Queued"):
                q.setAlphaF(0.62 + 0.25 * (0.5 + 0.5 * math.sin(now * 2.2)))
            p.setPen(q)
            p.setFont(self.f_line)
            p.drawText(QRectF(tx, y, W - tx - PAD, LINE_H), Qt.AlignVCenter | Qt.AlignLeft,
                       self.fm_line.elidedText(line, Qt.ElideRight, W - tx - PAD))
            y += LINE_H
        if rows:
            y += 4
        p.setFont(self.f_row)
        for r, op, hh in rows:
            rh = ROW_H * hh
            if op > 0.01:
                p.save()
                p.setOpacity(p.opacity() * op)
                p.setClipRect(QRectF(0, y, W, rh))
                ry = y + rh / 2
                ix = tx + 6
                self._row_icon(p, r, ix, ry, accent, now)
                state = r["state"]
                col = QColor(brand.STAR_CORE if state in ("run",) else brand.MIST)
                if state == "fail":
                    col = QColor(FAIL_C)
                p.setPen(col)
                text_x = ix + 14
                p.drawText(QRectF(text_x, y, W - text_x - PAD, rh), Qt.AlignVCenter | Qt.AlignLeft,
                           self.fm_row.elidedText(r["text"], Qt.ElideRight, W - text_x - PAD))
                p.restore()
            y += rh

    def _row_icon(self, p, r, x, y, accent, now):
        st = r["state"]
        if st == "run":
            self._spinner(p, x, y, 5.0, accent, now)
        elif st == "done":
            prog = ease_out((now - r["t_change"]) / T_TICK)
            self._tick(p, x, y, 4.6, QColor(DONE_C), prog)
        elif st == "fail":
            self._cross(p, x, y, 4.5, QColor(FAIL_C), ring=False)
        else:  # plan item not started
            q = QColor(brand.MIST)
            q.setAlpha(120)
            p.setPen(QPen(q, 1.3))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(x, y), 4.2, 4.2)

    @staticmethod
    def _spinner(p, x, y, r, color, now, slow=False):
        track = QColor(color)
        track.setAlpha(50)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(track, 1.8))
        p.drawEllipse(QPointF(x, y), r, r)
        pen = QPen(color, 1.9)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        ang = (now * (180 if slow else 400)) % 360
        span = 100 + 50 * math.sin(now * 3)
        p.drawArc(QRectF(x - r, y - r, 2 * r, 2 * r), int(-ang * 16), int(span * 16))

    @staticmethod
    def _tick(p, x, y, s, color, prog):
        pts = [QPointF(x - s, y + 0.1 * s), QPointF(x - 0.3 * s, y + 0.75 * s), QPointF(x + s, y - 0.7 * s)]
        l1 = math.dist((pts[0].x(), pts[0].y()), (pts[1].x(), pts[1].y()))
        l2 = math.dist((pts[1].x(), pts[1].y()), (pts[2].x(), pts[2].y()))
        d = prog * (l1 + l2)
        path = QPainterPath(pts[0])
        if d <= l1:
            t = d / l1
            path.lineTo(pts[0] + (pts[1] - pts[0]) * t)
        else:
            path.lineTo(pts[1])
            t = (d - l1) / l2
            path.lineTo(pts[1] + (pts[2] - pts[1]) * t)
        pen = QPen(color, 1.9)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)

    def _tick_circle(self, p, x, y, r, color, prog):
        fill = QColor(color)
        fill.setAlpha(int(60 * prog))
        p.setPen(QPen(color, 1.8))
        p.setBrush(fill)
        p.drawEllipse(QPointF(x, y), r * (0.85 + 0.15 * prog), r * (0.85 + 0.15 * prog))
        self._tick(p, x, y, r * 0.48, color.lighter(120), prog)

    @staticmethod
    def _cross(p, x, y, r, color, ring=True):
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        if ring:
            p.drawEllipse(QPointF(x, y), r, r)
        s = r * (0.42 if ring else 0.9)
        p.drawLine(QPointF(x - s, y - s), QPointF(x + s, y + s))
        p.drawLine(QPointF(x - s, y + s), QPointF(x + s, y - s))
