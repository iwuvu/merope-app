"""Always-open mic (wake.mic_mode "open"), hold-to-mute, and the wake word tool (merope/wake.py)."""
import time
import unittest

import numpy as np

from merope import wake as W


class Stt:
    def __init__(self):
        self.next = ""

    def transcribe(self, audio, initial_prompt=None):
        return self.next


class App:
    def __init__(self, mode="open"):
        self.cfg = {"wake": {"mic_mode": mode, "secret_enabled": True, "secret_word": "pineapple"}}
        self.stt = Stt()
        self.need_mic = False
        self.turns = []
        self.history = []

    def ui(self, fn, *a):
        fn(*a)

    def emit(self, *a, **k):
        pass

    def earcon(self, *a):
        pass

    def cancel(self):
        pass

    def on(self, *a):
        pass


class Spot:
    desc = "fake"
    model = object()

    def __init__(self, app):
        self.app = app

    def transcribe(self, audio, prompt=None):
        return self.app.stt.next


def seg(s=1.5):
    return W.Segment(np.zeros(int(16000 * s), np.float32), s, 0.3, time.perf_counter(), -30.0)


class OpenMic(unittest.TestCase):
    def setUp(self):
        self.app = App("open")
        self.lst = W.Listener(self.app, spotter=Spot(self.app), threaded=False)
        self.lst.on_turn = lambda text, s, stt: self.app.turns.append(text)

    def say(self, text):
        self.app.stt.next = text
        self.lst.handle(seg())

    def test_everything_is_a_turn_without_a_name(self):
        self.say("what's the weather like tomorrow")
        self.say("yes")
        self.assertEqual(self.app.turns, ["what's the weather like tomorrow", "yes"])

    def test_noise_and_hallucinations_dropped(self):
        for t in ("Thank you.", "Thanks for watching!", "um", "...", ""):
            self.say(t)
        self.assertEqual(self.app.turns, [])

    def test_hold_key_mutes(self):
        self.lst._on_ptt(down=True)
        self.assertEqual(self.lst.pause_reason(), "muted")
        self.say("this should not be heard")
        self.assertEqual(self.app.turns, [])
        self.assertFalse(self.lst.state()["on"])
        self.lst._on_ptt(down=False)
        self.say("now I'm back")
        self.assertEqual(self.app.turns, ["now I'm back"])

    def test_push_mode_needs_word(self):
        self.app.cfg["wake"]["mic_mode"] = "push"
        self.say("what's the weather like tomorrow")
        self.assertEqual(self.app.turns, [])
        self.lst._on_ptt(down=True)
        self.assertEqual(self.lst.pause_reason(), "push_to_talk")

    def test_stop_listening_goes_back_to_push(self):
        self.say("stop listening")
        self.assertEqual(self.app.cfg["wake"]["mic_mode"], "push")
        self.assertEqual(self.app.turns, [])

    def test_prompt_and_tools(self):
        self.assertIn("always open", W.prompt_line(self.app))
        self.assertEqual(W.set_mic_mode(self.app, "loud"), "error: mode is push or open")
        self.assertEqual(W.set_secret_word(self.app, "Peek a boo"), "")
        self.assertEqual(self.app.cfg["wake"]["secret_word"], "peek a boo")
        self.assertIn("peek a boo", W.prompt_line(self.app))


if __name__ == "__main__":
    unittest.main()
