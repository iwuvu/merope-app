"""The RPC schema is the single source of truth: sample messages validate, handlers cover the methods."""
import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope.rpc import protocol as P  # noqa: E402

SAMPLES = Path(__file__).resolve().parents[1] / "docs" / "architecture" / "samples"


class ProtocolTests(unittest.TestCase):
    def test_builders_validate(self):
        ok = [P.make_request("motor.move", {"to": {"x": 10, "y": 20}, "dry_run": True}),
              P.make_request("mutex.acquire", {"task_id": "t1", "mode": "yield", "ttl_ms": 5000}),
              P.make_request("screen.roi_diff", {"roi": {"x": 0, "y": 0, "w": 10, "h": 10}, "baseline_id": "b",
                                                 "after_ms": 250}),
              P.make_notification("tier.step", {"tier": 3, "step": 2, "of": 5, "label": "Filling the message"}),
              P.make_notification("mutex.preempted", {"task_id": "t1", "cause": "physical_mouse"}),
              P.make_response(1, {"ok": True}),
              P.make_error(1, P.GateMismatch("optical and logical disagree"))]
        for m in ok:
            self.assertEqual(P.validate(m), [], m)

    def test_bad_messages_rejected(self):
        bad = [P.make_request("motor.move", {"to": {"x": 1}}),                       # missing y
               P.make_request("screen.roi_diff", {"roi": {"x": 0, "y": 0, "w": 1, "h": 1}, "baseline_id": "b",
                                                  "after_ms": 900}),               # outside 150..400 ms
               P.make_request("screen.capture", {"max_side": 4096}),               # FinOps cap 1024
               P.make_request("mutex.acquire", {"task_id": "t", "mode": "grab"}),
               P.make_request("does.not_exist", {}),
               P.make_notification("tier.step", {"tier": 5, "step": 1, "of": 1, "label": "x"})]
        for m in bad:
            self.assertTrue(P.validate(m), m)

    def test_frames_roundtrip(self):
        buf = bytearray(P.encode_frame({"a": 1}) + P.encode_frame({"b": "é"}) + P.encode_frame({"c": 3})[:5])
        self.assertEqual(P.decode_frames(buf), [{"a": 1}, {"b": "é"}])
        self.assertEqual(len(buf), 5)

    def test_error_codes_map_to_classes(self):
        e = P.RpcError.from_error({"code": -32010, "message": "moved"})
        self.assertIsInstance(e, P.MutexPreempted)

    def test_samples_validate(self):
        files = sorted(SAMPLES.glob("*.json"))
        self.assertTrue(files)
        for f in files:
            for msg in json.loads(f.read_text(encoding="utf-8")):
                self.assertEqual(P.validate(msg), [], f"{f.name}: {msg.get('method')}")

    def test_orchestrator_shell_methods_in_schema(self):
        methods = set(P.schema_methods())
        for m in ("palette.list_actions", "palette.run", "preflight.run", "skill.run", "task.abort"):
            self.assertIn(m, methods)
        self.assertIn("task.finished", set(P.schema_events()))


if __name__ == "__main__":
    unittest.main()
