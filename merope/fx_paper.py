"""Merope's paper: written notes, steps and formulas on a card that stays (fx.py PaperMark draws it on the overlay).

A MARK {"type": "paper", "id": "p1", "title": "Quadratic formula", "text": "..."} (or "lines": [...]) becomes a dark
card (CLAUDE.md §7: #111113, 1 px border rgba(255,255,255,0.08), radius 16) with:
  - a header: the title, a pin (a pinned paper survives the next turn's clear; only its x closes it) and a close x;
  - the body, written in as she speaks, scrolling (wheel) when it is longer than the card;
  - a footer: Copy (the text to the clipboard) and Save as note (fx event paper_save -> main.py writes
    data/notes/papers/<date>-<title>.md).
The whole card drags (header or body). It belongs to the window it was drawn over (fx_owner.py): it hides while that
window is minimised or covered and moves with it.

Text: one item per line. "# " heading, "- " / "* " / "• " bullet, "1. " / "1) " numbered step, a whole line in $...$
or `...` (or starting with "= ") a formula, an empty line a gap, anything else a paragraph. Pure layout and painting
here (no overlay window): tests draw it into a QImage.
"""
import re

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen

W_DEFAULT, W_MIN, W_MAX = 360.0, 260.0, 560.0
H_MAX = 460.0          # the card's height cap (DIP) before the body scrolls
PAD = 18.0
HEADER_H = 46.0
FOOTER_H = 46.0
RADIUS = 16.0
BG = QColor(17, 17, 19, 246)                 # #111113
BORDER = QColor(255, 255, 255, 20)           # rgba(255,255,255,0.08)
TEXT = QColor(236, 236, 239)
MUTED = QColor(144, 147, 160)
BTN = QColor(255, 255, 255, 14)
BTN_HOT = QColor(255, 255, 255, 30)
FLASH_S = 1.4
MAX_CHARS = 6000

_HEAD = re.compile(r"^\s*#{1,3}\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*•]\s+(.*)$")
_STEP = re.compile(r"^\s*(\d{1,2})[.)]\s+(.*)$")
_FORMULA = re.compile(r"^\s*(?:\$\$?(.+?)\$\$?|`(.+)`|=\s+(.+))\s*$")


def _font(px, weight=QFont.Normal, families=("Segoe UI Variable Text", "Segoe UI", "SF Pro Text", "Helvetica Neue")):
    f = QFont()
    f.setFamilies(list(families))
    f.setPixelSize(int(px))
    f.setWeight(weight)
    return f


def math_font(px):
    return _font(px, QFont.Normal, ("Cambria Math", "STIX Two Math", "Cambria", "Times New Roman"))


def parse(text) -> list:
    """[(kind, text, n)] with kind heading | bullet | step | formula | para | gap."""
    if isinstance(text, (list, tuple)):
        text = "\n".join(str(t) for t in text)
    out = []
    for line in str(text or "")[:MAX_CHARS].replace("\r", "").split("\n"):
        if not line.strip():
            if out and out[-1][0] != "gap":
                out.append(("gap", "", 0))
            continue
        m = _HEAD.match(line)
        if m:
            out.append(("heading", m.group(1).strip(), 0))
            continue
        m = _FORMULA.match(line)
        if m:
            out.append(("formula", next(g for g in m.groups() if g).strip(), 0))
            continue
        m = _STEP.match(line)
        if m:
            out.append(("step", m.group(2).strip(), int(m.group(1))))
            continue
        m = _BULLET.match(line)
        if m:
            out.append(("bullet", m.group(1).strip(), 0))
            continue
        out.append(("para", line.strip(), 0))
    while out and out[-1][0] == "gap":
        out.pop()
    return out


def plain(items) -> str:
    """The paper as plain text (Copy, Save as note)."""
    lines = []
    for kind, text, n in items:
        if kind == "gap":
            lines.append("")
        elif kind == "heading":
            lines.append(text.upper() if len(text) < 40 else text)
        elif kind == "bullet":
            lines.append(f"- {text}")
        elif kind == "step":
            lines.append(f"{n}. {text}")
        else:
            lines.append(text)
    return "\n".join(lines).strip()


def markdown(title, items) -> str:
    lines = [f"# {title}", ""] if title else []
    for kind, text, n in items:
        lines.append({"gap": "", "heading": f"## {text}", "bullet": f"- {text}", "step": f"{n}. {text}",
                      "formula": f"$$ {text} $$"}.get(kind, text))
    return "\n".join(lines).strip() + "\n"


def _wrap(text, fm: QFontMetricsF, width):
    words, lines, cur = str(text).split(), [], ""
    for w in words:
        while fm.horizontalAdvance(w) > width and len(w) > 4:     # a very long token is broken
            k = len(w) - 1
            while k > 2 and fm.horizontalAdvance(w[:k]) > width:
                k -= 1
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(w[:k])
            w = w[k:]
        t = (cur + " " + w).strip()
        if cur and fm.horizontalAdvance(t) > width:
            lines.append(cur)
            cur = w
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines or [""]


