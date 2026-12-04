"""The shared microphone's stream lifecycle (merope/audio.py InputHub, Recorder): no stream is ever left running
without an owner.

The 4 Dec 2026 crash (data/crash.log 17:07:28, 0xc0000096 while "Garbage-collecting" on a thread with no Python
frame): ClearVoice gave the Bluetooth mic back on its timer thread (InputHub.release -> start) while the wake poll
thread saw "not running and not held" in the half second the stream took to open and opened a second one
(InputHub.restart). One of the two streams was overwritten while running. A sounddevice stream keeps its CFFI
callback in a reference cycle with itself and has no __del__, so the garbage collector later freed the callback
while PortAudio still called it, and the process jumped into freed memory. These tests use a fake sounddevice
whose streams take a while to open and record every stream that is dropped while it still runs.

    .venv\\Scripts\\python -m unittest tests.test_mic_lifecycle -v
"""
import sys
import threading
import time
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import audio as AU  # noqa: E402


class FakeStream:
    def __init__(self, sd, callback=None, device=None, **_kw):
        time.sleep(sd.open_s)              # a Bluetooth headset switching profile: opening is slow
        self.sd, self.callback, self.device = sd, callback, device
        self.active = False
        self.closed = False
        with sd.lock:
            sd.streams.append(self)

    def start(self):
        if self.closed:
            raise RuntimeError("start on a closed stream")
        time.sleep(self.sd.start_s)
        self.active = True

    def stop(self):
        self.active = False

    def close(self):
        self.active = False
        self.closed = True


class FakeSD:
    def __init__(self, open_s=0.05, start_s=0.0):
        self.open_s, self.start_s = open_s, start_s
        self.streams: list[FakeStream] = []
        self.lock = threading.Lock()
        self.default = type("D", (), {"device": (-1, -1)})()

    def InputStream(self, **kw):  # noqa: N802 - sounddevice's name
        return FakeStream(self, **kw)

    def query_devices(self, *a):
        if a:
            return {"name": "Fake mic"}
        return []


def orphans(sd: FakeSD, owners) -> list:
    """Streams not closed that no owner holds: PortAudio would keep calling a callback Python may free."""
    held = {id(getattr(o, "_stream", None)) for o in owners}
    return [s for s in sd.streams if not s.closed and id(s) not in held]


class InputHubRace(unittest.TestCase):
    def setUp(self):
        self._shared = AU.shared()

    def tearDown(self):
        AU.set_shared(self._shared)

    def test_release_vs_wake_poll_restart(self):
        """ClearVoice's take-back (release) on one thread, the wake poll's revive on another: one live stream."""
        for _ in range(25):
            sd = FakeSD(open_s=0.03)
            hub = AU.InputHub(None, sd=sd)
            hub.start()
            hub.hold()
            go = threading.Barrier(2)

            def take_back(go=go, hub=hub):
                go.wait()
                hub.release()

            def wake_poll(go=go, hub=hub):
                go.wait()
                time.sleep(0.005)          # lands inside the open
                hub.revive()

            ts = [threading.Thread(target=take_back), threading.Thread(target=wake_poll)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(5)
            self.assertEqual(orphans(sd, [hub]), [])
            self.assertTrue(hub.running)
            hub.stop()
            self.assertTrue(all(s.closed for s in sd.streams))

    def test_hold_during_open(self):
        """She starts speaking (hold) while the take-back is still opening the mic: nothing is left running."""
        for _ in range(25):
            sd = FakeSD(open_s=0.03, start_s=0.01)
            hub = AU.InputHub(None, sd=sd)
            hub.start()
            hub.hold()
            t = threading.Thread(target=hub.release)
            t.start()
            time.sleep(0.01)
            hub.hold()
            t.join(5)
            self.assertEqual(orphans(sd, [hub]), [])
            self.assertTrue(hub.held)
            self.assertFalse(hub.running)
            self.assertTrue(all(s.closed for s in sd.streams))

    def test_many_threads_hammer(self):
        sd = FakeSD(open_s=0.002)
        hub = AU.InputHub(None, sd=sd)
        hub.start()
        stop = time.time() + 1.5
        errors = []

        def churn(fn):
            while time.time() < stop:
                try:
                    fn()
                except Exception as e:  # noqa: BLE001
                    errors.append(e)

        fns = [hub.hold, hub.release, hub.revive, lambda: hub.restart(None), hub.start]
        ts = [threading.Thread(target=churn, args=(f,)) for f in fns]
        for t in ts:
            t.start()
        for t in ts:
            t.join(10)
        self.assertEqual(errors, [])
        self.assertEqual(orphans(sd, [hub]), [])
        self.assertLessEqual(sum(1 for s in sd.streams if not s.closed), 1)
        hub.stop()
        self.assertTrue(all(s.closed for s in sd.streams))

    def test_revive_only_when_down(self):
        sd = FakeSD(open_s=0.0)
        hub = AU.InputHub(None, sd=sd)
        hub.start()
        self.assertFalse(hub.revive())           # running: nothing to do
        hub.hold()
        self.assertFalse(hub.revive())           # held for her voice: ClearVoice gives it back, not the poll
        hub.release()
        hub._stream.active = False               # the device went away under it
        self.assertTrue(hub.revive())
        self.assertTrue(hub.running)
        self.assertEqual(sum(1 for s in sd.streams if not s.closed), 1)

    def test_failed_start_closes_the_stream(self):
        sd = FakeSD(open_s=0.0)

        def bad_start(self):
            raise RuntimeError("device busy")
        hub = AU.InputHub(None, sd=sd)
        orig = FakeStream.start
        FakeStream.start = bad_start
        try:
            with self.assertRaises(RuntimeError):
                hub.start()
        finally:
            FakeStream.start = orig
        self.assertIsNone(hub._stream)
        self.assertTrue(all(s.closed for s in sd.streams))

    def test_unclosable_stream_is_kept_alive(self):
        """A stream whose close() fails may still be calling back: keep it referenced instead of freeing it."""
        sd = FakeSD(open_s=0.0)
        hub = AU.InputHub(None, sd=sd)
        hub.start()
        s = hub._stream

        def boom():
            raise RuntimeError("PortAudio said no")
        s.close = boom
        hub.stop()
        self.assertIsNone(hub._stream)
        self.assertIn(s, AU._unclosed)
        AU._unclosed.remove(s)

    def test_feed_still_reaches_subscribers(self):
        hub = AU.InputHub(None, open_stream=False)
        got = []
        hub.subscribe(lambda d, n, t, s: got.append(d.shape))
        hub.feed(np.zeros(512, dtype=np.float32))
        self.assertEqual(got, [(512, 1)])


class RecorderRace(unittest.TestCase):
    def setUp(self):
        self._shared = AU.shared()
        AU.set_shared(None)
        self.sd = FakeSD(open_s=0.02)
        self._sd = AU._sd
        AU._sd = lambda: self.sd

    def tearDown(self):
        AU._sd = self._sd
        AU.set_shared(self._shared)

    def test_two_presses_at_once_open_one_stream(self):
        """Key hook and tap-to-talk both call start(): one stream, and stop() closes it."""
        for _ in range(10):
            rec = AU.Recorder()
            ts = [threading.Thread(target=rec.start) for _ in range(3)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(5)
            self.assertEqual(orphans(self.sd, [rec]), [])
            ts = [threading.Thread(target=rec.stop) for _ in range(3)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(5)
            self.assertIsNone(rec._stream)
            self.assertTrue(all(s.closed for s in self.sd.streams))


if __name__ == "__main__":
    unittest.main()
