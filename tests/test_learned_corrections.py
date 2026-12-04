"""Dictation's learned corrections: after a paste she watches the field read-only for ~20 s; words the user
re-spells go to the front of dictation.words (max 200). Fakes only, made-up words."""
import unittest

from merope import dictation_field as DF
from tests.dictation_fakes import Patched, make, patch_winput


class CorrectionsTest(unittest.TestCase):
    def test_spelling_fix(self):
        got = DF.corrections("send it to marope tomorrow", "Notes: send it to Merope tomorrow. Thanks")
        self.assertEqual(got, [("marope", "Merope")])

    def test_case_fix(self):
        self.assertEqual(DF.corrections("ask zentrix about it", "ask Zentrix about it"), [("zentrix", "Zentrix")])

    def test_joined_words(self):
        self.assertEqual(DF.corrections("open hey clicky now", "open HeyClicky now"), [("hey clicky", "HeyClicky")])

    def test_rewrite_common_words_and_numbers_are_not_learned(self):
        self.assertEqual(DF.corrections("the quick brown fox", "a totally different sentence here"), [])
        self.assertEqual(DF.corrections("i went there today", "i went their today"), [])       # common word
        self.assertEqual(DF.corrections("call me at five", "call me at 5550100199"), [])
        self.assertEqual(DF.corrections("mail bob today", "mail bob@example.com today"), [])
        self.assertEqual(DF.corrections("so we go", "So we go"), [])                          # sentence case
        self.assertEqual(DF.corrections("unchanged text here", "unchanged text here"), [])
        self.assertEqual(DF.corrections("", "anything"), [])

    def test_merge_newest_first_dedup_cap(self):
        words = [f"w{i}" for i in range(200)]
        out = DF.merge_words(words, ["Merope", "W5"])
        self.assertEqual(out[:2], ["Merope", "W5"])
        self.assertEqual(len(out), 200)
        self.assertNotIn("w5", out)
        self.assertEqual(sum(1 for w in out if w.lower() == "w5"), 1)


class WatchTest(unittest.TestCase):
    def clock(self):
        t = {"now": 0.0}
        return (lambda: t["now"]), (lambda s: t.__setitem__("now", t["now"] + s))

    def test_last_reading_wins_and_ends_after_duration(self):
        clock, sleep = self.clock()
        reads = iter(["send it to marope", "send it to Mer", "send it to Merope", "send it to Merope"] + [None] * 40)
        got = DF.watch("send it to marope", lambda: next(reads), lambda: True, duration_s=20, every_s=1,
                       sleep=sleep, clock=clock)
        self.assertEqual(got, [("marope", "Merope")])
        self.assertGreaterEqual(clock(), 20)

    def test_focus_leaving_ends_early_and_stop_drops(self):
        clock, sleep = self.clock()
        there = iter([True, True, False])
        got = DF.watch("ask zentrix", lambda: "ask Zentrix", lambda: next(there), sleep=sleep, clock=clock)
        self.assertEqual(got, [("zentrix", "Zentrix")])
        self.assertLess(clock(), 5)
        got = DF.watch("ask zentrix", lambda: "ask Zentrix", lambda: True, sleep=sleep, clock=clock,
                       stop=lambda: True)
        self.assertEqual(got, [])


class LearnTest(unittest.TestCase):
    FIELD = {"app": "notepad", "pid": 4242, "role": "Edit"}

    def test_watch_learns_and_saves(self):
        app, d = make({"words": ["Alpha"]})
        clock = {"t": 0.0}
        ps, _ = patch_winput(self.FIELD, text_after="Reminder: ask Zentrix today")
        with Patched(ps):
            d._watch("ask zentrix today", 4242, d.gen, sleep=lambda s: clock.__setitem__("t", clock["t"] + s),
                     clock=lambda: clock["t"])
        self.assertEqual(app.cfg["dictation"]["words"], ["Zentrix", "Alpha"])
        self.assertEqual(app.saved, 1)
        self.assertTrue(any("Zentrix" in t for _, t in app.logs))

    def test_learn_off_starts_no_watch(self):
        app, d = make({"learn": False, "cleanup": False})
        ps, pasted = patch_winput(self.FIELD, text_after="ask Zentrix")
        with Patched(ps):
            d._insert("ask zentrix", {"hwnd": 101, "pid": 4242})
        self.assertEqual(len(pasted), 1)
        self.assertEqual(app.cfg["dictation"]["words"], [])

    def test_other_app_field_is_not_read(self):
        app, d = make()
        ps, _ = patch_winput({"app": "notepad", "pid": 9}, text_after="whatever")
        with Patched(ps):
            self.assertIsNone(d._read_field_text(4242))

    def test_cap_200(self):
        app, d = make({"words": [f"word{i}" for i in range(200)]})
        d.learn(["Zentrix"])
        w = app.cfg["dictation"]["words"]
        self.assertEqual(len(w), 200)
        self.assertEqual(w[0], "Zentrix")


if __name__ == "__main__":
    unittest.main()
