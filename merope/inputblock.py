"""While Merope drives (merope/drive.py), the user's own mouse and keyboard are held back so a stray nudge can't
spoil a click; only Esc gets through, and Esc stops the drive. Like HeyClicky's ClickyUserInputBlocker
(findings/1-shell-platform.md §2.3: WH_MOUSE_LL + WH_KEYBOARD_LL that swallow user input during a drive, Escape
aborts, heartbeat and safety-timer watchdog).

- Merope's own SendInput events carry winput.MEROPE_SIGNATURE in dwExtraInfo and always pass.
- Esc (down) calls on_escape on a worker thread and is swallowed; the key-up passes so nothing stays stuck.
- Fail-open on every path: a safety timer (max_s) releases the block; pause() lifts it for consent cards; if the
  hook thread dies, Windows drops the hook (a slow callback also makes Windows remove it), so input comes back.
- Ctrl+Alt+Del and the secure desktop can't be blocked by any app; that is the user's last way out.
"""
import ctypes
import ctypes.wintypes as wt
import sys
import threading
import time

from .oshelp import WINFUNCTYPE, nowin_dll

user32 = nowin_dll("user32")     # stubs off Windows; macOS uses plat.mac.MacBlocker (end of the file)
kernel32 = nowin_dll("kernel32")

WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_KEYDOWN, WM_SYSKEYDOWN, WM_QUIT = 0x0100, 0x0104, 0x0012
VK_ESCAPE = 0x1B
LRESULT = ctypes.c_ssize_t
HOOKPROC = WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = (ctypes.c_int, HOOKPROC, wt.HINSTANCE, wt.DWORD)
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = (wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = (wt.HHOOK,)
user32.PostThreadMessageW.argtypes = (wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.GetMessageW.argtypes = (ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT)
kernel32.GetModuleHandleW.restype = wt.HMODULE


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


def _signature():
    from .winput import MEROPE_SIGNATURE
    return MEROPE_SIGNATURE


class InputBlocker:
    def __init__(self, on_escape=None, max_s: float = 300.0, watch_only: bool = False):
        self.on_escape = on_escape
        self.max_s = max_s
        self.watch_only = bool(watch_only)   # app recipes: never hold anything back, only report the user's input
        self.sig = _signature()
        self.paused = False
        self.escaped = False
        self.blocked_count = 0
        self.tid = None
        self.thread = None
        self.ready = threading.Event()
        self._kp = HOOKPROC(self._kb)
        self._mp = HOOKPROC(self._mouse)
        self._t0 = 0.0
        self.on_user = None      # takeover.TakeoverWatch.feed: the user's real input; True = they lead now
        self.leading = False     # the user leads (take over and teach): their input passes, Esc still stops
        self._held = set()

    # ---- decisions (pure, testable)
    def decide_key(self, vk: int, extra: int, down: bool) -> str:
        """'pass' | 'block' | 'escape' for one keyboard event."""
        if extra == self.sig or self.paused or self._expired() or self.watch_only:
            return "pass"
        if vk == VK_ESCAPE:
            return "escape" if down else "pass"
        return "pass" if self.leading else "block"

    def decide_mouse(self, extra: int) -> str:
        if extra == self.sig or self.paused or self._expired() or self.leading or self.watch_only:
            return "pass"
        return "block"

    def _expired(self) -> bool:
        return self._t0 and time.monotonic() - self._t0 > self.max_s

    # ---- hook callbacks (keep them tiny: Windows removes slow LL hooks)
    def _kb(self, code, wparam, lparam):
        if code >= 0:
            try:
                k = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                down = wparam in (WM_KEYDOWN, WM_SYSKEYDOWN)
                if self.on_user is not None and k.dwExtraInfo != self.sig and not self.paused:
                    self._observe_key(k.vkCode, k.scanCode, k.flags, down)
                d = self.decide_key(k.vkCode, k.dwExtraInfo, down)
                if d == "escape":
                    if not self.escaped:
                        self.escaped = True
                        if self.on_escape:
                            threading.Thread(target=self.on_escape, daemon=True, name="drive-esc").start()
                    return 1
                if d == "block":
                    self.blocked_count += 1
                    return 1
            except Exception:  # noqa: BLE001 - never trap the user's keyboard
                pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _mouse(self, code, wparam, lparam):
        if code >= 0:
            try:
                m = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if self.on_user is not None and m.dwExtraInfo != self.sig and not self.paused:
                    self._observe_mouse(wparam, m.pt.x, m.pt.y, m.flags, m.mouseData)
                if self.decide_mouse(m.dwExtraInfo) == "block":
                    self.blocked_count += 1
                    return 1
            except Exception:  # noqa: BLE001
                pass
        return user32.CallNextHookEx(None, code, wparam, lparam)

    def _observe_key(self, vk, scan, flags, down):
        from . import takeover as T
        try:
            if self.on_user(**T.win_key(vk, scan, flags, down, self._held, T.win_char_of)):
                self.leading = True
        except Exception:  # noqa: BLE001
            pass

    def _observe_mouse(self, msg, x, y, flags, data):
        from . import takeover as T
        try:
            kw = T.win_mouse(msg, x, y, flags, data)
            if kw and self.on_user(**kw):
                self.leading = True
        except Exception:  # noqa: BLE001
            pass

    def _run(self):
        self.tid = kernel32.GetCurrentThreadId()
        mod = kernel32.GetModuleHandleW(None)
        hk = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._kp, mod, 0)
        hm = user32.SetWindowsHookExW(WH_MOUSE_LL, self._mp, mod, 0)
        self.ready.set()
        msg = wt.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                pass
        finally:
            for h in (hk, hm):
                if h:
                    user32.UnhookWindowsHookEx(h)

    # ---- control
    def start(self):
        if self.thread and self.thread.is_alive():
            return self
        self._t0 = time.monotonic()
        self.escaped = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="merope-input-block")
        self.thread.start()
        self.ready.wait(1.0)
        # safety timer: unhook even if the drive never ends
        threading.Timer(self.max_s + 1.0, self.stop).start()
        return self

    def pause(self, on: bool = True):
        """Lift the block (e.g. while a consent card needs a click), and put it back."""
        self.paused = bool(on)

    def stop(self):
        t = self.thread
        if t and t.is_alive() and self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
            t.join(1.0)
        self.thread = None

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()


if sys.platform == "darwin":  # macOS: a CGEventTap blocker with the same API (plat/mac.py MacBlocker)
    from .plat.mac import MacBlocker as _MacBlocker

    class InputBlocker(_MacBlocker):  # noqa: F811
        def pause(self, on: bool = True):
            self.paused = bool(on)
