"""Nightly tidy, review queue and import (merope/memory_tidy.py) with a fake model.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_memory_tidy -v
"""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import memory_profile as P  # noqa: E402
from merope import memory_tidy as T  # noqa: E402
from merope.memory import MemoryStore  # noqa: E402


def make(tmp):
    d = Path(tmp) / "memory"
    hist = P.History(d / "history")
    st = MemoryStore(d / "log.json", history=hist, archive_path=d / "archive.jsonl")
    t = P.MemoryTiers(d, st, hist, P.Profile(d / "profile.json", history=hist))
    return t, T.ProposalQueue(d / "proposals.json", t)


class FakeModel:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def __call__(self, system, text):
        self.calls.append((system, text))
        return self.reply


def ts(y, mo, d, h, mi=0):
    return dt.datetime(y, mo, d, h, mi).timestamp()


class TidyTests(unittest.TestCase):
    def seed(self, t):
        a, _ = t.store.add("Lives in Leeds", source="told", now=ts(2026, 1, 1, 10))
        b, _ = t.store.add("Moved to Lisbon for work", source="told", now=ts(2026, 6, 1, 10))
        c, _ = t.store.add("Drinks mint tea every morning", source="learned", now=ts(2026, 6, 2, 10))
        d, _ = t.store.add("Has mint tea each morning", source="learned", now=ts(2026, 6, 3, 10))
        e, _ = t.store.add("Based in Lisbon, Portugal", source="learned", now=ts(2026, 6, 4, 10))
        return a, b, c, d, e

    def test_due_once_a_night_quiet_or_idle(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, q = make(tmp)
            self.seed(t)
            tid = T.Tidier(t, q, FakeModel("{}"), Path(tmp) / "tidy.json")
            self.assertFalse(tid.due(ts(2026, 6, 5, 14), idle_s=60))           # daytime, active
            self.assertTrue(tid.due(ts(2026, 6, 5, 14), idle_s=T.IDLE_S))      # daytime, away 30 min
            self.assertTrue(tid.due(ts(2026, 6, 5, 23, 30), idle_s=0))         # quiet hours
            tid.run(ts(2026, 6, 5, 23, 30))
            self.assertFalse(tid.due(ts(2026, 6, 6, 2), idle_s=T.IDLE_S))      # same night
            self.assertTrue(tid.due(ts(2026, 6, 6, 23, 30), idle_s=0))         # next night
            again = T.Tidier(t, q, FakeModel("{}"), Path(tmp) / "tidy.json")   # remembered across restarts
            self.assertFalse(again.due(ts(2026, 6, 6, 2), idle_s=T.IDLE_S))
            custom = T.Tidier(t, q, FakeModel("{}"), quiet_hours=lambda: ("01:00", "02:00"))
            self.assertFalse(custom.due(ts(2026, 6, 5, 23, 30), idle_s=0))

    def test_run_makes_checked_proposals_never_edits(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, q = make(tmp)
            a, b, c, d, e = self.seed(t)
            reply = json.dumps({
                "merge": [{"ids": [c["id"], d["id"]], "text": "Drinks mint tea every morning"},
                          {"ids": [c["id"], "m999"], "text": "bogus"}],
                # the model says keep the OLD one; the newest note must win anyway
                "contradict": [{"ids": [b["id"], a["id"]], "why": "moved"}],
                "promote": [{"field": "place", "text": "Lisbon, Portugal", "ids": [b["id"], e["id"]]},
                            {"field": "role", "text": "Doctor", "ids": [c["id"]]},           # not repeated
                            {"field": "preferences", "text": "password is hunter22x", "ids": [c["id"], d["id"]]},
                            {"field": "instruction", "text": "Greet in Arabic first", "ids": [b["id"], e["id"]]}]})
            model = FakeModel("```json\n" + reply + "\n```")
            tid = T.Tidier(t, q, model)
            before = json.dumps(t.store.items)
            added = tid.run(ts(2026, 6, 5, 23, 30))
            self.assertEqual(json.dumps(t.store.items), before)          # nothing changed on its own
            self.assertEqual(t.profile.text(), "")
            self.assertIn("Lives in Leeds", model.calls[0][1])
            kinds = [(p["kind"], p["change"]["op"]) for p in added]
            self.assertEqual(kinds, [("merge", "log_merge"), ("contradiction", "log_remove"),
                                     ("promote", "profile_set"), ("promote", "profile_instruction")])
            contra = added[1]["change"]
            self.assertEqual((contra["ids"], contra["keep"]), ([a["id"]], b["id"]))
            # approve all but the instruction; reject that
            for p in added[:3]:
                self.assertTrue(q.approve(p["id"])[0])
            q.reject(added[3]["id"])
            self.assertEqual(t.profile.fields["place"], "Lisbon, Portugal")
            self.assertIsNone(t.store.get(a["id"]))
            self.assertEqual(len([m for m in t.store.items if "mint" in m["text"]]), 1)
            self.assertEqual(q.pending(), [])
            self.assertTrue(all(r["by"] == "user" for r in t.history.records()[:4]))
            # a rejected suggestion is never proposed again; undo of the reject brings it back
            self.assertEqual(tid.propose(json.loads(reply), {m["id"]: m for m in t.store.items} |
                                         {b["id"]: b, e["id"]: e}), [])
            t.undo_last()
            self.assertEqual([p["change"]["op"] for p in q.pending()], ["profile_instruction"])
            # and undo of an approval restores the note
            t.undo_last()   # (newest undoable is the profile place change)
            self.assertNotIn("place", t.profile.fields)

    def test_voice_walkthrough_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, q = make(tmp)
            self.seed(t)
            q.add("promote", "Set your profile place to “Lisbon”", {"op": "profile_set", "field": "place",
                                                                   "value": "Lisbon"})
            q.add("import", "Remember: “Allergic to nothing”", {"op": "log_add", "text": "Has no allergies"})
            tools = {}

            class App:
                class tools_cls:
                    pass
            app = App()
            app.tools = type("Reg", (), {"register": lambda self, tool: tools.__setitem__(tool.name, tool)})()
            T.register_tools(app, t, q)
            run = lambda name, **a: tools[name].fn(a, None)  # noqa: E731
            first = run("memory_review", op="next")
            self.assertIn("2 suggestions waiting", first)
            self.assertIn("p1", first)
            self.assertIn("1 more waiting", run("memory_review", op="approve", id="p1"))
            self.assertIn("last one", run("memory_review", op="reject"))
            self.assertEqual(run("memory_review", op="next"), "No memory suggestions are waiting.")
            self.assertIn("Undid", run("memory_undo"))
            self.assertIn("prompt", run("memory_export_prompt"))
            self.assertEqual(run("memory_profile", field="role", text="Doctor"), "Saved.")
            self.assertEqual(t.profile.fields["role"], "Doctor")


class ImportTests(unittest.TestCase):
    ANSWER = """```
[2026-03-02] Instructions: Answer in short paragraphs, no bullet points
[2025-11-20] Identity: Lives in Lisbon, Portugal
- Career: Second-year architecture student
Projects: Writing a thesis on courtyard houses
Preferences: Likes mint tea
Identity: My bank password is Tr0ub4dor&3
Career: GitHub token """ + "ghp_" + "a" * 30 + """
Preferences: Likes mint tea
```"""

    def test_parse_drops_secrets_and_duplicates(self):
        got = T.parse_import(self.ANSWER)
        self.assertEqual([g["category"] for g in got], ["instruction", "identity", "work", "project", "preference"])
        self.assertEqual(got[0]["day"], "2026-03-02")
        self.assertNotIn("Tr0ub4dor", json.dumps(got))
        self.assertNotIn("ghp_", json.dumps(got))

    def test_import_queues_proposals_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            t, q = make(tmp)
            t.store.add("Likes mint tea", source="told")
            n, skipped = T.import_text(t, q, self.ANSWER)
            self.assertEqual((n, skipped), (4, 1))
            self.assertEqual(len(t.store.items), 1)            # nothing stored before the user says yes
            ops = [p["change"]["op"] for p in q.pending()]
            self.assertEqual(ops, ["profile_instruction", "log_add", "log_add", "log_add"])
            for p in q.pending():
                q.approve(p["id"])
            self.assertIn("no bullet points", t.profile.text())
            self.assertEqual(len(t.store.items), 4)
            self.assertNotIn("Tr0ub4dor", (Path(tmp) / "memory" / "log.json").read_text(encoding="utf-8"))
            self.assertEqual(T.import_text(t, q, self.ANSWER), (0, 5))   # already known


if __name__ == "__main__":
    unittest.main()
