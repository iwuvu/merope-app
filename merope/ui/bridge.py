"""Python <-> QML bridges. All QObjects here live on the GUI thread; other threads reach them through Invoker.

QML context properties (set by shell.create_shell):
    Merope    AppBridge      app state + actions (ask, cancel, openPage, speak, copy, openUrl, ...)
    Config    ConfigBridge   dotted get/set into app.cfg, debounced save, apply hooks
    Consents  ConsentQueue   approval cards (app.consent blocks a worker thread until answered)
    Pages     PageRegistry   sidebar pages and settings sub-pages registered by plugins
"""
import os
import sys
import threading
import traceback
import uuid
import webbrowser
from pathlib import Path

from PySide6.QtCore import (QCoreApplication, QEventLoop, QObject, Property, Qt, QThread, QTimer, QUrl, Signal,
                            Slot)

QML_DIR = Path(__file__).resolve().parent / "qml"


def _on_gui_thread() -> bool:
    app = QCoreApplication.instance()
    return app is not None and QThread.currentThread() == app.thread()


# ================================================================================================ Invoker
class Invoker(QObject):
    """`invoker(fn, *args)` runs fn(*args) on the thread that owns the invoker (the GUI thread), in call order per
    calling thread. Safe from any thread, also before the event loop starts (calls wait in the queue)."""
    _call = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._call.connect(self._run, Qt.QueuedConnection)

    def __call__(self, fn, *args, **kw):
        self._call.emit((fn, args, kw))

    @Slot(object)
    def _run(self, job):
        fn, args, kw = job
        try:
            fn(*args, **kw)
        except Exception:  # noqa: BLE001 - one bad UI call must not take the loop down
            traceback.print_exc()

    def call_sync(self, fn, *args, timeout: float = 2.0):
        """Run fn on the GUI thread and wait for its result (returns None on timeout)."""
        if _on_gui_thread():
            return fn(*args)
        done, box = threading.Event(), {}

        def run():
            try:
                box["r"] = fn(*args)
            finally:
                done.set()
        self(run)
        done.wait(timeout)
        return box.get("r")


# ================================================================================================ star path
def star_svg_path(R: float = 8.0) -> str:
    """brand.sparkle_path as an SVG path string (centred on 0,0, footprint 2R)."""
    from ..brand import sparkle_path
    p = sparkle_path(R, 3.6 * R / 8.0, 1.05 * R / 8.0)
    out, i, n = [], 0, p.elementCount()
    while i < n:
        e = p.elementAt(i)
        if e.isMoveTo():
            out.append(f"M {e.x:.3f} {e.y:.3f}")
            i += 1
        elif e.isLineTo():
            out.append(f"L {e.x:.3f} {e.y:.3f}")
            i += 1
        else:  # CurveToElement + 2 CurveToDataElements
            c2, end = p.elementAt(i + 1), p.elementAt(i + 2)
            out.append(f"C {e.x:.3f} {e.y:.3f} {c2.x:.3f} {c2.y:.3f} {end.x:.3f} {end.y:.3f}")
            i += 3
    return " ".join(out) + " Z"


# ================================================================================================ AppBridge
def _system_reduced_motion() -> bool:
    if sys.platform == "darwin":   # System Settings > Accessibility > Display > Reduce motion
        from ..plat import mac
        return mac.reduce_motion()
    try:
        import ctypes
        v = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(v), 0)  # SPI_GETCLIENTAREAANIMATION
        return not v.value
    except Exception:  # noqa: BLE001
        return False


