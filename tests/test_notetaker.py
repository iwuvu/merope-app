"""A sister keeps revision notes while the user studies (merope/notetaker.py): start_notes, every turn followed in the
background (questions, slips, things to remember with a trick), note_add / note_screenshot on request, stop_notes
writes and opens note.md. No model or UI: app.complete is faked.

    .venv\\Scripts\\python -m unittest tests.test_notetaker -v
"""
import base64
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import notetaker as N  # noqa: E402
from merope.tools import ToolRegistry  # noqa: E402

JPG = base64.b64encode(b"\xff\xd8fakejpeg").decode()


class FakeApp:
    def __init__(self):
        self.cfg = {"jobs": {}}
        self.logs, self.extras, self.hooks = [], [], []
        self.tools = ToolRegistry(self)
        self.reply = {}

    def log(self, who, text):
        self.logs.append(text)

    def add_prompt_extra(self, fn, dynamic=False):
        self.extras.append(fn)

    def add_turn_hook(self, fn):
        self.hooks.append(fn)

    def complete(self, system, text, images=(), max_chars=0, cancelled=None):
        return "Here: " + json.dumps(self.reply)


class Notes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.p = mock.patch.object(N, "NOTES", self.root)
        self.p.start()
        self.app = FakeApp()
        N.setup(self.app)
        self.notes = self.app.notes

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def call(self, name, args=None, ctx=None):
        return self.app.tools.tools[name].fn(args or {}, ctx or {})

    def test_session_follows_turns_and_writes_the_note(self):
        self.assertIn("start_notes", self.app.extras[0]())
        self.assertFalse(self.app.tools.tools["note_add"].enabled())
        r = self.call("start_notes", {"topic": "Cardiology MCQs", "focus": "questions, where I fall, tricks",
                                      "who": "Asterope"})
        self.assertTrue(r.startswith("ok"), r)
        self.assertTrue(self.app.tools.tools["note_add"].enabled())
        self.assertIn("Asterope is keeping revision notes", self.app.extras[0]())
        # a study turn, followed in the background
        self.app.reply = {"question": "First-line drug in stable angina?", "answer": "Beta blocker",
                          "slip": "Picked a nitrate", "remember": "Beta blockers cut mortality",
                          "trick": "B before N: Block before Nitrate", "screenshot": True}
        shot = SimpleNamespace(images=[(JPG, "screen")])
        self.notes.follow("Is it nitrates?", "No, a beta blocker first.", shot)
        # small talk is skipped
        self.app.reply = {"question": ""}
        self.notes.follow("thanks", "Any time.", None)
        md = self.notes.path().read_text(encoding="utf-8")
        self.assertIn("1. First-line drug in stable angina?", md)
        self.assertIn("Picked a nitrate", md)
        self.assertIn("**Trick:** B before N", md)
        self.assertIn("![question 1](q1.jpg)", md)
        self.assertTrue((self.notes.path().parent / "q1.jpg").exists())
        self.assertEqual(self.notes.counts(), {"questions": 1, "slips": 1, "tricks": 1})

    def test_on_request_tools_and_stop(self):
        self.call("start_notes", {"topic": "Renal"})
        self.assertEqual(self.notes.session["who"], N.DEFAULT_WHO)
        self.call("note_add", {"question": "Cause of nephrotic syndrome in kids?", "answer": "Minimal change"})
        self.call("note_add", {"slip": "Said FSGS", "trick": "Kids are minimal"})     # goes with the last question
        r = self.call("note_screenshot", {}, {"shot": SimpleNamespace(images=[(JPG, "s")])})
        self.assertTrue(r.startswith("ok"), r)
        ents = self.notes.session["entries"]
        self.assertEqual(len(ents), 1)
        self.assertEqual(ents[0]["slip"], "Said FSGS")
        self.assertEqual(ents[0]["image"], "q1.jpg")
        folder = Path(self.notes.session["dir"])
        with mock.patch("merope.oshelp.startfile") as opened:
            r = self.call("stop_notes")
        self.assertIn("1 questions and 1 slips", r)
        opened.assert_called_once()
        self.assertIsNone(self.notes.session)
        self.assertIn("Said FSGS", (folder / "note.md").read_text(encoding="utf-8"))

    def test_session_survives_a_restart(self):
        self.call("start_notes", {"topic": "Neuro"})
        self.call("note_add", {"question": "Q1"})
        again = N.Notes(self.app, self.root)
        self.assertEqual(again.session["topic"], "Neuro")
        self.assertEqual(again.session["entries"][0]["question"], "Q1")

    def test_turn_hook_registered_and_quiet_when_off(self):
        self.assertEqual(len(self.app.hooks), 1)
        with mock.patch.object(self.app, "complete") as c:
            self.app.hooks[0]("hi", "hello", None)     # no session: nothing runs
        c.assert_not_called()


if __name__ == "__main__":
    unittest.main()
