"""Fakes for the dictation tests (test_dictation_context, test_secure_field, test_learned_corrections)."""
import sys
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from merope import dictation, winput  # noqa: E402


class FakeFx:
    def __init__(self):
        self.chips = []

    def level(self, v):
        pass

    def dictation_live(self, text):
        self.chips.append(text)


class FakeSTT:
    def __init__(self, text="hello there friend"):
        self.text = text

    def transcribe(self, audio, initial_prompt=None):
        return self.text


class FakeRec:
    def __init__(self):
        self.started = 0
        self.stopped = 0

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1
        return np.zeros(16000, dtype=np.float32)

    def peek(self, max_s=None):
        return np.zeros(16000, dtype=np.float32)


class FakeApp:
    def __init__(self, cfg=None, provider=True, reply=None):
        self.cfg = {"dictation": dict(cfg or {}, consented=True)}
        self.stt = FakeSTT()
        self.fx = FakeFx()
        self.turn_id = 0
        self.provider = object() if provider else None
        self.reply = reply
        self.states, self.logs, self.spoken, self.prompts = [], [], [], []
        self.saved = 0

    def set_state(self, s, label=""):
        self.states.append(s)

    def log(self, who, text):
        self.logs.append((who, text))

    def speak(self, text, **kw):
        self.spoken.append(text)

    def earcon(self, name):
        pass

    def save_config(self):
        self.saved += 1

    def complete(self, system, text, max_chars=0):
        self.prompts.append((system, text))
        return self.reply if self.reply is not None else text


def make(cfg=None, **kw):
    app = FakeApp(cfg, **kw)
    d = dictation.Dictation(app)
    d.rec = FakeRec()
    return app, d


def patch_winput(field=None, fg=None, paste_ok=True, text_after=None):
    """Patch merope.winput's OS calls. field: the focused_field() result (a dict, or a callable)."""
    fg = fg or {"hwnd": 101, "title": "Example", "pid": 4242}
    pasted = []

    def focused_field(before_chars=200, want_before=True):
        f = field(want_before) if callable(field) else dict(field or {})
        if not want_before:
            f.pop("before", None)
        return f

    def paste_text(text, hwnd=None, **kw):
        pasted.append((text, hwnd))
        return {"ok": paste_ok, "error": None if paste_ok else "nope", "window": fg["title"]}

    ps = [mock.patch.object(winput, "focused_field", focused_field),
          mock.patch.object(winput, "foreground", lambda: dict(fg)),
          mock.patch.object(winput, "focus_window", lambda h, timeout_s=0.6: True),
          mock.patch.object(winput, "paste_text", paste_text),
          mock.patch.object(winput, "record_insert", lambda *a, **k: None),
          mock.patch.object(winput, "is_own_window", lambda info: False),
          mock.patch.object(winput, "set_text", lambda *a, **k: True),
          mock.patch.object(winput, "focused_text", lambda max_chars=20000: text_after)]
    return ps, pasted


class Patched:
    def __init__(self, ps):
        self.ps = ps

    def __enter__(self):
        for p in self.ps:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.ps):
            p.stop()