class AppBridge(QObject):
    """QML name `Merope`."""
    stateChanged = Signal()
    pausedChanged = Signal()
    hotkeysChanged = Signal()
    motionChanged = Signal()
    capturableChanged = Signal()
    pageRequested = Signal(str, "QVariantMap")   # (page id, args) -> Main.qml switches page
    toastRequested = Signal(str, str)            # (text, tone)
    hideRequested = Signal()
    quittingChanged = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self._quitting = False
        self._state, self._detail = "idle", ""
        self._star = star_svg_path()
        self._sys_reduced = _system_reduced_motion()

    # ---- properties
    def _get_state(self):
        return self._state

    def _get_detail(self):
        return self._detail

    state = Property(str, _get_state, notify=stateChanged)
    stateDetail = Property(str, _get_detail, notify=stateChanged)

    def _get_paused(self):
        return bool(getattr(self.app, "paused", False))

    paused = Property(bool, _get_paused, notify=pausedChanged)

    def _get_quitting(self):
        return self._quitting

    # True once the app was asked to quit (Dock/menu Quit, logout, tray Quit): windows then accept their close
    # instead of hiding or asking "skip the tour?", so nothing cancels the quit
    quitting = Property(bool, _get_quitting, notify=quittingChanged)

    def set_quitting(self):
        if not self._quitting:
            self._quitting = True
            self.quittingChanged.emit()

    def _get_hotkeys(self):
        out = {}
        for name in getattr(self.app, "_hotkeys", {}):
            try:
                out[name] = self.app.hotkey(name)
            except Exception:  # noqa: BLE001
                pass
        return out

    hotkeys = Property("QVariantMap", _get_hotkeys, notify=hotkeysChanged)

    @Slot(result="QVariantList")
    def macModifiers(self):  # noqa: N802
        """macOS: the modifier keys held right now, with sides ("right option", "left cmd"), read from the HID
        state. The KeyRecorder asks here when a modifier goes down or up, so a held set never goes stale.
        Elsewhere: []."""
        if sys.platform != "darwin":
            return []
        try:
            import Quartz
            from ..hotkeys import DEVICE_MASK
            flags = int(Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState))
        except Exception:  # noqa: BLE001
            return []
        names = {61: "right option", 58: "left option", 54: "right cmd", 55: "left cmd", 62: "right control",
                 59: "left control", 60: "right shift", 56: "left shift", 63: "fn"}
        return [names[k] for k in (59, 62, 58, 61, 56, 60, 55, 54, 63) if flags & DEVICE_MASK.get(k, 0)]

    def _get_reduced(self):
        return bool(self.app.cfg.get("ui", {}).get("reduce_motion", False)) or self._sys_reduced

    reducedMotion = Property(bool, _get_reduced, notify=motionChanged)

    def _get_capturable(self):
        return capturable(self.app.cfg)

    capturable = Property(bool, _get_capturable, notify=capturableChanged)

    def _get_star(self):
        return self._star

    starPath = Property(str, _get_star, constant=True)

    # ---- called by the app (GUI thread)
    def set_state(self, state: str, detail: str = ""):
        if (state, detail) != (self._state, self._detail):
            self._state, self._detail = state, detail
            self.stateChanged.emit()

    # ---- slots for QML
    @Slot(str, result=str)
    def hotkey(self, name: str) -> str:
        try:
            return self.app.hotkey(name)
        except Exception:  # noqa: BLE001
            return ""

    @Slot(str, result=str)
    def hotkeyDefault(self, name: str) -> str:
        entry = getattr(self.app, "_hotkeys", {}).get(name)
        return entry[0] if entry else ""

    @Slot(str, result=str)
    def hotkeyTitle(self, name: str) -> str:
        titles = getattr(self.app, "_hotkey_titles", {})
        return titles.get(name) or {"push_to_talk": "Push to talk", "stop": "Stop"}.get(name) \
            or name.replace("_", " ").capitalize()

    @Slot(str, result=str)
    def secretGet(self, name: str) -> str:
        try:
            from .. import secrets
            return secrets.get_key(name) or ""
        except Exception:  # noqa: BLE001
            return ""

    @Slot(str, str)
    def secretSet(self, name: str, value: str):
        try:
            from .. import secrets
            secrets.set_key(name, value.strip())
        except Exception as e:  # noqa: BLE001
            self.toastRequested.emit(f"Couldn't store it: {e}", "danger")

    @Slot(str)
    def ask(self, text: str):
        text = (text or "").strip()
        if text:
            self.app.ask(text)

    @Slot()
    def cancel(self):
        threading.Thread(target=self.app.cancel, daemon=True).start()

    @Slot(str)
    @Slot(str, "QVariantMap")
    def openPage(self, page: str, args=None):
        self.app.open_page(page, **dict(args or {}))

    @Slot(str)
    def speak(self, text: str):
        if text:
            self.app.speak(text)

    @Slot()
    def activateWindow(self):  # noqa: N802
        """Make Merope the active app so key presses reach her window (the shortcut recorder). macOS: a window
        opened from the island isn't always the key window."""
        if sys.platform == "darwin":
            try:
                from ..plat import mac
                mac.activate_self()
            except Exception:  # noqa: BLE001
                pass

    @Slot()
    def signInClaude(self):  # noqa: N802
        """The "Sign in to Claude again" button (an expired login) and other sign-in prompts."""
        self.app.open_login("claude_cli")

    @Slot()
    def replayTour(self):
        """Open the welcome tour window (ui/onboarding.py); the spoken tour is the fallback without a shell."""
        shell = getattr(self.app, "shell", None)
        if shell is not None and hasattr(shell, "open_onboarding"):
            shell.open_onboarding()
            return
        try:
            from .. import extras
            threading.Thread(target=extras.run_tour, args=(self.app,), daemon=True).start()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    @Slot(str)
    def copy(self, text: str):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text or "")
        self.toastRequested.emit("Copied", "info")

    @Slot(str)
    def openPath(self, path: str):
        try:
            from ..oshelp import startfile
            startfile(path)   # os.startfile on Windows, `open` on macOS
        except OSError as e:
            self.toastRequested.emit(f"Couldn't open it: {e}", "danger")

    @Slot(str)
    def openUrl(self, url: str):
        if str(url).startswith(("http://", "https://")):
            webbrowser.open(url)

    @Slot(str)
    @Slot(str, str)
    def toast(self, text: str, tone: str = "info"):
        self.toastRequested.emit(text, tone)

    @Slot(bool)
    def setPaused(self, paused: bool):
        if hasattr(self.app, "set_paused"):
            threading.Thread(target=self.app.set_paused, args=(bool(paused),), daemon=True).start()

    @Slot()
    def hide(self):
        self.hideRequested.emit()


