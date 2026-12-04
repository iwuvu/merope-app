"""munim-computer-use + OpenAdapt adapters: dry-run init, policy -> Halo gate, motor fallback, Esc yield.
No real input is sent: munim is faked at the MCP boundary and OpenAdapt is replaced by a sleeping child."""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope.adapters import munim, openadapt  # noqa: E402
from merope.rpc.protocol import GateMismatch, Killed, PermissionMissing  # noqa: E402
from merope.tiers import skill as sk  # noqa: E402
from merope.tiers.router import Router  # noqa: E402
from tests.test_tiers_router import Events, wa_motor, wa_skill  # noqa: E402

OUTLINE = ('WhatsApp window\n- e3 Edit "Search"\n- e7 Edit "Type a message" value "hi"\n'
           '- e8 Button "Voice message"\n- e9 Button "Send"')


class FakeMunim:
    def __init__(self, outline=OUTLINE, on_call=None, error=None):
        self.outline, self.on_call, self.error, self.calls = outline, on_call, error, []

    def has(self, name):
        return name == munim.SERVER

    def call_tool(self, name, tool, args):
        self.calls.append((tool, args))
        if self.on_call:
            self.on_call(tool)
        if tool == "run_steps" and self.error:
            return {"isError": True, "content": [{"type": "text", "text": self.error}]}
        return {"content": [{"type": "text", "text": self.outline}]}


def driver(tmp, mcp, policy=None, confirm=lambda t, a: True):
    pol = munim.Policy(Path(tmp) / "policy.json")
    if policy is not None:
        pol.path.write_text(policy if isinstance(policy, str) else json.dumps(policy), encoding="utf-8")
    return munim.MunimDriver(mcp, confirm=confirm, emit=Events(), data_dir=tmp, policy=pol)


def t3_steps(params):
    route = next(r for r in wa_skill().routes if r["kind"] == "ax")
    return route, [sk.render(s, params) for s in route["steps"]]


P = {"contact": "Mum", "text": "on my way"}


class MunimTests(unittest.TestCase):
    def test_entry_launches_pinned_local_stdio(self):
        from merope.discovery.autoload import launch_spec
        spec = launch_spec(munim.ENTRY)
        self.assertEqual(spec["command"], "npx")
        self.assertEqual(spec["args"], ["-y", f"munim-computer-use@{munim.VERSION}"])

    def test_compile_splits_at_gate(self):
        route, steps = t3_steps(P)
        plan = munim.compile_route(route, steps, "WhatsApp")
        self.assertFalse(plan.physical)
        self.assertEqual([len(s) for s in plan.segments], [4, 1])
        self.assertIn(1, plan.gates)
        self.assertEqual(plan.segments[0][2], {"tool": "press_key", "args": {"key": "return"}})

    def test_dry_run_initialises_without_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            mcp = FakeMunim()
            route, steps = t3_steps(P)
            out = driver(tmp, mcp).run(route, steps, app="WhatsApp", dry_run=True)
            self.assertEqual(mcp.calls, [])
            self.assertEqual([o["tool"] for o in out], ["run_steps", "run_steps"])

    def test_live_run_gates_then_sends(self):
        with tempfile.TemporaryDirectory() as tmp:
            mcp = FakeMunim()
            route, steps = t3_steps(P)
            res = driver(tmp, mcp).run(route, steps, app="WhatsApp", dry_run=False)
            self.assertTrue(all(r["ok"] for r in res))
            runs = [a for t, a in mcp.calls if t == "run_steps"]
            self.assertEqual(runs[-1]["steps"], [{"tool": "click", "args": {"element_id": "e9"}}])

    def test_gate_rejects_microphone(self):
        with tempfile.TemporaryDirectory() as tmp:
            mcp = FakeMunim(outline='- e7 Edit "Type a message" value "hi"\n- e9 Button "Send voice message"')
            route, steps = t3_steps(P)
            with self.assertRaises(GateMismatch):
                driver(tmp, mcp).run(route, steps, app="WhatsApp", dry_run=False)
            self.assertNotIn({"tool": "click", "args": {"element_id": "e9"}},
                             [s for t, a in mcp.calls if t == "run_steps" for s in a["steps"]])

    def test_policy_block_ask_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            route, steps = t3_steps(P)
            with self.assertRaises(PermissionMissing):
                driver(tmp, FakeMunim(), {"apps": {"WhatsApp": "block"}}).run(route, steps, app="WhatsApp",
                                                                               dry_run=False)
            with self.assertRaises(PermissionMissing):        # invalid file blocks everything, like munim
                driver(tmp, FakeMunim(), "{not json").run(route, steps, app="WhatsApp", dry_run=False)
            asked = []
            d = driver(tmp, FakeMunim(), {"apps": {"whatsapp": "ask"}},
                       confirm=lambda t, a: asked.append(t) or True)
            d.run(route, steps, app="WhatsApp", dry_run=False)
            self.assertEqual(len(asked), 1)
            eff = json.loads(d.effective.path.read_text(encoding="utf-8"))
            self.assertEqual(eff["apps"]["whatsapp"], "ask")          # grant ends with the task
            self.assertEqual(eff["foreground"], "block")

    def test_esc_yields_between_run_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            abort = threading.Event()
            mcp = FakeMunim(on_call=lambda tool: abort.set() if tool == "run_steps" else None)
            d = driver(tmp, mcp)
            d.abort = abort
            route, steps = t3_steps(P)
            with self.assertRaises(Killed):
                d.run(route, steps, app="WhatsApp", dry_run=False)
            self.assertEqual(sum(1 for t, _ in mcp.calls if t == "run_steps"), 1)

    def test_router_prefers_munim_then_falls_back_to_motor(self):
        with tempfile.TemporaryDirectory() as tmp:
            ev = Events()
            mcp = FakeMunim()
            d = driver(tmp, mcp)
            d.emit = ev                      # the orchestrator gives both the same broadcast
            r = Router(wa_motor(), emit=ev, confirm=lambda t, d: True, data_dir=tmp, platform="windows",
                       ax_driver=d)
            res = r.run(wa_skill(), P, max_tier=3)
            self.assertTrue(res.ok, res.error)
            self.assertTrue(any(t == "run_steps" for t, _ in mcp.calls))
            self.assertTrue(any("[Tier 3 · AXTree]" in p.get("label", "") for m, p in ev if m == "tier.step"))
            # munim says it needs the screen before anything ran -> Rust motor takes the same route
        with tempfile.TemporaryDirectory() as tmp2:      # fresh idempotency ledger (same send otherwise refused)
            motor = wa_motor()
            r2 = Router(motor, emit=Events(), confirm=lambda t, d: True, data_dir=tmp2, platform="windows",
                        ax_driver=driver(tmp2, FakeMunim(error="foreground_required: window not in front")))
            res2 = r2.run(wa_skill(), P, max_tier=3)
            self.assertTrue(res2.ok, res2.error)
            self.assertTrue(any(m == "ax.invoke" for m, _ in motor.calls))


