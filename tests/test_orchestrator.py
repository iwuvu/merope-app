"""Orchestrator <-> Shell WebSocket contract: hello/token, palette, preflight, Halo confirm gate round trip."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["MEROPE_NO_MOTOR"] = "1"

from websockets.sync.client import connect  # noqa: E402

from merope import orchestrator  # noqa: E402
from merope.tiers import skill as sk  # noqa: E402


class OrchestratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        ready = threading.Event()
        box = {}

        def on_ready(port, server, orch):
            box.update(port=port, server=server, orch=orch)
            ready.set()
        cls.thread = threading.Thread(target=orchestrator.serve, kwargs={
            "port": 0, "token": "t0k", "data_dir": Path(cls.tmp), "on_ready": on_ready}, daemon=True)
        cls.thread.start()
        assert ready.wait(20)
        cls.port, cls.server, cls.orch = box["port"], box["server"], box["orch"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _ws(self, token="t0k"):
        ws = connect(f"ws://127.0.0.1:{self.port}")
        ws.send(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "sys.hello",
                            "params": {"protocol_version": "1.0.0", "role": "shell", "token": token}}))
        return ws, json.loads(ws.recv(timeout=5))

    def _call(self, ws, i, method, params=None):
        ws.send(json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}}))
        while True:
            m = json.loads(ws.recv(timeout=10))
            if m.get("id") == i:
                return m

    def test_bad_token_rejected(self):
        ws, hello = self._ws("nope")
        self.assertEqual(hello["error"]["code"], -32012)
        ws.close()

    def test_palette_and_preflight(self):
        ws, hello = self._ws()
        self.assertEqual(hello["result"]["role"], "orchestrator")
        acts = self._call(ws, 1, "palette.list_actions")["result"]
        wa = next(a for a in acts if a["action_id"] == "skill:whatsapp.send_message")
        self.assertEqual((wa["verb"], wa["tier_badge"]), ("Send WhatsApp", 2))
        checks = self._call(ws, 2, "preflight.run")["result"]
        self.assertTrue(all({"check", "ok"} <= set(c) for c in checks))
        self.assertEqual(self._call(ws, 3, "nope.nope")["error"]["code"], -32601)
        ws.close()

    def test_confirm_gate_round_trip(self):
        ws, _ = self._ws()
        r = self._call(ws, 1, "palette.run", {"action_id": "skill:whatsapp.send_message",
                                              "params": {"contact": "Mum", "text": "hi"}})
        self.assertIn("task_id", r["result"])
        gate = None
        while gate is None:
            m = json.loads(ws.recv(timeout=10))
            if m.get("method") == "gate.confirm_request":
                gate = m["params"]
        self.assertEqual(gate["risk"], "external")
        self.assertIn("Send WhatsApp", gate["action"])
        ws.send(json.dumps({"jsonrpc": "2.0", "method": "gate.confirm_reply",
                            "params": {"gate_id": gate["gate_id"], "ok": False}}))
        while True:
            m = json.loads(ws.recv(timeout=10))
            if m.get("method") == "task.finished":
                self.assertFalse(m["params"]["ok"])
                self.assertEqual(m["params"]["error"], "not confirmed")
                break
        ws.close()

    def test_user_skill_overrides_builtin(self):
        s = sk.load(sk.BUILTIN_DIR / "whatsapp.send_message.skill.yaml")
        s.data["palette"]["verb"] = "WhatsApp someone"
        self.orch.store.save(s)
        ws, _ = self._ws()
        acts = self._call(ws, 1, "palette.list_actions")["result"]
        self.assertIn("WhatsApp someone", [a["verb"] for a in acts])
        ws.close()


if __name__ == "__main__":
    unittest.main()
