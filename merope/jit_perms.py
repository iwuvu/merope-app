"""Permissions asked only when first needed (Grok Bot style), one sentence each, with a deep link to the right page of
the OS settings.

The welcome tour no longer opens with a permission wall. Instead the feature that needs a permission asks for it the
moment it is used:

* microphone        the first push-to-talk press (main.App.on_press) when the OS says the mic is off
* screen_recording  (Mac) the first screenshot (capture._grab_mac) when macOS would only show the wallpaper
* accessibility     (Mac) the first click or keystroke Merope sends (winput_mac.send)
* input             (Mac) at startup when the talk-key tap can't see keys (Input Monitoring)

The ask is a non-blocking card (ConsentQueue.request_async): the reason in one sentence, "Open Settings" (which also
shows the system prompt where the OS still offers one, firstrun.request) and "Not now". One card per permission per
session; after "Not now" the same card waits ASK_AGAIN_S. The read-only checks (preflight.py, Help's checks,
plat.mac permissions()) are unchanged.
"""
from __future__ import annotations

import sys
import threading
import time
import traceback

ASK_AGAIN_S = 15 * 60

PERMS = {   # id -> (name, one sentence: why)
    "microphone": ("Microphone", "Merope needs your microphone to hear you while you hold the talk key."),
    "screen_recording": ("Screen Recording",
                         "Merope needs Screen Recording to see the app you ask about; without it she only sees your "
                         "wallpaper."),
    "accessibility": ("Accessibility", "Merope needs Accessibility to click and type for you in other apps."),
    "input": ("Input Monitoring", "Merope needs Input Monitoring to hear your talk key while you're in other apps."),
}
MAC_PANES = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "input": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
}
WIN_PANES = {
    "microphone": "ms-settings:privacy-microphone",
    "screen_recording": "ms-settings:privacy-graphicsCaptureProgrammatic",
    "notifications": "ms-settings:notifications",
}

_app = None
_lock = threading.Lock()
_asked: dict[str, float] = {}      # pid -> when its card was last shown
_open: set[str] = set()            # cards on screen now


def install(app):
    """main.py calls this once; the low-level hooks (capture, winput_mac) then find the app here."""
    global _app
    _app = app


def pane(pid: str, sys_platform: str = sys.platform) -> str:
    """The settings page for pid: an x-apple.systempreferences: URL on a Mac, an ms-settings: URI on Windows."""
    if sys_platform == "darwin":
        return MAC_PANES.get(pid, "")
    if sys_platform == "win32":
        return WIN_PANES.get(pid, "")
    return ""


def status(pid: str, sys_platform: str = sys.platform, platform=None) -> bool | None:
    """True granted, False denied, None unknown (then nobody is asked)."""
    try:
        if pid == "microphone":
            from .firstrun import mic_status
            return mic_status(sys_platform)
        if sys_platform != "darwin" or pid not in ("screen_recording", "accessibility", "input"):
            return None     # Windows desktop apps need no screen / input / accessibility grant
        if platform is None:
            from . import plat
            platform = plat.get()
        return bool(platform.permissions().get(pid, True))
    except Exception:  # noqa: BLE001
        return None


def card_text(pid: str) -> tuple[str, str]:
    name, why = PERMS.get(pid, (pid.replace("_", " ").title(), "Merope needs this to go on."))
    where = "System Settings" if sys.platform == "darwin" else "Settings"
    return f"Allow {name}?", f"{why} Open Settings takes you to the right page of {where}; switch Merope on there."


def should_ask(pid: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with _lock:
        if pid in _open:
            return False
        last = _asked.get(pid)
        return last is None or now - last >= ASK_AGAIN_S


def need(pid: str, app=None, sys_platform: str = sys.platform, platform=None) -> bool:
    """A feature is about to use pid. True when it's granted (or the OS can't tell); False when it's off, and then
    the one-sentence card is shown (once per ASK_AGAIN_S). Never blocks, never raises."""
    st = status(pid, sys_platform, platform)
    if st is not False:
        return True
    ask(pid, app)
    return False


def ask(pid: str, app=None):
    app = app or _app
    if app is None or getattr(app, "consents", None) is None or not should_ask(pid):
        return
    with _lock:
        _asked[pid] = time.time()
        _open.add(pid)
    title, detail = card_text(pid)
    print(f"[perms] asking for {pid} now that it's needed", flush=True)

    def wait():
        try:
            if hasattr(app.consents, "request_async"):
                _rid, done, box = app.consents.request_async(title, detail, allow_label="Open Settings",
                                                             can_always=False)
                done.wait(600)
                verdict = box.get("r", "deny")
            else:
                verdict = app.consents.request(title, detail, "Open Settings", False)
            if verdict in ("allow", "always"):
                open_settings(pid)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        finally:
            with _lock:
                _open.discard(pid)
    threading.Thread(target=wait, daemon=True, name=f"perm-{pid}").start()


def open_settings(pid: str, sys_platform: str = sys.platform):
    """The system prompt where the OS still shows one, then the exact settings page."""
    try:
        from . import firstrun
        firstrun.request(pid, sys_platform=sys_platform)
    except Exception:  # noqa: BLE001
        pass
    url = pane(pid, sys_platform)
    if not url:
        return
    try:
        if sys_platform == "darwin":
            import subprocess
            subprocess.Popen(["open", url])   # noqa: S603, S607
        elif sys_platform == "win32":
            import os
            os.startfile(url)  # noqa: S606
    except OSError:
        traceback.print_exc()


def startup_check(app, platform=None):
    """Mac startup: no prompts for everything at once (the old request_permissions); only the talk key's Input
    Monitoring is asked now, because without it no hotkey works at all. The rest waits until it's needed."""
    install(app)
    if sys.platform != "darwin":
        return {}
    try:
        if platform is None:
            from . import plat
            platform = plat.get()
        have = platform.permissions()
    except Exception:  # noqa: BLE001
        return {}
    if have.get("input") is False:
        ask("input", app)
    return have


def reset():
    """Tests: forget what was asked."""
    with _lock:
        _asked.clear()
        _open.clear()
