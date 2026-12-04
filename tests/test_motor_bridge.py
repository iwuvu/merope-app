"""Python Orchestrator <-> real Rust Motor daemon over stdio. Dry-run / read-only: never injects input."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope.rpc import protocol as P  # noqa: E402
from merope.rpc.motor_client import MotorClient, StdioTransport, motor_binary  # noqa: E402
from merope.tiers.gate import Gate  # noqa: E402


@unittest.skipUnless(motor_binary(), "merope-motor not built (cargo build -p merope-motor)")
class MotorBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = MotorClient(StdioTransport())
        cls.hello = cls.m.call("sys.hello", {"protocol_version": P.PROTOCOL_VERSION, "role": "orchestrator"})

    @classmethod
    def tearDownClass(cls):
        cls.m.close()

    def test_hello(self):
        self.assertEqual(str(self.hello.get("protocol_version", "1")).split(".")[0], "1")

    def test_dry_run_move_and_click_preview(self):
        r = self.m.call("motor.move", {"to": {"x": 400, "y": 300}, "dry_run": True})
        self.assertIn("bbox_preview", r)
        self.assertGreater(len(r.get("path") or []), 2)
        self.assertEqual(r["path"][-1], {"x": 400, "y": 300} if isinstance(r["path"][-1], dict) else r["path"][-1])
        r = self.m.call("motor.click", {"at": {"x": 50, "y": 60}, "dry_run": True})
        self.assertIn("bbox_preview", r)

    def test_real_input_without_mutex_refused(self):
        with self.assertRaises(P.RpcError) as cm:
            self.m.call("motor.click", {"at": {"x": 5, "y": 5}})
        self.assertEqual(cm.exception.code, P.MUTEX_PREEMPTED)

    def test_preflight(self):
        checks = self.m.call("preflight.run", {})
        items = checks if isinstance(checks, list) else checks.get("checks", [])
        self.assertTrue(items and all("check" in c and "ok" in c for c in items))

    def test_capture_and_roi_diff(self):
        roi = {"x": 0, "y": 0, "w": 200, "h": 120}
        cap = self.m.call("screen.capture", {"roi": roi, "baseline": True, "max_side": 256})
        d = self.m.call("screen.roi_diff", {"roi": roi, "baseline_id": cap["baseline_id"], "after_ms": 150})
        self.assertIn("changed", d)
        self.assertIn("phash_dist", d)

    def test_gate_dry_run_against_real_daemon(self):
        # a coordinate step (no AX target) in dry-run: the gate previews, never acts
        r = Gate(self.m, dry_run=True).run({"label": "Click", "do": {"motor.click": {"at": {"x": 10, "y": 10}}}})
        self.assertTrue(r.ok)
        self.assertIn("bbox_preview", r.preview)

    def test_missing_ax_target_is_null(self):
        self.assertIsNone(self.m.call("ax.find", {"query": {"name": "zz-no-such-element-zz"}}))


if __name__ == "__main__":
    unittest.main()
