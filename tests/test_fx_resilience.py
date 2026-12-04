"""The overlay never blocks on main and never holds the mouse while stuck; a crashed overlay comes back.

merope/fx.py: emit() queues to a bounded pipe drained by one writer thread (drops when full, keeps order);
should_force_through() is the watchdog's decision. merope/fxclient.py: restart with backoff after an
unexpected exit, never after a requested stop.

    .venv\\Scripts\\python -m unittest tests.test_fx_resilience -v
"""
import json
import os
import queue
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from merope import fx as F  # noqa: E402
from merope import fxclient as C  # noqa: E402


class EventPipeTest(unittest.TestCase):
    def test_order_and_format(self):
        out, done = [], threading.Event()

        def write(line):
            out.append(line)
            if len(out) == 50:
                done.set()
        pipe = F.EventPipe(write=write, maxsize=1000, log=lambda _l: None)
        for i in range(50):
            self.assertTrue(pipe.put(json.dumps({"event": "x", "i": i}) + "\n"))
        self.assertTrue(done.wait(2))
        self.assertEqual([json.loads(x)["i"] for x in out], list(range(50)))
        self.assertTrue(all(x.endswith("\n") and x.count("\n") == 1 for x in out))

    def test_full_queue_drops_without_blocking(self):
        gate = threading.Event()
        written, logs = [], []

        def write(line):
            gate.wait(5)          # main isn't reading: the writer is stuck on the pipe
            written.append(line)
        pipe = F.EventPipe(write=write, maxsize=10, log=logs.append)
        t0 = time.perf_counter()
        results = [pipe.put(f"{i}\n") for i in range(200)]
        self.assertLess(time.perf_counter() - t0, 0.5)   # the caller (GUI thread) never waited
        self.assertGreater(pipe.dropped, 0)
        self.assertEqual(results.count(False), pipe.dropped)
        self.assertTrue(logs)                             # one line logged at the first drop
        self.assertLessEqual(len(logs), 1 + pipe.dropped // 100)
        gate.set()
        deadline = time.time() + 2
        while len(written) < results.count(True) and time.time() < deadline:
            time.sleep(0.01)
        kept = [int(x) for x in written]
        self.assertEqual(kept, sorted(kept))              # what got through kept its order
        self.assertEqual(len(kept), results.count(True))

    def test_write_errors_do_not_kill_the_writer(self):
        out, done = [], threading.Event()

        def write(line):
            if line == "bad\n":
                raise OSError("broken pipe")
            out.append(line)
            done.set()
        pipe = F.EventPipe(write=write, log=lambda _l: None)
        pipe.put("bad\n")
        pipe.put("good\n")
        self.assertTrue(done.wait(2))
        self.assertEqual(out, ["good\n"])

    def test_emit_uses_the_pipe_and_line_format(self):
        lines = []
        with mock.patch.object(F, "_PIPE", mock.Mock(put=lines.append)):
            F.emit({"event": "card_closed", "id": "a"})
        self.assertEqual(lines, [json.dumps({"event": "card_closed", "id": "a"}) + "\n"])


class WatchdogTest(unittest.TestCase):
    def test_decision(self):
        f = F.should_force_through
        self.assertFalse(f(10.0, 9.0, through=False))          # ticking: leave it
        self.assertTrue(f(10.0, 8.0, through=False))           # 2 s stall while holding the mouse
        self.assertTrue(f(100.0, 1.0, through=False))
        self.assertFalse(f(100.0, 1.0, through=True))          # already click-through
        self.assertFalse(f(10.0, 8.5, through=False, stall_s=2.0))
        self.assertTrue(f(10.0, 9.5, through=False, stall_s=0.5))

    def test_canvas_watchdog_forces_click_through_off_the_gui_thread(self):
        from tests.test_fx_persist import canvas  # a real Canvas, frames driven by the test (timer stopped)
        c = canvas()
        try:
            calls = []
            with mock.patch.object(F, "force_through_native", calls.append):
                c._through = False                       # holding the mouse (pointer on a card) ...
                c._beat = time.perf_counter() - 5.0      # ... and the GUI thread hasn't ticked for 5 s
                self.assertTrue(self._wait(lambda: calls, 2.0))
            self.assertEqual(calls, [c._native])
            self.assertTrue(c._through)
            self.assertTrue(c._forced)
            c._frame()                                   # the GUI thread runs again: the hover check decides
            self.assertGreater(c._beat, time.perf_counter() - 1.0)
        finally:
            c.follow.close()
            c.deleteLater()

    @staticmethod
    def _wait(cond, s):
        deadline = time.time() + s
        while not cond() and time.time() < deadline:
            time.sleep(0.02)
        return bool(cond())


class BackoffTest(unittest.TestCase):
    def test_schedule(self):
        self.assertEqual([C.restart_delay(i) for i in range(8)], [1, 2, 4, 8, 16, 30, 30, 30])
        self.assertEqual(C.restart_delay(1000), 30)


class _Stream:
    """A pipe end the test closes (EOF) to make the fake process 'exit'."""

    def __init__(self):
        self.q = queue.Queue()

    def __iter__(self):
        while True:
            line = self.q.get()
            if line is None:
                return
            yield line

    def close(self):
        self.q.put(None)


class FakeProc:
    def __init__(self, code=1, quits_on_request=True):
        self.stdout, self.stderr = _Stream(), _Stream()
        self.stdin = mock.Mock()
        self.stdin.write.side_effect = self._on_cmd
        self.code, self.quits = code, quits_on_request
        self.done = threading.Event()
        self.pid = 4242

    def _on_cmd(self, data):
        if self.quits and '"op": "quit"' in data:
            self.die(0)

    def die(self, code=None):
        if code is not None:
            self.code = code
        self.done.set()
        self.stderr.close()
        self.stdout.close()

    def poll(self):
        return self.code if self.done.is_set() else None

    def wait(self, timeout=None):
        if not self.done.wait(timeout if timeout is not None else 5):
            import subprocess
            raise subprocess.TimeoutExpired("fx", timeout)
        return self.code

    def kill(self):
        self.die(-9)


class FxClientRestartTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.log = Path(self.tmp.name) / "merope-fx.log"
        self.patch = mock.patch.object(C, "FX_LOG", self.log)
        self.patch.start()
        self.procs, self.sleeps = [], []

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def _client(self):
        def popen():
            p = FakeProc()
            self.procs.append(p)
            return p
        return C.FxClient(popen=popen, sleep=self.sleeps.append)

    def _wait(self, cond, s=3.0):
        deadline = time.time() + s
        while not cond() and time.time() < deadline:
            time.sleep(0.01)
        return cond()

    def test_unexpected_exit_is_logged_and_restarted(self):
        fx = self._client()
        first = self.procs[0]
        first.stderr.q.put("Traceback (most recent call last):\n")
        first.stderr.q.put("RuntimeError: boom\n")
        time.sleep(0.05)
        first.die(3)
        self.assertTrue(self._wait(lambda: fx.restarts == 1))
        self.assertIsNot(fx.proc, first)
        self.assertEqual(self.sleeps, [1.0])
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("code 3", text)
        self.assertIn("RuntimeError: boom", text)
        # the new process got the last config again
        sent = "".join(c.args[0] for c in fx.proc.stdin.write.call_args_list)
        self.assertIn('"op": "config"', sent)
        # a second quick crash backs off longer
        fx.proc.die(1)
        self.assertTrue(self._wait(lambda: fx.restarts == 2))
        self.assertEqual(self.sleeps, [1.0, 2.0])
        fx.close()

    def test_backoff_resets_after_a_long_run(self):
        fx = self._client()
        fx._attempt = 4
        fx.proc._fx_t0 -= C.STABLE_S + 1
        fx.proc.die(1)
        self.assertTrue(self._wait(lambda: fx.restarts == 1))
        self.assertEqual(self.sleeps, [1.0])
        fx.close()

    def test_requested_close_does_not_restart(self):
        fx = self._client()
        fx.close()
        time.sleep(0.2)
        self.assertEqual(fx.restarts, 0)
        self.assertEqual(len(self.procs), 1)
        self.assertEqual(self.sleeps, [])
        self.assertFalse(self.log.exists())

    def test_requested_restart_is_not_a_crash(self):
        fx = self._client()
        fx.restart()
        time.sleep(0.2)
        self.assertEqual(len(self.procs), 2)   # exactly the one restart() asked for
        self.assertEqual(fx.restarts, 0)
        self.assertEqual(self.sleeps, [])
        self.assertFalse(self.log.exists())
        fx.close()


    def test_exit_during_shutdown_is_not_restarted(self):
        fx = self._client()
        fx.begin_shutdown()                    # main's shutdown() starts: windows close, plugins stop ...
        self.procs[0].die(0)                   # ... and the overlay leaves before fx.close()
        time.sleep(0.2)
        self.assertEqual((fx.restarts, len(self.procs)), (0, 1))

    def test_clean_quit_is_not_restarted(self):
        fx = self._client()
        self.procs[0].stderr.q.put(C.QUIT_MARK + chr(10))
        time.sleep(0.05)
        self.procs[0].die(0)
        time.sleep(0.2)
        self.assertEqual((fx.restarts, len(self.procs)), (0, 1))
        self.assertIn("quit on purpose", self.log.read_text(encoding="utf-8"))
        fx.close()

    def test_quit_mark_matches_overlay(self):
        src = (Path(C.__file__).parent / "fx.py").read_text(encoding="utf-8")
        self.assertIn(f'QUIT_MARK = "{C.QUIT_MARK}"', src)

if __name__ == "__main__":
    unittest.main()