class Paper:
    """Layout, scroll, buttons and painting of one paper card (local coordinates: (0, 0) = its top-left)."""

    def __init__(self, spec: dict, width=None, max_h=None, accent="#9DB8FF"):
        spec = spec if isinstance(spec, dict) else {}
        self.title = " ".join(str(spec.get("title") or "Notes").split())[:70]
        body = spec.get("text")
        if body is None:
            body = spec.get("lines") or spec.get("items") or ""
        self.items = parse(body)
        self.accent = QColor(accent) if QColor(accent).isValid() else QColor("#9DB8FF")
        self.w = min(max(float(width or W_DEFAULT), W_MIN), W_MAX)
        self.max_h = min(max(float(max_h or H_MAX), 180.0), 900.0)
        self.f_title = _font(14, QFont.DemiBold)
        self.f_body = _font(14)
        self.f_head = _font(13, QFont.Bold)
        self.f_math = math_font(17)
        self.f_btn = _font(12, QFont.DemiBold)
        self.scroll = 0.0
        self.user_scrolled = False
        self.hover = None
        self.pinned = False
        self.flash = {}            # button kind -> perf time it was clicked ("Copied" / "Saved" for a moment)
        self._layout()

    # ---- layout ----------------------------------------------------------------------------------------------
    def _layout(self):
        """self.rows: [(kind, line text, x, y (baseline), font, n, item index, chars before it)]."""
        inner = self.w - 2 * PAD
        rows, y, chars = [], 6.0, 0
        for idx, (kind, text, n) in enumerate(self.items):
            if kind == "gap":
                y += 8
                continue
            font = {"heading": self.f_head, "formula": self.f_math}.get(kind, self.f_body)
            fm = QFontMetricsF(font)
            indent = 22.0 if kind in ("bullet", "step") else 0.0
            if kind == "heading":
                y += 6
            lines = _wrap(text.upper() if kind == "heading" else text, fm, inner - indent)
            for k, ln in enumerate(lines):
                y += fm.ascent()
                x = indent
                if kind == "formula":
                    x = max(0.0, (inner - fm.horizontalAdvance(ln)) / 2)
                rows.append((kind, ln, x, y, font, n if k == 0 else 0, idx, chars))
                chars += len(ln) + 1
                y += fm.descent() + (6 if kind == "formula" else 3)
            y += 7 if kind in ("formula", "heading") else 4
        self.rows = rows
        self.chars = max(chars, 1)
        self.content_h = y + 4
        self.h = min(HEADER_H + self.content_h + FOOTER_H, self.max_h)
        self.h = max(self.h, HEADER_H + 40 + FOOTER_H)

    @property
    def body(self) -> QRectF:
        return QRectF(PAD, HEADER_H, self.w - 2 * PAD, self.h - HEADER_H - FOOTER_H)

    def max_scroll(self):
        return max(0.0, self.content_h - self.body.height())

    def scroll_by(self, dy, by_user=True):
        before = self.scroll
        self.scroll = min(max(self.scroll + float(dy), 0.0), self.max_scroll())
        if by_user:
            self.user_scrolled = True
        return self.scroll != before

    def follow_writing(self, f):
        """While she writes (f 0..1 of the text shown), keep the newest line in view unless the user scrolled."""
        if self.user_scrolled or not self.rows:
            return
        n = int(self.chars * f)
        last = max((r for r in self.rows if r[7] <= n), key=lambda r: r[3], default=self.rows[0])
        want = self.max_scroll() if f >= 0.999 else last[3] + 8 - self.body.height()
        self.scroll = min(max(want, self.scroll, 0.0), self.max_scroll())

    def text(self):
        return plain(self.items)

    def markdown(self):
        return markdown(self.title, self.items)

    # ---- buttons ---------------------------------------------------------------------------------------------
    def buttons(self) -> dict:
        """kind -> local rect."""
        top = (HEADER_H - 26) / 2
        close = QRectF(self.w - PAD - 22, top, 26, 26)
        pin = QRectF(close.left() - 30, top, 26, 26)
        fy = self.h - FOOTER_H + (FOOTER_H - 28) / 2
        fm = QFontMetricsF(self.f_btn)
        cw = fm.horizontalAdvance("Copied") + 34
        sw = fm.horizontalAdvance("Save as note") + 34
        copy = QRectF(PAD - 4, fy, cw, 28)
        save = QRectF(copy.right() + 8, fy, sw, 28)
        return {"paper_close": close, "paper_pin": pin, "paper_copy": copy, "paper_save": save}

    def hit(self, q: QPointF):
        """What a local point is on: a button kind, "move" (anywhere else on the card) or None (off the card)."""
        if not QRectF(0, 0, self.w, self.h).contains(q):
            return None
        for kind, r in self.buttons().items():
            if r.adjusted(-3, -3, 3, 3).contains(q):
                return kind
        return "move"

    def flashing(self, now):
        return any(now - t < FLASH_S for t in self.flash.values())

    # ---- painting --------------------------------------------------------------------------------------------
    def paint(self, p: QPainter, f: float, now: float):
        """Draw at the painter's origin. f: share of the text written so far (0..1)."""
        r = QRectF(0, 0, self.w, self.h)
        card = QPainterPath()
        card.addRoundedRect(r, RADIUS, RADIUS)
        p.fillPath(card, BG)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(BORDER, 1))
        p.drawPath(card)
        # header: a small accent dot, the title, pin and close
        p.setPen(Qt.NoPen)
        p.setBrush(self.accent)
        p.drawEllipse(QPointF(PAD + 3, HEADER_H / 2), 3.5, 3.5)
        btn = self.buttons()
        p.setFont(self.f_title)
        p.setPen(TEXT)
        fm = QFontMetricsF(self.f_title)
        tr = QRectF(PAD + 14, 0, btn["paper_pin"].left() - PAD - 20, HEADER_H)
        p.drawText(tr, Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(self.title, Qt.ElideRight, tr.width()))
        p.setPen(QPen(QColor(255, 255, 255, 14), 1))
        p.drawLine(QPointF(PAD, HEADER_H - 0.5), QPointF(self.w - PAD, HEADER_H - 0.5))
        p.drawLine(QPointF(PAD, self.h - FOOTER_H + 0.5), QPointF(self.w - PAD, self.h - FOOTER_H + 0.5))
        self._icon_close(p, btn["paper_close"])
        self._icon_pin(p, btn["paper_pin"])
        # body (clipped, scrolled)
        body = self.body
        n = int(self.chars * max(0.0, min(1.0, f)))
        p.save()
        p.setClipRect(body)
        p.translate(body.left(), body.top() - self.scroll)
        for kind, ln, x, y, font, num, _idx, c0 in self.rows:
            if c0 >= n:
                break
            if y + 30 < self.scroll or y - 30 > self.scroll + body.height():
                continue
            shown = ln[:max(0, n - c0)]
            p.setFont(font)
            if kind == "heading":
                p.setPen(MUTED)
            elif kind == "formula":
                p.setPen(QColor(255, 255, 255))
            else:
                p.setPen(TEXT)
            p.drawText(QPointF(x, y), shown)
            if kind == "bullet" and ln and x > 0:
                p.setPen(Qt.NoPen)
                p.setBrush(self.accent)
                p.drawEllipse(QPointF(7, y - QFontMetricsF(font).ascent() * 0.36), 2.6, 2.6)
            elif kind == "step" and num:
                p.setFont(_font(12, QFont.Bold))
                p.setPen(self.accent)
                p.drawText(QRectF(0, y - 14, 18, 18), Qt.AlignLeft | Qt.AlignVCenter, str(num))
        p.restore()
        # scroll bar while the body overflows
        ms = self.max_scroll()
        if ms > 0:
            track = QRectF(self.w - 7, body.top() + 4, 3, body.height() - 8)
            th = max(24.0, track.height() * body.height() / self.content_h)
            ty = track.top() + (track.height() - th) * (self.scroll / ms)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 46))
            p.drawRoundedRect(QRectF(track.left(), ty, 3, th), 1.5, 1.5)
        # footer buttons
        for kind, word, done in (("paper_copy", "Copy", "Copied"), ("paper_save", "Save as note", "Saved")):
            br = btn[kind]
            hot = self.hover == kind
            p.setPen(Qt.NoPen)
            p.setBrush(BTN_HOT if hot else BTN)
            p.drawRoundedRect(br, 14, 14)
            p.setFont(self.f_btn)
            flashing = now - self.flash.get(kind, -10.0) < FLASH_S
            p.setPen(self.accent if flashing else TEXT)
            p.drawText(br, Qt.AlignCenter, done if flashing else word)

    def _btn_bg(self, p, r, kind, on=False):
        if self.hover == kind or on:
            p.setPen(Qt.NoPen)
            p.setBrush(BTN_HOT if self.hover == kind else BTN)
            p.drawRoundedRect(r, 13, 13)

    def _icon_close(self, p, r):
        self._btn_bg(p, r, "paper_close")
        c, k = r.center(), 4.5
        p.setPen(QPen(TEXT if self.hover == "paper_close" else MUTED, 1.6, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(c.x() - k, c.y() - k), QPointF(c.x() + k, c.y() + k))
        p.drawLine(QPointF(c.x() - k, c.y() + k), QPointF(c.x() + k, c.y() - k))

    def _icon_pin(self, p, r):
        self._btn_bg(p, r, "paper_pin", on=self.pinned)
        c = r.center()
        col = self.accent if self.pinned else (TEXT if self.hover == "paper_pin" else MUTED)
        p.save()
        p.translate(c)
        p.rotate(0 if self.pinned else 35)
        p.setPen(QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(col if self.pinned else Qt.NoBrush)
        head = QPainterPath()
        head.addRoundedRect(QRectF(-3.5, -7, 7, 7), 2, 2)
        p.drawPath(head)
        p.drawLine(QPointF(-5.5, 0), QPointF(5.5, 0))
        p.drawLine(QPointF(0, 0), QPointF(0, 7))
        p.restore()
