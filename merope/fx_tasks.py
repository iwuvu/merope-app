"""The helpers dock: what Merope's sisters (background jobs) are doing right now, as flat rows top-right.

One row per running or recent job (fx op "task"): the sister's colour dot, her name and her current step, one line,
ellipsized. Rows use the one flat bubble style (brand.draw_bubble: solid #111113, 1 px hairline, radius 10). A
finished row stays a little while (HOLD) and then fades out; a NeedsYou row stays until it is answered.

Clicking a row opens a small chat panel under it (SisterPanel, a focusable window in this overlay process): her last
few messages and a reply field. Enter sends {"event":"sister_reply","id","text"} (main: JobManager.tell). A
NeedsYou job shows its question inline with answer chips, and the chips and the field send
{"event":"sister_answer","id","text"} (main: JobManager.answer). "Open in Jobs" sends {"event":"job_click","id"}.
"Diary" sends {"event":"sister_diary","id"} (main: jobs.open_diary opens
data/jobs/sisters/<key>-diary.md). Esc or a click outside closes the panel. The dock takes clicks only on its rows (setMask).

    {"op":"task","id":"j1","title":"Remove the date","who":"Merope","color":"#9DB8FF","state":"Working",
     "line":"Looking at the bar config","steps":[{"id":"toolu_1","label":"Reading the config","state":"run"}],
     "msgs":[{"from":"you","text":"Remove the date"},{"from":"her","text":"On it"}],
     "ask":"","choices":[],"keep_going":false}
    {"op":"task_remove","id":"j1"}
"""
import math
import re
import time

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QRegion
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from . import brand

W = 340.0             # dock width
ROW_H = 34.0          # one row
GAP = 6.0             # between rows
TOP = 64.0            # from the top of the screen's work area
RIGHT = 16.0          # from the screen's right edge
PAD = 12.0
DOT_R = 4.0
DONE_C = "#5BE38A"
FAIL_C = "#FF7A66"
ASK_C = brand.GOLD
T_IN = 0.28           # a row slides in
HOLD = {"Done": 30.0, "Stopped": 10.0, "Failed": 60.0, "Check": 60.0}   # a finished row stays this long (recent sisters)
T_OUT = 0.45
PANEL_MSGS = 6        # messages shown in the chat panel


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
    """Keep a line readable for anyone: no paths, ids or command-like bits."""
    t = re.sub(r"[A-Za-z]:\\[^\s]*|(?:[\w.-]*/){2,}[\w.-]*|\b[0-9a-f]{8,}\b|\bj\d+\b|`[^`]*`", "", t)
    return re.sub(r"\s+", " ", t).strip(" -·:,")


def _emit(event: dict):
    from .fx import emit   # lazy: fx imports this module
    emit(event)


# Fallback colour per agent name (the colour sent with the task follows the kind of task; soft, calm). Edit here;
# unknown agents fall back to the colour they send.
AGENT_COLORS = {
    "Merope": "#9DB8FF",    # starlight blue
    "Atlas": "#E8AE92",     # ember orange
    "Electra": "#52D6FF",   # nebula cyan
    "Maia": "#E7AFC8",      # rose pink
    "Alcyone": "#FFB98A",   # peach
    "Taygete": "#98D4BF",   # mint
    "Celaeno": "#B9AAE3",   # orchid
    "Asterope": "#D6D6D6",  # silver
}

STATUS_TEXT = {"Working": "On it", "Queued": "Up next", "NeedsYou": "Waiting for you", "Done": "Done",
               "Check": "Needs a look", "Failed": "Didn't finish", "Stopped": "Stopped"}


def current_step(c: dict) -> str:
    """The row's one line: the question when she needs you, else her live line, else her running tool step."""
    if c.get("state") == "NeedsYou" and c.get("ask"):
        return c["ask"]
    if c.get("line"):
        return c["line"]
    steps = c.get("steps") or []
    run = [s for s in steps if s.get("state") == "run"]
    s = (run or steps or [{}])[-1]
    return str(s.get("label") or STATUS_TEXT.get(c.get("state"), ""))


