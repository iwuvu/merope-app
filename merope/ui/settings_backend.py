"""Merope's own Settings sub-pages (builder B): Models, Voice, Microphone, Dictation, Shortcuts, Cursor,
Privacy & data, About. register(app) is called by merope.ui.create_shell after the plugins registered theirs
(General comes from extras.py, Agents/Routines/Integrations from jobs.py, Proactive from proactive.py).

Live apply (ConfigBridge hooks, merope/ui/bridge.py -> apply_live):
    tts.kokoro_voice / speed / volume      Speaker.set_voice / set_speed / set_volume (no restart)
    tts.engine                             needs a restart (the page shows a chip)
    audio.input_device                     Recorder.device (push-to-talk and dictation)
    audio.output_device                    Speaker.set_device (+ overlay sounds when overlay.sounds_follow_output)
    stt.language                           Transcriber.language;  stt.model / stt.device need a restart
    ui.capturable                          also the overlay windows (fx config capturable)
    ui.show_in_taskbar                     the main window's taskbar button
"""
import platform
import threading
import shutil
import traceback
from pathlib import Path

from PySide6.QtCore import Property, QObject, Signal, Slot

from ..config import ROOT
from . import voices as _voices
from .audio_backend import AudioBackend
from .keys_backend import KeysBackend
from .providers_backend import ProvidersBackend, watch_provider

DATA = ROOT / "data"

# (id, title, subtitle, qml, icon, backend factory name)
PAGES = [
    ("models", "Models", "Which AI answers you, and how it sees your screen", "Models.qml", "model"),
    ("voice", "Voice", "How Merope sounds, and what it shows while it talks", "Voice.qml", "volume"),
    ("microphone", "Microphone", "Which mic Merope listens to", "Microphone.qml", "mic"),
    ("dictation", "Dictation", "Speak into any text field", "Dictation.qml", "dictation"),
    ("shortcuts", "Shortcuts", "The keys you hold and press", "Shortcuts.qml", "keyboard"),
    ("cursor", "Cursor", "Merope's star, its colour and its drawings", "Cursor.qml", "cursor"),
]
TAIL_PAGES = [
    ("privacy", "Privacy & approvals", "What Merope keeps, and what she may do without asking", "Privacy.qml",
     "privacy"),
    ("about", "About", "Versions, models and logs", "About.qml", "about"),
]
DEFAULTS = {  # settings Merope's pages add (read with these defaults everywhere)
    "overlay.captions": True, "overlay.cursor_updates": True, "overlay.earcons": True, "overlay.volume": 1.0,
    "overlay.hide_cursor": False, "overlay.shake_detach": True, "overlay.highlight": True,
    "overlay.hand_font": False, "overlay.ink_style": "clean", "overlay.sounds_follow_output": False, "tts.speed": 1.0, "tts.volume": 1.0,
    "audio.input_device": "", "audio.output_device": "", "ui.show_in_taskbar": True, "dictation.cleanup": True,
    "voice.barge_in": True, "voice.first_sound": True, "voice.backchannels": False, "voice.tap_to_talk": True,
}


def cfg_get(cfg: dict, key: str, default=None):
    node = cfg
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return DEFAULTS.get(key, default) if default is None else default
        node = node[part]
    return node


# ================================================================================================ live apply
def apply_tts(app):
    sp = getattr(app, "speaker", None)
    if sp is None:
        return
    t = app.cfg.get("tts", {})
    for fn, key, conv in (("set_voice", "kokoro_voice", str), ("set_speed", "speed", float),
                          ("set_volume", "volume", float)):
        if key in t and hasattr(sp, fn):
            try:
                getattr(sp, fn)(conv(t[key]))
            except (TypeError, ValueError):
                pass
    if t.get("edge_voice") and hasattr(sp, "edge_voice"):
        sp.edge_voice = str(t["edge_voice"])   # the online voice (engine "edge"), live
    for k in ("eleven_voice", "eleven_model"):   # ElevenLabs (engine "eleven"), live
        if k in t and hasattr(sp, k):
            setattr(sp, k, str(t[k] or ""))
    if hasattr(sp, "set_device"):
        sp.set_device(app.cfg.get("audio", {}).get("output_device") or None)


