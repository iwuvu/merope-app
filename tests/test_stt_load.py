"""The speech model loads on a background thread; push-to-talk waits for it without blocking anything."""
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import main  # noqa: E402


class Fx:
    def __init__(self):
        self.sent = []

    def level(self, v):
        pass

    def send(self, **kw):
        self.sent.append(kw)


class Fake:
    _load_stt = main.App._load_stt
    on_press = main.App.on_press

    def __init__(self):
        self.fx, self.stt, self.recorder, self.stt_error = Fx(), None, None, ""
        self.states, self.events, self.paused, self.need_mic = [], [], False, True
        self.last_activity = 0

    def ui(self, fn, *a):
        fn(*a)

    def set_state(self, s, d=""):
        self.states.append((s, d))

    def emit(self, ev, **kw):
        self.events.append((ev, kw))

    def prewarm(self):
        pass

    def _open_mic(self):
        return False


class T:
    desc = "small on cpu (int8)"

    def __init__(self, *a):
        pass


class SttLoadTests(unittest.TestCase):
    def test_success_sets_engine_then_idle(self):
        app = Fake()
        with mock.patch("merope.stt.Transcriber", T), mock.patch("merope.audio.Recorder", lambda **kw: "rec"):
            app._load_stt({"model": "small", "device": "auto", "language": None})
        self.assertIsInstance(app.stt.local, T)   # wrapped by stt_cloud.CloudSTT (cloud engines first)
        self.assertEqual(app.recorder, "rec")
        self.assertEqual(app.states[-1], ("idle", ""))
        self.assertIn(("stt_ready", {"ok": True}), app.events)

    def test_failure_is_a_note_not_a_crash(self):
        app = Fake()

        def boom(*a):
            raise OSError("no model")
        with mock.patch("merope.stt.Transcriber", boom):
            app._load_stt({"model": "small", "device": "auto", "language": None})
        self.assertIsNone(app.stt)
        self.assertEqual(app.states[-1], ("idle", "Speech unavailable"))
        self.assertIn("no model", app.stt_error)

    def test_push_to_talk_while_loading_does_nothing(self):
        app = Fake()
        app.on_press()
        self.assertEqual(app.states, [])
        self.assertIn("Still loading", app.fx.sent[0]["text"])

    def test_init_does_not_build_the_model_on_the_calling_thread(self):
        from pathlib import Path
        src = Path(main.__file__).read_text(encoding="utf-8")
        init = src[src.index("        self.recorder = self.stt = None"):src.index("        self.history")]
        self.assertNotIn("Transcriber(", init)
        self.assertIn('name="stt-load"', init)
        self.assertIsNotNone(threading)


if __name__ == "__main__":
    unittest.main()
