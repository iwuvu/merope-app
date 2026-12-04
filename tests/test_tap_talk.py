"""Tap to talk (merope/taptalk.py, hotkeys.HoldPTT.on_tap, App.toggle_talk): a quick tap starts recording, the next
tap sends, quiet after speech (1.6 s) or 60 s ends it, holding still works. Fake recorder, VAD and timers: no
microphone, no keyboard hook.
    .venv\\Scripts\\python -m unittest tests.test_tap_talk -v
"""
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import main, taptalk  # noqa: E402
from merope.hotkeys import DEVICE_MASK, HoldPTT, MacHotkeys  # noqa: E402

FRAME = taptalk.FRAME


class ManualTimer:
    def __init__(self):
        self.fns = []

    def __call__(self, delay, fn):
        self.fns.append(fn)
        return mock.MagicMock()

    def fire(self):
        fns, self.fns = self.fns, []
        for fn in fns:
            fn()


class LevelVad:
    def __call__(self, frame):
        return 0.9 if taptalk.rms(frame) > 0.01 else 0.05

    def reset(self):
        pass


def speech(seconds):
    n = int(seconds * taptalk.RATE)
    return (0.1 * np.sin(np.arange(n) / 5.0)).astype(np.float32)


def quiet(seconds):
    return np.zeros(int(seconds * taptalk.RATE), np.float32)


# ------------------------------------------------------------------------------------------------ key layer
class HoldPTTTapTests(unittest.TestCase):
    def make(self):
        self.ev = []
        self.timer = ManualTimer()
        return HoldPTT(lambda: self.ev.append("press"), lambda: self.ev.append("release"), 0.2,
                       timer=self.timer, on_tap=lambda: self.ev.append("tap"))

    def test_quick_tap_calls_on_tap(self):
        h = self.make()
        h.down()
        h.up()                       # before the hold timer fired
        self.assertEqual(self.ev, ["tap"])

    def test_hold_is_still_push_to_talk(self):
        h = self.make()
        h.down()
        self.timer.fire()            # held past the delay
        h.up()
        self.assertEqual(self.ev, ["press", "release"])

    def test_shortcut_is_not_a_tap(self):
        h = self.make()
        h.down()
        h.other_key()                # Ctrl+C
        h.up()
        self.assertEqual(self.ev, [])

    def test_mouse_held_is_not_a_tap(self):
        h = self.make()
        h.mouse_busy = lambda: True  # Ctrl+click
        h.down()
        h.up()
        self.assertEqual(self.ev, [])

    def test_hold_blocked_by_mouse_then_up_is_not_a_tap(self):
        h = self.make()
        h.down()
        h.mouse_busy = lambda: True
        self.timer.fire()            # the timer fired but did not commit (mouse button down)
        h.mouse_busy = lambda: False
        h.up()
        self.assertEqual(self.ev, [])

    def test_without_on_tap_a_tap_does_nothing(self):
        ev = []
        h = HoldPTT(lambda: ev.append("press"), lambda: ev.append("release"), 0.2, timer=ManualTimer())
        h.down()
        h.up()
        self.assertEqual(ev, [])

    def test_mac_binding_passes_on_tap(self):
        hk = MacHotkeys(hold_delay=0.2)
        taps = []
        hk.bind("push_to_talk", "right option", lambda: None, lambda: None, ptt=True,
                cfg={"mac_ptt_key": "right option"}, on_tap=lambda: taps.append(1))
        hold = hk.bindings[0]["ptt"]
        hold.timer = ManualTimer()
        hold.mouse_busy = lambda: False
        hk.handle("flags", 61, DEVICE_MASK[61])
        hk.handle("flags", 61, 0)
        self.assertEqual(taps, [1])