def apply_mic(app):
    name = app.cfg.get("audio", {}).get("input_device") or None
    rec = getattr(app, "recorder", None)
    if rec is not None:
        rec.device = name
    d = getattr(app, "plugins", {}).get("dictation")
    drec = getattr(getattr(d, "_d", None), "rec", None) if d is not None else None
    if drec is not None:
        drec.device = name


def apply_taskbar(app):
    """Show or hide the main window's taskbar button (WS_EX_APPWINDOW vs WS_EX_TOOLWINDOW)."""
    shell = getattr(app, "shell", None)
    if shell is None or shell.main is None or not getattr(shell, "native", False):
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        hwnd = int(shell.main.winId())
        show = bool(cfg_get(app.cfg, "ui.show_in_taskbar"))
        ex = u.GetWindowLongW(hwnd, -20)
        new = (ex | 0x40000) & ~0x80 if show else (ex | 0x80) & ~0x40000
        if new != ex:
            visible = shell.main.isVisible()
            if visible:
                u.ShowWindow(hwnd, 0)
            u.SetWindowLongW(hwnd, -20, new)
            if visible:
                u.ShowWindow(hwnd, 5)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


def apply_live(app, key: str):
    """ConfigBridge hook for tts.*, audio.*, stt.*, ui.capturable and ui.show_in_taskbar (GUI thread)."""
    if key.startswith("tts."):
        apply_tts(app)
    elif key == "audio.input_device":
        apply_mic(app)
    elif key == "audio.output_device":
        apply_tts(app)
        if cfg_get(app.cfg, "overlay.sounds_follow_output"):
            app.apply_settings()
    elif key == "stt.language":
        stt = getattr(app, "stt", None)
        if stt is not None:
            stt.language = app.cfg.get("stt", {}).get("language") or None
    elif key == "ui.capturable":
        app.apply_settings()
    elif key == "ui.show_in_taskbar":
        apply_taskbar(app)


def caption_timing(app):
    """Captions reveal word by word over the line's real audio length (Speaker.on_play -> fx op caption)."""
    sp = getattr(app, "speaker", None)
    fx = getattr(app, "fx", None)
    if sp is None or fx is None or not hasattr(sp, "on_play"):
        return
    sp.on_play = lambda text, seconds: fx.send(op="caption", text=text, dur=round(float(seconds), 2))


