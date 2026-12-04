"""A user quit is final: a pending update restart must not bring Merope back."""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import restart, updater  # noqa: E402


class FakePs:
    class Process:
        pid = 1

    @staticmethod
    def process_iter():
        return []


class NoRelaunch(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.p = [mock.patch.object(restart, "DATA", d), mock.patch.object(restart, "USER_QUIT", d / "user-quit"),
                  mock.patch.object(restart, "_psutil", lambda: FakePs), mock.patch.object(restart.time, "sleep"),
                  mock.patch("merope.pending.wait_until_quiet"), mock.patch.object(restart, "kill_tree")]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        self.tmp.cleanup()

    def test_quit_marker(self):
        t = time.time()
        self.assertFalse(restart.user_quit_since(t))
        restart.mark_user_quit()
        self.assertTrue(restart.user_quit_since(t - 1))

    def test_finish_stays_closed_after_a_user_quit(self):
        restart.mark_user_quit()
        with mock.patch.object(restart.subprocess, "Popen") as P:
            restart.finish()
        P.assert_not_called()

    def test_finish_relaunches_otherwise(self):
        with mock.patch.object(restart.subprocess, "Popen") as P, mock.patch.object(restart, "_mac_app_path", lambda: ""):
            restart.finish()
        P.assert_called_once()

    def test_mac_relaunch_goes_through_the_app(self):
        with mock.patch.object(restart.subprocess, "Popen") as P, \
                mock.patch.object(restart, "_mac_app_path", lambda: "/Applications/Merope.app"):
            restart.finish()
        self.assertEqual(P.call_args[0][0][:4], ["/usr/bin/open", "-g", "-a", "/Applications/Merope.app"])

    def test_quitting_cancels_a_pending_update_restart(self):
        updater.state["pending_restart"] = True
        updater.shutdown(None)
        self.assertFalse(updater.state["pending_restart"])


if __name__ == "__main__":
    unittest.main()
