"""macOS Screen Recording (and the other privacy grants), checked the way native Mac apps do it.

findings/16-mac-native.md §1 and HANDOVER open item 1 ("you're on the desktop wallpaper"): without Screen Recording
macOS still hands out screenshots, but they show only the wallpaper and the menu bar. Merope must never describe that
picture as the user's screen. So:

  screen_state(preflight)   "granted" | "missing". CGPreflightScreenCaptureAccess first; when it says no and the system
                            has already been asked once, an SCShareableContent probe in Merope.app's host
                            (`Merope --merope-probe --sck`): preflight can say "no" on newer macOS while access is on.
  looks_blind(windows)      the wallpaper-only test on CGWindowListCopyWindowInfo: without the grant macOS leaves out
                            every other app's window name (kCGWindowName).
  blocked(app)              the user asked about the screen and she can't see it: the first time the system asks
                            (CGRequestScreenCaptureAccess, once), after that the Privacy > Screen & System Audio
                            Recording page opens; plus a "Quit & Reopen" card (the grant applies to a fresh start).
                            capture.Shot.blocked then makes her say so instead of describing a wallpaper.
  probe() / request()       the host's JSON for the doctor: microphone, accessibility, input, automation.

State in data/mac-perms.json: when the system was asked, when access was last seen working.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

PANE_BASE = "x-apple.systempreferences:com.apple.preference.security?"
PANES = {
    "screen": PANE_BASE + "Privacy_ScreenCapture",      # "Screen & System Audio Recording" on macOS 15+
    "microphone": PANE_BASE + "Privacy_Microphone",
    "accessibility": PANE_BASE + "Privacy_Accessibility",
    "automation": PANE_BASE + "Privacy_Automation",
    "input": PANE_BASE + "Privacy_ListenEvent",
    "speech": PANE_BASE + "Privacy_SpeechRecognition",
}
PROBE_TTL_S = 10.0          # a probe starts a process: reuse its answer for this long
PANE_AGAIN_S = 30.0         # the pane opens at most this often (a turn can grab several times)
CARD_AGAIN_S = 10 * 60      # the Quit & Reopen card at most this often
OWN_NAMES = ("Merope",)     # her own windows (main and overlay processes) never count
IGNORED_OWNERS = ("Window Server", "Dock", "Control Center", "SystemUIServer", "Notification Center",
                  "WindowManager", "Wallpaper")

SAY_BLOCKED = ("I can't see your screen yet: macOS hasn't given me Screen Recording. I've opened the setting: switch "
               "Merope on there, then press Quit & Reopen.")
CARD_TITLE = "Let Merope see your screen"
CARD_DETAIL = ("In System Settings > Privacy & Security > Screen & System Audio Recording, switch Merope on. macOS "
               "applies it when she starts again, so press Quit & Reopen afterwards.")


# ------------------------------------------------------------------------------------------------ state file
class Store:
    """data/mac-perms.json (tests pass their own path)."""

    def __init__(self, path: Path | None = None):
        if path is None:
            from .config import ROOT
            path = ROOT / "data" / "mac-perms.json"
        self.path = Path(path)
        self._lock = threading.Lock()

    def load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            return {}

    def get(self, key, default=None):
        return self.load().get(key, default)

    def set(self, **kw) -> None:
        with self._lock:
            d = self.load()
            d.update(kw)
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(d, indent=1), encoding="utf-8")
            except OSError:
                pass


_store: Store | None = None
_mem = {"probe": (0.0, None), "pane": 0.0, "card": 0.0, "card_open": False}


def store() -> Store:
    global _store
    if _store is None:
        _store = Store()
    return _store


def reset(st: Store | None = None) -> None:
    """Tests: forget the cached probe and the throttles, optionally swap the store."""
    global _store
    _store = st
    _mem.update(probe=(0.0, None), pane=0.0, card=0.0, card_open=False)


# ------------------------------------------------------------------------------------------------ the host
def probe(sck: bool = False, host: str | None = None, run=subprocess.run, timeout: float = 8.0,
          now: float | None = None, cache: bool = True) -> dict:
    """The host's view (`Merope --merope-probe [--sck]`): {} without Merope.app's host or when it fails."""
    now = time.monotonic() if now is None else now
    t, d = _mem["probe"]
    if cache and d is not None and now - t < PROBE_TTL_S and (not sck or "screen_shareable" in d):
        return d
    if host is None:
        from .mac_identity import host_path
        host = host_path()
    if not host:
        return {}
    try:
        r = run([host, "--merope-probe"] + (["--sck"] if sck else []), capture_output=True, text=True,
                timeout=timeout)
        d = json.loads((r.stdout or "").strip().splitlines()[-1])
    except Exception:  # noqa: BLE001 - old app, timeout, garbage: no answer
        return {}
    if not isinstance(d, dict):
        return {}
    _mem["probe"] = (now, d)
    return d


def request(what: str, host: str | None = None, popen=subprocess.Popen) -> bool:
    """Ask the system once through the host (`--merope-request <what>`); False without the host."""
    if host is None:
        from .mac_identity import host_path
        host = host_path()
    if not host:
        return False
    try:
        popen([host, "--merope-request", what], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, close_fds=True)
    except OSError:
        return False
    _mem["probe"] = (0.0, None)
    return True


def _open_url(url: str) -> None:
    try:
        subprocess.Popen(["/usr/bin/open", url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL)
    except OSError:
        pass


# ------------------------------------------------------------------------------------------------ screen
def screen_state(preflight: bool, st: Store | None = None, prober=None) -> str:
    """"granted" or "missing". The SCShareableContent probe runs only after the system was asked once, so a check
    never shows the system prompt by surprise."""
    st = st or store()
    if preflight:
        st.set(screen_ok_at=time.time())
        return "granted"
    if not st.get("screen_asked_at"):
        return "missing"
    d = (prober or (lambda: probe(sck=True)))()
    if d.get("screen_preflight") is True or d.get("screen_shareable") is True:
        st.set(screen_ok_at=time.time())
        return "granted"
    return "missing"


def looks_blind(windows: list, own_pids=(), own_names=OWN_NAMES, min_windows: int = 2) -> bool:
    """True when the window list says the screenshot can only be wallpaper: at least min_windows normal windows of
    other apps are on screen and macOS gave none of them a name (it leaves kCGWindowName out without Screen
    Recording). Too few windows to tell: False (the preflight decides then)."""
    others = []
    for w in windows or []:
        try:
            if int(w.get("kCGWindowLayer", 0)) != 0:
                continue
            if int(w.get("kCGWindowOwnerPID", -1)) in set(own_pids):
                continue
            owner = str(w.get("kCGWindowOwnerName", ""))
            if owner in own_names or owner in IGNORED_OWNERS:
                continue
            if float(w.get("kCGWindowAlpha", 1.0)) <= 0:
                continue
            b = w.get("kCGWindowBounds") or {}
            if float(b.get("Width", 0)) < 50 or float(b.get("Height", 0)) < 50:
                continue
        except (TypeError, ValueError, AttributeError):
            continue
        others.append(w)
    if len(others) < min_windows:
        return False
    return not any("kCGWindowName" in w for w in others)


def _ask_in_process(what: str) -> None:
    """No Merope.app host (a bare Python): ask in this process."""
    try:
        if what == "screen":
            import Quartz
            Quartz.CGRequestScreenCaptureAccess()
        elif what == "input":
            import Quartz
            Quartz.CGRequestListenEventAccess()
        elif what == "accessibility":
            import ApplicationServices as AX
            AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True})
        elif what == "microphone":
            from .firstrun import request_mic
            request_mic("darwin")
    except Exception:  # noqa: BLE001
        pass


def ask_or_open(what: str, st: Store | None = None, ask_system=None, open_url=None) -> str:
    """A Fix / Allow button: the system's own prompt the first time ("asked"), the settings page after that
    ("opened"). macOS shows each prompt only once anyway; later presses would otherwise do nothing visible."""
    st = st or store()
    key = f"{what}_asked_at"
    if not st.get(key):
        st.set(**{key: time.time()})
        if ask_system is not None:
            ask_system()
        elif not request(what):
            _ask_in_process(what)
        return "asked"
    (open_url or _open_url)(PANES.get(what, PANES["screen"]))
    return "opened"


def blocked(app=None, st: Store | None = None, ask_system=None, open_url=None, reopen=None,
            now: float | None = None) -> str:
    """She needs the screen and can't see it. The first time: the system's own prompt (once, ever). After that: the
    Privacy > Screen & System Audio Recording page (at most every PANE_AGAIN_S) and a Quit & Reopen card (at most
    every CARD_AGAIN_S). Returns the sentence she says. Never raises."""
    st = st or store()
    now = time.monotonic() if now is None else now
    open_url = open_url or _open_url
    try:
        if not st.get("screen_asked_at"):
            print("[perms] Screen Recording: asking macOS (once)", flush=True)
            ask_or_open("screen", st, ask_system=ask_system)
        elif now - _mem["pane"] >= PANE_AGAIN_S or not _mem["pane"]:
            _mem["pane"] = now
            print("[perms] Screen Recording off: opening its settings page", flush=True)
            ask_or_open("screen", st, open_url=open_url)
        _offer_reopen(app, now, reopen)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
    return SAY_BLOCKED


def _offer_reopen(app, now: float, reopen=None) -> None:
    consents = getattr(app, "consents", None)
    if consents is None or _mem["card_open"] or (_mem["card"] and now - _mem["card"] < CARD_AGAIN_S):
        return
    _mem["card"] = now
    _mem["card_open"] = True
    if reopen is None:
        def reopen():
            from .mac_identity import quit_and_reopen
            quit_and_reopen(app)

    def wait():
        try:
            if hasattr(consents, "request_async"):
                _rid, done, box = consents.request_async(CARD_TITLE, CARD_DETAIL, allow_label="Quit & Reopen",
                                                         can_always=False)
                done.wait(900)
                verdict = box.get("r", "deny")
            else:
                verdict = consents.request(CARD_TITLE, CARD_DETAIL, "Quit & Reopen", False)
            if verdict in ("allow", "always"):
                reopen()
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
        finally:
            _mem["card_open"] = False
    threading.Thread(target=wait, daemon=True, name="perm-screen-reopen").start()


def on_mac(sys_platform: str = sys.platform) -> bool:
    return sys_platform == "darwin"