def capturable(cfg: dict) -> bool:
    """Merope's windows show in screen recordings only when the user (or MEROPE_UI_CAPTURABLE=1) says so."""
    return os.environ.get("MEROPE_UI_CAPTURABLE") == "1" or bool(cfg.get("ui", {}).get("capturable", True))


# ================================================================================================ ConfigBridge
def _coerce(old, new):
    if old is None or new is None:
        return new
    try:
        if isinstance(old, bool):
            if isinstance(new, str):
                return new.strip().lower() in ("1", "true", "yes", "on")
            return bool(new)
        if isinstance(old, int):
            return int(round(float(new)))
        if isinstance(old, float):
            return float(new)
        if isinstance(old, str):
            return "" if new is None else str(new)
    except (TypeError, ValueError):
        return old
    return new


class ConfigBridge(QObject):
    """QML name `Config`. Bind as `Config.revision, Config.get("overlay.color")` so the binding re-reads on change.

    set(key, value): coerces to the stored type, writes app.cfg, saves after 300 ms of quiet, then runs the
    apply hooks whose prefix matches (debounced 60 ms, once per hook)."""
    changed = Signal(str)
    revisionChanged = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self._rev = 0
        self._hooks: list[tuple[str, object]] = []
        self._due: list = []
        self._save = QTimer(self, singleShot=True, interval=300)
        self._save.timeout.connect(self.flush)
        self._apply = QTimer(self, singleShot=True, interval=60)
        self._apply.timeout.connect(self._run_hooks)
        self.add_hook("overlay.", lambda key: self.app.apply_settings())
        self.add_hook("hotkeys.", self._hotkeys_changed)
        self.add_hook("ui.capturable", lambda key: getattr(self.app, "shell", None) and self.app.shell.apply_capture())
        self.add_hook("ui.reduce_motion", lambda key: getattr(self.app, "bridge", None)
                      and self.app.bridge.motionChanged.emit())
        # live apply for Settings > Voice / Microphone / Dictation / General (merope/ui/settings_backend.apply_live):
        # tts.* voice/speed/volume, audio.* devices, stt.language, ui.capturable (overlay too), ui.show_in_taskbar.
        # stt.model / stt.device / tts.engine need a restart; vision.* / capture.* are read per turn.
        for prefix in ("tts.", "audio.", "stt.language", "ui.capturable", "ui.show_in_taskbar"):
            self.add_hook(prefix, self._apply_live)

    def _apply_live(self, key):
        from .settings_backend import apply_live
        apply_live(self.app, key)

    def add_hook(self, prefix: str, fn):
        """fn(key) runs on the GUI thread after a matching key changes (prefix "overlay." or an exact key)."""
        self._hooks.append((prefix, fn))

    def _hotkeys_changed(self, key):
        hk = self.app.cfg.get("hotkeys", {})
        if "push_to_talk" in hk:  # keep the legacy keys in step
            self.app.cfg["hotkey"] = hk["push_to_talk"]
        if "stop" in hk:
            self.app.cfg["clear_key"] = hk["stop"]
        if getattr(self.app, "recorder", None):
            self.app.bind_keys()
        if getattr(self.app, "bridge", None):
            self.app.bridge.hotkeysChanged.emit()

    # ---- QML API
    def _get_rev(self):
        return self._rev

    revision = Property(int, _get_rev, notify=revisionChanged)

    @Slot(str, result="QVariant")
    @Slot(str, "QVariant", result="QVariant")
    def get(self, key: str, default=None):
        node = self.app.cfg
        for part in key.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    @Slot(str, result=bool)
    def has(self, key: str) -> bool:
        return self.get(key, _MISSING) is not _MISSING

    @Slot(str, "QVariant")
    def set(self, key: str, value):  # noqa: A003
        if hasattr(value, "toVariant"):  # QJSValue
            value = value.toVariant()
        *parents, leaf = key.split(".")
        node = self.app.cfg
        for p in parents:
            if not isinstance(node.get(p), dict):
                node[p] = {}
            node = node[p]
        value = _coerce(node.get(leaf), value)
        if node.get(leaf, _MISSING) == value and leaf in node:
            return
        node[leaf] = value
        self.notify(key)
        self._save.start()

    def notify(self, key: str):
        """Tell QML (and the hooks) that key changed; call after editing app.cfg from Python (GUI thread)."""
        self._rev += 1
        self.revisionChanged.emit()
        self.changed.emit(key)
        for prefix, fn in self._hooks:
            if (key == prefix or key.startswith(prefix)) and all(f is not fn for f, _ in self._due):
                self._due.append((fn, key))
        if self._due:
            self._apply.start()

    def _run_hooks(self):
        due, self._due = self._due, []
        for fn, key in due:
            try:
                fn(key)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    @Slot()
    def flush(self):
        """Save now (also called on quit)."""
        self._save.stop()
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def pending(self) -> bool:
        return self._save.isActive()