# ------------------------------------------------------------------------------------------------ end-pointing
class EndPointerTests(unittest.TestCase):
    def test_stops_after_quiet_following_speech(self):
        ep = taptalk.EndPointer(vad=LevelVad(), silence_s=1.6, max_s=60)
        self.assertIsNone(ep.push(speech(1.0)))
        self.assertIsNone(ep.push(quiet(1.2)))
        self.assertEqual(ep.push(quiet(0.5)), "silence")

    def test_quiet_before_speech_never_stops(self):
        ep = taptalk.EndPointer(vad=LevelVad(), silence_s=1.6, max_s=60)
        self.assertIsNone(ep.push(quiet(5.0)))
        self.assertIsNone(ep.push(speech(0.5)))

    def test_max_time(self):
        ep = taptalk.EndPointer(vad=LevelVad(), silence_s=1.6, max_s=3)
        self.assertEqual(ep.push(speech(3.2)), "max")

    def test_energy_fallback_without_vad(self):
        ep = taptalk.EndPointer(vad=None, silence_s=1.0, max_s=60)
        ep.push(speech(0.6))
        self.assertTrue(ep.speech_s > 0.4)
        self.assertEqual(ep.push(quiet(1.1)), "silence")

    def test_pause_tracking(self):
        ep = taptalk.EndPointer(vad=LevelVad(), silence_s=99, max_s=99)
        ep.push(speech(1.0))
        self.assertTrue(ep.speaking)
        ep.push(quiet(0.8))
        self.assertFalse(ep.speaking)
        self.assertAlmostEqual(ep.pause_s, 0.8, delta=0.07)

    def test_session_calls_done_once(self):
        got = []
        s = taptalk.TapSession({"voice": {"tap_silence_s": 1.0}}, got.append, vad=LevelVad(), timer=False,
                               threaded=False)
        s.feed(speech(0.5))
        s.feed(quiet(1.2))
        s.feed(quiet(1.2))
        self.assertEqual(got, ["silence"])

    def test_session_backstop_timer(self):
        got = []
        timer = ManualTimer()
        taptalk.TapSession({}, got.append, vad=LevelVad(), timer=lambda d, fn: (timer(d, fn), mock.MagicMock())[1],
                           threaded=False)
        timer.fire()
        self.assertEqual(got, ["max"])

    def test_closed_session_never_fires(self):
        got = []
        s = taptalk.TapSession({"voice": {"tap_silence_s": 1.0}}, got.append, vad=LevelVad(), timer=False,
                               threaded=False)
        s.close()
        s.feed(speech(0.5))
        s.feed(quiet(2.0))
        self.assertEqual(got, [])


# ------------------------------------------------------------------------------------------------ the app
class Rec:
    def __init__(self):
        self._stream = None
        self.on_chunk = None
        self.starts = 0

    def start(self):
        self._stream = object()
        self.starts += 1

    def stop(self):
        self._stream = None
        return speech(1.0)


class Fx:
    def __init__(self):
        self.sent = []

    def send(self, **kw):
        self.sent.append(kw)

    def clear(self):
        pass


class Speaker:
    def interrupt(self):
        pass


class Fake:
    toggle_talk = main.App.toggle_talk
    on_press = main.App.on_press
    on_release = main.App.on_release
    _enter_tap = main.App._enter_tap
    _finish_tap = main.App._finish_tap
    _send_recording = main.App._send_recording
    _on_rec_chunk = main.App._on_rec_chunk
    _tap_on = main.App._tap_on
    _tap_fn = main.App._tap_fn
    cancel = main.App.cancel

    def __init__(self, cfg=None):
        self.cfg = cfg or {}
        self.fx, self.recorder, self.stt = Fx(), Rec(), object()
        self.speaker = Speaker()
        self.paused = False
        self.states, self.events, self.sent_audio = [], [], []
        self._tap, self._tap_lock, self._swallow_release, self._rec_t0, self._rec_listeners = \
            None, threading.Lock(), False, 0.0, []
        self.turn_id = 0
        self._chat_end = None
        self.retention = None
        self.filler = None
        self.need_mic = True
        self.last_activity = 0

    def set_state(self, s, d=""):
        self.states.append((s, d))

    def emit(self, ev, **kw):
        self.events.append((ev, kw))

    def prewarm(self):
        pass

    def _open_mic(self):
        return False

    def _asking(self):
        return False

    def _first_sound(self):
        self.events.append(("first_sound", {}))

    def _from_audio(self, audio, released):
        self.sent_audio.append(audio)


class SyncThread:
    def __init__(self, target=None, args=(), kwargs=None, **_):
        self.t, self.a, self.k = target, args, kwargs or {}

    def start(self):
        self.t(*self.a, **self.k)


