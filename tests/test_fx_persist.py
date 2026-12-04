"""Marks stay on screen while the user moves, clicks and drags (merope/fx.py Canvas, merope/fx_scroll.py).

Root cause this guards: a left-drag anywhere (selecting text, grabbing a card through the click-through overlay)
was taken for a scroll; the band under the marks had changed (hover effects, the pointer, Merope's own star and
spinning figures, which show in the capture when "Show in screen recordings" is on) and was not found again, so
the group was "lost" and faded. Plus the canvas wiped everything 12 s after the last draw (clear_after_s).

    .venv\\Scripts\\python -m unittest tests.test_fx_persist -v
"""
import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np  # noqa: E402
from PySide6.QtCore import QPointF, QRectF  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import fx as F  # noqa: E402
from merope import fx_scroll as FS  # noqa: E402


def _texture(h, w, seed):
    rng = np.random.default_rng(seed)
    return rng.uniform(0, 255, (h // 8, w // 8)).repeat(8, 0).repeat(8, 1).astype(np.float32)[:h, :w]


class Quiet:
    def pen(self, *_a, **_k):
        pass


class Buddy:
    def fly_to(self, *_a, **_k):
        pass

    def ride(self, *_a, **_k):
        pass


class FakeFx:
    def __init__(self):
        self.color = QColor("#9DB8FF")
        self.multi_color, self.scroll_follow, self.highlight = True, False, True
        self.clear_after = 0.3          # an old config's clear_after_s: must no longer wipe anything
        self.sound, self.buddy = Quiet(), Buddy()
        self.line_end = 0.0

    def stack_highlight(self, _front):
        pass


def canvas():
    c = F.Canvas(FakeFx())
    c.timer.stop()   # frames are driven by the test
    c.resize(1600, 1000)
    return c


class Events:
    def __init__(self):
        self.got = []

    def __enter__(self):
        self.old = F.emit
        F.emit = self.got.append
        return self

    def __exit__(self, *_):
        F.emit = self.old


class Measure(unittest.TestCase):
    """fx_scroll.Follower.measure: who may call a group lost."""

    def _changed_not_found(self):
        page = _texture(3000, 600, 8)
        base = (page[0:800].copy(), 100, 0, 600, 800)
        cur = (page[1500:2300].copy(), 100, 0, 600, 800)   # the band under the group is gone from view
        return base, cur

    def test_a_drag_never_loses_a_group(self):
        base, cur = self._changed_not_found()
        res, _ = FS.Follower.measure(base, cur, {1: (400, 400, 120)}, {"dir_y": 0, "real": False})
        self.assertNotIn(1, res, "a plain drag (text selection, a card grabbed) must not fade the marks")

    def test_a_real_scroll_still_loses_it(self):
        base, cur = self._changed_not_found()
        res, _ = FS.Follower.measure(base, cur, {1: (400, 400, 120)}, {"dir_y": -1, "real": True})
        self.assertEqual(res[1], (0, 0, True))

    def test_mid_scroll_measurement_never_loses(self):
        base, cur = self._changed_not_found()
        res, _ = FS.Follower.measure(base, cur, {1: (400, 400, 120)}, {"dir_y": -1, "real": True, "mid": True})
        self.assertNotIn(1, res)

    def test_pointer_columns_are_left_out(self):
        page = _texture(800, 600, 9)
        before, after = page.copy(), page.copy()
        # a hover effect / the pointer and Merope's star beside it, only in the second capture
        after[360:440, 330:450] = 255.0
        base = (before, 0, 0, 600, 800, (380, 400))
        cur = (after, 0, 0, 600, 800, (380, 400))
        res, _ = FS.Follower.measure(base, cur, {1: (380, 400, 200)}, {"dir_y": -1, "real": True})
        self.assertNotIn(1, res, "nothing scrolled: the group stays where it is")
        # without the pointer's position the same pixels read as 'changed but not found' (the old bug)
        res2, _ = FS.Follower.measure(base[:5], cur[:5], {1: (380, 400, 200)}, {"dir_y": -1, "real": True})
        self.assertTrue(res2.get(1, (0, 0, False))[2])

    def test_scroll_with_the_pointer_over_the_page_is_still_followed(self):
        page = _texture(1400, 600, 10)
        before, after = page[0:800].copy(), page[150:950].copy()     # moved up by 150
        after[380:460, 300:420] = 255.0                              # the pointer sits on it
        res, moved = FS.Follower.measure((before, 0, 0, 600, 800, (340, 420)), (after, 0, 0, 600, 800, (340, 420)),
                                         {1: (340, 420, 200)}, {"dir_y": -1, "real": True})
        self.assertTrue(moved)
        self.assertEqual(res[1], (0, -150, False))


class FollowerInput(unittest.TestCase):
    def test_wheel_is_real_drag_is_not_and_own_pieces_are_ignored(self):
        f = FS.Follower(grab=lambda *a: np.zeros((10, 10), np.float32))
        try:
            f.note_scroll(-1, real=False)
            f.note_scroll(-1)
            self.assertEqual([e[3] for e in f.events], [False, True])
            f.events.clear()
            f.ignore = lambda: True       # the pointer is on a figure: the wheel zooms it, the page did not scroll
            f._on_wheel(False, -120)
            self.assertEqual(f.events, [])
        finally:
            f.close()

    def test_pgdn_is_a_real_key_arrows_and_space_are_not(self):
        self.assertIn(0x22, FS.REAL_KEYS)
        self.assertNotIn(0x20, FS.REAL_KEYS)
        self.assertNotIn(0x28, FS.REAL_KEYS)


class Persist(unittest.TestCase):
    def setUp(self):
        self.c = canvas()

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def _draw(self):
        c = self.c
        c.add({"type": "card", "id": "c1", "x": 100, "y": 100, "w": 300, "h": 400, "heading": "Notes"})
        c.add({"type": "write", "in": "c1", "x": 0, "y": 0, "text": "on the card"})
        c.add({"type": "ring", "x": 700, "y": 500, "r": 30})
        return c

    def test_no_timeout(self):
        c = self._draw()
        c.last_draw = c.next_free = time.perf_counter() - 60   # a minute of reading
        for _ in range(5):
            c._frame()
        self.assertEqual(len(c.live()), len(c.marks))
        self.assertTrue(c.live())

    def test_pieces_are_pinned_pointing_marks_ride(self):
        c = self._draw()
        kinds = {m.kind: m.pinned for m in c.marks}
        self.assertTrue(kinds["card"])
        self.assertTrue(kinds["write"], "drawn on a card: stays with the card")
        self.assertFalse(kinds["ring"])
        gids = set(c._groups())
        self.assertEqual(gids, {m.group for m in c.marks if m.kind == "ring"})

    def test_lost_only_takes_its_own_pointing_group(self):
        c = self._draw()
        card = next(m for m in c.marks if m.kind == "card")
        ring = next(m for m in c.marks if m.kind == "ring")
        c.apply_shift(card.group, 0, -900, True)       # a pinned piece is never lost
        self.assertIsNone(card.erase_at)
        c.apply_shift(ring.group, 0, 0, True)
        self.assertIsNotNone(ring.erase_at)

    def test_clear_is_the_new_turn(self):
        c = self._draw()
        c.clear()
        self.assertFalse(c.live())

    def test_drawn_after_a_scroll_lands_where_the_page_is(self):
        c = self.c
        c.add({"type": "ring", "x": 600, "y": 500, "r": 30})
        ring = c.marks[-1]
        c.apply_shift(ring.group, 0, -80, False)
        c.add({"type": "underline", "x1": 580, "x2": 640, "y": 560})
        u = c.marks[-1]
        self.assertAlmostEqual(u.off[1].target, -80)
        self.assertAlmostEqual(u.off[1].x, -80, msg="it starts there (no glide from the old place)")
        c.set_monitor(0, 0, 1600, 1000)       # a new screenshot: new marks are where it shows them
        c.add({"type": "underline", "x1": 580, "x2": 640, "y": 600})
        self.assertEqual(c.marks[-1].off[1].target, 0.0)

    def test_highlight_lines_hug_the_words(self):
        c = self.c
        c.add({"type": "highlight", "x": 100, "y": 100, "w": 500, "h": 60,
               "lines": [[100, 100, 500, 25], [100, 130, 300, 25]]})
        washes = [m for m in c.marks if isinstance(m, F.Wash)]
        self.assertEqual(len(washes), 2)
        self.assertAlmostEqual(washes[1].poly.boundingRect().width(), 1.2 * 0.3 * c.width(), delta=8)
        self.assertGreater(washes[1].start, washes[0].start)


class Hands(unittest.TestCase):
    """Hit regions: what takes the mouse, and what dragging / closing does."""

    def setUp(self):
        self.c = canvas()
        c = self.c
        c.add({"type": "card", "id": "c1", "x": 100, "y": 100, "w": 300, "h": 400, "heading": "Notes"})
        c.add({"type": "write", "in": "c1", "x": 0, "y": 0, "text": "on the card"})
        c.add({"type": "ring", "x": 700, "y": 500, "r": 30})
        self.card = next(m for m in c.marks if m.kind == "card")
        self.later = time.perf_counter() + 30

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def test_hit_regions(self):
        c, r = self.c, self.card.rect
        self.assertEqual(c.hit((r.left() + 16, r.top() + 15), self.later)[0], "close")
        self.assertEqual(c.hit((r.center().x(), r.center().y()), self.later)[0], "move")
        self.assertIsNone(c.hit((r.right() + 300, r.bottom() + 300), self.later), "elsewhere: click-through")
        ring = next(m for m in c.marks if m.kind == "ring")
        rc = ring.box().center()
        self.assertIsNone(c.hit((rc.x(), rc.y()), self.later), "pointing marks stay click-through")

    def test_drag_moves_the_card_and_what_is_on_it(self):
        c = self.c
        group = c.card_group(self.card)
        self.assertEqual(len(group), 2)
        c.move_marks(group, 40, 25)
        for m in group:
            self.assertEqual((m.off[0].x, m.off[1].x), (40, 25))
            self.assertTrue(m.off[0].settled())
        ring = next(m for m in c.marks if m.kind == "ring")
        self.assertEqual(ring.off[0].x, 0)
        r = self.card.rect
        self.assertEqual(c.hit((r.center().x() + 40, r.center().y() + 25), self.later)[0], "move")

    def test_close_dot_closes_only_that_card(self):
        c = self.c
        with Events() as ev:
            c.close_card(self.card)
        self.assertIn({"event": "card_closed", "id": "c1"}, ev.got)
        self.assertEqual({m.kind for m in c.live()}, {"ring"})

    def test_hover_lifts_click_through_only_over_a_piece(self):
        c = self.c
        calls = []
        old_ct, old_pos = F.set_click_through, F.cursor_pos
        F.set_click_through = lambda w, through: calls.append(through)
        try:
            g = c.geometry()
            r = self.card.rect
            F.cursor_pos = lambda: (g.x() + r.center().x(), g.y() + r.center().y())
            c.show()
            c._hover(self.later)
            self.assertEqual(calls, [False])
            self.assertTrue(c.follow.ignore(), "the wheel / a drag on a piece is not a page scroll")
            F.cursor_pos = lambda: (g.x() + r.right() + 400, g.y() + r.bottom() + 300)
            c._hover(self.later)
            self.assertEqual(calls, [False, True])
            self.assertFalse(c.follow.ignore())
        finally:
            F.set_click_through, F.cursor_pos = old_ct, old_pos


class Parity(unittest.TestCase):
    """Highlights hug the words (merope/texthug.py) and typing checks it landed (merope/winput.py)."""

    def test_line_rects_inside_the_box_become_one_wash_per_line(self):
        from merope import texthug as T
        box = (100, 100, 500, 160)
        rects = [(104, 104, 300, 124), (300, 104, 480, 124),      # two pieces of the first line
                 (104, 130, 360, 150),                            # the second line
                 (104, 400, 480, 420)]                            # far below: another paragraph
        lines = T.pick_lines(rects, box)
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], (104, 104, 480, 124))
        self.assertIsNone(T.pick_lines([(0, 0, 4000, 3000)], box), "a whole document is not the words")
        self.assertIsNone(T.pick_lines([], box))

    def test_hug_mark_keeps_the_models_box_without_text(self):
        from merope import texthug as T
        old = T.text_lines
        try:
            T.text_lines = lambda box, deadline_s=0.25: None
            m = {"type": "highlight", "x": 100, "y": 100, "w": 300, "h": 40}
            self.assertIs(T.hug_mark(m, (0, 0, 2000, 1000)), m)
            T.text_lines = lambda box, deadline_s=0.25: [(200, 100, 600, 130), (200, 135, 400, 165)]
            out = T.hug_mark(m, (0, 0, 2000, 1000))
            self.assertEqual(len(out["lines"]), 2)
            self.assertAlmostEqual(out["x"], 100)
            self.assertAlmostEqual(out["w"], 200)
        finally:
            T.text_lines = old

    def test_landed(self):
        from merope import winput as W
        self.assertTrue(W.landed("hello world", "Dear ", "Dear hello world"))
        self.assertFalse(W.landed("hello world", "Dear ", "Dear "), "the field did not change: nothing arrived")
        self.assertIsNone(W.landed("hello", None, None), "an unreadable field: can't tell")


if __name__ == "__main__":
    unittest.main()