_MISSING = object()


# ================================================================================================ ConsentQueue
class ConsentQueue(QObject):
    """QML name `Consents`. `current` is the card on screen ({id, title, detail, allowLabel, canAlways, canLater});
    `waiting` counts the cards behind it. QML answers with answer(id, "allow" | "always" | "deny" | "notnow")
    ("notnow": the card's "Not now (30 min)", only offered when canLater)."""
    changed = Signal()
    finished = Signal()   # the queue became empty
    started = Signal()    # the queue became non-empty

    def __init__(self, invoker: Invoker, parent=None):
        super().__init__(parent)
        self._invoke = invoker
        self._queue: list[dict] = []
        self._waits: dict[str, tuple[threading.Event, dict]] = {}

    def _get_current(self):
        return dict(self._queue[0]) if self._queue else {}

    def _get_waiting(self):
        return max(0, len(self._queue) - 1)

    def _get_count(self):
        return len(self._queue)

    current = Property("QVariantMap", _get_current, notify=changed)
    waiting = Property(int, _get_waiting, notify=changed)
    count = Property(int, _get_count, notify=changed)

    def request(self, title, detail, allow_label="Allow", can_always=True, can_later=False) -> str:
        """Blocking. Returns "allow", "always", "deny" or (can_later only) "notnow"."""
        rid = uuid.uuid4().hex[:10]
        done, box = threading.Event(), {}
        self._waits[rid] = (done, box)
        item = {"id": rid, "title": str(title), "detail": str(detail or ""), "allowLabel": str(allow_label or "Allow"),
                "canAlways": bool(can_always), "canLater": bool(can_later)}
        if _on_gui_thread():
            print("[ui] warning: app.consent called on the GUI thread; spinning a local event loop", flush=True)
            self._push(item)
            loop = QEventLoop()
            timer = QTimer(singleShot=False, interval=30)
            timer.timeout.connect(lambda: done.is_set() and loop.quit())
            timer.start()
            if not done.is_set():
                loop.exec()
            timer.stop()
        else:
            self._invoke(self._push, item)
            done.wait()
        return box.get("r", "deny")

    def request_ask(self, question, options=(), detail="") -> tuple:
        """A question card (kind "ask"): option buttons and a text box. Non-blocking: returns (id, event, box);
        box["r"] gets the answer text ("" = cancelled). merope/askuser.py waits on it and also answers it by voice.
        detail: longer text in the card's scrolling box (merope/team.py's plan card)."""
        rid = uuid.uuid4().hex[:10]
        done, box = threading.Event(), {}
        self._waits[rid] = (done, box)
        item = {"id": rid, "kind": "ask", "title": str(question), "detail": str(detail or ""), "allowLabel": "",
                "options": [str(o) for o in (options or ()) if str(o).strip()][:6], "canAlways": False,
                "canLater": False}
        if _on_gui_thread():
            self._push(item)
        else:
            self._invoke(self._push, item)
        return rid, done, box

    def request_async(self, title, detail, allow_label="Allow", can_always=True, live=None) -> tuple:
        """A consent card that doesn't block: (id, event, box); box["r"] gets "allow" | "always" | "deny" when it is
        answered or closed (close_card). merope/live_approval.py: a sister's question while she works, which the
        phone can answer too (first answer wins); live is its id, so the Telegram hook doesn't send it twice."""
        rid = uuid.uuid4().hex[:10]
        done, box = threading.Event(), {}
        self._waits[rid] = (done, box)
        item = {"id": rid, "title": str(title), "detail": str(detail or ""), "allowLabel": str(allow_label or "Allow"),
                "canAlways": bool(can_always), "canLater": False, "live": str(live or "")}
        if _on_gui_thread():
            self._push(item)
        else:
            self._invoke(self._push, item)
        return rid, done, box

    def close_card(self, rid: str, result: str = "deny"):
        """Answer (close) a card from any thread."""
        if _on_gui_thread():
            self.answer(rid, result)
        else:
            self._invoke(self.answer, rid, result)

    def close_ask(self, rid: str, text: str = ""):
        """Answer a question card from any thread (voice reply, cancel)."""
        if _on_gui_thread():
            self.answer(rid, "say:" + str(text))
        else:
            self._invoke(self.answer, rid, "say:" + str(text))

    def _push(self, item):
        self._queue.append(item)
        self.changed.emit()
        if len(self._queue) == 1:
            self.started.emit()

    @Slot(str, str)
    def answer(self, rid: str, result: str):
        item = next((x for x in self._queue if x["id"] == rid), {})
        if item.get("kind") == "ask" or (not item and rid in self._waits and str(result).startswith("say:")):
            result = str(result)[4:] if str(result).startswith("say:") else ""
        elif result not in ("allow", "always", "deny", "notnow") or (result == "notnow" and not item.get("canLater")):
            result = "deny"
        self._queue = [x for x in self._queue if x["id"] != rid]
        done, box = self._waits.pop(rid, (None, None))
        if done is not None:
            box["r"] = result
            done.set()
        self.changed.emit()
        if not self._queue:
            self.finished.emit()

    def deny_all(self):
        for x in list(self._queue):
            self.answer(x["id"], "deny")


