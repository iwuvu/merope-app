"""Backends behind Merope's settings pages (builder B). Offscreen; never writes config.json or secrets.bin.

    .venv\\Scripts\\python -m unittest tests.test_ui_settings -v

Covers: Models (load / collect / save with a temp config, a fake secrets store, voice-switch watching),
Shortcuts conflict logic and assign/reset, audio device listing + mic test with a fake sounddevice, the live
apply hooks (tts / audio / stt), voices, settings page order, and the overlay's new ops (captions, config gates,
job notes) in a subprocess (QWidget needs a QApplication; the smoke tests own a QGuiApplication).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402

from merope import audio  # noqa: E402
from merope.ui import create_shell, make_qt_app  # noqa: E402
from merope.ui import keys_backend as kb  # noqa: E402
from merope.ui import providers_backend as pb  # noqa: E402
from merope.ui import settings_backend as sb  # noqa: E402
from merope.ui import voices  # noqa: E402
from merope.ui.preview import make_app  # noqa: E402


def pump(ms=50, until=None, timeout=3.0):
    end = time.time() + timeout
    while True:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        if until is None or until() or time.time() > end:
            return


class FakeSecrets:
    def __init__(self):
        self.store = {}

    def get_key(self, pid):
        return self.store.get(pid, "")

    def set_key(self, pid, key):
        if key:
            self.store[pid] = key
        else:
            self.store.pop(pid, None)


class TempApp:
    """cfg + save_config into a temp file (never the user's config.json)."""

    def __init__(self, cfg, path):
        self.cfg, self.path, self.reloads = cfg, path, 0

    def save_config(self):
        self.path.write_text(json.dumps(self.cfg), encoding="utf-8")

    def reload_provider(self):
        self.reloads += 1


# ================================================================================================ providers
class Providers(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "config.json"
        base = json.loads((ROOT / "config.json").read_text(encoding="utf-8")) if (ROOT / "config.json").exists() else {}
        base.setdefault("providers", {})
        self.app = TempApp(base, self.path)
        self.sec = FakeSecrets()

    def tearDown(self):
        self.tmp.cleanup()

    def test_form_for_each_preset(self):
        for name in pb.PRESETS:
            f = pb.form_for(self.app.cfg, name, self.sec)
            self.assertEqual(f["name"], name)
            self.assertEqual(f["baseEditable"], f["kind"] == "openai")
            if f["kind"] in ("anthropic", "claude_cli"):
                self.assertEqual(f["effortField"], "effort")
                self.assertIn("low", f["efforts"])
        self.assertTrue(pb.form_for(self.app.cfg, "OpenAI", self.sec)["keyEditable"])
        self.assertFalse(pb.form_for(self.app.cfg, "Local (Ollama)", self.sec)["keyEditable"])
        self.assertTrue(pb.form_for(self.app.cfg, "Claude subscription (Claude Code)", self.sec)["staticModels"])

    def test_collect_overrides_and_key(self):
        name, over = pb.collect(self.app.cfg, "OpenRouter", {"model": " qwen/x ", "baseUrl": "https://o/v1",
                                                             "key": "sk-1"}, self.sec)
        self.assertEqual(over, {"model": "qwen/x", "base_url": "https://o/v1"})
        self.assertEqual(self.sec.store, {"openrouter": "sk-1"})
        _, over = pb.collect(self.app.cfg, "Anthropic (Claude API)", {"model": "m", "effort": "high", "key": ""},
                             self.sec)
        self.assertEqual(over, {"model": "m", "effort": "high"})
        pb.collect(self.app.cfg, "Local (Ollama)", {"model": "a", "key": "ignored"}, self.sec)
        self.assertNotIn("ollama", self.sec.store)

    def test_save_provider_writes_temp_config(self):
        msg = pb.save_provider(self.app, "Local (Ollama)", {"model": "llava", "baseUrl": "http://h:1/v1"}, self.sec,
                               reload=False)
        self.assertIn("Local (Ollama)", msg)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["provider"], "Local (Ollama)")
        self.assertEqual(saved["providers"]["Local (Ollama)"]["model"], "llava")
        self.assertEqual(saved["providers"]["Local (Ollama)"]["base_url"], "http://h:1/v1")
        self.assertEqual(pb.current_of(self.app.cfg)["model"], "llava")


# ================================================================================================ keys
class Keys(unittest.TestCase):
    def test_overlaps(self):
        self.assertTrue(kb.overlaps("ctrl", "right ctrl"))
        self.assertTrue(kb.overlaps("Control", "left ctrl"))
        self.assertFalse(kb.overlaps("left ctrl", "right ctrl"))
        self.assertTrue(kb.overlaps("ctrl+shift+m", "shift+ctrl+m"))
        self.assertFalse(kb.overlaps("ctrl", "ctrl+c"))
        self.assertFalse(kb.overlaps("f8", "f9"))
        self.assertTrue(kb.overlaps("escape", "esc"))

    def test_find_conflict(self):
        cur = {"push_to_talk": "ctrl", "stop": "esc", "dictation": "f8"}
        self.assertEqual(kb.find_conflict(cur, "dictation", "right ctrl"), "push_to_talk")
        self.assertIsNone(kb.find_conflict(cur, "dictation", "f9"))
        self.assertIsNone(kb.find_conflict(cur, "push_to_talk", "right ctrl"))  # itself


# ================================================================================================ audio
class FakeStream:
    def __init__(self, callback=None, device=None, **kw):
        self.callback, self.device, self.started, self.closed = callback, device, False, False

    def start(self):
        self.started = True
        self.callback(np.full((800, 1), 0.2, np.float32), 800, None, None)

    def stop(self):
        pass

    def close(self):
        self.closed = True


class FakeSD:
    class default:  # noqa: N801
        device = (1, 3)

    def __init__(self):
        self.streams = []

    def query_devices(self):
        return [
            {"name": "Mic A (MME)", "hostapi": 0, "max_input_channels": 2, "max_output_channels": 0},
            {"name": "Headset Mic", "hostapi": 1, "max_input_channels": 1, "max_output_channels": 0},
            {"name": "Webcam Mic", "hostapi": 1, "max_input_channels": 1, "max_output_channels": 0},
            {"name": "Speakers", "hostapi": 1, "max_input_channels": 0, "max_output_channels": 2},
            {"name": "Headset Mic", "hostapi": 1, "max_input_channels": 1, "max_output_channels": 0},
        ]

    def InputStream(self, **kw):  # noqa: N802
        s = FakeStream(**kw)
        self.streams.append(s)
        return s


class Audio(unittest.TestCase):
    def test_list_and_resolve(self):
        sd = FakeSD()
        ins = audio.list_devices("input", sd)
        self.assertEqual([d["name"] for d in ins], ["Headset Mic", "Webcam Mic"])  # default host API, no dupes
        self.assertTrue(ins[0]["default"])
        self.assertEqual([d["name"] for d in audio.list_devices("output", sd)], ["Speakers"])
        self.assertEqual(audio.resolve_device("Webcam Mic", "input", sd), 2)
        self.assertEqual(audio.resolve_device("Webcam", "input", sd), 2)
        self.assertIsNone(audio.resolve_device("", "input", sd))
        self.assertIsNone(audio.resolve_device("Gone", "input", sd))


# ================================================================================================ Qt-backed
class FakeSpeaker:
    def __init__(self):
        self.voice, self.speed, self.volume, self.device, self.said = "af_heart", 1.0, 1.0, None, []
        self.on_play = None
        self.kokoro = object()
        self.desc = "kokoro (af_heart)"

    def set_voice(self, v):
        self.voice = v

    def set_speed(self, v):
        self.speed = v

    def set_volume(self, v):
        self.volume = v

    def set_device(self, d):
        self.device = d

    def voices(self):
        return ["af_heart", "bm_george", "jf_alpha"]

    def say(self, t, on_start=None):
        self.said.append(t)

    def interrupt(self):
        pass


class FakeRecorder:
    device = None
    _stream = None


class FakeStt:
    language = None
    desc = "small on cpu"


class QtBacked(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = make_qt_app()
        cls.app = make_app()
        cls.app.speaker = FakeSpeaker()
        cls.app.recorder = FakeRecorder()
        cls.app.stt = FakeStt()
        cls.shell = create_shell(cls.app, native=False)
        pump(100)

    def test_page_order(self):
        ids = self.app.pages.ids("settings")
        self.assertEqual(ids[0], "general")
        core = ["models", "voice", "microphone", "dictation", "shortcuts", "cursor"]
        # builders' own pages may sit between the core ones (Island & window, Companions after Voice)
        self.assertEqual([i for i in ids if i in core], core)
        self.assertLess(ids.index("models"), ids.index("cursor"))
        if "companions" in ids:
            self.assertEqual(ids.index("companions"), ids.index("voice") + 1)
        self.assertEqual(ids[-2:], ["privacy", "about"])

    def test_sections(self):
        secs = self.app.pages._get_sections()
        ids = [s["id"] for s in secs]
        self.assertEqual(ids[0], "general")
        self.assertLessEqual(len(secs), 10)
        self.assertEqual(ids[-3:], ["privacy", "shortcuts", "about"])
        listening = next(s for s in secs if s["id"] == "listening")
        self.assertEqual(listening["pages"][:1], ["voice"])
        self.assertIn("microphone", listening["pages"])
        every = [p for s in secs for p in s["pages"]]
        self.assertEqual(sorted(every), sorted(self.app.pages.ids("settings")))   # no page lost

    def test_old_ids_and_section_ids_route(self):
        reg = self.app.pages
        self.assertEqual(reg.resolve_settings("voice"), "voice")            # an old page id is still a page
        self.assertEqual(reg.resolve_settings("listening"), "voice")        # a section opens its first page
        self.assertEqual(reg.resolve_settings("look"), "cursor")
        self.assertEqual(reg.resolve_settings("permissions"), "privacy")    # alias
        self.assertEqual(reg.resolve_settings("nope"), "")
        self.assertEqual(reg.section_of("microphone")["title"], "Voice & listening")

    def test_section_ids_open_in_qml(self):
        from PySide6.QtCore import QObject
        self.app.open_page("settings/look")
        page = None
        for _ in range(20):
            pump(30)
            page = self.shell.main.findChild(QObject, "settingsPage")
            if page is not None and page.property("currentSub") == "cursor":
                break
        self.assertIsNotNone(page)
        self.assertEqual(page.property("currentSub"), "cursor")
        tabs = self.shell.main.findChild(QObject, "settingsTabs")
        self.assertTrue(tabs.property("shown"))   # Look & cursor holds Cursor and Island & window

    def test_live_apply_hooks(self):
        cb = self.app.config_bridge
        cb.set("tts.speed", 1.25)
        cb.set("tts.kokoro_voice", "bm_george")
        cb.set("audio.input_device", "Desk Mic")
        cb.set("stt.language", "de")
        pump(50, until=lambda: self.app.stt.language == "de")
        self.assertEqual(self.app.speaker.speed, 1.25)
        self.assertEqual(self.app.speaker.voice, "bm_george")
        self.assertEqual(self.app.recorder.device, "Desk Mic")
        self.assertEqual(self.app.stt.language, "de")
        cb.set("audio.output_device", "Speakers")
        pump(50, until=lambda: self.app.speaker.device == "Speakers")
        self.assertEqual(self.app.speaker.device, "Speakers")

    def test_caption_timing_hook(self):
        sb.caption_timing(self.app)
        self.app.fx.sent.clear()
        self.app.speaker.on_play("Hello there", 1.234)
        self.assertEqual(self.app.fx.sent[-1], {"op": "caption", "text": "Hello there", "dur": 1.23})

    def test_keys_backend(self):
        k = kb.KeysBackend(self.app)
        names = [i["name"] for i in k._get_items()]
        self.assertEqual(names[:4], ["push_to_talk", "quick_ask", "stop", "dictation"])   # Ask Merope after talk
        ptt = self.app.hotkey("push_to_talk")
        self.assertTrue(k.assign("dictation", ptt).startswith("Already used by"))
        self.assertEqual(k.assign("dictation", "f9"), "")
        self.assertEqual(self.app.cfg["hotkeys"]["dictation"], "f9")
        k.reset("dictation")
        self.assertEqual(self.app.cfg["hotkeys"]["dictation"], "f8")
        bound = self.app.bound
        k.resetAll()
        pump(50, until=lambda: self.app.bound > bound)
        self.assertGreater(self.app.bound, bound)

    def test_providers_backend_follows_voice_switch(self):
        b = pb.ProvidersBackend(self.app, secrets=FakeSecrets())
        hits = []
        b.currentChanged.connect(lambda: hits.append(1))
        old = self.app.cfg.get("provider")
        try:
            self.app.cfg["provider"] = "Local (Ollama)"
            self.app.reload_provider = lambda: None
            pb.watch_provider(self.app)
            self.app.reload_provider()          # what system_tools.switch_model does
            pump(50, until=lambda: hits)
            self.assertTrue(hits)
            self.assertEqual(b._get_current()["name"], "Local (Ollama)")
            self.assertEqual(b.load("")["name"], "Local (Ollama)")
        finally:
            self.app.cfg["provider"] = old
            del self.app.reload_provider

    def test_audio_backend_with_fakes(self):
        sd = FakeSD()
        a = sb.AudioBackend(self.app, sd=sd, mic_users=lambda: [r"C:#Program Files#Zoom#bin#Zoom.exe"])
        self.assertEqual([o["label"] for o in a._get_inputs()], ["Windows default", "Headset Mic", "Webcam Mic"])
        self.assertEqual(a._get_default_in(), "Headset Mic")
        self.app.cfg.setdefault("audio", {})["input_device"] = "Webcam Mic"
        self.assertEqual(a.startTest(), "")
        self.assertEqual(sd.streams[-1].device, 2)
        pump(50, until=lambda: a._get_level() > 0)
        self.assertAlmostEqual(a._get_level(), 0.2, places=3)
        a.stopTest()
        self.assertTrue(sd.streams[-1].closed)
        self.assertFalse(a._get_testing())
        a.refreshMicUsers()
        self.assertEqual(a._get_users(), ["Zoom"])

    def test_voice_backend(self):
        v = sb.VoiceBackend(self.app, sd=FakeSD(), mic_users=lambda: [])
        ids = [x["id"] for x in v._get_voices()]
        self.assertEqual(ids, ["af_heart", "bm_george"])  # English only
        v.previewVoice("bm_george")
        from merope.ui.audio_backend import TEST_LINE
        self.assertEqual(self.app.speaker.said[-1], TEST_LINE)

    def test_privacy_backend(self):
        p = sb.PrivacyBackend(self.app)
        self.app.cfg.setdefault("tools", {})["always_allow"] = {"run_command": True, "write_file": True}
        self.assertEqual(len(p._get_allowed()), 2)
        p.revoke("run_command")
        self.assertEqual(list(self.app.cfg["tools"]["always_allow"]), ["write_file"])
        p.revokeAll()
        self.assertEqual(self.app.cfg["tools"]["always_allow"], {})


class Voices(unittest.TestCase):
    def test_list(self):
        vs = voices.voice_list()
        self.assertEqual(vs[0]["id"], "af_heart")
        self.assertTrue(all(v["accent"] in ("American", "British") for v in vs))
        self.assertTrue(all(v["traits"] for v in vs))
        d = voices.describe("bm_george")
        self.assertEqual((d["name"], d["accent"], d["gender"]), ("George", "British", "Male"))


FX_SCRIPT = r'''
import os, sys, time, json
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, sys.argv[1])
from PySide6.QtWidgets import QApplication
app = QApplication([])
from merope import fx as F
fx = F.Fx(tray=False)
out = {}
fx.handle({"op": "config", "captions": True, "cursor_updates": True, "shake_detach": False, "highlight": False,
           "hide_cursor": True, "hand_font": True, "capturable": True, "device": ""})
out["gates"] = [fx.shake_detach, fx.highlight, fx.hide_cursor, F.STYLE["hand"], F.CAPTURE["on"]]
fx.canvas.hl.set_ptt(True)
out["hl_blocked"] = not fx.canvas.hl.ptt
long = " ".join(["word%d" % i for i in range(60)])
fx.handle({"op": "say", "text": long})
fx.handle({"op": "caption", "text": long, "dur": 9.0})
c = fx.caption
out["pages"] = len(c.pages)
out["max_lines"] = max(len(p) for p in c.pages)
out["reveal"] = c.reveal
out["buddy_say_bubble"] = fx.buddy.note_text
fx.handle({"op": "job", "id": "j1", "title": "Report", "state": "Working"})
fx.handle({"op": "job", "id": "j1", "title": "Report", "state": "Done"})
out["note"] = fx.buddy.note_text
fx.handle({"op": "clear"})
out["hiding"] = c.hide_t0 is not None
fx.handle({"op": "config", "captions": False})
fx.handle({"op": "say", "text": "not shown"})
out["captions_off"] = c.text != "not shown"
print(json.dumps(out))
'''


class Overlay(unittest.TestCase):
    def test_fx_ops(self):
        r = subprocess.run([sys.executable, "-c", FX_SCRIPT, str(ROOT)], capture_output=True, text=True, timeout=60,
                           cwd=str(ROOT))
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out["gates"], [False, False, True, True, True])
        self.assertTrue(out["hl_blocked"])
        self.assertGreater(out["pages"], 1)
        self.assertLessEqual(out["max_lines"], 2)
        self.assertEqual(out["reveal"], 9.0)
        self.assertEqual(out["buddy_say_bubble"], "")   # spoken lines never go to the cursor bubble
        self.assertEqual(out["note"], "Report: done")
        self.assertTrue(out["hiding"])
        self.assertTrue(out["captions_off"])


if __name__ == "__main__":
    unittest.main()
