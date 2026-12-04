"""Small Win32 helpers shared by the page reader, proactive moments and extras (no third-party deps).

Everything here is best effort: on failure a helper returns a neutral value instead of raising.
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import time

from .oshelp import nowin_dll

user32 = nowin_dll("user32")     # stubs off Windows; macOS replaces the helpers at the end of the file
kernel32 = nowin_dll("kernel32")

# GetForegroundWindow and friends need explicit prototypes so 64-bit handles aren't truncated
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.MonitorFromWindow.restype = wt.HANDLE
user32.MonitorFromWindow.argtypes = [wt.HWND, wt.DWORD]
user32.IsZoomed.argtypes = [wt.HWND]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetShellWindow.restype = wt.HWND

SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "NotifyIconOverflowWindow",
                 "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow", "TopLevelWindowForOverflowXamlIsland"}


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT), ("dwFlags", wt.DWORD)]


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


# ------------------------------------------------------------------------------------------------ windows
def foreground_hwnd() -> int:
    return user32.GetForegroundWindow() or 0


def window_pid(hwnd) -> int:
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_title(hwnd) -> str:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def window_class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def process_path(pid: int) -> str:
    """Full exe path of a process (empty when access is denied)."""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def app_name(pid: int) -> str:
    """'chrome', 'WINWORD', ... (exe base name without .exe)."""
    p = process_path(pid)
    return os.path.splitext(os.path.basename(p))[0] if p else ""


def foreground_info() -> dict:
    hwnd = foreground_hwnd()
    if not hwnd:
        return {}
    pid = window_pid(hwnd)
    return {"hwnd": hwnd, "pid": pid, "title": window_title(hwnd), "class": window_class(hwnd), "app": app_name(pid)}


def monitor_rect(hwnd):
    MONITOR_DEFAULTTONEAREST = 2
    mon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    mi = _MONITORINFO()
    mi.cbSize = ctypes.sizeof(mi)
    if not mon or not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return r.left, r.top, r.right, r.bottom


def is_fullscreen_foreground(skip_pids=()) -> bool:
    """True when the window in front covers its whole monitor (video, game, slideshow), ignoring the desktop
    and ordinary maximized windows with a title bar."""
    try:
        hwnd = foreground_hwnd()
        if not hwnd or hwnd == user32.GetShellWindow() or not user32.IsWindowVisible(hwnd):
            return False
        if window_class(hwnd) in SHELL_CLASSES or window_pid(hwnd) in set(skip_pids):
            return False
        r = wt.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return False
        m = monitor_rect(hwnd)
        if not m:
            return False
        covers = r.left <= m[0] and r.top <= m[1] and r.right >= m[2] and r.bottom >= m[3]
        if not covers:
            return False
        WS_CAPTION = 0x00C00000
        style = user32.GetWindowLongW(hwnd, -16) & 0xFFFFFFFF
        if user32.IsZoomed(hwnd) and (style & WS_CAPTION) == WS_CAPTION:
            return False  # maximized with an auto-hide taskbar, not fullscreen
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------------------------------------ input
def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input anywhere in the session (GetLastInputInfo)."""
    try:
        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(lii)
        if not user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        now = kernel32.GetTickCount() & 0xFFFFFFFF
        return ((now - lii.dwTime) & 0xFFFFFFFF) / 1000.0
    except Exception:  # noqa: BLE001
        return 0.0


# ------------------------------------------------------------------------------------------------ quiet
QUNS = {1: "not_present", 2: "busy", 3: "d3d_fullscreen", 4: "presentation", 5: "accepts_notifications",
        6: "quiet_time", 7: "app"}
QUIET_QUNS = {1, 2, 3, 4, 6, 7}


def notification_state() -> str:
    """SHQueryUserNotificationState as a name ('accepts_notifications' means free to talk)."""
    try:
        st = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) != 0:
            return "unknown"
        return QUNS.get(st.value, f"state{st.value}")
    except Exception:  # noqa: BLE001
        return "unknown"


# WNF_SHEL_QUIETHOURS_ACTIVE_PROFILE_CHANGED: 0 = off, 1 = priority only, 2 = alarms only (Focus assist / DND)
_WNF_QUIET_HOURS = 0x0D83063EA3BF1C75


def focus_assist_profile() -> int | None:
    """Focus assist / Do not disturb profile from the shell's WNF state (undocumented, best effort)."""
    try:
        ntdll = ctypes.windll.ntdll
        name = ctypes.c_uint64(_WNF_QUIET_HOURS)
        stamp = wt.ULONG(0)
        buf = wt.DWORD(0)
        size = wt.ULONG(ctypes.sizeof(buf))
        status = ntdll.NtQueryWnfStateData(ctypes.byref(name), None, None, ctypes.byref(stamp),
                                           ctypes.byref(buf), ctypes.byref(size))
        if status != 0:
            return None
        return int(buf.value) if size.value else 0
    except Exception:  # noqa: BLE001
        return None


def _own_mic_keys() -> set[str]:
    """ConsentStore NonPackaged key names (path with '#' for '\\') of the interpreters Merope may run under."""
    paths = {sys.executable, getattr(sys, "_base_executable", sys.executable)}
    out = set()
    for p in list(paths):
        for name in ("python.exe", "pythonw.exe"):
            out.add(os.path.join(os.path.dirname(p), name).replace("\\", "#").lower())
    return out


def mic_users(exclude_own: bool = True) -> list[str]:
    """Apps the Windows privacy store says are using the microphone right now (LastUsedTimeStop == 0)."""
    import winreg
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    own = _own_mic_keys() if exclude_own else set()
    found = []

    def scan(path):
        try:
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, path)
        except OSError:
            return
        with k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                if sub == "NonPackaged":
                    continue
                try:
                    with winreg.OpenKey(k, sub) as sk:
                        start = winreg.QueryValueEx(sk, "LastUsedTimeStart")[0]
                        stop = winreg.QueryValueEx(sk, "LastUsedTimeStop")[0]
                except OSError:
                    continue
                if start and stop == 0 and sub.lower() not in own:
                    found.append(sub)

    scan(base)
    scan(base + r"\NonPackaged")
    return found


def mic_in_use_by_other() -> bool:
    try:
        return bool(mic_users())
    except Exception:  # noqa: BLE001
        return False


if sys.platform == "darwin":  # macOS: the same helpers through merope.plat (a "hwnd" is the app's pid)
    from .winutil_mac import (app_name, focus_assist_profile, foreground_hwnd, foreground_info,  # noqa: E402,F401
                              idle_seconds, is_fullscreen_foreground, is_window, mic_in_use_by_other, mic_users,
                              monitor_rect, notification_state, process_path, window_class, window_pid,
                              window_title)


if __name__ == "__main__":  # quick look on this machine
    t = time.perf_counter()
    print("foreground:", {k: v for k, v in foreground_info().items() if k != "title"})
    print("idle_seconds:", round(idle_seconds(), 1))
    print("fullscreen:", is_fullscreen_foreground())
    print("notification_state:", notification_state())
    print("focus_assist_profile:", focus_assist_profile())
    print("mic users:", [u.rsplit("#", 1)[-1] for u in mic_users()])
    print(f"{(time.perf_counter() - t) * 1000:.0f} ms")