# ================================================================================================ PageRegistry
# Settings shows ~8 sections (Grok Bot style); each section holds one or more of the registered sub-pages, shown as
# tabs on top of the section. Page ids never change: "settings/voice" still opens Voice (inside "Voice & listening"),
# and a section id opens its first page ("settings/listening" -> voice). A page no section lists (a plugin's) gets
# a section of its own, before Privacy.
SETTINGS_SECTIONS = [
    ("general", "General", "settings", "Startup, your AI and updates",
     ["general", "models", "updates"]),
    ("listening", "Voice & listening", "volume", "How Merope sounds and how she hears you",
     ["voice", "companions", "microphone", "calling", "dictation"]),
    ("look", "Look & cursor", "cursor", "Her star, its drawings and the notch",
     ["cursor", "appearance"]),
    ("helpers", "Helpers & routines", "jobs", "Sisters who work in the background, and repeats",
     ["agents", "boxes", "routines"]),
    ("connections", "Connections", "plug", "Apps, tools and your phone",
     ["integrations", "telegram"]),
    ("privacy", "Privacy & approvals", "privacy", "What she keeps, and when she asks first",
     ["privacy"]),
    ("shortcuts", "Shortcuts", "keyboard", "The keys you hold and press",
     ["shortcuts"]),
    ("about", "About", "about", "Versions, logs and what's new",
     ["about", "heyclicky"]),
]
SECTION_ALIASES = {"voice-listening": "listening", "look-cursor": "look", "helpers-routines": "helpers",
                   "privacy-approvals": "privacy", "permissions": "privacy", "island": "appearance",
                   "window": "appearance", "models-ai": "models", "brain": "models"}


