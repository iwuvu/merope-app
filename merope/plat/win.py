"""Windows backend of merope.plat (see base.py for the contract).

Reuses the existing modules instead of copying them, so their public names (and the tests that patch them) keep
working, and other workstreams can keep editing them:
  input, clipboard text, paste, focus  -> merope.winput   (SendInput, private clipboard, paste_text, focus_window)
  UI Automation object                 -> merope.snap._uia (comtypes IUIAutomation, one per thread)
  file clipboard fallback              -> merope.driveverify (PowerShell Set-/Get-Clipboard)
  screenshots                          -> merope.capture   (mss, Shot, build_images)
  input blocking                       -> merope.inputblock.InputBlocker (WH_*_LL hooks)
  overlay window flags                 -> the same calls as fx.native_setup / ui.shell._set_affinity
Calls go through the module (winput.send(...), not a copied name) so mock.patch.object on those modules still
reaches what this backend does.

New here: the batched UI Automation snapshot (ax_tree, CacheRequest + FindAllBuildCache per level), element
actions, native CF_HDROP file clipboard, app launching (Get-StartApps AUMIDs, Start Menu .lnk, URIs, executables),
UIPI elevation check, screen-settle wait.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time

from .. import capture, inputblock, winput
from .base import Element, InputBlockerHandle, Monitor, Platform, Window

user32 = ctypes.WinDLL("user32", use_last_error=True)       # own instance: argtypes don't leak to fx/shell
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
try:
    shcore = ctypes.WinDLL("shcore")
except OSError:  # pragma: no cover - very old Windows
    shcore = None

user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_long]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
user32.SetWindowDisplayAffinity.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SetWindowPos.restype = wt.BOOL
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
user32.MonitorFromPoint.restype = wt.HMONITOR
WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = [wt.HANDLE]
kernel32.GetCurrentProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
advapi32.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
advapi32.GetTokenInformation.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD,
                                         ctypes.POINTER(wt.DWORD)]

GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0x0, 0x11
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
GW_OWNER = 4
WM_CLOSE = 0x0010
PROCESS_QUERY_LIMITED_INFORMATION, TOKEN_QUERY, TokenElevation = 0x1000, 0x0008, 20
CF_HDROP = 15

# ---------------------------------------------------------------- UI Automation ids
CONTROL_TYPES = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
    50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
    50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider", 50016: "Spinner",
    50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip",
    50023: "Tree", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane", 50034: "Header",
    50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator", 50039: "SemanticZoom",
    50040: "AppBar",
}
P_NAME, P_TYPE, P_RECT, P_ENABLED, P_PID, P_HWND, P_OFFSCREEN, P_FOCUS, P_VALUE = (
    30005, 30003, 30001, 30010, 30002, 30020, 30022, 30008, 30045)
PATTERN_PROPS = {  # availability property -> short name
    30031: "invoke", 30043: "value", 30041: "toggle", 30036: "select", 30028: "expand", 30040: "text",
    30034: "scroll", 30033: "range", 30090: "legacy",
}
PROPS = [P_NAME, P_TYPE, P_RECT, P_ENABLED, P_PID, P_HWND, P_OFFSCREEN, P_FOCUS, P_VALUE] + list(PATTERN_PROPS)
ACTION_PATTERNS = {"invoke", "value", "toggle", "select", "expand", "range"}
PLAIN = {50025, 50026, 50032, 50033, 50038, 50027, 50014, 50021, 50010, 50037, 50040}  # listed only with a name
UIA_InvokePatternId, UIA_ValuePatternId, UIA_ExpandCollapsePatternId = 10000, 10002, 10005
UIA_SelectionItemPatternId, UIA_TextPatternId, UIA_TogglePatternId = 10010, 10014, 10015
UIA_LegacyIAccessiblePatternId = 10018


def _uia():
    from .. import snap
    return snap._uia()


def _U():
    _uia()  # generates comtypes.gen.UIAutomationClient on first use
    from comtypes.gen import UIAutomationClient as U
    return U


def _hwnd_of(w) -> int:
    """HWND from a Window, a dict from winput.window_info, a QWidget/QWindow (winId) or an int."""
    if w is None:
        return 0
    if isinstance(w, Window):
        return int(w.handle or 0)
    if isinstance(w, dict):
        return int(w.get("hwnd") or 0)
    if hasattr(w, "winId"):
        return int(w.winId())
    try:
        return int(w)
    except (TypeError, ValueError):
        return 0


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("\u200b", "")).strip().lower()


class WinBlocker(InputBlockerHandle):
    """inputblock.InputBlocker behind the platform handle (pause/resume instead of pause(on))."""

    def __init__(self, on_escape=None, max_s: float = 300.0):
        self.blocker = inputblock.InputBlocker(on_escape=on_escape, max_s=max_s)

    def start(self):
        self.blocker.start()
        return self

    def pause(self):
        self.blocker.pause(True)

    def resume(self):
        self.blocker.pause(False)

    def stop(self):
        self.blocker.stop()

    @property
    def escaped(self) -> bool:
        return self.blocker.escaped

    @property
    def active(self) -> bool:
        t = self.blocker.thread
        return bool(t and t.is_alive()) and not self.blocker.paused


class WinPlatform(Platform):
    name = "windows"

    def __init__(self):
        self._live: dict[str, object] = {}     # snapshot id -> live IUIAutomationElement
        self._live_lock = threading.Lock()
        self._snap_no = 0
        self._extra_no = 0
        self._apps_cache: tuple[float, list] = (0.0, [])
        self._tls = threading.local()
        self._warm: set = set()                # windows whose (Chromium) accessibility tree is already on

    # ================================================================== input
    def move_to(self, x, y, glide_s=0.0):
        winput.move_to(x, y, glide_s)

    def click(self, x, y, button="left", count=1):
        if button not in winput.BUTTONS:
            raise ValueError(f"unknown button {button!r}")
        winput.move_to(x, y)
        time.sleep(0.03)
        ok = True
        for k in range(max(1, int(count))):
            ins = winput.click_inputs(button)
            ok = winput.send(ins) == len(ins) and ok
            if k + 1 < count:
                time.sleep(0.06)
        return ok

    def drag(self, x1, y1, x2, y2, duration_s=0.35, button="left"):
        down, up = winput.BUTTONS[button]
        winput.move_to(x1, y1)
        time.sleep(0.03)
        ok = winput.send([winput.absolute_move_input(int(x1), int(y1)), winput.mouse_input(down)]) == 2
        steps = max(4, int(duration_s / 0.015))
        try:
            for k in range(1, steps + 1):
                t = k / steps
                t = t * t * (3 - 2 * t)
                winput.send([winput.absolute_move_input(int(x1 + (x2 - x1) * t), int(y1 + (y2 - y1) * t))])
                time.sleep(duration_s / steps)
        finally:
            ok = winput.send([winput.mouse_input(up)]) == 1 and ok  # never leave the button down
        winput.move_to(x2, y2)
        return ok

    def scroll(self, x, y, dy=0, dx=0):
        winput.move_to(x, y)
        time.sleep(0.02)
        ok = True
        if dy:
            ins = winput.wheel_inputs(dy)
            ok = winput.send(ins) == len(ins)
        if dx:
            ins = winput.wheel_inputs(dx, horizontal=True)
            ok = winput.send(ins) == len(ins) and ok
        return ok

    def type_text(self, text):
        return winput.type_text(text)

    def press_combo(self, combo):
        n = winput.press_combo(combo)
        return bool(n) and n == 2 * len(winput.parse_combo(combo))

    def paste_text(self, text, verify=True):
        before = self._focused_text() if verify else None
        res = winput.paste_text(text)
        if not res.get("ok"):
            return False
        if not verify:
            return True
        want = _norm_text(text)[:60]
        after = None
        for _ in range(4):
            after = self._focused_text()
            if after is None or want in _norm_text(after):
                break
            time.sleep(0.1)
        if after is None or (not after and not before):
            return True   # the control can't be read: a clean injection counts as landed
        return want in _norm_text(after)

    def release_modifiers(self):
        winput.release_modifiers()

    def release_stranded_keys(self):
        held = [vk for vk in range(0x08, 0xFF)
                if vk not in (0x0A, 0x0B) and user32.GetAsyncKeyState(vk) & 0x8000]
        if held:
            winput.send([winput.key_input(vk, True) for vk in held])
        return held

    # ================================================================== screen
    def monitors(self):
        import mss
        out = []
        with mss.MSS() as sct:
            for i, m in enumerate(sct.monitors[1:], start=1):
                mon = Monitor(index=i, left=m["left"], top=m["top"], width=m["width"], height=m["height"],
                              primary=(m["left"] == 0 and m["top"] == 0))
                mon.scale = self._monitor_scale(m["left"] + m["width"] // 2, m["top"] + m["height"] // 2)
                out.append(mon)
        return out

    @staticmethod
    def _monitor_scale(x, y) -> float:
        try:
            hmon = user32.MonitorFromPoint(wt.POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
            dx, dy = wt.UINT(), wt.UINT()
            if shcore and shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                return dx.value / 96.0
        except Exception:  # noqa: BLE001
            pass
        return 1.0

    def monitor_at(self, x, y):
        mons = self.monitors()
        return next((m for m in mons if m.contains(x, y)), None) or next((m for m in mons if m.primary), mons[0])

    def cursor_pos(self):
        return winput.cursor_pos()

    def capture(self, monitor=None, max_width=1280, quality=80, mode="full"):
        if monitor is None:
            return capture.grab(mode=mode, max_width=max_width, quality=quality)
        if isinstance(monitor, int):
            monitor = next(m for m in self.monitors() if m.index == monitor)
        import mss
        from PIL import Image
        with mss.MSS() as sct:
            raw = sct.grab(monitor.as_mss())
        img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        cx, cy = winput.cursor_pos()
        cursor = (cx - monitor.left, cy - monitor.top) if monitor.contains(cx, cy) else None
        fitted = capture._fit(img, max_width if mode == "full" or cursor is None else 768)
        return capture.Shot(images=capture.build_images(img, cursor, mode, max_width=max_width, quality=quality),
                            left=monitor.left, top=monitor.top, width=monitor.width, height=monitor.height,
                            img_w=fitted.width, img_h=fitted.height)

    def wait_screen_settle(self, region=None, timeout=1.0, threshold=1.5, interval=0.08):
        import mss
        from PIL import Image, ImageChops, ImageStat
        if region is None:
            m = self.monitor_at(*self.cursor_pos())
            box = m.as_mss()
        else:
            x, y, w, h = region
            box = {"left": int(x), "top": int(y), "width": max(1, int(w)), "height": max(1, int(h))}
        end = time.monotonic() + timeout
        prev = None
        with mss.MSS() as sct:
            while True:
                raw = sct.grab(box)
                im = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX").convert("L")
                if im.width > 200:
                    im = im.resize((200, max(1, round(im.height * 200 / im.width))), Image.BILINEAR)
                if prev is not None and ImageStat.Stat(ImageChops.difference(im, prev)).mean[0] <= threshold:
                    return True
                prev = im
                if time.monotonic() >= end:
                    return False
                time.sleep(interval)

    # ================================================================== windows and apps
    @staticmethod
    def _process_name(pid: int) -> str:
        if not pid:
            return ""
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wt.DWORD(1024)
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return os.path.basename(buf.value)
        finally:
            kernel32.CloseHandle(h)
        return ""

    def window(self, hwnd) -> Window:
        """Window for a raw HWND (empty Window for 0 / a dead handle)."""
        hwnd = _hwnd_of(hwnd)
        if not hwnd or not user32.IsWindow(hwnd):
            return Window()
        info = winput.window_info(hwnd)
        r = wt.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        return Window(handle=hwnd, title=info["title"], app=self._process_name(info["pid"]), pid=info["pid"],
                      rect=(r.left, r.top, r.right - r.left, r.bottom - r.top))

    def foreground(self):
        return self.window(user32.GetForegroundWindow())

    def focus_window(self, w, timeout_s=0.6):
        return winput.focus_window(_hwnd_of(w), timeout_s)

    def is_own_window(self, w):
        if isinstance(w, Window):
            return bool(w.pid) and w.pid == os.getpid()
        hwnd = _hwnd_of(w)
        return bool(hwnd) and winput.is_own_window(winput.window_info(hwnd))

    @staticmethod
    def _elevated(h) -> bool | None:
        tok = wt.HANDLE()
        if not advapi32.OpenProcessToken(h, TOKEN_QUERY, ctypes.byref(tok)):
            return None
        try:
            val, n = wt.DWORD(), wt.DWORD()
            if not advapi32.GetTokenInformation(tok, TokenElevation, ctypes.byref(val), 4, ctypes.byref(n)):
                return None
            return bool(val.value)
        finally:
            kernel32.CloseHandle(tok)

    def self_elevated(self) -> bool:
        return bool(self._elevated(kernel32.GetCurrentProcess()))

    def window_elevated(self, w):
        pid = w.pid if isinstance(w, Window) else winput.window_info(_hwnd_of(w)).get("pid", 0)
        if not pid or self.self_elevated():
            return False
        h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED: a higher-integrity process
        try:
            return bool(self._elevated(h))
        finally:
            kernel32.CloseHandle(h)

    @staticmethod
    def top_windows() -> list:
        """Visible, titled, unowned top-level HWNDs (what Alt+Tab roughly shows)."""
        out = []

        @WNDENUMPROC
        def cb(h, _):
            if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) and not user32.GetWindow(h, GW_OWNER):
                if not user32.GetWindowLongW(h, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
                    out.append(int(h))
            return True

        user32.EnumWindows(cb, 0)
        return out

    def close_window(self, w) -> bool:
        """Ask a window to close (WM_CLOSE): the app may still prompt to save."""
        hwnd = _hwnd_of(w)
        return bool(hwnd) and bool(user32.PostMessageW(hwnd, WM_CLOSE, 0, 0))

    def list_apps(self):
        t, apps = self._apps_cache
        if apps and time.monotonic() - t < 600:
            return list(apps)
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command",
                                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                                "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
                               capture_output=True, timeout=20, creationflags=0x08000000)
            data = json.loads(r.stdout.decode("utf-8", "replace") or "[]")
            if isinstance(data, dict):
                data = [data]
            apps = [{"name": d.get("Name") or "", "id": d.get("AppID") or ""} for d in data if d.get("AppID")]
        except Exception as e:  # noqa: BLE001
            print(f"[plat] Get-StartApps failed: {e}", flush=True)
            apps = []
        if apps:
            self._apps_cache = (time.monotonic(), apps)
        return list(apps)

    def _find_app(self, name: str) -> dict | None:
        n = name.strip().lower()
        apps = self.list_apps()
        for test in (lambda a: a["name"].lower() == n, lambda a: a["id"].lower() == n,
                     lambda a: a["name"].lower().startswith(n), lambda a: n in a["name"].lower()):
            hit = next((a for a in apps if test(a)), None)
            if hit:
                return hit
        return None

    @staticmethod
    def _find_shortcut(name: str) -> str | None:
        n = name.strip().lower()
        roots = [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu"),
                 os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu")]
        links = [p for r in roots if r and os.path.isdir(r) for p in glob.glob(os.path.join(r, "**", "*.lnk"),
                                                                                 recursive=True)]
        stem = lambda p: os.path.splitext(os.path.basename(p))[0].lower()  # noqa: E731
        return next((p for p in links if stem(p) == n), None) or next((p for p in links if n in stem(p)), None)

    @staticmethod
    def _is_uri(s: str) -> bool:
        return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]{1,}:", s)) and not re.match(r"^[a-zA-Z]:[\\/]", s)

    def _start(self, target: str) -> dict | None:
        """Start target; returns {"how", "match", "pid"} or None when nothing matched."""
        t = target.strip().strip('"')
        if not t:
            return None
        if self._is_uri(t):  # whatsapp:, ms-settings:, shell:AppsFolder\..., https://...
            os.startfile(t)
            return {"how": "uri", "match": re.split(r"[:\\/!]", t.split(":", 1)[-1] or t)[-1] or t, "pid": 0}
        if os.path.exists(t):
            os.startfile(t)
            return {"how": "path", "match": os.path.splitext(os.path.basename(t))[0], "pid": 0}
        if "!" in t and " " not in t:  # an AUMID
            os.startfile("shell:AppsFolder\\" + t)
            app = next((a for a in self.list_apps() if a["id"].lower() == t.lower()), None)
            return {"how": "aumid", "match": app["name"] if app else t.split("_")[0].split(".")[-1], "pid": 0}
        app = self._find_app(t)
        if app:
            os.startfile("shell:AppsFolder\\" + app["id"])
            return {"how": "startapps", "match": app["name"], "pid": 0, "id": app["id"]}
        lnk = self._find_shortcut(t)
        if lnk:
            os.startfile(lnk)
            return {"how": "lnk", "match": os.path.splitext(os.path.basename(lnk))[0], "pid": 0}
        exe = shutil.which(t) or shutil.which(t + ".exe")
        if exe:
            p = subprocess.Popen([exe], creationflags=0x00000008 | 0x00000200)  # DETACHED | NEW_PROCESS_GROUP
            return {"how": "exe", "match": os.path.splitext(os.path.basename(exe))[0], "pid": p.pid}
        return None

    def _matches(self, w: Window, words: list) -> bool:
        hay = f"{w.title} {w.app}".lower()
        return any(x in hay for x in words)

    def launch_app(self, name_or_id_or_uri, wait_s=8.0):
        before = set(self.top_windows())
        try:
            how = self._start(name_or_id_or_uri)
        except OSError as e:
            print(f"[plat] launch {name_or_id_or_uri!r} failed: {e}", flush=True)
            return None
        if not how:
            return None
        words = {w for w in re.split(r"[^a-z0-9]+", f"{how['match']} {name_or_id_or_uri}".lower()) if len(w) > 2}
        words -= {"exe", "lnk", "app", "shell", "appsfolder", "microsoft", "windows", "https", "http", "www", "com"}
        words = sorted(words) or [name_or_id_or_uri.lower()]
        end = time.monotonic() + wait_s
        fresh = None
        while time.monotonic() < end:
            new = [self.window(h) for h in self.top_windows() if h not in before]
            for w in new:
                if (how["pid"] and w.pid == how["pid"]) or self._matches(w, words):
                    return w
            fg = self.foreground()
            if fg and fg.handle not in before and not self.is_own_window(fg):
                fresh = fresh or fg
            if fg and self._matches(fg, words) and not self.is_own_window(fg):
                return fg  # an app that was already open came to the front
            time.sleep(0.15)
        if fresh:
            return fresh
        # already running and didn't come forward: hand back its window
        return next((w for w in map(self.window, self.top_windows()) if self._matches(w, words)), None)

    def open_url(self, url):
        try:
            os.startfile(url)
            return True
        except OSError:
            import webbrowser
            return webbrowser.open(url)

    def open_path(self, path):
        try:
            os.startfile(os.path.abspath(path))
            return True
        except OSError as e:
            print(f"[plat] open {path!r} failed: {e}", flush=True)
            return False

    # ================================================================== clipboard
    def clipboard_text(self):
        try:
            return winput.get_text()
        except OSError:
            return None

    def set_clipboard_text(self, text, private=True):
        try:
            return winput.set_text(text, private)
        except OSError:
            return False

    @staticmethod
    def parse_hdrop(raw: bytes) -> list:
        """File paths from CF_HDROP bytes (a DROPFILES header + a double-NUL-terminated list)."""
        if not raw or len(raw) < 20:
            return []
        off, _x, _y, _nc, wide = struct.unpack_from("<IiiII", raw, 0)
        body = raw[off:]
        text = body.decode("utf-16-le", "replace") if wide else body.decode("mbcs", "replace")
        return [p for p in text.split("\x00\x00", 1)[0].split("\x00") if p]

    @staticmethod
    def build_hdrop(paths: list) -> bytes:
        body = ("\x00".join(paths) + "\x00\x00").encode("utf-16-le")
        return struct.pack("<IiiII", 20, 0, 0, 0, 1) + body

    def clipboard_files(self):
        try:
            with winput.clip_lock, winput._Clipboard():
                raw = winput._get(CF_HDROP)
            return self.parse_hdrop(raw)
        except OSError:
            from .. import driveverify
            return driveverify.clipboard_files()

    def set_clipboard_files(self, paths):
        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        paths = [os.path.abspath(str(p)) for p in paths]
        if not paths or not all(os.path.exists(p) for p in paths):
            return False
        same = lambda: {os.path.normcase(p) for p in paths} <= {os.path.normcase(p) for p in self.clipboard_files()}  # noqa: E731,E501
        try:
            effect = user32.RegisterClipboardFormatW("Preferred DropEffect")
            items = {CF_HDROP: self.build_hdrop(paths)}
            if effect:
                items[effect] = (1).to_bytes(4, "little")  # DROPEFFECT_COPY
            if winput.write(items, private=False) and same():
                return True
        except OSError as e:
            print(f"[plat] native file clipboard failed: {e}", flush=True)
        if len(paths) == 1:  # the PowerShell way driveverify has always used
            from .. import driveverify
            return driveverify.set_clipboard_files(paths[0])
        return False

    def clipboard_seq(self):
        return winput.sequence()

    # ================================================================== accessibility
    def _cache_request(self):
        cr = getattr(self._tls, "cr", None)
        if cr is None:
            uia = _uia()
            U = _U()
            cr = uia.CreateCacheRequest()
            for p in PROPS:
                cr.AddProperty(p)
            cr.TreeScope = U.TreeScope_Element
            cr.AutomationElementMode = U.AutomationElementMode_Full
            self._tls.cr = cr
            self._tls.cond_all = uia.ControlViewCondition
            self._tls.cond_vis = uia.CreateAndCondition(uia.ControlViewCondition,
                                                        uia.CreatePropertyCondition(P_OFFSCREEN, False))
        return cr

    def _register(self, raw, prefix="x") -> str:
        with self._live_lock:
            self._extra_no += 1
            i = f"{prefix}{self._extra_no}"
            self._live[i] = raw
        return i

    @staticmethod
    def _cached(raw, pid):
        try:
            return raw.GetCachedPropertyValue(pid)
        except Exception:  # noqa: BLE001
            return None

    def _element(self, raw, el_id: str, depth=0, parent="") -> Element:
        g = lambda p: self._cached(raw, p)  # noqa: E731
        rect = (0, 0, 0, 0)
        try:
            b = raw.CachedBoundingRectangle
            rect = (int(b.left), int(b.top), int(b.right - b.left), int(b.bottom - b.top))
        except Exception:  # noqa: BLE001
            pass
        ct = int(g(P_TYPE) or 0)
        pats = [n for p, n in PATTERN_PROPS.items() if g(p)]
        return Element(id=el_id, name=str(g(P_NAME) or "")[:200], role=CONTROL_TYPES.get(ct, str(ct)), rect=rect,
                       value=str(g(P_VALUE) or "")[:500], enabled=bool(g(P_ENABLED)), patterns=pats,
                       pid=int(g(P_PID) or 0), hwnd_or_ref=int(g(P_HWND) or 0), depth=depth, parent=parent,
                       focused=bool(g(P_FOCUS)))

    def _listed(self, e: Element) -> bool:
        if e.name.strip():
            return True
        if any(p in ACTION_PATTERNS for p in e.patterns):
            return True
        ct = next((k for k, v in CONTROL_TYPES.items() if v == e.role), 0)
        return ct not in PLAIN and ct not in (50020, 50006)  # unnamed Text/Image say nothing

    def ax_tree(self, window=None, max_nodes=150, visible_only=True, deadline_s=1.5, max_visit=None):
        """See Platform.ax_tree. Breadth-first: one FindAllBuildCache(TreeScope_Children) per expanded node, every
        property fetched in that one cross-process call. Walk stops at max_nodes listed elements, max_visit
        visited nodes (default 6 x max_nodes) or deadline_s.

        Chromium (Chrome, Edge, Electron, WebView2) only builds its web tree after the first UIA client asks, so
        the first snapshot of such a window that comes back thin is retaken once after a short wait."""
        hwnd = _hwnd_of(window) if window is not None else int(user32.GetForegroundWindow() or 0)
        out = self._walk(hwnd, max_nodes, visible_only, deadline_s, max_visit)
        if hwnd and hwnd not in self._warm:
            self._warm.add(hwnd)
            if len(out) < min(40, max_nodes):
                buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(hwnd, buf, 64)
                if buf.value.startswith("Chrome_WidgetWin"):
                    time.sleep(0.3)
                    out = self._walk(hwnd, max_nodes, visible_only, deadline_s, max_visit)
        return out

    def _walk(self, hwnd, max_nodes, visible_only, deadline_s, max_visit):
        uia = _uia()
        U = _U()
        cr = self._cache_request()
        cond = self._tls.cond_vis if visible_only else self._tls.cond_all
        if not hwnd:
            return []
        t0 = time.perf_counter()
        try:
            root = uia.ElementFromHandleBuildCache(hwnd, cr)
        except Exception:  # noqa: BLE001
            return []
        with self._live_lock:
            self._snap_no += 1
            self._live = {k: v for k, v in self._live.items() if not k.startswith("e")}
        max_visit = max_visit or max(600, 6 * max_nodes)
        out, live = [], {}
        r0 = self._element(root, "e0")
        win_rect = winput.virtual_screen()  # window rects can be stale (tiling WMs, cloaked); clip to the desktop
        live["e0"] = root
        if self._listed(r0):
            out.append(r0)
        queue = [(root, "e0", 0)]
        visited, n = 1, 0
        while queue and len(out) < max_nodes and visited < max_visit:
            if time.perf_counter() - t0 > deadline_s:
                break
            raw, pid_, depth = queue.pop(0)
            try:
                kids = raw.FindAllBuildCache(U.TreeScope_Children, cond, cr)
                count = kids.Length if kids else 0
            except Exception:  # noqa: BLE001
                continue
            for i in range(count):
                try:
                    k = kids.GetElement(i)
                except Exception:  # noqa: BLE001
                    continue
                n += 1
                visited += 1
                eid = f"e{n}"
                e = self._element(k, eid, depth + 1, pid_)
                empty = e.rect[2] <= 0 or e.rect[3] <= 0
                if visible_only and not empty and not self._on_screen(e.rect, win_rect):
                    continue  # scrolled or moved off the desktop: skip it and its subtree
                live[eid] = k
                if self._listed(e) and len(out) < max_nodes and not (visible_only and empty):
                    out.append(e)  # rect-less wrappers (WebView2 groups) are walked through, not listed
                queue.append((k, eid, depth + 1))
        with self._live_lock:
            self._live.update(live)
        self.last_tree_ms = (time.perf_counter() - t0) * 1000
        return out

    @staticmethod
    def _on_screen(rect, win_rect) -> bool:
        x, y, w, h = rect
        if w <= 0 or h <= 0:
            return False
        wx, wy, ww, wh = win_rect
        if ww <= 0 or wh <= 0:
            return True
        return x < wx + ww and y < wy + wh and x + w > wx and y + h > wy

    def _live_el(self, el):
        """The live IUIAutomationElement for an Element / id, or None."""
        key = el.id if isinstance(el, Element) else str(el)
        with self._live_lock:
            return self._live.get(key)

    def _from_raw(self, raw) -> Element | None:
        if raw is None:
            return None
        try:
            raw = raw.BuildUpdatedCache(self._cache_request())
        except Exception:  # noqa: BLE001
            return None
        return self._element(raw, self._register(raw))

    def ax_element_at(self, x, y):
        try:
            from comtypes.gen.UIAutomationClient import tagPOINT
            _U()
            return self._from_raw(_uia().ElementFromPoint(tagPOINT(int(x), int(y))))
        except Exception:  # noqa: BLE001
            return None

    def ax_focused(self):
        try:
            return self._from_raw(_uia().GetFocusedElement())
        except Exception:  # noqa: BLE001
            return None

    def ax_find(self, name=None, role=None, window=None, contains=False):
        els = self.ax_tree(window, max_nodes=400)
        n = (name or "").strip().lower()
        r = (role or "").strip().lower()
        out = []
        for e in els:
            if r and e.role.lower() != r:
                continue
            if n:
                en = e.name.strip().lower()
                if not ((n in en) if contains else en == n):
                    continue
            out.append(e)
        return out

    def _pattern(self, raw, pattern_id, iface_name):
        U = _U()
        p = raw.GetCurrentPattern(pattern_id)
        if not p:
            return None
        return p.QueryInterface(getattr(U, iface_name))

    def ax_invoke(self, el):
        raw = self._live_el(el)
        e = el if isinstance(el, Element) else None
        if raw is not None:
            for pid_, iface, call, label in (
                    (UIA_InvokePatternId, "IUIAutomationInvokePattern", lambda p: p.Invoke(), "invoke"),
                    (UIA_SelectionItemPatternId, "IUIAutomationSelectionItemPattern", lambda p: p.Select(), "select"),
                    (UIA_TogglePatternId, "IUIAutomationTogglePattern", lambda p: p.Toggle(), "toggle"),
                    (UIA_LegacyIAccessiblePatternId, "IUIAutomationLegacyIAccessiblePattern",
                     self._default_action, "default")):
                try:
                    p = self._pattern(raw, pid_, iface)
                    if p is not None and call(p) is not False:
                        return label
                except Exception:  # noqa: BLE001
                    continue
            if e is None:
                try:
                    e = self._from_raw(raw)
                except Exception:  # noqa: BLE001
                    e = None
        if e is not None and e.rect[2] > 0 and e.rect[3] > 0:
            cx, cy = e.center
            return "click" if self.click(cx, cy) else ""
        return ""

    @staticmethod
    def _default_action(p):
        if not (p.CurrentDefaultAction or "").strip():
            return False
        p.DoDefaultAction()
        return True

    def ax_set_value(self, el, text):
        raw = self._live_el(el)
        if raw is None:
            return False
        try:
            p = self._pattern(raw, UIA_ValuePatternId, "IUIAutomationValuePattern")
            if p is not None and not p.CurrentIsReadOnly:
                p.SetValue(text)
                if _norm_text(text) in _norm_text(self._raw_text(raw)):
                    return True
        except Exception:  # noqa: BLE001
            pass
        try:
            raw.SetFocus()
        except Exception:  # noqa: BLE001
            e = el if isinstance(el, Element) else self._from_raw(raw)
            if e is None or not self.click(*e.center):
                return False
        time.sleep(0.08)
        self.press_combo("ctrl+a")
        self.paste_text(text, verify=False)
        time.sleep(0.1)
        return _norm_text(text) in _norm_text(self._raw_text(raw))

    def _raw_text(self, raw, limit=20000) -> str:
        """TextPattern text, else Value, else Name. A control that takes text (Text/Value pattern) returns its
        own text even when empty, never its label."""
        editable = False
        try:
            p = self._pattern(raw, UIA_TextPatternId, "IUIAutomationTextPattern")
            if p is not None:
                editable = True
                t = p.DocumentRange.GetText(limit)
                if t:
                    return t
        except Exception:  # noqa: BLE001
            pass
        try:
            p = self._pattern(raw, UIA_ValuePatternId, "IUIAutomationValuePattern")
            if p is not None:
                editable = True
                v = p.CurrentValue
                if v:
                    return str(v)
        except Exception:  # noqa: BLE001
            pass
        if editable:
            return ""
        try:
            return str(raw.CurrentName or "")
        except Exception:  # noqa: BLE001
            return ""

    def ax_text(self, el):
        raw = self._live_el(el)
        if raw is None:
            return el.value or el.name if isinstance(el, Element) else ""
        return self._raw_text(raw)

    def _focused_text(self) -> str | None:
        """Text of the focused control, None when it can't be read (or is Merope's own)."""
        try:
            raw = _uia().GetFocusedElement()
            if raw is None or raw.CurrentProcessId == os.getpid():
                return None
            for pid_, iface in ((UIA_ValuePatternId, "IUIAutomationValuePattern"),
                                (UIA_TextPatternId, "IUIAutomationTextPattern")):
                p = self._pattern(raw, pid_, iface)
                if p is None:
                    continue
                if pid_ == UIA_ValuePatternId:
                    return str(p.CurrentValue or "")
                return str(p.DocumentRange.GetText(20000) or "")
        except Exception:  # noqa: BLE001
            pass
        return None

    def ax_text_range_rects(self, el, substring):
        raw = self._live_el(el)
        if raw is None or not substring:
            return []
        try:
            p = self._pattern(raw, UIA_TextPatternId, "IUIAutomationTextPattern")
            if p is None:
                return []
            rng = p.DocumentRange.FindText(substring, False, True)
            if not rng:
                return []
            v = list(rng.GetBoundingRectangles() or [])
            return [tuple(int(round(c)) for c in v[k:k + 4]) for k in range(0, len(v) - 3, 4)]
        except Exception:  # noqa: BLE001
            return []

    # ================================================================== input blocker
    def input_blocker(self, on_escape=None, max_s=300.0):
        return WinBlocker(on_escape, max_s)

    # ================================================================== overlay windows
    def click_through(self, qwidget, on=True):
        """Same flags as fx.native_setup: TOOLWINDOW | NOACTIVATE, plus LAYERED | TRANSPARENT when on. Off drops
        only TRANSPARENT (a Qt translucent window must stay LAYERED)."""
        hwnd = _hwnd_of(qwidget)
        if not hwnd:
            return False
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if on:
            style |= WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_LAYERED | WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        ctypes.set_last_error(0)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        return ctypes.get_last_error() == 0

    def exclude_from_capture(self, qwidget, on=True):
        hwnd = _hwnd_of(qwidget)
        return bool(hwnd) and bool(user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE if on else WDA_NONE))

    def set_topmost(self, qwidget):
        hwnd = _hwnd_of(qwidget)
        return bool(hwnd) and bool(user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                                       SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE))