class AppTapTests(unittest.TestCase):
    def setUp(self):
        p = [mock.patch.object(main.threading, "Thread", SyncThread),
             mock.patch.object(main, "pending", mock.MagicMock()),
             mock.patch.object(taptalk.threading, "Timer", lambda d, fn: mock.MagicMock()),
             mock.patch.object(taptalk, "shared_vad", lambda load=True: None)]
        for x in p:
            x.start()
            self.addCleanup(x.stop)

    def test_tap_starts_and_next_tap_sends(self):
        app = Fake()
        self.assertTrue(app.toggle_talk())
        self.assertIsNotNone(app._tap)
        self.assertIsNotNone(app.recorder._stream)
        self.assertIn(("tap_talk", {"on": True}), app.events)
        self.assertTrue(app.toggle_talk())
        self.assertIsNone(app._tap)
        self.assertIsNone(app.recorder._stream)
        self.assertEqual(len(app.sent_audio), 1)
        self.assertIn(("ptt", {"down": False}), app.events)
        self.assertIn(("first_sound", {}), app.events)

    def test_quiet_after_speech_sends_by_itself(self):
        app = Fake({"voice": {"tap_silence_s": 1.6}})
        app.toggle_talk()
        app._tap.ep.vad = LevelVad()
        app._tap.threaded = False
        for block in (speech(1.0), quiet(1.0), quiet(1.0)):
            app.recorder.on_chunk(block)
        self.assertIsNone(app._tap)
        self.assertEqual(len(app.sent_audio), 1)

    def test_holding_still_works(self):
        app = Fake()
        app.on_press()
        app._rec_t0 -= 2.0               # held for two seconds
        app.on_release()
        self.assertEqual(len(app.sent_audio), 1)
        self.assertIsNone(app._tap)

    def test_short_press_of_a_plain_key_becomes_tap_mode(self):
        app = Fake()
        app.on_press()                   # F8: recording starts at once
        app.on_release()                 # let go right away
        self.assertIsNotNone(app._tap)
        self.assertEqual(app.sent_audio, [])
        app.on_press()                   # the next press sends
        app.on_release()                 # and its key-up is swallowed
        self.assertEqual(len(app.sent_audio), 1)
        self.assertIsNone(app._tap)
        self.assertIsNone(app.recorder._stream)

    def test_tap_off_keeps_old_behaviour(self):
        app = Fake({"voice": {"tap_to_talk": False}})
        self.assertIsNone(app._tap_fn())
        app.on_press()
        app.on_release()
        self.assertEqual(len(app.sent_audio), 1)

    def test_escape_drops_a_tapped_recording(self):
        app = Fake()
        app.toggle_talk()
        app.cancel()
        self.assertIsNone(app._tap)
        self.assertIsNone(app.recorder._stream)
        self.assertEqual(app.sent_audio, [])

    def test_no_tap_while_holding(self):
        app = Fake()
        app.on_press()
        app._rec_t0 -= 2.0
        self.assertFalse(app.toggle_talk())
        self.assertIsNone(app._tap)

    def test_paused_does_nothing(self):
        app = Fake()
        app.paused = True
        self.assertFalse(app.toggle_talk())
        self.assertEqual(app.recorder.starts, 0)


class WiringTests(unittest.TestCase):
    def test_plugins_and_bindings(self):
        self.assertIn("taptalk", main.PLUGINS)
        self.assertIn("filler", main.PLUGINS)
        src = Path(main.__file__).read_text(encoding="utf-8")
        self.assertIn("on_tap=self._tap_fn()", src)

    def test_composer_mic(self):
        qml = (ROOT / "merope" / "ui" / "qml" / "components" / "chat" / "Composer.qml").read_text(encoding="utf-8")
        self.assertIn("signal talk()", qml)
        self.assertIn('"mic"', qml)
        chat = (ROOT / "merope" / "ui" / "qml" / "pages" / "Chat.qml").read_text(encoding="utf-8")
        self.assertIn("page.chat.talk()", chat)

    def test_defaults(self):
        import json
        d = json.loads((ROOT / "config.default.json").read_text(encoding="utf-8"))["voice"]
        self.assertTrue(d["tap_to_talk"])
        self.assertEqual(d["tap_silence_s"], 1.6)
        self.assertEqual(d["tap_max_s"], 60)


if __name__ == "__main__":
    unittest.main()