def settings_sections(pages: list[dict]) -> list[dict]:
    """Registered settings pages -> [{id, title, icon, subtitle, pages: [page ids]}] (empty sections dropped)."""
    have = [p["id"] for p in pages]
    listed = {pid for s in SETTINGS_SECTIONS for pid in s[4]}
    out = []
    for sid, title, icon, sub, members in SETTINGS_SECTIONS:
        if sid == "privacy":   # plugin pages no section lists: one section each, before Privacy
            for p in pages:
                if p["id"] not in listed:
                    out.append({"id": p["id"], "title": p["title"], "icon": p.get("icon", ""),
                                "subtitle": p.get("subtitle", ""), "pages": [p["id"]]})
        ids = [m for m in members if m in have]
        if ids:
            out.append({"id": sid, "title": title, "icon": icon, "subtitle": sub, "pages": ids})
    return out


class PageRegistry(QObject):
    """QML name `Pages`. `pages`: sidebar pages sorted by order. `settings`: settings sub-pages in insertion order
    (or after= another id). Each entry: {id, title, icon, url, order, subtitle, schema, section, hasBackend}.
    `sections`: the settings pages grouped into sections (SETTINGS_SECTIONS); resolveSettings(id) maps a section
    id or an alias to a page id."""
    changed = Signal()

    def __init__(self, app, parent=None):
        super().__init__(parent)
        self.app = app
        self._pages: list[dict] = []
        self._settings: list[dict] = []
        self._backends: dict[str, object] = {}
        self._factories: dict[str, object] = {}

    @staticmethod
    def resolve_qml(qml, folder: str) -> str:
        if not qml:
            return ""
        s = str(qml)
        if s.startswith(("qrc:", "file:")):
            return s
        p = Path(s)
        if not p.is_absolute():
            p = QML_DIR / folder / s if (QML_DIR / folder / s).exists() else QML_DIR / s
        return QUrl.fromLocalFile(str(p)).toString()

    def _set_backend(self, pid, backend):
        if backend is None:
            return
        if isinstance(backend, QObject):
            self._backends[pid] = backend
        elif callable(backend):
            self._factories[pid] = backend
        else:
            raise TypeError("backend must be a QObject or a factory fn(app) -> QObject")

    def add_page(self, pid, title, icon="", qml=None, backend=None, order=50):
        self._pages = [p for p in self._pages if p["id"] != pid]
        self._pages.append({"id": pid, "title": title, "icon": icon or "", "url": self.resolve_qml(qml, "pages"),
                            "order": order, "section": "main", "subtitle": "", "schema": [],
                            "hasBackend": backend is not None})
        self._pages.sort(key=lambda p: (p["order"], p["title"]))
        self._set_backend(pid, backend)
        self.changed.emit()

    def add_settings_page(self, pid, title, subtitle="", qml=None, schema=None, backend=None, after=None, icon=""):
        if not qml and schema is None:
            raise ValueError("add_settings_page needs qml or schema")
        self._settings = [p for p in self._settings if p["id"] != pid]
        entry = {"id": pid, "title": title, "icon": icon or "", "url": self.resolve_qml(qml, "settings"),
                 "order": 0, "section": "settings", "subtitle": subtitle or "", "schema": list(schema or []),
                 "hasBackend": backend is not None}
        pos = next((i + 1 for i, p in enumerate(self._settings) if after and p["id"] == after), len(self._settings))
        self._settings.insert(pos, entry)
        self._set_backend(pid, backend)
        self.changed.emit()

    def entry(self, pid) -> dict | None:
        return next((p for p in self._pages + self._settings if p["id"] == pid), None)

    def ids(self, section="main") -> list[str]:
        return [p["id"] for p in (self._pages if section == "main" else self._settings)]

    def _get_pages(self):
        return [dict(p) for p in self._pages]

    def _get_settings(self):
        return [dict(p) for p in self._settings]

    def _get_sections(self):
        return settings_sections(self._settings)

    def resolve_settings(self, pid: str) -> str:
        """A settings page id, a section id or an alias -> the page id to show ("" when unknown)."""
        pid = str(pid or "").strip().lower()
        ids = [p["id"] for p in self._settings]
        if pid in ids:
            return pid
        pid = SECTION_ALIASES.get(pid, pid)
        if pid in ids:
            return pid
        sec = next((s for s in self._get_sections() if s["id"] == pid), None)
        return sec["pages"][0] if sec else ""

    def section_of(self, pid: str) -> dict:
        pid = self.resolve_settings(pid)
        return next((s for s in self._get_sections() if pid in s["pages"]), {})

    @Slot(str, result=str)
    def resolveSettings(self, pid: str):  # noqa: N802
        return self.resolve_settings(pid)

    @Slot(str, result="QVariantMap")
    def sectionOf(self, pid: str):  # noqa: N802
        return dict(self.section_of(pid))

    pages = Property("QVariantList", _get_pages, notify=changed)
    settings = Property("QVariantList", _get_settings, notify=changed)
    sections = Property("QVariantList", _get_sections, notify=changed)

    @Slot(str, result=QObject)
    def backend(self, pid: str):
        b = self._backends.get(pid)
        if b is None and pid in self._factories:
            try:
                b = self._factories.pop(pid)(self.app)
                self._backends[pid] = b
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        # Keep backends owned by Python: an unparented QObject handed to QML gets JS ownership and can be
        # garbage-collected (seen in builder C's tests). Parenting it to the registry pins its lifetime.
        if isinstance(b, QObject) and b.parent() is None:
            b.setParent(self)
        return b

    @Slot(str, result="QVariantMap")
    def get(self, pid: str):
        return dict(self.entry(pid) or {})

