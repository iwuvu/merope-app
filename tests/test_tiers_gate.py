"""O-H-V-A-C gate: invariant cross-checks and ROI confirmation (CLAUDE.md §2)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from merope.rpc.protocol import DiffUnconfirmed, GateMismatch  # noqa: E402
from merope.tiers.gate import Gate, semantic_conflict  # noqa: E402


class FakeMotor:
    """Scriptable screen: elements by name, a text buffer, and whether actions visibly change the screen."""

    def __init__(self, elements=None, buffer="", changes=True):
        self.elements = elements or {}
        self.buffer = buffer
        self.changes = changes
        self.calls = []

    def _match(self, q):
        import re
        for name, el in self.elements.items():
            if q.get("name") and q["name"] != name:
                continue
            if q.get("name_re") and not re.search(q["name_re"], name):
                continue
            if q.get("role") and q["role"] != el.get("role"):
                continue
            return {"ref": el.get("ref", name), "name": name, **el}
        return None

    def call(self, method, params=None, **meta):
        params = params or {}
        self.calls.append((method, params))
        if method == "ax.find":
            return self._match(params["query"])
        if method == "ax.read":
            el = self._match(params["query"]) if "query" in params else None
            return {"value": self.buffer if (el and el.get("role") == "Edit") else (el or {}).get("name", "")}
        if method == "screen.capture":
            return {"baseline_id": "b1"}
        if method == "screen.roi_diff":
            return {"changed": self.changes, "ratio": 0.2 if self.changes else 0.0, "phash_dist": 9}
        if method == "ax.snapshot":
            return {"rect": {"x": 0, "y": 0, "w": 800, "h": 600}}
        if params.get("dry_run"):
            return {"bbox_preview": {"x": 10, "y": 10, "w": 30, "h": 20}}
        return {"ok": True}


SEND_STEP = {
    "label": "Send",
    "gate": {
        "logical": {"ax.read": {"query": {"role": "Edit", "name_re": "Type a message"}}, "expect": "non_empty"},
        "optical": {"ax.find": {"query": {"role": "Button", "name_re": "^Send$"}},
                    "reject_name_re": "Voice|Microphone"},
    },
    "do": {"ax.invoke": {"query": {"role": "Button", "name_re": "^Send$"}}},
    "confirm": {"roi_diff": {"roi": "active_window", "min_ratio": 0.01, "after_ms": 250}},
}
BOX = {"role": "Edit", "rect": {"x": 100, "y": 500, "w": 500, "h": 40}}
SEND = {"role": "Button", "ref": "e9", "rect": {"x": 620, "y": 500, "w": 40, "h": 40}}
MIC = {"role": "Button", "ref": "e10", "rect": {"x": 620, "y": 500, "w": 40, "h": 40}}


class GateTests(unittest.TestCase):
    def test_send_passes_when_buffer_and_button_agree(self):
        m = FakeMotor({"Type a message": BOX, "Send": SEND}, buffer="hello")
        r = Gate(m).run(SEND_STEP, "s5")
        self.assertTrue(r.ok and r.verified)
        self.assertEqual([c["ok"] for c in r.checks], [True, True])
        methods = [c[0] for c in m.calls]
        self.assertLess(methods.index("screen.capture"), methods.index("ax.invoke"))   # baseline before act
        self.assertGreater(methods.index("screen.roi_diff"), methods.index("ax.invoke"))  # confirm after act
        invoke = next(p for mth, p in m.calls if mth == "ax.invoke")
        self.assertEqual(invoke.get("ref"), "e9")          # acts on the exact element that was verified

    def test_empty_buffer_halts_before_click(self):
        # empty buffer: WhatsApp shows the microphone where Send was; nothing may be clicked
        m = FakeMotor({"Type a message": BOX, "Voice message": MIC}, buffer="")
        with self.assertRaises(GateMismatch):
            Gate(m).run(SEND_STEP)
        self.assertNotIn("ax.invoke", [c[0] for c in m.calls])

    def test_logical_fails_even_if_send_visible(self):
        m = FakeMotor({"Type a message": BOX, "Send": SEND}, buffer="   ")
        with self.assertRaises(GateMismatch):
            Gate(m).run(SEND_STEP)
        self.assertNotIn("ax.invoke", [c[0] for c in m.calls])

    def test_semantic_conflict_microphone_for_send(self):
        step = {"label": "Send the message", "do": {"ax.invoke": {"query": {"role": "Button", "name_re": "message"}}}}
        m = FakeMotor({"Voice message": MIC})
        with self.assertRaises(GateMismatch) as cm:
            Gate(m).run(step)
        self.assertIn("intent 'send'", cm.exception.message)
        self.assertIsNotNone(semantic_conflict("send", {"name": "Record voice"}))
        self.assertIsNone(semantic_conflict("send", {"name": "Send"}))

    def test_disabled_target_halts(self):
        m = FakeMotor({"Save": {"role": "Button", "enabled": False, "rect": {"x": 0, "y": 0, "w": 9, "h": 9}}})
        with self.assertRaises(GateMismatch):
            Gate(m).run({"label": "Save", "do": {"ax.invoke": {"query": {"name": "Save"}}}})

    def test_no_visible_change_is_unconfirmed(self):
        m = FakeMotor({"Type a message": BOX, "Send": SEND}, buffer="hi", changes=False)
        with self.assertRaises(DiffUnconfirmed):
            Gate(m, confirm_retries=1).run(SEND_STEP)
        self.assertEqual(sum(1 for c in m.calls if c[0] == "screen.roi_diff"), 2)   # one retry

    def test_roi_diff_timing_clamped(self):
        step = dict(SEND_STEP, confirm={"roi_diff": {"roi": {"x": 0, "y": 0, "w": 50, "h": 50}, "after_ms": 2000}})
        m = FakeMotor({"Type a message": BOX, "Send": SEND}, buffer="hi")
        Gate(m).run(step)
        diff = next(p for mth, p in m.calls if mth == "screen.roi_diff")
        self.assertTrue(150 <= diff["after_ms"] <= 400)

    def test_dry_run_previews_without_acting(self):
        m = FakeMotor({"Type a message": BOX, "Send": SEND}, buffer="hi")
        r = Gate(m, dry_run=True).run(SEND_STEP)
        self.assertTrue(r.ok)
        self.assertIn("bbox_preview", r.preview)
        invoke = next(p for mth, p in m.calls if mth == "ax.invoke")
        self.assertTrue(invoke["dry_run"])
        self.assertNotIn("screen.roi_diff", [c[0] for c in m.calls])

    def test_missing_target_halts(self):
        with self.assertRaises(GateMismatch):
            Gate(FakeMotor({})).run({"label": "Open", "do": {"ax.invoke": {"query": {"name": "Open"}}}})


if __name__ == "__main__":
    unittest.main()
