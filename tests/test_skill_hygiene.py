"""Skill hygiene (merope/skill_hygiene.py): per-skill stats, the weekly suggest-only tidy, approve / reject one by
one (cards and voice). Fakes only: no model, no screen; every skill and name is made up.

    .venv\\Scripts\\python -m unittest tests.test_skill_hygiene -v
"""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import skill_hygiene as H  # noqa: E402
from merope import skill_replay as R  # noqa: E402
from merope import skills, teach  # noqa: E402
from merope import takeover as T  # noqa: E402

DAY = 86400.0
BODY = "## When to use\nA made-up task.\n\n## Steps\n1. Open the app\n2. Press the button\n3. Check it worked\n"


class Clock:
    def __init__(self, t=2_000_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.sk = self.data / "skills"
        self.clock = Clock()
        self.hy = H.Hygiene(self.sk, clock=self.clock)

    def tearDown(self):
        self.tmp.cleanup()

    def put(self, name, desc, used_days_ago=0.0, demo=True):
        skills.put(name, desc, BODY, "merope", self.sk, extra={"source": "demo"} if demo else None)
        u = skills._usage(self.sk)
        u[name]["used"] = u[name]["created"] = self.clock.t - used_days_ago * DAY
        skills._save_usage(u, self.sk)

    def kinds(self):
        return sorted((p["kind"], p["change"].get("skill") or p["change"].get("drop")) for p in self.hy.queue.pending())


class TestStats(Base):
    def test_runs_successes_failures_last_used_and_steps(self):
        self.hy.note_learned("water-plants", 4)
        self.hy.record_run("water-plants", True, steps=4, tokens_saved=7000)
        self.clock.t += 10
        self.hy.record_run("water-plants", False, failed_step=3, why="target not found", demo="d.json")
        self.hy.record_run("water-plants", None, via="model")           # outcome unknown: counted, not judged
        self.hy.record_run("water-plants", False, counted=False)         # the user said no: not a failure
        e = self.hy.stats("water-plants")
        self.assertEqual((e["runs"], e["ok"], e["fail"], e["fails_in_row"]), (3, 1, 1, 1))
        self.assertEqual((e["last_fail_step"], e["repair_demo"], e["tokens_saved"]), (3, "d.json", 7000))
        self.assertEqual(e["last_used"], self.clock.t)
        self.assertEqual(e["via"], {"replay": 2, "model": 1})
        self.assertEqual((e["demo_steps"], e["steps_last"], e["bloated"]), (4, 4, False))
        self.hy.record_run("water-plants", True, steps=9)
        self.assertTrue(self.hy.stats("water-plants")["bloated"])       # more than 1.5x the demo's steps
        self.assertEqual(self.hy.stats("water-plants")["fails_in_row"], 0)


class TestReview(Base):
    def test_weekly_and_suggest_only(self):
        self.put("old-report", "Build the old weekly report", used_days_ago=61)
        self.put("fresh-report", "Something used yesterday", used_days_ago=1)
        self.assertTrue(self.hy.due())
        added = self.hy.review()
        self.assertEqual([p["kind"] for p in added], ["retire"])
        self.assertTrue((self.sk / "old-report" / "SKILL.md").is_file())   # nothing changed on its own
        self.assertFalse(self.hy.due())
        self.clock.t += 6 * DAY
        self.assertFalse(self.hy.due())
        self.clock.t += DAY
        self.assertTrue(self.hy.due())
        self.assertEqual(self.hy.review(), [])                            # the same suggestion isn't queued twice

    def test_merge_repair_promote(self):
        self.put("send-chat-message", "Send a chat message to a contact in the chat app")
        self.put("send-chat-messages", "Send a chat message to a contact in the chat app")
        self.put("rename-photos", "Rename holiday photos by date")
        for _ in range(3):
            self.hy.record_run("send-chat-message", True)
        self.hy.record_run("rename-photos", False, failed_step=2, why="target not found")
        self.hy.record_run("rename-photos", False, failed_step=2, why="target not found")
        self.hy.review()
        self.assertEqual(self.kinds(), [("merge", "send-chat-messages"), ("promote", "send-chat-message"),
                                        ("repair", "rename-photos")])
        merge = next(p for p in self.hy.queue.pending() if p["kind"] == "merge")
        self.assertEqual(merge["change"]["keep"], "send-chat-message")    # the more used one stays
        self.assertTrue(all(p["id"].startswith("s") for p in self.hy.queue.pending()))

    def test_learned_skills_are_not_archived_silently(self):
        self.put("old-learned", "A learned task nobody used", used_days_ago=90)
        self.put("old-hermes", "A hermes note nobody used", used_days_ago=90, demo=False)
        moved = skills.archive_stale(self.sk, now=self.clock.t, keep_learned=True)
        self.assertEqual(moved, ["old-hermes"])
        self.assertTrue((self.sk / "old-learned" / "SKILL.md").is_file())


class TestApprove(Base):
    def test_approve_retire_and_merge_reject_never_again(self):
        self.put("old-report", "Build the old weekly report", used_days_ago=70)
        self.put("send-chat-message", "Send a chat message to a contact in the chat app")
        self.put("send-chat-messages", "Send a chat message to a contact in the chat app")
        self.hy.record_run("send-chat-messages", True)
        self.hy.review()
        ids = {p["kind"]: p["id"] for p in self.hy.queue.pending()}
        ok, msg = self.hy.approve(ids["retire"])
        self.assertTrue(ok, msg)
        self.assertTrue((self.sk / ".archive" / "old-report" / "SKILL.md").is_file())
        self.assertNotIn("old-report", [s["name"] for s in skills.list_skills(self.sk)])
        ok, msg = self.hy.reject(ids["merge"])
        self.assertIn("won't suggest", msg)
        self.clock.t += 8 * DAY
        self.hy.review()
        self.assertEqual(self.hy.queue.pending(), [])                     # rejected: never again
        self.assertEqual(self.hy.approve("s99"), (False, "That suggestion is gone."))

    def test_approve_merge_moves_the_runs(self):
        self.put("send-chat-message", "Send a chat message to a contact in the chat app")
        self.put("send-chat-messages", "Send a chat message to a contact in the chat app")
        self.hy.record_run("send-chat-message", True)
        self.hy.record_run("send-chat-message", True)
        self.hy.record_run("send-chat-messages", True)
        self.hy.review()
        pid = next(p["id"] for p in self.hy.queue.pending() if p["kind"] == "merge")
        ok, _ = self.hy.approve(pid)
        self.assertTrue(ok)
        self.assertEqual(self.hy.stats("send-chat-message")["runs"], 3)
        self.assertTrue((self.sk / ".archive" / "send-chat-messages").is_dir())

    def test_approve_promote_calls_the_builder(self):
        self.put("rename-photos", "Rename holiday photos by date")
        self.hy.record_run("rename-photos", True)
        self.hy.record_run("rename-photos", True)
        built = []
        self.hy.promote = lambda n: built.append(n) or "Building a faster way."
        self.hy.review()
        ok, msg = self.hy.approve(self.hy.queue.pending()[0]["id"])
        self.assertEqual((ok, msg, built), (True, "Building a faster way.", ["rename-photos"]))
        self.clock.t += 8 * DAY
        self.hy.record_run("rename-photos", True)
        self.hy.review()
        self.assertEqual(self.hy.queue.pending(), [])                     # promoted once

    def test_repair_asks_to_be_shown_then_splices_the_watch_demo(self):
        demo = T.save_demo("send a chat message", _chat_events(), self.data / "demos")
        draft = {"name": "send-chat-message", "description": "Send a chat message", "title": "send a chat message",
                 "params": ["contact", "message"], "body": BODY}
        teach.offer(None, draft, demo, ask_fn=lambda q, o, c: "Save", data=self.data)
        H._inst.pop(str(self.sk), None)
        hy = H.get(self.sk)
        hy.clock = self.clock
        hy.record_run("send-chat-message", False, failed_step=2, why="target not found")
        hy.record_run("send-chat-message", False, failed_step=2, why="target not found")
        hy.review()
        p = hy.queue.pending()[0]
        self.assertEqual(p["kind"], "repair")
        self.assertIn("you show me just that step", p["summary"])
        ok, msg = hy.approve(p["id"])
        self.assertTrue(ok)
        self.assertIn('watch_me with goal "repair send-chat-message step 2"', msg)
        fix = T.save_demo("repair", [{"t": 0.1, "kind": "key_down", "key": "Tab", "element": {"name": "Search",
                                                                                              "role": "Edit"}},
                                     {"t": 0.2, "kind": "key_up", "key": "Tab", "element": {"name": "Search",
                                                                                            "role": "Edit"}}],
                          self.data / "demos")
        self.assertIsNone(hy.take_repair_demo(fix, "water the plants"))     # another recording isn't taken
        line = hy.take_repair_demo(fix, "repair send-chat-message step 2")
        self.assertIn("Fixed step 2", line)
        self.assertEqual(R.load_plan("send-chat-message", self.sk)["steps"][1]["say"], "press Tab")
        self.assertEqual(hy.stats("send-chat-message")["fails_in_row"], 0)
        H._inst.pop(str(self.sk), None)


def _chat_events():
    s = {"name": "Search", "role": "Edit", "automation_id": "search"}
    c = {"name": "Type a message", "role": "Edit", "automation_id": "compose"}
    ev, t = [], [0.0]

    def add(**e):
        t[0] += 0.2
        e["t"] = round(t[0], 3)
        ev.append(e)
    for el, text in ((s, "Nadia K"), (c, "hi there")):
        add(kind="mouse_down", x=1, y=1, button="left", element=el)
        add(kind="mouse_up", x=1, y=1, button="left", element=el)
        for ch in text:
            k = "space" if ch == " " else ch
            add(kind="key_down", key=k, element=el)
            add(kind="key_up", key=k, element=el)
        if el is s:
            add(kind="mouse_down", x=5, y=5, button="left", element={"name": "Nadia K", "role": "ListItem"})
            add(kind="mouse_up", x=5, y=5, button="left", element={"name": "Nadia K", "role": "ListItem"})
    add(kind="key_down", key="Enter", element=c)
    add(kind="key_up", key="Enter", element=c)
    return ev


class TestVoiceAndCards(Base):
    def test_voice_walkthrough_one_at_a_time(self):
        self.put("old-report", "Build the old weekly report", used_days_ago=70)
        self.put("older-memo", "Write the quarterly memo", used_days_ago=80)
        self.hy.review()
        tool = H.tool_fn(self.hy)
        first = tool({"op": "next"}, {})
        self.assertIn("2 skill suggestions waiting", first)
        self.assertIn("skill_review", first)
        res = tool({"op": "reject"}, {})                                  # no id: the next one
        self.assertIn("1 more waiting", res)
        res = tool({"op": "approve"}, {})
        self.assertIn("last one", res)
        self.assertEqual(tool({"op": "next"}, {}), "No skill suggestions are waiting.")
        self.assertIsNone(H.context_line(self.hy, "walk me through them"))

    def test_context_line_only_when_relevant(self):
        self.put("old-report", "Build the old weekly report", used_days_ago=70)
        self.hy.review()
        self.assertIn("skill_review", H.context_line(self.hy, "any suggestions for me?"))
        self.assertIsNone(H.context_line(self.hy, "what's the weather"))

    def test_memory_page_shows_and_routes_skill_cards(self):
        try:
            from merope.ui.memory_backend import MemoryBackend
        except Exception as e:  # noqa: BLE001 - no Qt here
            self.skipTest(f"no Qt: {e}")
        self.put("old-report", "Build the old weekly report", used_days_ago=70)
        self.hy.review()

        class App:
            pass
        app = App()
        app.skill_hygiene = self.hy
        app.ui = lambda fn: fn()
        mb = MemoryBackend.__new__(MemoryBackend)
        mb.app, mb.queue, mb.skills = app, None, self.hy
        mb._proposals = []
        self.assertTrue(mb._skill_card("s1"))
        self.assertFalse(mb._skill_card("p1"))
        self.assertEqual(json.loads(json.dumps(self.hy.queue.pending()))[0]["source"], "skills")


if __name__ == "__main__":
    unittest.main()
