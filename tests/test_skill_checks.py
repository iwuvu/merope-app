"""Skill checks (merope/skill_checks.py, skill_replay.py, skill_hygiene.py, teach.py): learned skills carry a
"check after" section; replay runs it; two failed checks in a row bench the skill (no automatic replay or offer)
and the hygiene queue offers a repair; a repair unbenches it. Fake platform, made-up names.

    .venv\\Scripts\\python -m unittest tests.test_skill_checks -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skill_replay import DRAFT, FakePlat, events, motor_for  # noqa: E402

from merope import skill_checks as SC  # noqa: E402
from merope import skill_hygiene as H  # noqa: E402
from merope import skill_replay as R  # noqa: E402
from merope import skills, teach  # noqa: E402
from merope import takeover as T  # noqa: E402

CHECK = "## Check after\n- on screen: {message}\n- control: Type a message\n- the chat looks right\n"
BODY = ("## When to use\nSend a chat message.\n\n## Fill in\n- {contact}: who\n- {message}: the text\n\n## Steps\n"
        "1. Search {contact}\n2. Open the chat\n3. Type {message} and press Enter\n\n" + CHECK + "\n## Pitfalls\n- none\n")


class SentPlat(FakePlat):
    """A sent message shows up as a bubble (a control named with its text) in the made-up chat app."""

    def __init__(self, shows=True, **kw):
        super().__init__(**kw)
        self.shows = shows

    def press_combo(self, combo):
        ok = super().press_combo(combo)
        if self.shows and self.sent:
            from merope.plat.base import Element
            self.els[("Text", self.sent[-1])] = Element("b1", self.sent[-1], "Text", (0, 300, 200, 20))
        return ok

    def ax_find(self, name=None, role=None, window=None, contains=False):
        if contains and name:
            return [e for (r, n), e in self.els.items() if name in n and (role is None or r == role)]
        return super().ax_find(name, role, window)


class Parse(unittest.TestCase):
    def test_section_and_kinds(self):
        got = SC.parse(BODY)
        self.assertEqual([c["kind"] for c in got], ["screen", "control", "note"])
        self.assertEqual(got[0]["value"], "{message}")
        self.assertEqual(SC.parse("## Steps\n1. x\n"), [])
        self.assertEqual(SC.parse(SC.TEMPLATE), [])               # the template's hints are never checks

    def test_teach_asks_for_it(self):
        self.assertIn("## Check after", teach.LEARN_SYSTEM)

    def test_file_check(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "made-up.txt"
            self.assertEqual(SC.run([{"kind": "file", "value": str(f)}], {}, None)[0], False)
            f.write_text("x", encoding="utf-8")
            self.assertEqual(SC.run([{"kind": "file", "value": "{p}"}], {"p": str(f)}, None), (True, ""))
            self.assertEqual(SC.run([{"kind": "note", "value": "looks fine"}], {}, None), (None, ""))


class Replay(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.sk = self.data / "skills"
        self.permits = self.data / "permits"
        demo_path = T.save_demo("send a chat message", events(), self.data / "demos")
        demo = json.loads(demo_path.read_text(encoding="utf-8"))
        self.plan = R.compile_plan(demo, {**DRAFT, "body": BODY})
        skills.put("send-chat-message", DRAFT["description"], BODY, "merope", self.sk,
                   extra={"source": "demo", "params": ["contact", "message"], "title": DRAFT["title"]})
        R.save_plan("send-chat-message", self.plan, self.sk)
        self.hy = H.Hygiene(self.sk)

    def op(self, fp):
        return R.run_op("send-chat-message", {"contact": "Nadia K", "message": "see you at noon"}, self.sk,
                        motor=motor_for(fp), ask=lambda q, o: "Yes", never=lambda: None, permit_dir=self.permits,
                        hygiene=self.hy, user_leads=lambda: False)

    def test_plan_keeps_the_check(self):
        self.assertEqual([c["kind"] for c in self.plan["check"]], ["screen", "control", "note"])

    def test_passing_check(self):
        fp = SentPlat(shows=True)
        msg = self.op(fp)
        self.assertTrue(msg.startswith("Done"), msg)
        self.assertEqual(fp.sent, ["see you at noon"])
        st = self.hy.stats("send-chat-message")
        self.assertEqual(st.get("checks_failed_in_row"), 0)
        self.assertTrue(st.get("last_check_ok"))

    def test_two_failed_checks_bench_it_and_offer_a_repair(self):
        for _ in range(2):
            fp = SentPlat(shows=False)                 # Enter pressed, but the message never shows up
            msg = self.op(fp)
            self.assertIn("the check after failed", msg)
            self.assertNotIn("Done:", msg)
        self.assertTrue(self.hy.benched("send-chat-message"))
        cards = self.hy.queue.pending()
        self.assertEqual([c["kind"] for c in cards], ["repair"])
        self.assertTrue(cards[0]["change"].get("benched"))
        self.assertIn("check after failed 2 times", cards[0]["summary"])
        # benched: not replayed by itself, not offered, marked in the index
        fp = SentPlat(shows=True)
        msg = self.op(fp)
        self.assertIn("is benched", msg)
        self.assertEqual(fp.log, [])
        self.assertIsNone(teach.matching("send a chat message to Nadia K", self.sk))
        self.assertIn("benched", skills.index_text(self.sk))
        # the weekly review doesn't add a second repair card
        self.hy.review()
        self.assertEqual(len([c for c in self.hy.queue.pending() if c["kind"] == "repair"]), 1)
        # repaired: back in use
        self.hy._repaired("send-chat-message")
        self.assertFalse(self.hy.benched("send-chat-message"))
        self.assertTrue(self.op(SentPlat(shows=True)).startswith("Done"))

    def test_a_pass_resets_the_count(self):
        self.op(SentPlat(shows=False))
        self.op(SentPlat(shows=True))
        self.op(SentPlat(shows=False))
        self.assertFalse(self.hy.benched("send-chat-message"))


if __name__ == "__main__":
    unittest.main()
