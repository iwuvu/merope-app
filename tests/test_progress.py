"""What she noticed (merope/progress.py): each detection signal with fakes (phrase, OCR near the marks, task end,
notes extract), the actions (log, ladder, notes, clearing only the current walkthrough), never a suggestion; and the
one-time offer after a new task.

    .venv\\Scripts\\python -m unittest tests.test_progress -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import progress as P  # noqa: E402
from merope.retention import Retention  # noqa: E402
from merope.tiers.ladder import Ladder  # noqa: E402


class FakeFx:
    def __init__(self):
        self.ops = []

    def draw(self, m):
        self.ops.append(("draw", m))

    def clear(self):
        self.ops.append(("clear",))

    def send(self, **cmd):
        self.ops.append(("send", cmd))


class FakeNotes:
    def __init__(self, on=True):
        self.session = {"dir": "x"} if on else None
        self.added = []
        self.listeners = []

    def add(self, **kw):
        self.added.append(kw)


class FakeApp:
    def __init__(self, root):
        self.turn_id = 1
        self.fx = FakeFx()
        self.retention = Retention(self.fx)
        self.ladder = Ladder(Path(root) / "skill_tiers.json", ask=lambda q, o: "Not now", mcp_check=lambda a: None,
                             fast_candidates=lambda *a: [])
        self.notes = FakeNotes()
        self.suggestions = []
        self.hooks = []

    # anything that would show a suggestion is recorded so the tests can assert it never happens
    def show_next_pills(self, items, shot=None):
        self.suggestions.append(items)

    def chat(self, kind, **kw):
        if kind == "next":
            self.suggestions.append(kw)

    def add_turn_hook(self, fn):
        self.hooks.append(fn)

    def add_prompt_extra(self, fn, dynamic=False):
        pass


SHOT = SimpleNamespace(left=0, top=0, width=1000, height=1000, images=[])


class Signals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = FakeApp(self.root)
        self.screen = []          # what the fake OCR reads
        self.grabs = []
        self.prog = P.Progress(self.app, root=self.root, threaded=False, skills_base=self.root / "skills",
                               grab=lambda *px: self.grabs.append(px) or "img",
                               read=lambda img: [{"text": t} for t in self.screen],
                               ask=lambda q, o: self.fail("no offer expected here"))
        self.app.progress = self.prog

    def tearDown(self):
        self.tmp.cleanup()

    def kinds(self):
        return [(e["kind"], e["signal"]) for e in reversed(self.prog.recent(50))]

    def test_a_phrase(self):
        for text, want in (("I'm done", "finished"), ("that worked!", "solved"), ("got it", "solved"),
                           ("خلصت", "finished"), ("تم", "finished")):
            self.assertEqual(P.phrase_kind(text), want, text)
        for text in ("are you done?", "not done yet", "I haven't finished", "what is the meaning of the word done "
                     "in this long sentence about something else entirely"):
            self.assertIsNone(P.phrase_kind(text), text)
        self.prog.on_turn("solved it", "Nice.", SHOT)
        self.assertEqual(self.kinds(), [("solved", "phrase")])
        self.assertEqual(self.grabs, [])      # no marks, no task: no OCR at all

    def test_b_ocr_near_last_marks(self):
        self.app.retention.draw({"type": "ring", "x": 400, "y": 400, "w": 100, "h": 50, "beat": "1.0"})
        self.screen = ["Question 3"]
        self.prog.on_turn("check my answer", "Look here.", SHOT)
        self.assertEqual(len(self.grabs), 1)
        x, y, w, h = self.grabs[0]
        self.assertTrue(300 <= x <= 400 and w < 400 and h < 300)     # only the region around the marks
        self.assertEqual(self.kinds(), [])
        self.app.retention.reset()
        self.screen = ["Question 3", "Correct!"]
        self.prog.on_turn("ok", "Well done.", SHOT)
        self.assertEqual(self.kinds(), [("solved", "ocr")])
        self.assertEqual(P.screen_words([{"text": "Message Sent"}, {"text": "Incorrect"}]), {"sent", "incorrect"})

    def test_c_task_end_state(self):
        self.app.ladder.note_run("files.find", 3, True, {})
        self.prog.task_ended("files.find", True, "Finished", tier=3, new=False)
        self.prog.on_turn("find my cv", "Found it.", SHOT)
        self.assertEqual(self.kinds(), [("finished", "task")])
        self.assertEqual(self.prog.recent(1)[0]["skill"], "files.find")
        self.prog.task_ended("files.find", False, "Failed", tier=3)
        self.prog.on_turn("again", "No.", SHOT)
        self.assertEqual(len(self.kinds()), 1)

    def test_d_notes_extract(self):
        self.prog.on_notes({"question": "Q", "answer": "B12"})
        self.prog.on_notes({"question": "Q", "slip": "mixed up folate"})
        self.prog.on_notes({"question": ""})
        self.assertEqual(self.kinds(), [("solved", "notes"), ("slipped", "notes")])
        self.assertEqual(self.app.notes.added, [])   # not written back into the notes it came from

    def test_actions_notes_ladder_and_walkthrough_clear(self):
        self.app.ladder.note_run("quiz.answer", 3, True, {})
        self.prog.last_skill = "quiz.answer"
        self.app.retention.draw({"type": "num", "x": 10, "y": 10, "n": 1, "beat": "1.0"})
        self.prog.on_turn("that worked", "Great.", SHOT)
        self.assertIn(("clear",), self.app.fx.ops)                       # the walkthrough on screen goes
        self.assertEqual(self.app.ladder.get("quiz.answer")["confirmed"], 1)
        self.assertTrue(self.app.notes.added)
        # a later turn's drawing is never cleared by an older detection
        self.app.fx.ops.clear()
        self.app.retention.draw({"type": "num", "x": 10, "y": 10, "n": 1, "beat": "2.0"})
        self.prog.handle("finished", "ocr", turn=0)
        self.assertNotIn(("clear",), self.app.fx.ops)

    def test_no_suggestions_ever(self):
        self.app.retention.draw({"type": "ring", "x": 400, "y": 400, "w": 100, "h": 50, "beat": "1.0"})
        self.screen = ["Saved"]
        self.prog.task_ended("doc.save", True, "Finished", tier=3, new=False)
        self.prog.on_turn("done", "Saved.", SHOT)
        self.prog.on_notes({"answer": "x"})
        self.assertTrue(self.kinds())
        self.assertEqual(self.app.suggestions, [])
        self.assertFalse([op for op in self.app.fx.ops if op[0] == "draw" and op[1].get("type") != "ring"])

    def test_setup_registers_hook_and_notes_listener(self):
        app = FakeApp(self.root)
        P.setup(app)
        self.assertEqual(app.hooks, [app.progress.on_turn])
        self.assertIn(app.progress.on_notes, app.notes.listeners)


class Offers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.app = FakeApp(self.root)
        self.asked, self.jobs = [], []
        self.answer = "Record my clicks as a workflow"
        self.t = [1000.0]
        self.prog = P.Progress(self.app, root=self.root, threaded=False, skills_base=self.root / "skills",
                               grab=lambda *px: "img", read=lambda img: [],
                               ask=lambda q, o: self.asked.append((q, o)) or self.answer,
                               start_job=lambda goal, title: self.jobs.append(goal) or "j1",
                               options=lambda s, a, t: (P.CLICKS, 3, "clicks"), now=lambda: self.t[0])
        self.app.progress = self.prog

    def tearDown(self):
        self.tmp.cleanup()

    def run_task(self, skill="paint.save_as", new=True, tier=4):
        self.app.ladder.note_run(skill, tier, True, {})
        self.prog.task_ended(skill, True, "Finished", tier=tier, new=new, app_name="paint", text="save it as png")
        self.prog.on_turn("save it as png", "Done.", SHOT)

    def test_new_task_offers_once(self):
        self.run_task()
        self.assertEqual(len(self.asked), 1)
        q, opts = self.asked[0]
        self.assertEqual(q, "That was new. Want me to build a faster way for next time?")
        self.assertEqual(opts, ["Record my clicks as a workflow", "No"])
        self.assertEqual(len(self.jobs), 1)
        self.assertIn("Tier 3 click workflow", self.jobs[0])
        s = self.app.ladder.get("paint.save_as")
        self.assertEqual([p["tier"] for p in s["pending"]], [3])
        self.run_task(new=True)            # same skill again: never asked twice
        self.assertEqual(len(self.asked), 1)

    def test_best_option_comes_first(self):
        self.prog._options = lambda s, a, t: ("Add a free paint connector", 2, "connector")
        self.answer = "Add a free paint connector"
        self.run_task()
        self.assertEqual(self.asked[0][1], ["Add a free paint connector", P.CLICKS, "No"])
        self.assertIn("Tier 2 route", self.jobs[0])

    def test_no_is_remembered_for_30_days(self):
        self.answer = "No"
        self.prog.maybe_offer("calc.add", "calc", "add numbers")
        self.assertEqual(self.jobs, [])
        self.prog.maybe_offer("calc.add", "calc", "add numbers")
        self.assertEqual(len(self.asked), 1)
        self.t[0] += 31 * 86400
        self.prog.maybe_offer("calc.add", "calc", "add numbers")
        self.assertEqual(len(self.asked), 2)

    def test_no_offer_when_known_or_busy(self):
        self.run_task(new=False)                          # the ladder knew it
        self.assertEqual(self.asked, [])
        for _ in range(2):
            self.app.ladder.note_run("mail.send", 3, True, {})
        self.assertIsNone(self.prog.maybe_offer("mail.send", "mail"))   # history on the ladder
        from merope import skills
        skills.create("notepad-save", "Save a file in Notepad", "## Steps\n1. Press Ctrl+S\n2. Type the name and "
                      "press Enter.", base=self.root / "skills")
        self.assertIsNone(self.prog.maybe_offer("notepad-save", "notepad", "save"))   # a Hermes skill covers it
        self.app.retention.draw({"type": "num", "x": 1, "y": 1, "n": 1})
        self.assertIsNone(self.prog.maybe_offer("brand-new", "x"))      # never during a walkthrough
        self.assertEqual(self.asked, [])

    def test_demo_offers(self):
        d = self.root / "demos"
        d.mkdir()
        (d / "d1.json").write_text(json.dumps({"goal": "Rename the photos by date", "app": "explorer",
                                               "steps": [{"label": "click Rename"}]}), encoding="utf-8")
        self.prog.scan_demos()
        self.assertEqual(len(self.asked), 1)
        self.prog.scan_demos()
        self.assertEqual(len(self.asked), 1)


if __name__ == "__main__":
    unittest.main()