class OpenAdaptTests(unittest.TestCase):
    ROWS = [
        {"i": 0, "kind": "click", "x": 40, "y": 30, "t": 0.5,
         "structural": {"role": "Edit", "name": "Search", "window_name": "WhatsApp"}},
        {"i": 1, "kind": "type", "text": "Mum", "param": "contact", "t": 1.0,
         "structural": {"role": "Edit", "name": "Search"}},
        {"i": 2, "kind": "key", "key": "enter", "t": 1.6},
        {"i": 3, "kind": "hotkey", "modifiers": ["ctrl"], "key": "f", "t": 2.0},
    ]

    def test_commands(self):
        cmd = openadapt.record_cmd("out", params={"contact": "Mum"}, secrets=["password"])
        self.assertEqual(cmd[:4], ["uvx", "--python", "3.12", openadapt.SPEC])
        self.assertIn("--yes", cmd)
        self.assertEqual(cmd[cmd.index("--secret") + 1], "password")
        if sys.platform == "win32":
            self.assertIsNone(openadapt.serve_cmd("c"))
            self.assertIsNone(openadapt.mcp_entry("c"))
        else:
            self.assertEqual(openadapt.serve_cmd("c")[-3:], ["serve", "--from-compiled", "c"])

    def test_dry_run_initialises(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = openadapt.Recorder(Path(tmp) / "r")
            res = rec.start(dry_run=True)
            self.assertTrue(res.ok and res.dry_run)
            self.assertIsNone(rec.proc)
            self.assertTrue(rec.stop().ok)

    def test_esc_kills_recording_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = openadapt.Recorder(Path(tmp) / "r")
            rec.argv = [sys.executable, "-c", "import time; time.sleep(60)"]
            rec.start()
            t0 = time.monotonic()
            rec.kill()
            rec.proc.wait(timeout=5)
            self.assertLess(time.monotonic() - t0, 2.0)
            self.assertTrue(rec.killed.is_set())

    def test_ingest_to_rea_skill(self):
        evs = openadapt.to_events(self.ROWS)
        kinds = [e.kind for e in evs]
        self.assertEqual(kinds.count("mouse_down"), 1)
        self.assertIn("text", kinds)
        self.assertEqual(evs[0].element["name"], "Search")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "events.jsonl").write_text("\n".join(json.dumps(r) for r in self.ROWS) + "\n", encoding="utf-8")
            (d / "meta.json").write_text(json.dumps({"params": {"contact": "Mum"}, "task_description": "find"}),
                                         encoding="utf-8")
            data, stats = openadapt.to_skill(d, skill_id="rec.find_mum", name="Find Mum")
            self.assertEqual(sk.validate(data), [])
            self.assertEqual(data["provenance"]["recorder"]["engine"], "openadapt")
            self.assertIn("contact", data.get("params") or {})


if __name__ == "__main__":
    unittest.main()
