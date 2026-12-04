"""The team plan card (merope/team.py propose / revise / start / undo): Merope proposes which sisters do what, the user
edits it on the existing question card, starts or cancels it, and can undo it. It never grants anything new."""
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import jobs, team  # noqa: E402


class ScriptedConsents:
    """Answers each question card with the next scripted reply, and records the cards."""

    def __init__(self, replies):
        self.replies, self.cards = list(replies), []

    def request_ask(self, question, options=(), detail=""):
        done, box = threading.Event(), {}
        self.cards.append({"q": question, "options": list(options), "detail": detail})
        box["r"] = self.replies.pop(0) if self.replies else ""
        done.set()
        return f"a{len(self.cards)}", done, box

    def close_ask(self, rid, text=""):
        pass


class FakeApp:
    def __init__(self, replies):
        self.cfg = {"jobs": {"live_approval": True}, "permissions": {"mode": "ask"}}
        self.consents = ScriptedConsents(replies)
        self.tools, self.provider = None, None
        self.fx = mock.Mock()
        self.spoken, self.earcons, self.logs = [], [], []
        self.consent_calls = 0

    def save_config(self):
        pass

    def log(self, *a):
        self.logs.append(a)

    def earcon(self, name):
        self.earcons.append(name)

    def speak(self, text, *a, **k):
        self.spoken.append(text)

    def set_state(self, *a, **k):
        pass

    def consent(self, *a, **k):
        self.consent_calls += 1
        return "allow"


MEMBERS = [{"to": "Electra", "brief": "Find flights to London on the 12th"},
           {"to": "Taygete", "brief": "Compare hotels near Paddington"}]


class PlanCard(unittest.TestCase):
    def make(self, replies):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        app = FakeApp(replies)
        mgr = jobs.JobManager(app, "claude", Path(self.tmp.name))
        mgr.pump = lambda: None          # nothing runs
        return app, mgr

    def test_edit_then_start(self):
        app, mgr = self.make(["drop Taygete; Celaeno: chart the flight prices", "Electra: also check trains",
                              "Start"])
        msg = team.propose(mgr, "my London trip", MEMBERS)
        self.assertTrue(msg.startswith("ok: team"), msg)
        cards = app.consents.cards
        self.assertEqual(len(cards), 3)
        self.assertEqual(cards[0]["options"], ["Start", "Cancel"])
        self.assertIn("Team for my London trip", cards[0]["q"])
        self.assertIn("Taygete: Compare hotels", cards[0]["detail"])
        self.assertIn("allows nothing new", cards[0]["detail"])
        self.assertNotIn("Taygete:", cards[1]["detail"])
        self.assertIn("Celaeno: chart the flight prices", cards[1]["detail"])
        self.assertIn("Electra: also check trains", cards[2]["detail"])
        started = mgr.store.list()
        self.assertEqual(sorted(mgr.persona_for(j)["name"] for j in started), ["Celaeno", "Electra"])
        tid = started[0]["team_id"]
        self.assertTrue(all(j["team_id"] == tid for j in started))
        self.assertEqual(app.consent_calls, 0)                # the plan card was the start approval
        for j in started:                                     # nothing new: the usual ask mode
            self.assertEqual(mgr.effective_mode(j), "ask")
        self.assertIn("Electra", app.spoken[0])

    def test_cancel_starts_nothing(self):
        app, mgr = self.make(["Cancel"])
        self.assertIn("cancelled", team.propose(mgr, "trip", MEMBERS))
        self.assertEqual(mgr.store.list(), [])

    def test_no_answer_starts_nothing(self):
        app, mgr = self.make([""])
        self.assertIn("cancelled", team.propose(mgr, "trip", MEMBERS))
        self.assertEqual(mgr.store.list(), [])

    def test_unknown_change_keeps_the_plan_and_says_so(self):
        app, mgr = self.make(["make it nicer", "Cancel"])
        team.propose(mgr, "trip", MEMBERS)
        self.assertIn("didn't understand", app.consents.cards[1]["detail"])
        self.assertIn("Taygete: Compare hotels", app.consents.cards[1]["detail"])

    def test_model_revision_when_rules_dont_match(self):
        app, mgr = self.make(["make it nicer", "Start"])
        app.provider = "x"
        app.complete = lambda s, t, max_chars=0: '[{"to": "Maia", "brief": "Write the itinerary"}]'
        team.propose(mgr, "trip", MEMBERS)
        self.assertIn("Maia: Write the itinerary", app.consents.cards[1]["detail"])
        self.assertEqual([mgr.persona_for(j)["name"] for j in mgr.store.list()], ["Maia"])

    def test_bad_plan_is_refused(self):
        app, mgr = self.make([])
        self.assertTrue(team.propose(mgr, "trip", [{"to": "Nobody", "brief": "x"}]).startswith("error"))
        self.assertEqual(app.consents.cards, [])

    def test_undo(self):
        app, mgr = self.make(["Start"])
        team.propose(mgr, "trip", MEMBERS)
        self.assertEqual(len(mgr.store.list()), 2)
        msg = team.undo_team(mgr)
        self.assertTrue(msg.startswith("ok"), msg)
        self.assertEqual(mgr.store.list(), [])                # archived
        self.assertTrue(all(j["state"] == "Stopped" for j in mgr.store.list(include_archived=True)))
        self.assertTrue(team.undo_team(mgr).startswith("error"))
        self.assertEqual(team.load_teams(mgr)[-1]["state"], "undone")

    def test_revise_rules(self):
        plan, _ = team.normalize_plan({}, MEMBERS)
        p2, note = team.revise_plan({}, plan, "add Alcyone: make a day-by-day plan")
        self.assertEqual([m["name"] for m in p2], ["Electra", "Taygete", "Alcyone"])
        self.assertEqual(note, "")
        p3, _ = team.revise_plan({}, p2, "without Electra")
        self.assertEqual([m["name"] for m in p3], ["Taygete", "Alcyone"])
        big, problems = team.normalize_plan({}, [{"to": n, "brief": "x"} for n in
                                                 ("Maia", "Electra", "Alcyone", "Taygete", "Celaeno")])
        self.assertEqual(len(big), 4)
        self.assertTrue(problems)

    def test_tool_is_registered_and_safe(self):
        registered = {}

        class Reg:
            def register(self, tool):
                registered[tool.name] = tool
        app, mgr = self.make(["Start"])
        app.tools = Reg()
        jobs._register_tools(app, mgr)
        for name in ("propose_team", "undo_team", "sister_diary"):
            self.assertIn(name, registered)
        out = registered["propose_team"].fn({"goal": "trip", "members": MEMBERS}, {})
        self.assertTrue(out.startswith("ok: team"), out)


if __name__ == "__main__":
    unittest.main()