# ================================================================================================ backends
class VoiceBackend(AudioBackend):
    """Voice page: voice tiles + the output part of AudioBackend."""
    voicesChanged = Signal()

    def _get_voices(self):
        sp = getattr(self.app, "speaker", None)
        avail = sp.voices() if sp is not None and hasattr(sp, "voices") else []
        return _voices.voice_list(avail)

    voices = Property("QVariantList", _get_voices, notify=voicesChanged)

    def _get_engine(self):
        sp = getattr(self.app, "speaker", None)
        return getattr(sp, "desc", "") if sp is not None else ""

    engineDesc = Property(str, _get_engine, constant=True)

    def _get_kokoro(self):
        sp = getattr(self.app, "speaker", None)
        return sp is None or getattr(sp, "kokoro", None) is not None

    kokoroReady = Property(bool, _get_kokoro, constant=True)

    # ---- ElevenLabs (merope/eleven.py): the account's voices and this month's characters, fetched off the GUI thread
    elevenChanged = Signal()
    _elevenDone = Signal(object, object, str)

    def _eleven_state(self):
        if not hasattr(self, "_el"):
            self._el = {"voices": [], "usage": "", "error": "", "busy": False}
            self._elevenDone.connect(self._eleven_done)
        return self._el

    def _get_el_voices(self):
        return self._eleven_state()["voices"]

    def _get_el_usage(self):
        return self._eleven_state()["usage"]

    def _get_el_error(self):
        return self._eleven_state()["error"]

    def _get_el_busy(self):
        return self._eleven_state()["busy"]

    def _get_el_key(self):
        from .. import eleven
        eleven.forget_key()
        return bool(eleven.get_key())

    elevenVoices = Property("QVariantList", _get_el_voices, notify=elevenChanged)
    elevenUsage = Property(str, _get_el_usage, notify=elevenChanged)
    elevenError = Property(str, _get_el_error, notify=elevenChanged)
    elevenBusy = Property(bool, _get_el_busy, notify=elevenChanged)
    elevenHasKey = Property(bool, _get_el_key, notify=elevenChanged)

    @Slot()
    def refreshEleven(self):  # noqa: N802
        st = self._eleven_state()
        if st["busy"]:
            return
        st["busy"] = True
        self.elevenChanged.emit()

        def work():
            from .. import eleven
            eleven.forget_key()
            try:
                vs = eleven.voices()
                u = eleven.usage()
                self._elevenDone.emit(vs, u, "" if eleven.get_key() else "Add your ElevenLabs API key first.")
            except Exception as e:  # noqa: BLE001
                self._elevenDone.emit([], {}, str(e))
        threading.Thread(target=work, daemon=True, name="eleven-voices").start()

    def _eleven_done(self, vs, u, err):
        st = self._eleven_state()
        st.update(voices=list(vs or []), error=err, busy=False,
                  usage=(f"{u['used']:,} of {u['limit']:,} characters used this month" + (f" across {u['accounts']} accounts" if u.get("accounts", 1) > 1 else "") if u and u.get("limit") else ""))
        t = self.app.cfg.setdefault("tts", {})
        if vs and not t.get("eleven_voice"):   # first time: pick the first voice so it just works
            t["eleven_voice"] = vs[0]["id"]
            try:
                self.app.save_config()
            except Exception:  # noqa: BLE001
                pass
            apply_tts(self.app)
        self.elevenChanged.emit()

    @Slot(str)
    def previewEleven(self, voice_id):  # noqa: N802
        sp = getattr(self.app, "speaker", None)
        if sp is not None and hasattr(sp, "say"):
            sp.say("Hi, I'm Merope. This is how I sound.", voice=voice_id)


def _chat_dir(app) -> Path:
    store = getattr(app, "chats", None)
    folder = getattr(store, "folder", None)
    return Path(folder) if folder else DATA / "chats"


class PrivacyBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        app.config_bridge.changed.connect(lambda k: k.startswith(("tools", "permissions")) and self.changed.emit())

    # ------------------------------------------------------------------ permissions (merope/guard.py)
    def _guard(self):
        from ..guard import Guard
        reg = getattr(self.app, "tools", None)
        try:
            g = getattr(reg, "guard", None) if reg is not None else None
        except Exception:  # noqa: BLE001
            g = None
        if not isinstance(g, Guard):
            g = getattr(self, "_own_guard", None) or Guard(self.app, DATA)
            self._own_guard = g
        return g

    def _get_audit(self):
        from datetime import datetime
        from ..guard import CATEGORIES, read_audit
        rows = []
        for e in reversed(read_audit(getattr(self._guard(), "data", DATA))):
            try:
                when = datetime.fromtimestamp(float(e.get("time", 0))).strftime("%d %b %H:%M")
            except (TypeError, ValueError, OSError):
                when = ""
            backups = [b for b in e.get("backups") or [] if isinstance(b, dict) and Path(b.get("backup", "")).is_file()]
            rows.append({"id": str(e.get("id", "")), "when": when, "tool": str(e.get("tool", "")),
                         "summary": str(e.get("summary", "")), "via": str(e.get("via", "")),
                         "category": CATEGORIES.get(e.get("category"), str(e.get("category", ""))),
                         "undo": str(e.get("undo", "")) if backups else "", "canRestore": bool(backups)})
        return rows

    auditLog = Property("QVariantList", _get_audit, notify=changed)

    def _get_categories(self):
        from ..guard import CATEGORIES
        over = (self.app.cfg.get("permissions", {}) or {}).get("overrides", {}) or {}
        keys = ("delete", "overwrite", "install", "system", "network", "processes", "programs", "commands",
                "typing", "send", "jobs")
        return [{"key": k, "title": CATEGORIES[k], "ask": over.get(k) == "ask"} for k in keys]

    categories = Property("QVariantList", _get_categories, notify=changed)

    def _get_backups(self):
        return str(getattr(self._guard(), "data", DATA) / "backups")

    backupsFolder = Property(str, _get_backups, notify=changed)

    @Slot(str, bool)
    def setAskFirst(self, key, on):  # noqa: N802
        perms = self.app.cfg.setdefault("permissions", {})
        over = perms.setdefault("overrides", {})
        if on:
            over[key] = "ask"
        else:
            over.pop(key, None)
        self.app.config_bridge.notify("permissions.overrides")
        self.app.config_bridge._save.start()
        self.changed.emit()

    @Slot()
    def clearAudit(self):  # noqa: N802
        self._guard().clear_audit()
        self.changed.emit()

    @Slot(str)
    def restore(self, entry_id):
        res = self._guard().restore(entry_id)
        ok = not res.startswith("error")
        self.app.bridge.toast(("Restored the earlier version." if ok else res.removeprefix("error: ").capitalize()),
                              "success" if ok else "danger")
        self.changed.emit()

    @Slot()
    def openBackups(self):  # noqa: N802
        p = Path(self._get_backups())
        p.mkdir(parents=True, exist_ok=True)
        self.app.bridge.openPath(str(p))

    def _tool_title(self, name):
        tools = getattr(getattr(self.app, "tools", None), "tools", {}) or {}
        t = tools.get(name)
        desc = getattr(t, "desc", "") or getattr(t, "description", "") if t is not None else ""
        return name.replace("_", " ").capitalize(), str(desc)

    def _get_allowed(self):
        allowed = self.app.cfg.get("tools", {}).get("always_allow", {}) or {}
        out = []
        for name, on in sorted(allowed.items()):
            if on:
                title, desc = self._tool_title(name)
                out.append({"name": name, "title": title, "desc": desc})
        return out

    alwaysAllowed = Property("QVariantList", _get_allowed, notify=changed)

    @Slot(str)
    def revoke(self, name):
        allowed = self.app.cfg.get("tools", {}).get("always_allow", {})
        if name in allowed:
            allowed.pop(name, None)
            self.app.config_bridge.notify("tools.always_allow")
            self.app.config_bridge._save.start()
            self.changed.emit()

    @Slot()
    def revokeAll(self):  # noqa: N802
        if self.app.cfg.get("tools", {}).get("always_allow"):
            self.app.cfg["tools"]["always_allow"] = {}
            self.app.config_bridge.notify("tools.always_allow")
            self.app.config_bridge._save.start()
            self.changed.emit()
            self.app.bridge.toast("Merope will ask again before those actions.", "info")

    def _get_chats(self):
        store = getattr(self.app, "chats", None)
        if store is not None and hasattr(store, "index"):
            return len(store.index)
        d = _chat_dir(self.app)
        return len(list(d.glob("*.json"))) if d.is_dir() else 0

    chatCount = Property(int, _get_chats, notify=changed)

    @Slot()
    def clearChats(self):  # noqa: N802
        store = getattr(self.app, "chats", None)
        try:
            if store is not None and hasattr(store, "clear_all"):
                store.clear_all()
            else:
                d = _chat_dir(self.app)
                for f in d.glob("*.json") if d.is_dir() else []:
                    f.unlink(missing_ok=True)
            self.app.bridge.toast("Chat history cleared.", "info")
        except OSError as e:
            self.app.bridge.toast(f"Couldn't clear it: {e}", "danger")
        self.changed.emit()

    def _get_memories(self):
        try:
            import json
            p = DATA / "memory" / "log.json"   # the two-tier log (merope/memory_profile.py)
            if not p.exists():
                p = DATA / "memory.json"
            return len(json.loads(p.read_text(encoding="utf-8"))) if p.exists() else 0
        except (OSError, ValueError):
            return 0

    memoryCount = Property(int, _get_memories, notify=changed)

    def _get_data(self):
        return str(DATA)

    dataFolder = Property(str, _get_data, constant=True)

    @Slot()
    def refresh(self):
        self.changed.emit()


