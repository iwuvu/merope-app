"""Offer to learn after a take-over (merope/learn_offer.py): asked once after a task the user did part of by hand;
yes runs learn_demo on that recording; two no's for the same kind of task and she stops asking. Fakes only: no
hooks, no model; every name is made up.

    .venv\\Scripts\\python -m unittest tests.test_learn_offer -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import learn_offer as L  # noqa: E402
from merope import skills, teach  # noqa: E402
from merope import takeover as T  # noqa: E402

FIELD = {"name": "Search", "role": "Edit", "automation_id": "search"}


def events(n_clicks=2, named=True, secret=False):
    ev, t = [], [0.0]

    def add(**e):
        t[0] += 0.3
        e["t"] = round(t[0], 3)
        ev.append(e)
    for i in range(n_clicks):
        el = {"name": f"Button {i}", "role": "Button"} if named else {}
        add(kind="mouse_down", x=100 * i + 7, y=40 * i + 9, button="left", element=el)
        add(kind="mouse_up", x=100 * i + 7, y=40 * i + 9, button="left", element=el)
    if secret:
        pw = {"name": "Password", "role": "Edit", "is_password": True}
        for _ in range(4):
            add(kind="key_down", key="x", element=pw)
            add(kind="key_up", key="x", element=pw)
    return ev


class FakeProgress:
    def __init__(self):
        self.demos_seen = set()


class FakeApp:
    def __init__(self):
        self.progress = FakeProgress()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.app = FakeApp()
        self.asked, self.learned, self.answers = [], [], []
        self.lo = L.LearnOffer(self.app, self.data, ask=self.ask, learn=self.learned.append, wait_idle=lambda: None,
                               threaded=False)

    def tearDown(self):
        self.tmp.cleanup()

    def ask(self, q, o):
        self.asked.append((q, o))
        return self.answers.pop(0) if self.answers else None

    def demo(self, goal="export the invoice", **kw):
        return T.save_demo(goal, events(**kw), self.data / "demos")


class TestRepeatable(Base):
    def test_rules(self):
        load = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
        self.assertEqual(L.repeatable(load(self.demo())), (True, ""))
        self.assertEqual(L.repeatable(load(self.demo(n_clicks=1)))[1], "too short")
        self.assertFalse(L.repeatable(load(self.demo(named=False, n_clicks=3)))[0])    # wandering clicks only
        self.assertEqual(L.repeatable(load(self.demo(n_clicks=1, secret=True)))[1], "mostly secrets")

    def test_kind_of(self):
        self.assertEqual(L.kind_of("Export the invoice for March 2026"), "export-invoice-march")
        self.assertEqual(L.kind_of("whatsapp-send"), "whatsapp-send")


class TestOffer(Base):
    def test_yes_learns_that_recording_once(self):
        d = self.demo()
        self.answers = ["Yes"]
        self.assertEqual(self.lo.on_task_end("export the invoice", [d], "Finished", "drive"), "yes")
        self.assertEqual(self.asked, [(L.QUESTION, [L.YES, L.NO])])
        self.assertEqual(self.learned, [d])
        self.assertIn(d.name, self.app.progress.demos_seen)      # progress' own question won't ask about it too
        self.assertIsNone(self.lo.on_task_end("export the invoice", [d], "Finished", "drive"))   # never twice
        self.assertEqual(len(self.asked), 1)

    def test_two_nos_for_the_same_kind_and_she_stops(self):
        self.answers = ["No", "no thanks"]
        self.assertEqual(self.lo.on_task_end("export the invoice", [self.demo()], "Finished", "do_app"), "no")
        self.assertEqual(self.lo.on_task_end("Export the invoice", [self.demo()], "Finished", "do_app"), "no")
        self.assertTrue(self.lo.muted("export-invoice"))
        self.assertIsNone(self.lo.on_task_end("export the invoice", [self.demo()], "Finished", "do_app"))
        self.assertEqual(len(self.asked), 2)
        self.answers = ["Yes"]                                    # another kind of task is still asked
        self.assertEqual(self.lo.on_task_end("rename the photos", [self.demo("rename the photos")], "Finished",
                                             "do_app"), "yes")
        self.assertEqual(self.learned and self.learned[0].name.startswith("rename-the-photos"), True)

    def test_not_asked_when_not_repeatable_stopped_known_or_busy(self):
        self.assertIsNone(self.lo.on_task_end("click around", [self.demo(n_clicks=1)], "Finished", "drive"))
        self.assertIsNone(self.lo.on_task_end("export the invoice", [self.demo()], "UserTookOver", "drive"))
        self.assertIsNone(self.lo.on_task_end("export the invoice", [], "Finished", "drive"))
        skills.put("export-the-invoice", "Export the invoice from the billing app",
                   "## When to use\nExport the invoice.\n\n## Steps\n1. Open billing\n2. Press Export\n",
                   "merope", self.data / "skills", extra={"source": "demo", "title": "export the invoice"})
        self.assertIsNone(self.lo.on_task_end("export the invoice", [self.demo()], "Finished", "drive"))

        class Asks:
            @staticmethod
            def pending():
                return [1]
        self.app.asks = Asks()
        self.assertIsNone(self.lo.on_task_end("rename the photos", [self.demo("rename the photos")], "Finished",
                                              "drive"))
        self.assertEqual(self.asked, [])

    def test_closed_question_is_not_a_no(self):
        self.answers = [None]
        self.assertIsNone(self.lo.on_task_end("export the invoice", [self.demo()], "Finished", "drive"))
        self.assertFalse(self.lo.muted("export-invoice"))

    def test_task_ended_reaches_listeners(self):
        got = []
        T.task_listeners.append(lambda *a: got.append(a))
        try:
            self.assertEqual(T.task_ended("g", [], "Finished"), 0)
            self.assertEqual(T.task_ended("g", ["a.json"], "Finished", "drive"), 1)
        finally:
            T.task_listeners.pop()
        self.assertEqual(got, [("g", ["a.json"], "Finished", "drive")])

    def test_yes_queues_learn_demo_on_that_recording(self):
        d = self.demo()
        started = []
        old = teach._background
        teach._background = lambda app, entry, data=None: started.append((entry, data))
        try:
            L._learn(self.app, d, self.data)
        finally:
            teach._background = old
        entry = json.loads(Path(started[0][0]).read_text(encoding="utf-8"))
        self.assertEqual(Path(entry["demo"]), d)
        self.assertEqual(entry["state"], "learn")

    def test_recipe_lead_demos_reach_the_offer(self):
        """A do_app recipe in which the user showed a step tells takeover.task_ended (macros.run)."""
        from merope import macros
        got = []
        T.task_listeners.append(lambda goal, demos, ending, source: got.append((goal, len(demos), source)))
        w = T.TakeoverWatch(clock=lambda: 1.0, locate=lambda x, y: {}, focused=lambda: {})
        lead = T.Lead(w, None, "chat-send", self.data / "demos")
        lead.demos.append(self.demo())
        try:
            src = Path(macros.__file__).read_text(encoding="utf-8")
            self.assertIn('T.task_ended(lead.goal, lead.demos, r.get("ending", ""), "do_app")', src)
            T.task_ended(lead.goal, lead.demos, "Finished", "do_app")
        finally:
            T.task_listeners.pop()
        self.assertEqual(got, [("chat-send", 1, "do_app")])


if __name__ == "__main__":
    unittest.main()
