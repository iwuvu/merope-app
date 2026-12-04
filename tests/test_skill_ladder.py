"""The skill ladder (merope/tiers/ladder.py): task skills graduate 4 -> 3 after 2 named vision runs (asking once),
-> 2 when an MCP hook serves the app, -> 1 when a fast route passes a dry run; 2 failures in a row on the top route
demote one tier; without an app the graduation waits as pending.

    .venv\\Scripts\\python -m unittest tests.test_skill_ladder -v
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.tiers import ladder as L  # noqa: E402


class Ladder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "skill_tiers.json"
        self.asked = []

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, answer="Yes", ask=True, mcp=None, fast=None):
        def asker(q, opts):
            self.asked.append((q, opts))
            return answer
        return L.Ladder(self.path, ask=asker if ask else None, mcp_check=lambda a: mcp,
                        fast_candidates=lambda *a: fast or [])

    def test_vision_to_accessibility_after_two_named_runs(self):
        lad = self.make()
        trace = {"elements": ["Button:Send", "Edit:Search"]}
        r1 = lad.note_run("send-hello-to-sara", 4, True, trace)
        self.assertEqual(r1["events"], [])
        self.assertEqual(lad.get("send-hello-to-sara")["tier"], 4)
        r2 = lad.note_run("send-hello-to-sara", 4, True, trace)
        self.assertEqual([e["event"] for e in r2["events"]], ["graduated"])
        s = lad.get("send-hello-to-sara")
        self.assertEqual(s["tier"], 3)
        self.assertEqual(s["routes"]["3"]["elements"], ["Button:Send", "Edit:Search"])
        self.assertIn(s["routes"]["3"]["api"], ("uia", "ax", "atspi"))
        # the approval question was asked exactly once, in the agreed words
        self.assertEqual(len(self.asked), 1)
        q, opts = self.asked[0]
        self.assertEqual(q, "I can do 'send-hello-to-sara' a faster way now (accessibility controls). "
                            "Use it from now on?")
        self.assertEqual(opts, ["Yes", "Not now"])
        lad.note_run("send-hello-to-sara", 3, True, {})
        self.assertEqual(len(self.asked), 1)

    def test_runs_without_element_names_do_not_graduate(self):
        lad = self.make()
        for _ in range(3):
            lad.note_run("x", 4, True, {})
        self.assertEqual(lad.get("x")["tier"], 4)
        self.assertEqual(self.asked, [])

    def test_declined_is_not_asked_again(self):
        lad = self.make(answer="Not now")
        t = {"elements": ["Button:Go"]}
        lad.note_run("s", 4, True, t)
        ev = lad.note_run("s", 4, True, t)["events"]
        self.assertEqual(ev[0]["event"], "declined")
        lad.note_run("s", 4, True, t)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(lad.get("s")["tier"], 4)

    def test_pending_without_an_app(self):
        lad = self.make(ask=False)
        t = {"elements": ["Button:Go"]}
        lad.note_run("s", 4, True, t)
        ev = lad.note_run("s", 4, True, t)["events"]
        self.assertEqual(ev[0]["event"], "pending")
        s = lad.get("s")
        self.assertEqual(s["tier"], 4)
        self.assertEqual([p["tier"] for p in s["pending"]], [3])
        lad.note_run("s", 4, True, t)
        self.assertEqual(len(lad.get("s")["pending"]), 1)      # not pended twice
        self.assertTrue(lad.resolve_pending("s", 3, True))
        self.assertEqual(lad.get("s")["tier"], 3)
        self.assertEqual(lad.summary()[0]["tier_name"], "accessibility controls")

    def test_demotion_after_two_failures_on_the_top_route(self):
        lad = self.make()
        lad.note_run("whatsapp.send_text", 3, True, {})
        lad.note_run("whatsapp.send_text", 3, False, {"why": "search box not found"})
        self.assertEqual(lad.get("whatsapp.send_text")["tier"], 3)
        ev = lad.note_run("whatsapp.send_text", 3, False, {"why": "search box not found"})["events"]
        self.assertEqual(ev[0]["event"], "demoted")
        s = lad.get("whatsapp.send_text")
        self.assertEqual(s["tier"], 4)
        self.assertIn("2 failures in a row", s["log"][-1]["line"])
        self.assertIn("search box not found", s["routes"]["3"]["demoted"]["why"])
        self.assertEqual(s["fails_in_row"], 0)

    def test_success_resets_the_failure_count(self):
        lad = self.make()
        lad.note_run("a.b", 3, False, {})
        lad.note_run("a.b", 3, True, {})
        lad.note_run("a.b", 3, False, {})
        self.assertEqual(lad.get("a.b")["tier"], 3)
        self.assertAlmostEqual(lad.get("a.b")["success_rate"], 1 / 3, places=2)

    def test_mcp_hook_graduates_to_tier_2(self):
        lad = self.make(mcp="openwa")
        ev = lad.note_run("whatsapp.send_text", 3, True, {}, app_name="whatsapp")["events"]
        self.assertEqual(ev[0]["event"], "graduated")
        self.assertEqual(lad.get("whatsapp.send_text")["tier"], 2)
        self.assertIn("(app connector (MCP))", self.asked[0][0])

    def test_fast_route_needs_a_dry_run(self):
        bad = [{"route": {"tier": 1, "kind": "cli", "argv": ["no-such-tool-xyz"]}, "why": "cli"}]
        lad = self.make(fast=bad)
        self.assertEqual(lad.note_run("t.a", 3, True, {})["events"], [])
        good = [{"route": {"tier": 1, "kind": "url_scheme", "url": "whatsapp://send?text={{text}}"}, "why": "link"}]
        lad2 = L.Ladder(Path(self.tmp.name) / "b.json", ask=lambda q, o: "Yes", mcp_check=lambda a: None,
                        fast_candidates=lambda *a: good)
        ev = lad2.note_run("t.a", 3, True, {})["events"]
        self.assertEqual((ev[0]["event"], ev[0]["tier"]), ("graduated", 1))
        self.assertIn("whatsapp://send", lad2.prompt_line())

    def test_mcp_stub_and_hook(self):
        self.assertIsNone(L.mcp_available("nothing-here"))
        hook = lambda a: "bridge" if a == "whatsapp" else None  # noqa: E731
        L.register_mcp_hook(hook)
        try:
            self.assertEqual(L.mcp_available("whatsapp"), "bridge")
        finally:
            L._MCP_HOOKS.remove(hook)

    def test_note_task_tells_progress_and_never_raises(self):
        got = []
        app = SimpleNamespace(ladder=self.make(), progress=SimpleNamespace(
            task_ended=lambda *a, **k: got.append((a, k))))
        out = L.note_task(app, "files.find", 3, True, "Finished", {}, app_name="files")
        self.assertTrue(out["new"])
        self.assertEqual(got[0][0][:3], ("files.find", True, "Finished"))
        self.assertTrue(got[0][1]["new"])
        self.assertFalse(L.note_task(app, "files.find", 3, True, "Finished")["new"])
        app.progress = SimpleNamespace()     # a broken listener: logged, never raised
        L.note_task(app, "files.find", 3, True, "Finished")

    def test_ax_api_per_os(self):
        self.assertEqual(L.ax_api("win32"), "uia")
        self.assertEqual(L.ax_api("darwin"), "ax")


if __name__ == "__main__":
    unittest.main()
