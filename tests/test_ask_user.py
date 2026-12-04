"""Ask instead of calling it off: merope/askuser.py (blocking question answered by click, typing or voice) and
merope/names.py (Arabic <-> Latin names), plus WhatsApp asking "Do you mean الوارث?".

    .venv\\Scripts\\python -m unittest tests.test_ask_user -v
"""
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import askuser, names  # noqa: E402


class Names(unittest.TestCase):
    def test_across_scripts(self):
        for latin in ("Alwarith", "Al Warith", "alwareth", "Al-Warith", "Lwarth"):   # STT drops the A
            self.assertGreaterEqual(names.same(latin, "الوارث"), 1, latin)
        self.assertGreaterEqual(names.same("Yousef", "يوسف"), 1)
        self.assertGreaterEqual(names.same("Khalid", "خالد"), 1)
        self.assertEqual(names.same("Alwarith", "Alwarith"), 2)

    def test_rejects_other_names(self):
        self.assertEqual(names.same("Alwarith", "يوسف"), 0)
        self.assertEqual(names.same("Ahmed", "محمد"), 0)
        self.assertEqual(names.same("Sara", "Khalid"), 0)

    def test_best_and_search_strings(self):
        ranked = names.best("Alwarith", ["يوسف", "وارث الكندي", "الوارث"])
        self.assertEqual(ranked[0][1], "الوارث")
        self.assertEqual(names.arabic_queries("Alwarith"), ["الو", "و"])
        self.assertEqual(names.arabic_queries("الوارث"), [])


class FakeApp:
    def __init__(self):
        self.said = []

    def speak(self, t):
        self.said.append(t)


class Asks(unittest.TestCase):
    def _ask_in_thread(self, app, options, cancelled=None):
        out = {}
        th = threading.Thread(target=lambda: out.setdefault("a", askuser.ask(app, "Do you mean الوارث?", options,
                                                                              cancelled)))
        th.start()
        for _ in range(300):
            a = getattr(app, "asks", None)
            if a is not None and a.pending() and (not hasattr(app, "said") or app.said):
                break
            time.sleep(0.01)
        return th, out

    def test_voice_yes_picks_the_option(self):
        app = FakeApp()
        th, out = self._ask_in_thread(app, ["الوارث", "No"])
        self.assertTrue(app.asks.pending())
        self.assertEqual(app.said, ["Do you mean الوارث?"])
        self.assertTrue(app.asks.answer("yes"))
        th.join(2)
        self.assertEqual(out["a"], "الوارث")
        self.assertFalse(app.asks.pending())

    def test_own_words_and_ordinals(self):
        self.assertEqual(askuser.resolve("the second one", ["A", "B"]), "B")
        self.assertEqual(askuser.resolve("Al Warith", ["الوارث", "يوسف"]), "الوارث")
        self.assertEqual(askuser.resolve("call it Waleed", ["A", "B"]), "call it Waleed")

    def test_cancel_returns_none(self):
        app = FakeApp()
        stop = threading.Event()
        th, out = self._ask_in_thread(app, [], stop.is_set)
        stop.set()
        th.join(2)
        self.assertIsNone(out["a"])
        self.assertFalse(app.asks.answer("late"))   # nothing open any more


class WhatsAppAsks(unittest.TestCase):
    def test_close_name_counts_as_a_match(self):
        from merope.macros import whatsapp as W
        self.assertEqual(W.match_tier("الوارث", "Alwarith"), 1)
        self.assertEqual(W.match_tier("يوسف", "Alwarith"), 0)
        self.assertIn("الو", W._queries("Alwarith"))

    def test_no_app_to_ask_keeps_old_behaviour(self):
        from merope.macros import Ctx
        from merope.macros import whatsapp as W
        self.assertIsNone(W._ask(Ctx(None), "?", []))


if __name__ == "__main__":
    unittest.main()
