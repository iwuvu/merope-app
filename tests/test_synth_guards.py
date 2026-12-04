"""Write-safety guards (merope/synth/guards.py): confirm gate, idempotency ledger, dry-run masking, rate limit.

    PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -m unittest tests.test_synth_guards
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.synth.guards import MASK, DuplicateWrite, Guard, IdempotencyLedger, RateLimiter, WriteRefused  # noqa: E402
from merope.synth.operation import Operation  # noqa: E402


def write_op():
    return Operation(id="login_note", site="notes.test", method="POST", url_template="https://notes.test/api/note",
                     query={"api_key": "{{key}}", "lang": "en"}, headers={"x-csrf-token": "{{_csrf}}", "accept": "x"},
                     body={"text": "{{text}}", "password": "{{pw}}", "nested": {"session_id": "abc"}}, body_kind="json",
                     params={"text": {"type": "string"}, "pw": {"type": "string"}, "key": {"type": "string"}},
                     derive=[{"name": "_csrf", "from_request_index": 0, "from": {}, "regex": "x"}],
                     cookies_ref="synth:notes.test", secret_headers=["authorization"], write=True)


ARGS = {"text": "hello", "pw": "hunter2", "key": "K-123"}


class Guards(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = [1000.0]
        self.asked = []

    def tearDown(self):
        self.tmp.cleanup()

    def guard(self, answer=True):
        def confirm(text, detail):
            self.asked.append((text, detail))
            return answer
        return Guard(self.tmp.name, confirm, limiter=RateLimiter(0, (0, 0), sleep=lambda s: None),
                     now=lambda: self.t[0])

    def test_dry_run_masks_secrets(self):
        d = self.guard().dry_run(write_op(), ARGS)
        text = json.dumps(d)
        self.assertTrue(d["dry_run"] and d["write"])
        for secret in ("hunter2", "K-123", "abc"):
            self.assertNotIn(secret, text)
        req = d["request"]
        self.assertEqual(req["body"]["text"], "hello")                  # ordinary input stays readable
        self.assertEqual(req["body"]["password"], MASK)
        self.assertEqual(req["headers"]["x-csrf-token"], MASK)
        self.assertEqual(req["headers"]["authorization"], MASK)
        self.assertIn("lang=en", req["url"])
        self.assertIn("api_key=***", req["url"])
        self.assertIn("secrets store", req["cookies"])

    def test_confirm_gate(self):
        with self.assertRaises(WriteRefused):
            self.guard(False).before(write_op(), ARGS)
        self.assertTrue(self.asked[0][0].startswith("POST notes.test/api/note"))
        self.assertNotIn("hunter2", json.dumps(self.asked[0][1]))      # the Halo never sees secrets
        with self.assertRaises(WriteRefused):
            Guard(self.tmp.name, None).before(write_op(), ARGS)        # no gate available -> refuse
        read = Operation(id="r", site="s", method="GET", url_template="https://s.test/")
        self.assertIsNone(Guard(self.tmp.name, None, limiter=RateLimiter(0, (0, 0))).before(read, {}))

    def test_idempotency(self):
        g = self.guard()
        key = g.before(write_op(), ARGS)
        self.assertTrue(key)
        with self.assertRaises(DuplicateWrite) as cm:
            g.before(write_op(), dict(reversed(list(ARGS.items()))))   # same args, other order
        self.assertIn("same arguments", str(cm.exception))
        g.before(write_op(), {**ARGS, "text": "other"})                # different args are fine
        self.t[0] += 601
        g.before(write_op(), ARGS)                                     # TTL passed
        g.after(key, False, 422)                                       # a 4xx releases the claim
        led = IdempotencyLedger(Path(self.tmp.name) / "synth_idempotency.json", now=lambda: self.t[0])
        k = led.claim("a/b", {"x": 1})
        led.release(k)
        led.claim("a/b", {"x": 1})

    def test_rate_limit_jitter(self):
        sleeps, clock = [], [0.0]
        rl = RateLimiter(1.0, (0.1, 0.2), sleep=sleeps.append, now=lambda: clock[0])
        rl.wait("a")
        rl.wait("a")
        rl.wait("b")
        self.assertEqual(len(sleeps), 1)
        self.assertTrue(1.1 <= sleeps[0] <= 1.2)


if __name__ == "__main__":
    unittest.main()
