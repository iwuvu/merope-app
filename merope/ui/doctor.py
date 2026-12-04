"""Help page backend: the Doctor (troubleshooting checks with fixes), guide tours ("Show me") and bug reports.

Doctor checks run each on its own worker thread and report into a DictListModel (GUI thread via app.ui):

    {id, title, subtitle, state "idle"|"running"|"ok"|"warn"|"fail"|"skip", detail, fix, fixLabel, progress}

A check is fn(app) -> dict(state, detail, fix="", fixLabel=""). A fix is fn(app, progress) -> str | None (a line
for the row; progress(fraction, text) updates it while it runs); after a fix the check runs again.
Tests swap CHECKS / FIXES or the small helpers (http_get, which, record_audio) for fakes.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import traceback

from PySide6.QtCore import Property, QObject, Signal, Slot

from .models import DictListModel

from ..oshelp import DETACHED, NO_WINDOW, startfile  # noqa: E402 (flags are 0 off Windows)

IS_MAC = sys.platform == "darwin"
# System Settings > Privacy & Security panes (x-apple.systempreferences URLs, macOS 13+ System Settings honours them)
MAC_PANES = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "input": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
}
MAC_PERMISSION_NAMES = {"accessibility": "Accessibility", "screen_recording": "Screen Recording",
                        "input": "Input Monitoring", "microphone": "Microphone", "automation": "Automation"}


# ================================================================================================ helpers (fakeable)
def http_get(url: str, timeout: float = 2.0):
    import requests
    r = requests.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def http_stream(url: str, body: dict, timeout: float = 30.0):
    """POST and yield JSON lines (Ollama's streaming API)."""
    import requests
    with requests.post(url, json=body, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if line:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def which(name: str):
    return shutil.which(name)


def record_audio(seconds: float = 1.0):
    """Record from the default input; returns (rms, peak, device name)."""
    import numpy as np
    import sounddevice as sd
    dev = sd.query_devices(kind="input")
    data = sd.rec(int(16000 * seconds), samplerate=16000, channels=1, dtype="float32")
    sd.wait()
    x = data[:, 0]
    return float(np.sqrt(np.mean(x ** 2))), float(np.max(np.abs(x))) if len(x) else 0.0, str(dev.get("name", ""))


def provider_settings(app):
    from ..providers import settings_for
    name = app.cfg.get("provider", "Local (Ollama)")
    return name, settings_for(app.cfg, name)


def ollama_base(s: dict) -> str:
    base = str(s.get("base_url") or "http://localhost:11434/v1").rstrip("/")
    return base[:-3] if base.endswith("/v1") else base


def uses_ollama(s: dict) -> bool:
    return s.get("id") == "ollama" or ":11434" in str(s.get("base_url", ""))


def _ok(detail, **kw):
    return {"state": "ok", "detail": detail, **kw}


def _fail(detail, fix="", label="", state="fail"):
    return {"state": state, "detail": detail, "fix": fix, "fixLabel": label}


def _skip(detail):
    return {"state": "skip", "detail": detail}


# ================================================================================================ checks
def check_ollama(app):
    name, s = provider_settings(app)
    if not uses_ollama(s):
        return _skip("Your model doesn't use Ollama")
    try:
        http_get(ollama_base(s) + "/api/tags")
        return _ok("Ollama is running")
    except Exception:  # noqa: BLE001
        if which("ollama"):
            return _fail("Ollama isn't running", "start_ollama", "Start Ollama")
        return _fail("Ollama isn't installed", "get_ollama", "Get Ollama")


def _ollama_has(names: list[str], model: str) -> bool:
    want = model if ":" in model else model + ":latest"
    return model in names or want in names


def check_model_installed(app):
    name, s = provider_settings(app)
    if not uses_ollama(s):
        return _skip("Only needed for local models")
    model = str(s.get("model") or "")
    if not model:
        return _fail("No model chosen", "open_models", "Choose a model")
    try:
        tags = http_get(ollama_base(s) + "/api/tags")
    except Exception:  # noqa: BLE001
        return _fail("Start Ollama first", state="warn")
    names = [m.get("name", "") for m in tags.get("models", [])]
    if _ollama_has(names, model):
        return _ok(f"{model} is installed")
    return _fail(f"{model} isn't downloaded yet", "pull_model", "Download it")


def check_claude_cli(app):
    name, s = provider_settings(app)
    path = which("claude")
    if path:
        return _ok("Found the claude command")
    if s.get("kind") == "claude_cli":
        return _fail("Not found. Your model runs through it", "get_claude", "Get Claude Code")
    return _fail("Not found. Background jobs need it", "get_claude", "Get Claude Code", state="warn")


def check_api_key(app):
    name, s = provider_settings(app)
    if not s.get("needs_key"):
        return _skip(f"{name} doesn't need a key")
    try:
        from .. import secrets
        key = secrets.get_key(s["id"])
    except Exception:  # noqa: BLE001
        key = ""
    if key:
        return _ok(f"A key is saved for {name}")
    return _fail(f"No API key saved for {name}", "open_models", "Add a key")


ANSWER_TIMEOUT_S = 60


def check_model_answers(app):
    if getattr(app, "provider", None) is None:
        return _fail("No model is loaded", "open_models", "Open Models")
    name, s = provider_settings(app)
    model = s.get("model") or name
    box = {}

    def run():
        try:
            t0 = time.perf_counter()
            box["text"] = app.complete("Reply with one short word.", "Say ready.", max_chars=200)
            box["s"] = time.perf_counter() - t0
        except Exception as e:  # noqa: BLE001
            box["err"] = e
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(ANSWER_TIMEOUT_S)
    if t.is_alive():
        return _fail(f"{model} didn't answer within {ANSWER_TIMEOUT_S} s", "open_models", "Open Models")
    if "err" in box:
        return _fail(f"{model}: {str(box['err'])[:160]}", "open_models", "Open Models")
    if not (box.get("text") or "").strip():
        return _fail(f"{model} answered with nothing", "open_models", "Open Models")
    return _ok(f"{model} answered in {box['s']:.1f} s")


MIC_SILENT = 1e-6


def check_microphone(app):
    rec = getattr(app, "recorder", None)
    if rec is not None and getattr(rec, "_stream", None):
        return _fail("Recording right now. Try again after you let go of the talk key", state="warn")
    try:
        rms, peak, dev = record_audio(1.0)
    except Exception as e:  # noqa: BLE001
        return _fail(f"No microphone found ({str(e)[:80]})", "mic_privacy", "Microphone settings")
    if peak <= MIC_SILENT:
        return _fail(f"{dev or 'The microphone'} sends only silence. {'macOS' if IS_MAC else 'Windows'} may be "
                     "blocking it", "mic_privacy", "Microphone settings")
    return _ok(f"Hearing sound from {dev}" if dev else "Hearing sound")


def check_speech(app):
    parts, bad = [], []
    stt = getattr(app, "stt", None)
    if stt is not None:
        parts.append(f"speech-to-text {getattr(stt, 'desc', 'ready')}")
    elif getattr(app, "need_mic", True):
        bad.append("speech-to-text isn't loaded")
    sp = getattr(app, "speaker", None)
    if sp is not None:
        if getattr(sp, "kokoro", None) is not None:
            parts.append(f"voice {getattr(sp, 'desc', 'kokoro')}")
        else:
            return _fail(f"Using the {'system' if IS_MAC else 'Windows'} voice: the Kokoro voice files in models/ "
                         "didn't load", state="warn")
    else:
        bad.append("the voice isn't loaded")
    if bad:
        return _fail("; ".join(bad).capitalize())
    if not parts:
        return _skip("Not loaded in this mode")
    return _ok(", ".join(parts).capitalize())


def check_overlay(app):
    fx = getattr(app, "fx", None)
    proc = getattr(fx, "proc", None)
    if proc is None:
        return _skip("No overlay in this mode")
    if proc.poll() is None:
        return _ok("The notch and cursor are running")
    return _fail("The overlay stopped", "restart_overlay", "Restart it")


def check_hotkeys(app):
    keys = {}
    for name in getattr(app, "_hotkeys", {}):
        try:
            k = (app.hotkey(name) or "").strip().lower()
        except Exception:  # noqa: BLE001
            k = ""
        if k:
            keys.setdefault(k, []).append(name)
    clash = [(k, ns) for k, ns in keys.items() if len(ns) > 1]
    if clash:
        k, ns = clash[0]
        titles = " and ".join(app.bridge.hotkeyTitle(n) for n in ns)
        return _fail(f"{titles} both use {k}", "open_shortcuts", "Change")
    if getattr(app, "recorder", None) is None:
        return _fail("Not listening for keys: the microphone is off in this mode", state="warn")
    ptt = keys and next((k for k, ns in keys.items() if "push_to_talk" in ns), "")
    if IS_MAC:
        hk = getattr(app, "_mac_hotkeys", None)
        if hk is not None and not (hk.tap is not None and hk.tap.ok):
            return _fail("macOS isn't sending key events: allow Input Monitoring", "mac_input", "Open settings")
    from .onboarding import pretty_key
    return _ok(f"Hold {pretty_key(ptt)} to talk" if ptt else "Keys are bound", fix="rebind", fixLabel="Bind again")


def mac_permissions() -> dict:
    """plat.permissions() on macOS (tests replace it)."""
    from .. import plat
    return plat.get().permissions()


def check_mac_permissions(app):
    """macOS privacy grants: Accessibility (drive, element reads, blocking input), Screen Recording (screenshots),
    Input Monitoring (push-to-talk and the other keys)."""
    if not IS_MAC:
        return _skip("Only needed on macOS")
    try:
        have = mac_permissions()
    except Exception as e:  # noqa: BLE001
        return _fail(f"Couldn't read the permissions ({str(e)[:80]})")
    missing = [k for k in ("accessibility", "screen_recording", "input") if not have.get(k)]
    if not missing:
        return _ok("Accessibility, Screen Recording and Input Monitoring are allowed")
    names = " and ".join(MAC_PERMISSION_NAMES[k] for k in missing)
    return _fail(f"Merope needs {names}. Allow Merope there, then restart Merope", f"mac_{missing[0]}",
                 f"Open {MAC_PERMISSION_NAMES[missing[0]]}")


def mac_probe(sck: bool = False) -> dict:
    """Merope.app's host answering for her own identity (mac_screen_perm.probe; tests replace it)."""
    from .. import mac_screen_perm
    return mac_screen_perm.probe(sck=sck)


def mac_mic_status():
    """True / False / None (firstrun.mic_status on macOS; tests replace it)."""
    from ..firstrun import mic_status
    return mic_status("darwin")


def mac_mode() -> str:
    """"embedded" / "child" (inside Merope.app: listed as Merope) or "python" (a bare Python; tests replace it)."""
    from .. import mac_identity
    return mac_identity.mode()


def _as_who() -> str:
    return " (she is running as a bare Python, so macOS lists her as Python: open her from Merope.app)" \
        if mac_mode() == "python" else ""


def check_mac_microphone(app):
    """macOS Microphone for Merope (AVCaptureDevice, asked of her own identity)."""
    if not IS_MAC:
        return _skip("Only needed on macOS")
    st = mac_mic_status()
    if st is None:
        st = {"granted": True, "denied": False, "restricted": False}.get(mac_probe().get("microphone"))
    if st:
        return _ok("Merope can use the microphone")
    if st is None:
        return _fail("macOS hasn't asked yet: Allow, then click Allow in its box", "mac_microphone", "Allow",
                     state="warn")
    return _fail("Microphone is off for Merope" + _as_who(), "mac_microphone", "Open Microphone")


def check_mac_screen(app):
    """Screen Recording: preflight, then the SCShareableContent probe (mac_screen_perm). Without it every
    screenshot is wallpaper only, so she says so instead of describing it."""
    if not IS_MAC:
        return _skip("Only needed on macOS")
    try:
        have = mac_permissions()
    except Exception as e:  # noqa: BLE001
        return _fail(f"Couldn't read the permission ({str(e)[:80]})")
    if have.get("screen_recording"):
        return _ok("Merope can see your screen")
    if mac_probe(sck=True).get("screen_shareable") is True:   # on for Merope, but not yet for this run
        return _fail("Allowed in System Settings: Quit & Reopen so she can use it", "mac_reopen", "Quit & Reopen",
                     state="warn")
    return _fail("Screen Recording is off: she'd only see your wallpaper. Switch Merope on in Screen & System Audio "
                 "Recording, then Quit & Reopen" + _as_who(), "mac_screen_recording", "Allow")


def check_mac_accessibility(app):
    if not IS_MAC:
        return _skip("Only needed on macOS")
    try:
        have = mac_permissions()
    except Exception as e:  # noqa: BLE001
        return _fail(f"Couldn't read the permission ({str(e)[:80]})")
    if have.get("accessibility"):
        return _ok("Merope can click, type and read buttons for you")
    return _fail("Accessibility is off: she can't click or type in other apps" + _as_who(), "mac_accessibility",
                 "Allow")


def check_mac_automation(app):
    """Apple Events to System Events (AppleScript / JXA, her most direct way to drive apps)."""
    if not IS_MAC:
        return _skip("Only needed on macOS")
    st = mac_probe().get("automation")
    if st == "granted":
        return _ok("Merope can control apps with Apple Events")
    if st == "denied":
        return _fail("Automation is off for Merope: switch System Events on under Merope", "mac_automation",
                     "Open Automation")
    if st == "ask":
        return _fail("macOS hasn't asked yet: Allow, then click OK in its box", "mac_automation", "Allow",
                     state="warn")
    return _fail("Not checked yet (System Events isn't running): Allow asks macOS now", "mac_automation", "Allow",
                 state="warn")


def check_mac_input(app):
    if not IS_MAC:
        return _skip("Only needed on macOS")
    try:
        have = mac_permissions()
    except Exception as e:  # noqa: BLE001
        return _fail(f"Couldn't read the permission ({str(e)[:80]})")
    if have.get("input"):
        return _ok("Your talk key works in every app")
    return _fail("Input Monitoring is off: the talk key only works inside Merope" + _as_who(), "mac_input",
                 "Allow")


def check_apppage(app):
    """Read-only: can Merope use the app's own page (Electron / WebView2 debug port) for the apps installed here?
    Never relaunches anything (apppage.AppPages.probe)."""
    from .. import apppage
    cfg = (getattr(app, "cfg", None) or {}).get("apppage") or {}
    try:
        rows = [r for r in apppage.AppPages(cfg).probe_all() if r["state"] != "skip" or r.get("engine")]
    except Exception as e:  # noqa: BLE001
        return _fail(f"Couldn't look at the apps ({str(e)[:80]})", state="warn")
    if not rows:
        return _skip("No Electron or WebView2 app found (WhatsApp, Teams, Discord, Slack)")
    detail = "; ".join(f"{r['title']}: {r['detail']}" for r in rows)
    if not cfg.get("enabled"):
        return _skip("Off. " + detail)
    if any(r["state"] == "fail" for r in rows):
        return _fail(detail, state="warn")
    return _ok(detail) if all(r["state"] == "ok" for r in rows) else _fail(detail, state="warn")


CHECKS = [  # (id, title, subtitle, fn)
    ("ollama", "Ollama", "Local models need the Ollama app running", check_ollama),
    ("model_installed", "Local model", "The model you chose is downloaded", check_model_installed),
    ("claude_cli", "Claude Code", "The claude command for your plan and for jobs", check_claude_cli),
    ("api_key", "API key", "A key for the model provider you use", check_api_key),
    ("model_answers", "Model answers", "A short test question", check_model_answers),
    ("microphone", "Microphone", "A one-second listen", check_microphone),
    ("speech", "Speech and voice", "Speech-to-text and Merope's voice", check_speech),
    ("overlay", "Notch and cursor", "The overlay process that draws on your screen", check_overlay),
    ("hotkeys", "Shortcuts", "Your talk and stop keys", check_hotkeys),
    ("apppage", "App pages", "Can I work inside WhatsApp, Teams or Discord's own page? (no restart)",
     check_apppage),
]
MAC_CHECKS = [  # one row per macOS privacy grant, each with its own Fix button
    ("mac_microphone", "Microphone", "So she can hear you", check_mac_microphone),
    ("mac_screen", "Screen Recording", "So she can see what you ask about", check_mac_screen),
    ("mac_accessibility", "Accessibility", "So she can click and type for you", check_mac_accessibility),
    ("mac_automation", "Automation", "So she can control apps with Apple Events", check_mac_automation),
    ("mac_input", "Input Monitoring", "So your talk key works in every app", check_mac_input),
]
if IS_MAC:
    CHECKS[0:0] = MAC_CHECKS


# ================================================================================================ fixes
def fix_start_ollama(app, progress):
    exe = which("ollama")
    if not exe:
        return "Ollama isn't installed"
    subprocess.Popen([exe, "serve"], creationflags=DETACHED | NO_WINDOW, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
    _, s = provider_settings(app)
    for i in range(20):
        progress(-1, "Starting Ollama…")
        try:
            http_get(ollama_base(s) + "/api/tags", timeout=1.0)
            return None
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    return "Ollama didn't start. Open it from " + ("Applications" if IS_MAC else "the Start menu")


def fix_pull_model(app, progress):
    _, s = provider_settings(app)
    model = str(s.get("model") or "")
    progress(0.0, f"Downloading {model}…")
    last = ""
    for ev in http_stream(ollama_base(s) + "/api/pull", {"name": model, "stream": True}, timeout=600):
        if ev.get("error"):
            return f"Download failed: {ev['error']}"
        total, done = ev.get("total"), ev.get("completed")
        last = ev.get("status", last)
        if total and done is not None:
            progress(min(1.0, done / total), f"Downloading {model}: {done / 1e9:.1f} of {total / 1e9:.1f} GB")
        else:
            progress(-1, last.capitalize() if last else f"Downloading {model}…")
    if getattr(app, "reload_provider", None):
        app.reload_provider()
    return None


def _open_url(url):
    def go(app, progress):
        app.ui(app.bridge.openUrl, url)
        return "Opened in your browser"
    return go


def _open_page(page):
    def go(app, progress):
        app.open_page(page)
        return None
    return go


def fix_mic_privacy(app, progress):
    if IS_MAC:
        startfile(MAC_PANES["microphone"])
        return "Opened the macOS microphone settings"
    os.startfile("ms-settings:privacy-microphone")  # noqa: S606
    return "Opened Windows microphone settings"


MAC_ASK_ID = {"screen_recording": "screen"}   # doctor name -> mac_screen_perm name


def _mac_pane(which):
    """Fix: the system's own prompt the first time, the right Privacy page after that (mac_screen_perm)."""
    def go(app, progress):
        from .. import mac_screen_perm
        what = MAC_ASK_ID.get(which, which)
        name = MAC_PERMISSION_NAMES[which]
        done = mac_screen_perm.ask_or_open(what, open_url=startfile)
        if done == "asked":
            return f"macOS asked about {name}: click Allow (or OK) in its box"
        if which in ("screen_recording", "input"):
            return f"Opened {name}: switch Merope on, then Quit & Reopen"
        return f"Opened {name} in System Settings: switch Merope on"
    return go


def fix_mac_reopen(app, progress):
    from .. import mac_identity
    progress(-1, "Reopening Merope…")
    if mac_identity.quit_and_reopen(app):
        return "Reopening Merope…"
    return "Quit Merope, then open her again from Applications"


def fix_restart_overlay(app, progress):
    fx = app.fx
    if not hasattr(fx, "restart"):
        return "This overlay can't restart"
    progress(-1, "Restarting…")
    fx.restart()
    try:
        from .. import snap
        snap.skip_pids.add(fx.proc.pid)
    except Exception:  # noqa: BLE001
        pass
    if hasattr(app, "apply_settings"):
        app.ui(app.apply_settings)
    time.sleep(0.6)
    return None


def fix_rebind(app, progress):
    done = threading.Event()

    def go():
        try:
            app.bind_keys()
        finally:
            done.set()
    app.ui(go)
    done.wait(3)
    return "Keys bound again"


FIXES = {
    "start_ollama": fix_start_ollama,
    "get_ollama": _open_url("https://ollama.com/download"),
    "pull_model": fix_pull_model,
    "get_claude": _open_url("https://claude.com/claude-code"),
    "open_models": _open_page("settings/models"),
    "open_shortcuts": _open_page("settings/shortcuts"),
    "mic_privacy": fix_mic_privacy,
    "restart_overlay": fix_restart_overlay,
    "rebind": fix_rebind,
    "mac_accessibility": _mac_pane("accessibility"),
    "mac_screen_recording": _mac_pane("screen_recording"),
    "mac_input": _mac_pane("input"),
    "mac_microphone": _mac_pane("microphone"),
    "mac_automation": _mac_pane("automation"),
    "mac_reopen": fix_mac_reopen,
    "open_boxes": _open_page("settings/boxes"),
}
# fixes that only open something (a page, a URL): the row says so, and the result stays until the next run
OPEN_ONLY = {"get_ollama", "get_claude", "open_models", "open_shortcuts", "mic_privacy", "mac_accessibility",
             "mac_screen_recording", "mac_input", "mac_microphone", "mac_automation", "mac_reopen", "open_boxes"}
# checks that depend on another: re-run them too after a fix of the first
DEPENDS = {"ollama": ["model_installed", "model_answers"], "model_installed": ["model_answers"],
           "api_key": ["model_answers"]}
if IS_MAC:
    DEPENDS["mac_input"] = ["hotkeys"]
    DEPENDS["mac_microphone"] = ["microphone"]


def _box_checks(app) -> list:
    """One row per paired Linux box (merope/boxes, "agent computers"); none when no box is paired."""
    try:
        from .. import boxes
        return boxes.doctor_checks(app)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return []


class Doctor:
    """Runs CHECKS on worker threads; results go to `model` (a DictListModel) on the GUI thread."""

    def __init__(self, app, model: DictListModel, checks=None, fixes=None, on_change=None):
        self.app = app
        self.model = model
        self.checks = list(checks if checks is not None else CHECKS + _box_checks(app))
        self.fixes = dict(fixes if fixes is not None else FIXES)
        self.on_change = on_change or (lambda: None)
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self.results: dict[str, dict] = {}
        self.model.set_items([self._row(cid) for cid, *_ in self.checks])

    def _meta(self, cid):
        return next(c for c in self.checks if c[0] == cid)

    def _row(self, cid, **kw):
        _, title, subtitle, _ = self._meta(cid)
        base = {"id": cid, "title": title, "subtitle": subtitle, "state": "idle", "detail": "", "fix": "",
                "fixLabel": "", "progress": -1.0, "busy": False}
        base.update(self.results.get(cid, {}))
        base.update(kw)
        return base

    def _push(self, cid, **kw):
        row = self._row(cid, **kw)
        self.app.ui(self._apply, row)

    def _apply(self, row):
        self.model.upsert(row)
        self.on_change()

    @property
    def running(self) -> bool:
        with self._lock:
            return bool(self._running)

    def run_all(self):
        threads = [self.run(cid) for cid, *_ in self.checks]
        return [t for t in threads if t is not None]

    def run(self, cid):
        with self._lock:
            if cid in self._running:
                return None
            self._running.add(cid)
        self.results.pop(cid, None)
        self._push(cid, state="running", detail="Checking…", busy=True)
        t = threading.Thread(target=self._run, args=(cid,), daemon=True, name=f"doctor-{cid}")
        t.start()
        return t

    def _run(self, cid):
        fn = self._meta(cid)[3]
        try:
            res = fn(self.app) or _skip("")
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            res = _fail(f"The check itself failed: {str(e)[:120]}")
        res = {"fix": "", "fixLabel": "", **res, "progress": -1.0, "busy": False}
        self.results[cid] = res
        with self._lock:
            self._running.discard(cid)
        self._push(cid)

    def fix(self, cid):
        res = self.results.get(cid) or {}
        fid = res.get("fix", "")
        fn = self.fixes.get(fid)
        if fn is None:
            return None
        with self._lock:
            if cid in self._running:
                return None
            self._running.add(cid)
        self._push(cid, busy=True, detail="Working on it…")
        t = threading.Thread(target=self._fix, args=(cid, fid, fn), daemon=True, name=f"doctor-fix-{cid}")
        t.start()
        return t

    def _fix(self, cid, fid, fn):
        def progress(frac, text=""):
            self._push(cid, busy=True, progress=float(frac), detail=text or "Working on it…")
        try:
            note = fn(self.app, progress)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            note = f"That didn't work: {str(e)[:120]}"
        with self._lock:
            self._running.discard(cid)
        if fid in OPEN_ONLY:
            self._push(cid, busy=False, progress=-1.0, detail=note or self.results.get(cid, {}).get("detail", ""))
            return
        known = {c[0] for c in self.checks}
        threads = [self.run(cid)] + [self.run(d) for d in DEPENDS.get(cid, []) if d in known]
        for t in threads:
            if t is not None:
                t.join()
        if note and self.results.get(cid, {}).get("state") != "ok":
            self._push(cid, detail=note)

    def summary(self) -> str:
        states = [self.results.get(cid, {}).get("state") for cid, *_ in self.checks]
        if not any(states) or self.running:
            return ""
        bad = sum(1 for s in states if s == "fail")
        warn = sum(1 for s in states if s == "warn")
        if not bad and not warn:
            return "Everything looks right"
        n = bad + warn
        return f"{n} thing{'s' if n != 1 else ''} to look at"


# ================================================================================================ guide tours
def _primary_monitor():
    if IS_MAC:
        try:
            from .. import plat
            m = next((m for m in plat.get().monitors() if m.primary), None)
            if m is not None:
                return m.left, m.top, m.width, m.height
        except Exception:  # noqa: BLE001
            pass
        return 0, 0, 2880, 1800
    try:
        import ctypes
        u = ctypes.windll.user32
        return 0, 0, int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
    except Exception:  # noqa: BLE001
        return 0, 0, 1920, 1080


def guide_tours(app) -> dict:
    """Guide id -> [(line, marks)] for "Show me" (marks on the 0-1000 grid of the primary monitor)."""
    def key(name, fallback):
        try:
            return app.hotkey(name) if name in getattr(app, "_hotkeys", {}) else fallback
        except Exception:  # noqa: BLE001
            return fallback
    ptt = key("push_to_talk", "right ctrl")
    stop = key("stop", "esc")
    dic = key("dictation", "")
    from .onboarding import pretty_key
    P = pretty_key(ptt)
    return {
        "talk": [
            (f"Hold {P}, ask me something, then let go.", [{"type": "note", "x": 380, "y": 300, "text": f"hold {ptt}, talk, let go"}]),
            ("I can see your screen, so I can point at things while I answer.", [{"type": "ring", "x": 500, "y": 520, "r": 60}]),
            (f"Press {stop.title()} to stop me.", [{"type": "text", "x": 420, "y": 700, "text": f"{stop} = stop"}]),
        ],
        "highlight": [
            (f"Hold {P} and move the cursor over something to highlight it.", [{"type": "highlight", "x": 360, "y": 430, "w": 280, "h": 56}]),
            ("Ask about it while you hold, and I'll read what's under the gold.", [{"type": "arrow", "x1": 300, "y1": 600, "x2": 380, "y2": 480}]),
        ],
        "dictation": [
            (f"Click into any text box and hold {dic.title() or 'your dictation key'}.", [{"type": "box", "x": 330, "y": 420, "w": 340, "h": 70}]),
            ("Speak, let go, and I'll type what you said, cleaned up.", [{"type": "text", "x": 350, "y": 460, "text": "your words land here"}]),
        ],
        "jobs": [
            ("Ask me to start a background job, like researching something, and I'll keep working while you do.", [{"type": "note", "x": 380, "y": 320, "text": "start a job to research…"}]),
            ("Its card waits up here. Click it to see the details.", [{"type": "ring", "x": 500, "y": 30, "r": 50}]),
        ],
        "routines": [
            ("Ask for something on a schedule, like every weekday at nine.", [{"type": "note", "x": 380, "y": 320, "text": "every weekday at 9"}]),
            ("I'll ask before the first run, and you can pause it in Settings › Routines.", []),
        ],
        "memory": [
            ("Tell me what's worth keeping, like that you prefer short answers.", [{"type": "note", "x": 380, "y": 320, "text": "remember: short answers"}]),
            ("You can read and edit everything I remember on the Memory page.", []),
        ],
        "proactive": [
            ("Now and then I speak up first: a morning hello, or a heads-up before a meeting.", [{"type": "ring", "x": 500, "y": 30, "r": 50}]),
            ("I stay quiet in full-screen apps, during calls and in Focus.", []),
        ],
        "models": [
            ("Say switch to Haiku, or use the local model, and I'll change who answers.", [{"type": "note", "x": 380, "y": 320, "text": "switch to Haiku"}]),
            ("Ask which model is answering any time.", []),
        ],
        "approvals": [
            ("Before I run a command or change a file, I ask first.", [{"type": "box", "x": 380, "y": 200, "w": 240, "h": 120}]),
            ("Choose Allow, Always allow, or Don't allow. Esc means no.", []),
        ],
    }


def run_tour(app, gid: str):
    steps = guide_tours(app).get(gid)
    if not steps:
        return False
    try:
        app.fx.set_monitor(*_primary_monitor())
    except Exception:  # noqa: BLE001
        pass
    try:
        app.cancel()
    except Exception:  # noqa: BLE001
        pass
    for text, marks in steps:
        app.speak(text, marks=marks)
    return True


# ================================================================================================ bug report
def versions(app) -> dict:
    out = {"Python": platform.python_version(), "Windows": platform.version()}
    try:
        import PySide6
        out["PySide6"] = PySide6.__version__
    except Exception:  # noqa: BLE001
        pass
    try:
        name, s = provider_settings(app)
        out["Model"] = f"{name} · {s.get('model') or '-'}"
    except Exception:  # noqa: BLE001
        pass
    sp = getattr(app, "speaker", None)
    if sp is not None:
        out["Voice"] = getattr(sp, "desc", "")
    stt = getattr(app, "stt", None)
    if stt is not None:
        out["Speech"] = getattr(stt, "desc", "")
    return out


def log_tail(lines: int = 80) -> str:
    from ..config import ROOT
    best = None
    for p in (ROOT / "data" / "merope.log", ROOT / "data" / "run.log", ROOT / "run.log"):
        try:
            if p.exists() and (best is None or p.stat().st_mtime > best.stat().st_mtime):
                best = p
        except OSError:
            continue
    if best is None:
        return "(no log file)"
    try:
        text = best.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return "(log unreadable)"
    return f"{best.name}:\n" + "\n".join(text[-lines:])


def bug_report(app) -> str:
    v = versions(app)
    head = "\n".join(f"{k}: {val}" for k, val in v.items())
    return f"Merope bug report\n\n{head}\n\nWhat happened:\n\n\nLog\n{log_tail()}\n"


# ================================================================================================ QML backend
class HelpBackend(QObject):
    """Backend of pages/Help.qml."""
    changed = Signal()

    def __init__(self, app, checks=None, fixes=None, parent=None):
        super().__init__(parent)
        self.app = app
        self._checks = DictListModel(roles=["id", "title", "subtitle", "state", "detail", "fix", "fixLabel",
                                            "progress", "busy"], parent=self)
        self.doctor = Doctor(app, self._checks, checks, fixes, on_change=self.changed.emit)
        self._ran = False

    def _get_checks(self):
        return self._checks

    def _get_running(self):
        return self.doctor.running

    def _get_summary(self):
        return self.doctor.summary()

    def _get_ran(self):
        return self._ran

    def _get_versions(self):
        return [{"name": k, "value": v} for k, v in versions(self.app).items()]

    checks = Property(QObject, _get_checks, constant=True)
    running = Property(bool, _get_running, notify=changed)
    summary = Property(str, _get_summary, notify=changed)
    ran = Property(bool, _get_ran, notify=changed)
    versionList = Property("QVariantList", _get_versions, constant=True)

    @Slot()
    def runChecks(self):
        self._ran = True
        self.doctor.run_all()
        self.changed.emit()

    @Slot(str)
    def fix(self, cid: str):
        self.doctor.fix(cid)

    @Slot(str)
    def showMe(self, gid: str):
        self.app.bridge.hide()
        threading.Thread(target=lambda: (time.sleep(0.35), run_tour(self.app, gid)), daemon=True).start()

    @Slot()
    def reportBug(self):
        try:
            text = bug_report(self.app)
        except Exception as e:  # noqa: BLE001
            text = f"Merope bug report\n(couldn't collect details: {e})"
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(text)
        self.app.bridge.toast("Copied the details. Paste them into your report", "info")

    @Slot()
    def openDataFolder(self):
        from ..config import ROOT
        folder = ROOT / "data"
        folder.mkdir(exist_ok=True)
        self.app.bridge.openPath(str(folder))


def backend_factory(app):
    return HelpBackend(app)

