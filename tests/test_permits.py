"""One-use permits (merope/permits.py, modified from Suparagent computers/grants.py): an approval is spent once,
only on exactly the approved tool + arguments, and expires.

    .venv\\Scripts\\python -m unittest tests.test_permits -v
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from merope import permits as P  # noqa: E402

TOOL = "whatsapp.send_text"
ARGS = {"chat": "الوارث the inheritor", "text": "update it bro"}


class Permits(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()) / "permits"

    def test_canonical_key_is_order_and_whitespace_blind_but_exact_on_words(self):
        self.assertEqual(P.key(TOOL, {"a": 1, "b": "x  y"}), P.key(TOOL, {"b": "x y", "a": 1}))
        self.assertEqual(P.canonical({"t": "é"}), P.canonical({"t": "é"}))   # one letter, two forms
        self.assertNotEqual(P.key(TOOL, ARGS), P.key(TOOL, dict(ARGS, text="update it bro!")))
        self.assertNotEqual(P.key(TOOL, ARGS), P.key("whatsapp.send_file", ARGS))
        self.assertNotEqual(P.key(TOOL, ARGS), P.key(TOOL, dict(ARGS, chat="someone else")))

    def test_issue_then_consume_once(self):
        P.issue(TOOL, ARGS, self.d)
        self.assertFalse(P.spent(TOOL, ARGS, self.d))
        self.assertTrue(P.consume(TOOL, ARGS, self.d))
        self.assertFalse(P.consume(TOOL, ARGS, self.d))          # spent: a second send needs a new approval
        self.assertTrue(P.spent(TOOL, ARGS, self.d))

    def test_changed_text_finds_no_permit(self):
        P.issue(TOOL, ARGS, self.d)
        self.assertFalse(P.consume(TOOL, dict(ARGS, text="update it bro, now"), self.d))
        self.assertTrue(P.consume(TOOL, ARGS, self.d))           # the approved one is still there

    def test_one_outstanding_per_call(self):
        P.issue(TOOL, ARGS, self.d)
        P.issue(TOOL, ARGS, self.d)                              # approved twice: still only one send
        self.assertTrue(P.consume(TOOL, ARGS, self.d))
        self.assertFalse(P.consume(TOOL, ARGS, self.d))

    def test_expired_permit_is_refused_and_removed(self):
        path = P.issue(TOOL, ARGS, self.d)
        old = time.time() - P.TTL_SECONDS - 5
        os.utime(path, (old, old))
        self.assertFalse(P.consume(TOOL, ARGS, self.d))
        self.assertFalse(path.exists())

    def test_revoke_and_refund(self):
        P.issue(TOOL, ARGS, self.d)
        self.assertEqual(P.revoke(TOOL, ARGS, self.d), 1)
        self.assertFalse(P.consume(TOOL, ARGS, self.d))
        P.issue(TOOL, ARGS, self.d)
        self.assertTrue(P.consume(TOOL, ARGS, self.d))
        P.refund(TOOL, ARGS, self.d)                             # the send call failed before anything went out
        self.assertFalse(P.spent(TOOL, ARGS, self.d))
        self.assertTrue(P.consume(TOOL, ARGS, self.d))

    def test_spent_window_and_sweep(self):
        P.issue(TOOL, ARGS, self.d)
        P.consume(TOOL, ARGS, self.d)
        later = time.time() + P.SPENT_SECONDS + 5
        self.assertFalse(P.spent(TOOL, ARGS, self.d, now=later))
        P.issue("x", {}, self.d)
        self.assertEqual(P.sweep(self.d, now=later), 2)
        self.assertEqual(os.listdir(self.d), [])

    def test_missing_folder_is_no_permit(self):
        self.assertFalse(P.consume(TOOL, ARGS, self.d / "nope"))
        self.assertFalse(P.spent(TOOL, ARGS, self.d / "nope"))

    def test_default_folder_and_override(self):
        P.use_folder(self.d)
        try:
            self.assertEqual(P.folder(), self.d)
            P.issue(TOOL, ARGS)
            self.assertTrue(P.consume(TOOL, ARGS))
        finally:
            P.use_folder(None)
        self.assertEqual(P.folder().parts[-2:], ("data", "permits"))


if __name__ == "__main__":
    unittest.main()