def dot_color(c: dict) -> QColor:
    st = c.get("state")
    if st == "NeedsYou":
        return QColor(ASK_C)
    if st == "Failed":
        return QColor(FAIL_C)
    if st == "Done":
        return QColor(DONE_C)
    return QColor(c.get("color") or brand.STARLIGHT)


class TaskRail(QWidget):
    """The dock (kept under its old name: fx.py builds it as self.tasks)."""

    def __init__(self, flags, native_setup, panel_setup=None, emit=None):
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.f_name = _font(12, QFont.DemiBold)
        self.f_line = _font(12)
        self.f_chip = _font(10, QFont.DemiBold)
        self.fm_name, self.fm_line, self.fm_chip = (QFontMetricsF(self.f_name), QFontMetricsF(self.f_line),
                                                    QFontMetricsF(self.f_chip))
        self.on_glow = None   # called when a job finishes (fx.py plays the chime)
        self.emit = emit or _emit
        self.cards: dict[str, dict] = {}
        self.order: list[str] = []
        self._content_h = 0.0
        self._max_h = 600
        self._place()
        self._native = native_setup
        self._panel_setup = panel_setup
        self.panel = None   # SisterPanel, made on the first click
        self._hits = []     # (job id, row rect in widget coords), for clicks and the input mask
        self._mask_key = None
        self.setCursor(Qt.PointingHandCursor)
        self._shown = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._frame)

    # ---- placement: top-right of the screen the cursor is on when a row arrives
    def _place(self):
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        h = int(min(a.height() - TOP - 40, max(40.0, self._content_h + 4)))
        self._max_h = int(a.height() - TOP - 40)
        self.setGeometry(QRect(int(a.right() + 1 - W - RIGHT), int(a.top() + TOP), int(W), h))

    def _ensure_shown(self):
        if not self._shown:
            self._place()
            self.show()
            self._native(self)
            self._shown = True
        if not self.timer.isActive():
            self.timer.start(33)

    # ---- commands
    def set_task(self, cmd: dict):
        jid = str(cmd.get("id") or "")
        if not jid:
            return
        now = time.perf_counter()
        c = self.cards.get(jid)
        if c is None:
            c = {"id": jid, "t_in": now, "state": "", "t_state": now, "y": None, "out": None}
            self.cards[jid] = c
            self.order.insert(0, jid)
        c["title"] = str(cmd.get("title") or c.get("title") or "Task")
        c["who"] = str(cmd.get("who") or c.get("who") or "Merope")
        col = QColor(str(cmd.get("color") or "") or AGENT_COLORS.get(c["who"], ""))
        c["color"] = col.name() if col.isValid() else brand.STARLIGHT
        c["line"] = _plain(str(cmd.get("line") or ""))
        c["steps"] = [s for s in (cmd.get("steps") or []) if isinstance(s, dict)]
        if "msgs" in cmd:
            c["msgs"] = [m for m in (cmd.get("msgs") or []) if isinstance(m, dict) and m.get("text")]
        c.setdefault("msgs", [])
        st = str(cmd.get("state") or "Working")
        c["ask"] = str(cmd.get("ask") or (c["line"] if st == "NeedsYou" else "") or "")
        c["choices"] = [str(x) for x in (cmd.get("choices") or []) if str(x).strip()][:4]
        c["keep_going"] = bool(cmd.get("keep_going"))
        if st != c["state"]:
            c["state"], c["t_state"] = st, now
            c["out"] = None
            if st == "Done" and self.on_glow:
                self.on_glow()      # a soft chime as her row turns green
        self._ensure_shown()
        if self.panel is not None and self.panel.jid == jid and self.panel.isVisible():
            self.panel.set_card(c)

    def remove(self, jid):
        c = self.cards.get(str(jid))
        if c and c["out"] is None:
            c["out"] = time.perf_counter()

    # ---- the chat panel
    def open_panel(self, jid):
        c = self.cards.get(jid)
        if c is None:
            return None
        if self.panel is None:
            self.panel = SisterPanel(self.emit, self._panel_setup)
        hit = next((r for j, r in self._hits if j == jid), None)
        below = self.mapToGlobal(QPointF(0, (hit.bottom() if hit else ROW_H) + 4).toPoint())
        self.panel.open_for(c, below.x(), below.y())
        return self.panel

    def toggle_panel(self, jid):
        if self.panel is not None and self.panel.isVisible() and self.panel.jid == jid:
            self.panel.close_panel()
            return None
        return self.open_panel(jid)

    def _panel_jid(self):
        p = self.panel
        return p.jid if p is not None and p.isVisible() else None

    # ---- animation
    def _frame(self):
        now = time.perf_counter()
        open_jid = self._panel_jid()
        for jid in list(self.order):
            c = self.cards[jid]
            hold = HOLD.get(c["state"])
            if c["out"] is None and hold is not None and now - c["t_state"] > hold and jid != open_jid:
                c["out"] = now
            if c["out"] is not None and now - c["out"] > T_OUT:
                self.order.remove(jid)
                self.cards.pop(jid, None)
                if jid == open_jid:
                    self.panel.close_panel()
        if not self.order:
            # nothing left to show: close the window so no empty rectangle stays on screen
            self.timer.stop()
            self._content_h = 0.0
            self._shown = False
            self.hide()
            return
        want = int(min(self._max_h, max(40.0, self._content_h + 4)))
        if abs(want - self.height()) > 2:
            self.resize(self.width(), want)
        self._apply_mask()
        self.update()

    def _apply_mask(self):
        """Only the rows take clicks; the rest of the strip stays click-through."""
        key = tuple((j, int(r.x()), int(r.y()), int(r.width()), int(r.height())) for j, r in self._hits)
        if key == self._mask_key:
            return
        self._mask_key = key
        reg = QRegion()
        for _j, r in self._hits:
            reg = reg.united(QRegion(r.toAlignedRect()))
        self.setMask(reg if self._hits else QRegion(0, 0, 1, 1))

    def mousePressEvent(self, e):
        pos = e.position()
        for jid, r in reversed(self._hits):
            if r.contains(pos):
                self.toggle_panel(jid)
                return

    # ---- painting: one flat row per sister
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.setCompositionMode(QPainter.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.transparent)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        now = time.perf_counter()
        y = 0.0
        hits = []
        open_jid = self._panel_jid()
        for jid in self.order:
            c = self.cards[jid]
            c["y"] = y if c["y"] is None else c["y"] + (y - c["y"]) * 0.22
            a_in = ease_out((now - c["t_in"]) / T_IN)
            op, dx = a_in, (1 - a_in) * 20
            if c["out"] is not None:
                f = ease_out((now - c["out"]) / T_OUT)
                op *= 1 - f
                dx += f * 24
            if op > 0.003:
                r = QRectF(dx, c["y"], W - 1, ROW_H)
                self.paint_row(p, c, r, op, now, selected=jid == open_jid)
                if c["out"] is None:
                    hits.append((jid, QRectF(0, c["y"], W, ROW_H)))
            y += (ROW_H + GAP) * (1 if c["out"] is None else max(0.0, 1 - ease_out((now - c["out"]) / T_OUT)))
        self._content_h = max(0.0, y - GAP)
        self._hits = hits
        p.end()

    def paint_row(self, p, c, r, op, now, selected=False):
        p.save()
        p.setOpacity(op)
        brand.draw_bubble(p, r, alpha=1.0)
        if selected:
            p.setPen(brand.bubble_border(2.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), brand.BUBBLE_RADIUS, brand.BUBBLE_RADIUS)
        st = c["state"]
        dc = dot_color(c)
        if st in ("Working", "Queued", "NeedsYou"):   # a calm breathing dot while she works or waits
            dc.setAlphaF(0.55 + 0.45 * (0.5 + 0.5 * math.sin(now * (4.0 if st == "NeedsYou" else 2.4))))
        cy = r.center().y()
        p.setPen(Qt.NoPen)
        p.setBrush(dc)
        p.drawEllipse(QPointF(r.left() + PAD + DOT_R, cy), DOT_R, DOT_R)
        x = r.left() + PAD + 2 * DOT_R + 8
        right = r.right() - PAD
        status = STATUS_TEXT.get(st, "") if st in ("NeedsYou", "Done", "Check", "Failed", "Stopped") else ""
        if status:
            sw = self.fm_chip.horizontalAdvance(status)
            p.setFont(self.f_chip)
            p.setPen(QColor(ASK_C) if st == "NeedsYou" else QColor(brand.MIST))
            p.drawText(QRectF(right - sw, r.top(), sw, r.height()), Qt.AlignVCenter | Qt.AlignRight, status)
            right -= sw + 8
        name = c["who"]
        nw = min(self.fm_name.horizontalAdvance(name), (right - x) * 0.45)
        p.setFont(self.f_name)
        p.setPen(QColor(brand.BUBBLE_TEXT))
        p.drawText(QRectF(x, r.top(), nw, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                   self.fm_name.elidedText(name, Qt.ElideRight, nw))
        x += nw + 8
        step = " ".join(current_step(c).split())
        if right - x > 12 and step:
            q = QColor(brand.MIST)
            q.setAlphaF(0.85)
            p.setFont(self.f_line)
            p.setPen(q)
            p.drawText(QRectF(x, r.top(), right - x, r.height()), Qt.AlignVCenter | Qt.AlignLeft,
                       self.fm_line.elidedText(step, Qt.ElideRight, right - x))
        p.restore()


_PANEL_CSS = f"""
QLabel {{ color: {brand.BUBBLE_TEXT}; background: transparent; }}
QLabel#who {{ font-weight: 600; }}
QLabel#her {{ color: {brand.BUBBLE_TEXT}; }}
QLabel#you {{ color: {brand.MIST}; }}
QLabel#ask {{ color: {brand.GOLD}; }}
QLabel#link {{ color: {brand.MIST}; }}
QLineEdit {{ background: {brand.NIGHT}; color: {brand.BUBBLE_TEXT}; border: 1px solid rgba(255,255,255,0.10);
             border-radius: 8px; padding: 6px 8px; selection-background-color: #3A3A40; }}
QPushButton {{ background: transparent; color: {brand.BUBBLE_TEXT}; border: 1px solid rgba(255,255,255,0.10);
               border-radius: 10px; padding: 3px 10px; }}
QPushButton:hover {{ border-color: rgba(255,255,255,0.22); }}
"""


class SisterPanel(QWidget):
    """The small chat panel under a dock row: her last few messages, her question with answer chips when she needs
    you, and a reply field. Focusable (unlike the rest of the overlay) so the field takes keys."""

    def __init__(self, emit, setup=None):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.emit = emit
        self._setup = setup
        self._set_up = False
        self.jid = None
        self.card = {}
        self.sent = []   # what the user sent from this panel (shown until the job's own messages catch up)
        self.setFixedWidth(int(W))
        self.setStyleSheet(_PANEL_CSS)
        self.setFont(_font(12))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        self.who = QLabel(objectName="who")
        self.link = QLabel('<a href="jobs" style="color:%s;text-decoration:none">Open in Jobs</a>' % brand.MIST,
                           objectName="link")
        self.link.setFont(_font(11))
        self.link.linkActivated.connect(lambda _h: self._open_jobs())
        self.diary = QLabel('<a href="diary" style="color:%s;text-decoration:none">Diary</a>' % brand.MIST,
                            objectName="link")
        self.diary.setFont(_font(11))
        self.diary.setToolTip("What she did, one line per finished job")
        self.diary.linkActivated.connect(lambda _h: self._open_diary())
        head.addWidget(self.who, 1)
        head.addWidget(self.diary, 0, Qt.AlignRight)
        head.addWidget(self.link, 0, Qt.AlignRight)
        lay.addLayout(head)
        self.msgs_box = QVBoxLayout()
        self.msgs_box.setSpacing(4)
        lay.addLayout(self.msgs_box)
        self.ask = QLabel(objectName="ask")
        self.ask.setWordWrap(True)
        lay.addWidget(self.ask)
        self.chips_row = QHBoxLayout()
        self.chips_row.setSpacing(6)
        lay.addLayout(self.chips_row)
        self.field = QLineEdit()
        self.field.returnPressed.connect(self.send)
        lay.addWidget(self.field)
        self.chips = []

    # ---- content
    def open_for(self, card, x, y):
        if card.get("id") != self.jid:
            self.sent = []
        self.jid = card.get("id")
        self.set_card(card)
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        self.adjustSize()
        h = self.sizeHint().height()
        self.move(int(min(x, a.right() - self.width())), int(min(y, a.bottom() - h)))
        self.show()
        if not self._set_up and self._setup:
            self._setup(self)
            self._set_up = True
        self.raise_()
        self.activateWindow()
        self.field.setFocus()

    def needs_you(self) -> bool:
        return self.card.get("state") == "NeedsYou"

    def messages(self) -> list:
        msgs = list(self.card.get("msgs") or [])
        known = {(m.get("from"), m.get("text")) for m in msgs}
        msgs += [m for m in self.sent if (m["from"], m["text"]) not in known]
        return msgs[-PANEL_MSGS:]

    def set_card(self, card):
        self.card = dict(card)
        name = self.card.get("who") or "Merope"
        self.who.setText(f"{name} · {self.card.get('title') or ''}")
        self.who.setStyleSheet("color: %s;" % (self.card.get("color") or brand.STARLIGHT))
        self.diary.setVisible(self.card.get("kind") != "task")     # Merope's own tasks have no diary
        while self.msgs_box.count():
            w = self.msgs_box.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for m in self.messages():
            mine = m.get("from") == "you"
            lab = QLabel(("You: " if mine else "") + str(m.get("text") or ""), objectName="you" if mine else "her")
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.msgs_box.addWidget(lab)
        ask = self.needs_you()
        self.ask.setText(self.card.get("ask") or "")
        self.ask.setVisible(ask and bool(self.card.get("ask")))
        for b in self.chips:
            self.chips_row.removeWidget(b)
            b.deleteLater()
        self.chips = []
        if ask:
            for text in self.card.get("choices") or []:
                b = QPushButton(text)
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, t=text: self.answer(t))
                self.chips_row.addWidget(b)
                self.chips.append(b)
            if self.chips:
                self.chips_row.addStretch(1)
        self.field.setPlaceholderText(f"Answer {name}…" if ask else f"Message {name}…")
        if self.isVisible():
            self.adjustSize()

    # ---- actions
    def send(self):
        text = self.field.text().strip()
        if not text or not self.jid:
            return
        self.field.clear()
        if self.needs_you():
            self.answer(text)
            return
        self.emit({"event": "sister_reply", "id": self.jid, "text": text})
        self._sent(text)

    def answer(self, text):
        text = (text or "").strip()
        if not text or not self.jid:
            return
        self.emit({"event": "sister_answer", "id": self.jid, "text": text})
        self.card["state"] = "Queued"     # optimistic: the job picks it up; the next "task" op confirms
        self._sent(text)

    def _sent(self, text):
        self.sent.append({"from": "you", "text": text})
        self.set_card(self.card)

    def _open_diary(self):
        if self.jid:
            self.emit({"event": "sister_diary", "id": self.jid})
        self.close_panel()

    def _open_jobs(self):
        if self.jid:
            self.emit({"event": "job_click", "id": self.jid})
        self.close_panel()

    def close_panel(self):
        self.hide()

    # ---- closing: Esc, or a click anywhere else (the panel loses activation)
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close_panel()
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == e.Type.ActivationChange and self.isVisible() and not self.isActiveWindow():
            QTimer.singleShot(0, self._close_if_inactive)

    def _close_if_inactive(self):
        if self.isVisible() and not self.isActiveWindow():
            self.close_panel()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        brand.draw_bubble(p, QRectF(self.rect()))
        p.end()
