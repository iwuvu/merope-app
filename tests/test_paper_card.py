"""Merope's paper card and the photo card (merope/fx_paper.py, merope/fx.py PaperMark / PhotoMark / Canvas,
merope/fx_owner.py, merope/notetaker.save_paper, merope/main.py paper_save): written notes that stay, drag, scroll,
copy, save as a note, pin and close; a paper follows the window it belongs to; photos drag; replay keeps papers.
Made-up example data only.

    .venv\\Scripts\\python -m unittest tests.test_paper_card -v
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QMouseEvent, QPainter, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from merope import fx as F  # noqa: E402
from merope import fx_owner, fx_paper  # noqa: E402
from tests.test_fx_persist import Events, canvas  # noqa: E402

TEXT = """# Method
1. Move everything to one side
2. Factor the quadratic
- check both roots
$ x = (-b ± √(b² − 4ac)) / 2a $
A made-up worked example follows."""
LONG = "\n".join(f"{i}. step number {i} of a long made-up list that wraps onto a second line" for i in range(1, 31))


def _mouse(kind, pt, buttons=Qt.LeftButton):
    p = QPointF(*pt)
    return QMouseEvent(kind, p, p, p, Qt.LeftButton, buttons, Qt.NoModifier)


def _click(c, pt):
    c.mousePressEvent(_mouse(QEvent.MouseButtonPress, pt))
    c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, pt, Qt.NoButton))


def _drag(c, a, b):
    c.mousePressEvent(_mouse(QEvent.MouseButtonPress, a))
    c.mouseMoveEvent(_mouse(QEvent.MouseMove, b))
    c.mouseReleaseEvent(_mouse(QEvent.MouseButtonRelease, b, Qt.NoButton))


class Owner:
    """fx_owner stand-in: capture() returns the token; state() answers what the test set."""

    def __init__(self, token=None):
        self.token, self.st = token, {"alive": True, "visible": True, "rect": (100, 100, 1200, 800)}

    def __enter__(self):
        self.old = fx_owner.capture, fx_owner.state
        fx_owner.capture = lambda *_a, **_k: self.token
        fx_owner.state = lambda *_a, **_k: dict(self.st)
        return self

    def __exit__(self, *_):
        fx_owner.capture, fx_owner.state = self.old


class Layout(unittest.TestCase):
    def test_parse_kinds(self):
        kinds = [k for k, _, _ in fx_paper.parse(TEXT)]
        self.assertEqual(kinds, ["heading", "step", "step", "bullet", "formula", "para"])
        self.assertEqual(fx_paper.parse("$$ E = mc^2 $$")[0][:2], ("formula", "E = mc^2"))
        self.assertEqual(fx_paper.parse(["a", "", "", "b"]), [("para", "a", 0), ("gap", "", 0), ("para", "b", 0)])

    def test_plain_and_markdown(self):
        p = fx_paper.Paper({"title": "Solving", "text": TEXT})
        self.assertIn("1. Move everything to one side", p.text())
        self.assertIn("- check both roots", p.text())
        md = p.markdown()
        self.assertTrue(md.startswith("# Solving"))
        self.assertIn("$$ x = ", md)

    def test_long_paper_scrolls_and_clamps(self):
        p = fx_paper.Paper({"title": "Long", "text": LONG}, max_h=400)
        self.assertLessEqual(p.h, 400)
        self.assertGreater(p.max_scroll(), 100)
        p.scroll_by(-50)
        self.assertEqual(p.scroll, 0.0)
        p.scroll_by(99999)
        self.assertEqual(p.scroll, p.max_scroll())
        short = fx_paper.Paper({"title": "Short", "text": "one line"})
        self.assertEqual(short.max_scroll(), 0.0)

    def test_follows_her_writing_until_the_user_scrolls(self):
        p = fx_paper.Paper({"title": "Long", "text": LONG}, max_h=400)
        p.follow_writing(1.0)
        self.assertAlmostEqual(p.scroll, p.max_scroll(), delta=1.0)
        p.scroll_by(-200)
        p.follow_writing(1.0)
        self.assertLess(p.scroll, p.max_scroll() - 100, "the user's scroll wins")

    def test_buttons_hit(self):
        p = fx_paper.Paper({"title": "T", "text": TEXT})
        for kind, r in p.buttons().items():
            self.assertEqual(p.hit(r.center()), kind)
        self.assertEqual(p.hit(QPointF(p.w / 2, p.h / 2)), "move")
        self.assertIsNone(p.hit(QPointF(-5, 5)))


class Card(unittest.TestCase):
    def setUp(self):
        self.c = canvas()

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def _paper(self, **kw):
        with Owner(kw.pop("token", None)):
            self.c.add({"type": "paper", "id": "p1", "title": "Solving", "text": TEXT, "x": 600, "y": 100, **kw})
        m = next(k for k in self.c.marks if isinstance(k, F.PaperMark))
        m.start -= 30
        return m

    def _at(self, m, kind):
        r = m.paper.buttons()[kind]
        c = r.center() + m.rect.topLeft() + QPointF(m.off[0].x, m.off[1].x)
        return c.x(), c.y()

    def test_it_is_a_pinned_board_piece_that_stays(self):
        m = self._paper()
        self.assertTrue(m.pinned)
        self.assertFalse(m.animating(time.perf_counter()), "written in: no more painting")
        self.assertEqual(self.c.hit((m.rect.center().x(), m.rect.center().y()))[0], "move")
        self.assertIsNone(self.c.hit((m.rect.left() - 40, m.rect.top())), "elsewhere stays click-through")

    def test_drag_moves_it(self):
        m = self._paper()
        a = (m.rect.center().x(), m.rect.center().y())
        _drag(self.c, a, (a[0] - 120, a[1] + 60))
        self.assertEqual((m.off[0].x, m.off[1].x), (-120.0, 60.0))

    def test_copy_and_save(self):
        m = self._paper()
        with Events() as ev:
            _click(self.c, self._at(m, "paper_copy"))
            _click(self.c, self._at(m, "paper_save"))
        self.assertIn("2. Factor the quadratic", QGuiApplication.clipboard().text())
        saves = [e for e in ev.got if e.get("event") == "paper_save"]
        self.assertEqual(len(saves), 1)
        self.assertEqual((saves[0]["id"], saves[0]["title"]), ("p1", "Solving"))
        self.assertIn("1. Move everything to one side", saves[0]["markdown"])
        self.assertTrue(m.paper.flashing(time.perf_counter()), "Copied / Saved shows for a moment")

    def test_close(self):
        m = self._paper()
        with Events() as ev:
            _click(self.c, self._at(m, "paper_close"))
        self.assertIsNotNone(m.erase_at)
        self.assertIn({"event": "paper_closed", "id": "p1"}, ev.got)

    def test_pinned_paper_outlives_clears_but_not_its_close(self):
        m = self._paper()
        self.c.add({"type": "ring", "x": 100, "y": 100, "r": 30})
        with Events() as ev:
            _click(self.c, self._at(m, "paper_pin"))
        self.assertTrue(m.user_pinned)
        self.assertIn({"event": "paper_pinned", "id": "p1", "pinned": True}, ev.got)
        self.c.clear()
        F.clear_keep_badges(self.c)
        F.fade_beat(self.c, getattr(m, "beat", None) or "x")
        self.assertIsNone(m.erase_at, "a new turn's clear keeps it")
        self.assertTrue(all(k.erase_at is not None for k in self.c.marks if k is not m))
        with Events():
            _click(self.c, self._at(m, "paper_close"))
        self.assertIsNotNone(m.erase_at)

    def test_unpinned_paper_goes_with_the_next_clear(self):
        m = self._paper()
        self.c.clear()
        self.assertIsNotNone(m.erase_at)

    def test_wheel_scrolls_a_long_paper(self):
        m = self._paper(text=LONG, h=400)
        self.assertGreater(m.paper.max_scroll(), 0)
        pos = QPointF(m.rect.center().x(), m.rect.center().y())
        e = QWheelEvent(pos, pos, QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False)
        self.c.wheelEvent(e)
        self.assertGreater(m.paper.scroll, 0)
        self.assertTrue(e.isAccepted())

    def test_same_id_rewrites_instead_of_a_second_card(self):
        m = self._paper()
        with Owner():
            self.c.add({"type": "paper", "id": "p1", "text": TEXT + "\n- one more made-up point"})
        self.assertEqual(len([k for k in self.c.marks if isinstance(k, F.PaperMark)]), 1)
        self.assertIn("one more made-up point", m.paper.text())
        self.assertEqual(m.paper.title, "Solving", "the title stays when the update has none")
        self.assertGreater(m.written(time.perf_counter()), 0.8, "what was written stays written")

    def test_it_paints(self):
        m = self._paper(text=LONG, h=400)
        img = QImage(1600, 1000, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        m.paint(p, time.perf_counter(), 1.0)
        p.end()
        mid = img.pixelColor(int(m.rect.left() + 6), int(m.rect.center().y()))
        self.assertGreater(mid.alpha(), 200)
        self.assertLess(mid.red(), 40, "a dark card")


class FollowsItsWindow(unittest.TestCase):
    def setUp(self):
        self.c = canvas()

    def tearDown(self):
        self.c.follow.close()
        self.c.deleteLater()

    def test_hides_moves_and_goes_with_its_window(self):
        with Owner(token=4242) as o:
            self.c.add({"type": "paper", "id": "p2", "title": "Notes", "text": TEXT, "x": 600, "y": 100})
            m = next(k for k in self.c.marks if isinstance(k, F.PaperMark))
            m.start -= 30
            self.assertEqual(m.owner, 4242)
            now = time.perf_counter()
            self.c._owners(now)
            self.assertFalse(m.owner_hidden)
            centre = (m.rect.center().x(), m.rect.center().y())
            o.st = {"alive": True, "visible": False, "rect": (100, 100, 1200, 800)}   # minimised / covered
            self.c._owners(now + 0.3)
            self.assertTrue(m.owner_hidden)
            self.assertIsNone(self.c.hit(centre), "a hidden paper never takes the mouse")
            self.assertAlmostEqual(m.vis_alpha(now + 1.0), 0.0)
            o.st = {"alive": True, "visible": True, "rect": (150, 80, 1200, 800)}      # back, and moved
            self.c._owners(now + 1.0)
            self.assertFalse(m.owner_hidden)
            dpr = self.c.devicePixelRatio()
            self.assertAlmostEqual(m.off[0].x, 50 / dpr)
            self.assertAlmostEqual(m.off[1].x, -20 / dpr)
            o.st = {"alive": False, "visible": False, "rect": None}                    # closed
            self.c._owners(now + 2.0)
            self.assertIsNotNone(m.erase_at)

    def test_a_pinned_paper_lets_go_of_a_closed_window(self):
        with Owner(token=7) as o:
            self.c.add({"type": "paper", "id": "p3", "title": "Notes", "text": TEXT})
            m = next(k for k in self.c.marks if isinstance(k, F.PaperMark))
            m.user_pinned = True
            o.st = {"alive": False, "visible": False, "rect": None}
            self.c._owners(time.perf_counter())
        self.assertIsNone(m.erase_at)
        self.assertIsNone(m.owner)

    def test_window_false_never_binds(self):
        with Owner(token=9):
            self.c.add({"type": "paper", "title": "Free", "text": "x", "window": False})
        m = next(k for k in self.c.marks if isinstance(k, F.PaperMark))
        self.assertIsNone(m.owner)

    def test_real_owner_queries_never_raise(self):
        st = fx_owner.state(0, (10, 10))
        self.assertIn("visible", st)
        fx_owner.capture(fx_owner.own_pids())


class Photo(unittest.TestCase):
    def test_photo_card_drags(self):
        c = canvas()
        try:
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / "made-up.png"
                img = QImage(300, 200, QImage.Format_RGB32)
                img.fill(QColor("#4A7"))
                img.save(str(path))
                c.add({"type": "photo", "path": str(path), "caption": "A made-up picture", "x": 300, "y": 200})
                m = next(k for k in c.marks if isinstance(k, F.PhotoMark))
                m.start -= 5
                a = (m.rect.center().x(), m.rect.center().y())
                self.assertEqual(c.hit(a)[0], "move")
                _drag(c, a, (a[0] + 90, a[1] - 40))
                self.assertEqual((m.off[0].x, m.off[1].x), (90.0, -40.0))
        finally:
            c.follow.close()
            c.deleteLater()


class MainSide(unittest.TestCase):
    def test_save_paper_writes_a_note_and_never_overwrites(self):
        from merope import notetaker
        with tempfile.TemporaryDirectory() as d:
            a = notetaker.save_paper("Solving: a made-up example", "# Solving\n\n1. one\n", root=Path(d))
            b = notetaker.save_paper("Solving: a made-up example", "# Solving\n\n1. two\n", root=Path(d))
            self.assertNotEqual(a, b)
            self.assertEqual(a.parent.name, "papers")
            self.assertIn("1. one", a.read_text(encoding="utf-8"))
            self.assertIn("1. two", b.read_text(encoding="utf-8"))

    def test_main_handles_paper_save(self):
        from merope import main as M
        from merope import notetaker
        logged = []

        class App:
            def log(self, who, text):
                logged.append(text)
        with tempfile.TemporaryDirectory() as d:
            old = notetaker.NOTES
            notetaker.NOTES = Path(d)
            try:
                path = M.App._paper_save(App(), {"event": "paper_save", "title": "Made-up notes",
                                                 "markdown": "# Made-up notes\n\n- a point\n"})
            finally:
                notetaker.NOTES = old
            self.assertTrue(path.is_file())
            self.assertIn("- a point", path.read_text(encoding="utf-8"))
        self.assertTrue(any("Made-up notes" in t for t in logged))

    def test_retention_replay_and_chat_keep_papers(self):
        from merope import lessons, retention
        from merope.ui import chat
        mark = {"type": "paper", "id": "p1", "title": "Solving", "text": TEXT, "beat": "3.0"}
        self.assertTrue(retention.exempt(mark))
        lesson = lessons.build(["Here's the method."], {}, [mark], 3)
        got = lessons.replay_marks(lesson["beats"][0], "r1.0")
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0]["type"], got[0]["text"], got[0]["beat"]), ("paper", TEXT, "r1.0"))
        norm = chat.normalize_marks([mark])
        self.assertEqual(norm[0]["type"], "paper")
        self.assertEqual(norm[0]["text"], "Solving")


if __name__ == "__main__":
    unittest.main()