class AboutBackend(QObject):
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        app.config_bridge.changed.connect(lambda k: k.startswith(("provider", "tts", "stt")) and self.changed.emit())

    def _get_info(self):
        import PySide6
        from ..providers import settings_for
        cfg = self.app.cfg
        name = cfg.get("provider", "Local (Ollama)")
        try:
            model = settings_for(cfg, name).get("model", "")
        except Exception:  # noqa: BLE001
            model = ""
        sp = getattr(self.app, "speaker", None)
        stt = getattr(self.app, "stt", None)
        s = cfg.get("stt", {})
        return {
            "version": _version(), "python": platform.python_version(), "qt": PySide6.__version__,
            "windows": platform.version(), "provider": name, "model": model or "default",
            "voice": getattr(sp, "desc", "") or f"kokoro ({cfg.get('tts', {}).get('kokoro_voice', '')}), not loaded",
            "stt": getattr(stt, "desc", "") or f"{s.get('model', 'large-v3-turbo')} ({s.get('device', 'auto')}), not loaded",
            "claudeCli": bool(shutil.which("claude")), "log": str(_log_path()), "root": str(ROOT),
        }

    info = Property("QVariantMap", _get_info, notify=changed)

    @Slot()
    def openLog(self):  # noqa: N802
        p = _log_path()
        if not p.exists():
            self.app.bridge.toast("There's no log file yet. Merope logs to data\\merope.log when it starts at login.",
                                  "info")
            return
        self.app.bridge.openPath(str(p))


def _log_path() -> Path:
    """The log the running app writes: the newest of merope.log (started at login) and run.log (started from a
    terminal), so a stale one-line merope.log never hides the live run.log."""
    found = []
    for name in ("merope.log", "run.log"):
        p = DATA / name
        try:
            found.append((p.stat().st_mtime, p))
        except OSError:
            continue
    return max(found)[1] if found else DATA / "merope.log"


def _version() -> str:
    try:
        from importlib.metadata import version
        return version("merope")
    except Exception:  # noqa: BLE001
        return "0.9 (source)"


# ================================================================================================ register
def register(app):
    """Add Merope's settings sub-pages and the live-apply wiring. Idempotent."""
    if getattr(app, "_settings_b_registered", False):
        return
    app._settings_b_registered = True
    factories = {
        "models": lambda a: ProvidersBackend(a), "voice": lambda a: VoiceBackend(a),
        "microphone": lambda a: AudioBackend(a), "dictation": None, "shortcuts": lambda a: KeysBackend(a),
        "cursor": None, "privacy": lambda a: PrivacyBackend(a), "about": lambda a: AboutBackend(a),
    }
    ids = app.pages.ids("settings")
    after = "general" if "general" in ids else None
    for pid, title, sub, qml, icon in PAGES:
        app.pages.add_settings_page(pid, title, sub, qml, None, factories[pid], after, icon)
        after = pid
    def tail():  # Privacy and About stay last, also after pages plugins add later (re-adding moves them)
        for pid, title, sub, qml, icon in TAIL_PAGES:
            app.pages.add_settings_page(pid, title, sub, qml, None, factories[pid], None, icon)
    tail()
    app.ui(tail)
    app.config_bridge.add_hook("ptt_hold_delay_s", lambda key: getattr(app, "recorder", None) and app.bind_keys())
    watch_provider(app)
    caption_timing(app)
    if hasattr(app, "on_fx_event"):  # tray "Replay the tour" (fx emits tray_tour)
        app.on_fx_event(lambda ev: ev.get("event") == "tray_tour" and app.ui(app.bridge.replayTour))
    apply_tts(app)
    apply_mic(app)
    try:
        app.apply_settings()   # the overlay gets every overlay.* setting once at startup
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    app.ui(apply_taskbar, app)  # after the shell exists

