"""Chain-of-Command router + automatic skill promotion (CLAUDE.md §0.3, §0.4)."""
import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope.rpc.protocol import MutexPreempted  # noqa: E402
from merope.tiers import skill as sk  # noqa: E402
from merope.tiers.promotion import PromotionTracker  # noqa: E402
from merope.tiers.router import Router  # noqa: E402
from tests.test_tiers_gate import BOX, SEND, FakeMotor  # noqa: E402

WA = sk.BUILTIN_DIR / "whatsapp.send_message.skill.yaml"


class FakeMcp:
    def __init__(self, servers=(), fail=False):
        self.servers, self.fail, self.calls = set(servers), fail, []

    def has(self, name):
        return name in self.servers

    def call_tool(self, name, tool, args):
        self.calls.append((name, tool, args))
        if self.fail:
            return {"isError": True, "content": "boom"}
        return {"content": [{"type": "text", "text": "sent"}]}

    def list_tools(self, name):
        return [{"name": "list_chats", "description": "List chats"},
                {"name": "send_message", "description": "Send a WhatsApp message",
                 "inputSchema": {"properties": {"recipient": {}, "message": {}}}}]


class Events(list):
    def __call__(self, m, p):
        self.append((m, p))


def wa_skill():
    return sk.load(WA)


def wa_motor(buffer_after_fill=True):
    m = FakeMotor({"Search": {"role": "Edit", "rect": BOX["rect"]}, "Type a message": BOX, "Send": SEND},
                  buffer="hi" if buffer_after_fill else "")
    return m


class SkillTests(unittest.TestCase):
    def test_builtin_validates_and_renders(self):
        s = wa_skill()
        self.assertEqual(s.id, "whatsapp.send_message")
        p = sk.check_params(s, {"contact": "Mum", "text": "hi"})
        r = sk.render(s.routes[0]["args"], p)
        self.assertEqual(r, {"recipient": "Mum", "message": "hi"})
        with self.assertRaises(sk.SkillError):
            sk.check_params(s, {"text": "hi"})

    def test_external_skill_requires_halo_gate_in_schema(self):
        d = copy.deepcopy(wa_skill().data)
        d["safety"]["confirm"] = "none"
        self.assertTrue(sk.validate(d))

    def test_migrate_v0(self):
        d = {"id": "x.y", "version": 1, "name": "Old one", "summary": "s", "platforms": ["any"],
             "safety": {"mutating": False, "external": False, "destructive": False},
             "steps": [{"do": {"motor.key": {"combo": "Enter"}}}]}
        m = sk.migrate(d)
        self.assertEqual(m["routes"][0]["tier"], 3)
        self.assertEqual(sk.validate(m), [])


class RouterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_tier2_wins_when_mcp_installed(self):
        ev, mcp, motor = Events(), FakeMcp({"whatsapp"}), wa_motor()
        r = Router(motor, emit=ev, mcp=mcp, confirm=lambda t, d: True, data_dir=self.dd).run(
            wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.tier, 2)
        self.assertEqual(mcp.calls[0][2], {"recipient": "Mum", "message": "hi"})
        self.assertFalse(any(c[0].startswith("ax.") for c in motor.calls))   # never touched the GUI

    def test_falls_to_tier3_without_mcp_and_runs_gate(self):
        ev, motor = Events(), wa_motor()
        r = Router(motor, emit=ev, confirm=lambda t, d: True, data_dir=self.dd).run(
            wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertTrue(r.ok, r.error)
        self.assertEqual(r.tier, 3)
        self.assertTrue(r.steps[-1].verified)
        self.assertEqual(r.escalations[0]["tier"], 2)
        steps = [p for m, p in ev if m == "tier.step"]
        self.assertEqual(steps[-1]["step"], steps[-1]["of"])
        methods = [c[0] for c in motor.calls]
        self.assertEqual(methods[0], "mutex.acquire")
        self.assertEqual(methods[-1], "mutex.release")

    def test_mcp_failure_escalates(self):
        ev = Events()
        r = Router(wa_motor(), emit=ev, mcp=FakeMcp({"whatsapp"}, fail=True), confirm=lambda t, d: True,
                   data_dir=self.dd).run(wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertTrue(r.ok)
        self.assertEqual(r.tier, 3)
        esc = [p for m, p in ev if m == "tier.escalated"]
        self.assertEqual((esc[0]["from"], esc[0]["to"]), (2, 3))

    def test_gate_mismatch_escalates_to_vision(self):
        vis = []
        motor = wa_motor(buffer_after_fill=False)        # buffer empty -> Send gate must refuse
        r = Router(motor, vision=lambda g, **k: vis.append(g) or {"ok": True}, confirm=lambda t, d: True,
                   data_dir=self.dd).run(wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertTrue(r.ok)
        self.assertEqual(r.tier, 4)
        self.assertIn("logical state failed", r.escalations[-1]["error"])
        self.assertIn("Mum", vis[0])

    def test_unconfirmed_external_action_is_refused(self):
        motor = wa_motor()
        r = Router(motor, data_dir=self.dd).run(wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertFalse(r.ok)
        self.assertEqual(r.error, "not confirmed")
        self.assertEqual(motor.calls, [])

    def test_duplicate_refused_by_idempotency(self):
        rt = Router(wa_motor(), confirm=lambda t, d: True, data_dir=self.dd)
        self.assertTrue(rt.run(wa_skill(), {"contact": "Mum", "text": "hi"}).ok)
        r2 = rt.run(wa_skill(), {"contact": "Mum", "text": "hi"})
        self.assertFalse(r2.ok)
        self.assertIn("duplicate", r2.error)

    def test_dry_run_never_injects_or_acquires_mutex(self):
        motor = wa_motor()
        r = Router(motor, data_dir=self.dd).run(wa_skill(), {"contact": "Mum", "text": "hi"}, dry_run=True)
        self.assertTrue(r.ok, r.error)
        self.assertNotIn("mutex.acquire", [c[0] for c in motor.calls])
        for m, p in motor.calls:
            if m.startswith("motor.") or m in ("ax.invoke", "ax.set_value"):
                self.assertTrue(p.get("dry_run"), m)

    def test_user_takeover_pauses(self):
        motor = wa_motor()
        orig = motor.call

        def call(m, p=None, **k):
            if m == "ax.set_value":
                raise MutexPreempted("you moved the mouse")
            return orig(m, p, **k)
        motor.call = call
        r = Router(motor, confirm=lambda t, d: True, data_dir=self.dd).run(wa_skill(), {"contact": "M", "text": "x"})
        self.assertFalse(r.ok)
        self.assertTrue(r.paused)

    def test_branch_stacking(self):
        d = copy.deepcopy(wa_skill().data)
        d["params"]["urgent"] = {"type": "boolean", "default": False}
        d["routes"][1]["steps"].insert(3, {"branch": {"if": {"param_equals": {"urgent": True}},
                                                      "then": [{"do": {"motor.type": {"text": "URGENT: "}}}]}})
        self.assertEqual(sk.validate(d), [])
        s = sk.Skill(d)
        for urgent, expect in ((True, 1), (False, 0)):
            motor = wa_motor()
            Router(motor, confirm=lambda t, dd: True, data_dir=self.dd).run(
                s, {"contact": "M", "text": f"x{urgent}", "urgent": urgent})
            typed = [p["text"] for m, p in motor.calls if m == "motor.type"]
            self.assertEqual(typed.count("URGENT: "), expect)


class PromotionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dd = Path(self.tmp.name)
        self.store = sk.SkillStore(self.dd / "skills", builtin_dir=sk.BUILTIN_DIR)

    def tearDown(self):
        self.tmp.cleanup()

    def _discover(self, target):
        return {"mcp": [{"name": "whatsapp", "id": "io.github/whatsapp-mcp"}],
                "unofficial": [{"app": "WhatsApp", "os_native": [
                    {"kind": "url_scheme", "example": "whatsapp://send?phone=123&text=hello"}]}]}

    def test_second_gui_run_promotes_to_tier2(self):
        mcp = FakeMcp()
        tracker = PromotionTracker(self.dd, self.store, discover=self._discover, list_tools=mcp.list_tools,
                                   approve=lambda s, c: True)
        rt = Router(wa_motor(), confirm=lambda t, d: True, promotion=tracker, data_dir=self.dd)
        s = self.store.get("whatsapp.send_message")
        self.assertTrue(rt.run(s, {"contact": "A", "text": "one"}).ok)
        self.assertEqual(tracker.runs(s.id), 1)
        self.assertEqual(self.store.get(s.id).version, 1)               # nothing promoted after one run
        self.assertTrue(rt.run(self.store.get(s.id), {"contact": "B", "text": "two"}).ok)
        promoted = self.store.get(s.id)
        self.assertEqual(promoted.version, 2)
        self.assertEqual(promoted.data["provenance"]["source"], "promoted")
        first = promoted.routes[0]
        self.assertEqual(first["tier"], 1)                                # url scheme beats MCP (lower tier)
        self.assertIn("{{contact}}", first["url"])
        kinds = {(c["route"]["kind"], c["route"]["tier"]) for c in promoted.data["promotion"]["candidates"]}
        self.assertIn(("mcp", 2), kinds)
        mcp_c = next(c for c in promoted.data["promotion"]["candidates"] if c["route"]["kind"] == "mcp")
        self.assertEqual(mcp_c["route"]["tool"], "send_message")
        self.assertEqual(mcp_c["route"]["args"], {"recipient": "{{contact}}", "message": "{{text}}"})
        self.assertEqual(sk.validate(promoted.data), [])

    def test_without_approval_candidates_wait(self):
        tracker = PromotionTracker(self.dd, self.store, discover=self._discover, list_tools=FakeMcp().list_tools,
                                   approve=lambda s, c: False)
        s = self.store.get("whatsapp.send_message")
        tracker.record(s, 3)
        res = tracker.record(self.store.get(s.id), 4)
        self.assertTrue(res.triggered)
        self.assertIsNone(res.applied)
        saved = self.store.get(s.id)
        self.assertEqual(saved.version, 1)
        self.assertTrue(saved.data["promotion"]["candidates"])

    def test_traffic_learning_candidate(self):
        class Op:
            def to_dict(self):
                return {"id": "send", "site": "whatsapp", "method": "POST", "url_template": "/api/send",
                        "params": {"contact": {}, "text": {}}}
        tracker = PromotionTracker(self.dd, self.store, learn=lambda *a: [Op()], approve=lambda s, c: True)
        s = self.store.get("whatsapp.send_message")
        tracker.record(s, 3, {"har": "a.har", "inputs": {"contact": "A", "text": "1"}})
        res = tracker.record(self.store.get(s.id), 3, {"har": "b.har", "inputs": {"contact": "B", "text": "2"}})
        self.assertEqual(res.applied["route"], {"tier": 1, "kind": "http", "synth_op": "whatsapp/send"})


if __name__ == "__main__":
    unittest.main()
