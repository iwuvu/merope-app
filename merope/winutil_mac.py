"""winutil's helpers on macOS (page reader, proactive moments, companions idle time, the mic-in-use check).

A "hwnd" here is the frontmost app's pid. What macOS doesn't expose publicly answers neutrally: the Focus mode
(notification_state "unknown", focus_assist_profile None) and which other apps use the microphone ([]).
"""
from __future__ import annotations

from . import plat
from .plat import mac as _mac


def _fg():
    try:
        return plat.get().foreground()
    except Exception:  # noqa: BLE001
        return plat.Window()


def foreground_hwnd() -> int:
    return int(_fg().pid or 0)


def window_pid(hwnd) -> int:
    return int(hwnd or 0)


def window_title(hwnd) -> str:
    w = _fg()
    return w.title if hwnd and int(w.pid or 0) == int(hwnd) else ""


def window_class(hwnd) -> str:
    return ""


def is_window(hwnd) -> bool:
    return bool(hwnd) and _mac.pid_alive(int(hwnd))


def process_path(pid: int) -> str:
    try:
        app = _mac.AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
        url = app.executableURL() if app is not None else None
        return str(url.path()) if url is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def app_name(pid: int) -> str:
    return _mac.app_name_of(pid)


def foreground_info() -> dict:
    w = _fg()
    if not w.pid:
        return {}
    return {"hwnd": int(w.pid), "pid": int(w.pid), "title": w.title, "class": "", "app": w.app}


def monitor_rect(hwnd):
    w = _fg()
    try:
        m = plat.get().monitor_at(w.rect[0] + w.rect[2] // 2, w.rect[1] + w.rect[3] // 2)
        return m.left, m.top, m.left + m.width, m.top + m.height
    except Exception:  # noqa: BLE001
        return None


def is_fullscreen_foreground(skip_pids=()) -> bool:
    """The frontmost window covers its whole display (a full-screen video, game or slideshow). The Finder's
    desktop and Merope's own processes never count."""
    try:
        w = _fg()
        if not w.pid or w.pid in set(skip_pids) or w.app in ("Finder", "Dock", "WindowServer"):
            return False
        x, y, ww, hh = w.rect
        if ww <= 0 or hh <= 0:
            return False
        m = monitor_rect(w.pid)
        return bool(m) and x <= m[0] and y <= m[1] and x + ww >= m[2] and y + hh >= m[3]
    except Exception:  # noqa: BLE001
        return False


def idle_seconds() -> float:
    return _mac.idle_seconds()


def notification_state() -> str:
    return "unknown"


def focus_assist_profile():
    return None


def mic_users(exclude_own: bool = True) -> list:
    return []


def mic_in_use_by_other() -> bool:
    return False
