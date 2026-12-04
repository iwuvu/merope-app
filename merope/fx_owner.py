"""Drawings belong to the window they are about (findings/16 §0 item 5): a paper card remembers the window it was
drawn over, hides while that window is minimised, on another desktop or covered by another window, comes back with
it and moves along when it is dragged. Used by fx.py Canvas (a few times a second, on the GUI thread).

capture(exclude_pids) -> token or None: the window in front now (not Merope's own processes, not the desktop).
state(token, point)   -> {"alive": bool, "visible": bool, "rect": (x, y, w, h) or None}
    point = the card's centre in OS screen units (Windows: physical px; macOS: points). "visible" is False while the
    window is minimised / cloaked / off-screen, or another normal window above it covers that point.
Best effort: on any failure state() answers visible (a card never vanishes because a query failed).
"""
import ctypes
import os

from .oshelp import IS_MAC

ALWAYS = {"alive": True, "visible": True, "rect": None}


# ------------------------------------------------------------------------------------------------ Windows
if not IS_MAC and os.name == "nt":
    import ctypes.wintypes as wt

    _u = ctypes.WinDLL("user32", use_last_error=True)
    try:
        _dwm = ctypes.WinDLL("dwmapi")
    except OSError:   # pragma: no cover
        _dwm = None
    _u.GetForegroundWindow.restype = wt.HWND
    _u.GetAncestor.argtypes = (wt.HWND, wt.UINT)
    _u.GetAncestor.restype = wt.HWND
    _u.GetWindow.argtypes = (wt.HWND, wt.UINT)
    _u.GetWindow.restype = wt.HWND
    _u.IsWindow.argtypes = (wt.HWND,)
    _u.IsWindowVisible.argtypes = (wt.HWND,)
    _u.IsIconic.argtypes = (wt.HWND,)
    _u.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
    _u.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
    _u.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
    _u.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
    _u.GetShellWindow.restype = wt.HWND
    GA_ROOT, GW_HWNDPREV, GWL_EXSTYLE, DWMWA_CLOAKED = 2, 3, -20, 14
    WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x8, 0x20, 0x80, 0x08000000
    SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow"}

    def _pid(h):
        pid = wt.DWORD(0)
        _u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        return pid.value

    def _cls(h):
        buf = ctypes.create_unicode_buffer(128)
        _u.GetClassNameW(h, buf, 128)
        return buf.value

    def _rect(h):
        r = wt.RECT()
        if not _u.GetWindowRect(h, ctypes.byref(r)):
            return None
        return (r.left, r.top, r.right - r.left, r.bottom - r.top)

    def _cloaked(h):
        if _dwm is None:
            return False
        v = ctypes.c_int(0)
        try:
            _dwm.DwmGetWindowAttribute(wt.HWND(h), DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
        except OSError:
            return False
        return bool(v.value)

    def capture(exclude_pids=()):
        h = _u.GetForegroundWindow()
        if not h:
            return None
        h = _u.GetAncestor(h, GA_ROOT) or h
        if h == _u.GetShellWindow() or _cls(h) in SHELL or _pid(h) in set(exclude_pids):
            return None
        return int(h)

    def _covers(h, own):
        ex = _u.GetWindowLongW(h, GWL_EXSTYLE) & 0xFFFFFFFF
        if ex & (WS_EX_TOPMOST | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE):
            return False
        if not _u.IsWindowVisible(h) or _u.IsIconic(h) or _cloaked(h) or _pid(h) == own:
            return False
        return _cls(h) not in SHELL

    def state(token, point=None):
        try:
            h = wt.HWND(int(token))
            if not _u.IsWindow(h):
                return {"alive": False, "visible": False, "rect": None}
            rect = _rect(h)
            if not _u.IsWindowVisible(h) or _u.IsIconic(h) or _cloaked(int(token)):
                return {"alive": True, "visible": False, "rect": rect}
            if point is not None:
                own, x, y = os.getpid(), int(point[0]), int(point[1])
                w, n = _u.GetWindow(h, GW_HWNDPREV), 0
                while w and n < 400:
                    n += 1
                    r = _rect(w)
                    if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3] and r[2] > 40 and r[3] > 40 \
                            and _covers(w, own):
                        return {"alive": True, "visible": False, "rect": rect}
                    w = _u.GetWindow(w, GW_HWNDPREV)
            return {"alive": True, "visible": True, "rect": rect}
        except Exception:  # noqa: BLE001
            return dict(ALWAYS)


# ------------------------------------------------------------------------------------------------ macOS
elif IS_MAC:
    def _quartz():
        try:
            import Quartz
            return Quartz
        except Exception:  # noqa: BLE001
            return None

    def _front_pid():
        try:
            import AppKit
            app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            return int(app.processIdentifier()) if app is not None else 0
        except Exception:  # noqa: BLE001
            return 0

    def _bounds(d):
        b = d.get("kCGWindowBounds") or {}
        return tuple(float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))

    def capture(exclude_pids=()):
        Q = _quartz()
        pid = _front_pid()
        if Q is None or not pid or pid in set(exclude_pids):
            return None
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        for d in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:   # front to back
            if int(d.get("kCGWindowOwnerPID", 0)) == pid and int(d.get("kCGWindowLayer", 0)) == 0:
                b = _bounds(d)
                if b[2] > 40 and b[3] > 40:
                    return int(d.get("kCGWindowNumber", 0)) or None
        return None

    def state(token, point=None):
        Q = _quartz()
        if Q is None:
            return dict(ALWAYS)
        try:
            num = int(token)
            opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
            wins = list(Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or [])
            mine = next((d for d in wins if int(d.get("kCGWindowNumber", 0)) == num), None)
            if mine is None:   # minimised, on another Space, or closed
                one = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, num) or []
                alive = any(int(d.get("kCGWindowNumber", 0)) == num for d in one)
                return {"alive": alive, "visible": False, "rect": _bounds(one[0]) if alive and one else None}
            rect = _bounds(mine)
            if point is not None:
                own, x, y = os.getpid(), float(point[0]), float(point[1])
                for d in wins:
                    if int(d.get("kCGWindowNumber", 0)) == num:
                        break
                    if int(d.get("kCGWindowLayer", 0)) != 0 or float(d.get("kCGWindowAlpha", 1.0)) <= 0.05 \
                            or int(d.get("kCGWindowOwnerPID", 0)) == own:
                        continue
                    bx, by, bw, bh = _bounds(d)
                    if bw > 40 and bh > 40 and bx <= x < bx + bw and by <= y < by + bh:
                        return {"alive": True, "visible": False, "rect": rect}
            return {"alive": True, "visible": True, "rect": rect}
        except Exception:  # noqa: BLE001
            return dict(ALWAYS)


# ------------------------------------------------------------------------------------------------ elsewhere
else:   # pragma: no cover
    def capture(exclude_pids=()):
        return None

    def state(token, point=None):
        return dict(ALWAYS)


def own_pids():
    """Merope's processes: this overlay and the app that started it (its chat window is not a window to follow)."""
    out = {os.getpid()}
    try:
        out.add(os.getppid())
    except (AttributeError, OSError):
        pass
    return out
