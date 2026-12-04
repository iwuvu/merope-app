"""Win32 input helpers shared by system_tools, dictation and drive (ctypes only, no pywin32).

- Clipboard: snapshot / restore, and writing text with the formats that keep it out of Windows clipboard
  history and cloud sync (ExcludeClipboardContentFromMonitorProcessing, CanIncludeInClipboardHistory=0,
  CanUploadToCloudClipboard=0).
- paste_text(): clipboard write + Ctrl+V via SendInput + restore of what was there before.
- SendInput builders for keys, Unicode typing and mouse buttons/wheel. Every event Merope injects carries
  MEROPE_SIGNATURE in dwExtraInfo so it can be told apart from the user's own input.
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time

from .oshelp import nowin_dll

# off Windows these are stubs (the prototypes below still apply); macOS swaps the API in at the end of the file
user32 = nowin_dll("user32", use_last_error=True)
kernel32 = nowin_dll("kernel32", use_last_error=True)

ULONG_PTR = ctypes.c_size_t
MEROPE_SIGNATURE = 0x4D45524F  # "MERO"

# ---------------------------------------------------------------- SendInput structures
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, KEYEVENTF_SCANCODE = 0x1, 0x2, 0x4, 0x8
MOUSEEVENTF_MOVE, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x1, 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x8, 0x10, 0x20, 0x40
MOUSEEVENTF_WHEEL, MOUSEEVENTF_HWHEEL = 0x800, 0x1000
MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_ABSOLUTE = 0x4000, 0x8000
WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wt.DWORD), ("wParamL", wt.WORD), ("wParamH", wt.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wt.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT
user32.MapVirtualKeyW.argtypes = [wt.UINT, wt.UINT]
user32.MapVirtualKeyW.restype = wt.UINT
user32.VkKeyScanW.argtypes = [wt.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.SetCursorPos.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int

# ---------------------------------------------------------------- key names
VK = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D, "shift": 0x10, "ctrl": 0x11, "control": 0x11,
    "alt": 0x12, "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22, "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28, "printscreen": 0x2C, "insert": 0x2D,
    "delete": 0x2E, "del": 0x2E, "win": 0x5B, "windows": 0x5B, "cmd": 0x5B, "meta": 0x5B, "super": 0x5B,
    "apps": 0x5D, "menu": 0x5D, "numlock": 0x90, "scrolllock": 0x91,
    "volumemute": 0xAD, "volumedown": 0xAE, "volumeup": 0xAF,
    "medianext": 0xB0, "mediaprev": 0xB1, "mediastop": 0xB2, "mediaplaypause": 0xB3, "playpause": 0xB3,
}
VK.update({f"f{i}": 0x6F + i for i in range(1, 25)})
VK.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})
VK.update({str(d): 0x30 + d for d in range(10)})
MODIFIERS = {0x10, 0x11, 0x12, 0x5B}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0x90}


def key_vk(name: str) -> int:
    """VK code for a key name ('ctrl', 'f5', 'a', '/', ...). Raises ValueError for unknown keys."""
    n = name.strip().lower().replace(" ", "")
    if n in VK:
        return VK[n]
    if len(name.strip()) == 1:
        r = user32.VkKeyScanW(name.strip())
        if r != -1 and (r & 0xFF) != 0xFF:
            return r & 0xFF
    raise ValueError(f"unknown key {name!r}")


def parse_combo(combo: str) -> list[int]:
    """'ctrl+shift+s' -> [VK_CONTROL, VK_SHIFT, 'S']. Modifiers first, then the main key(s)."""
    if not isinstance(combo, str) or not combo.strip():
        raise ValueError("empty key combination")
    s = combo.strip()
    parts = ["+"] if s == "+" else [p for p in s.replace("++", "+plus").split("+") if p.strip()]
    parts = ["+" if p == "plus" else p for p in parts]
    if not parts or len(parts) > 5:
        raise ValueError(f"bad key combination {combo!r}")
    vks = [key_vk(p) for p in parts]
    return sorted(vks, key=lambda v: 0 if v in MODIFIERS else 1)


def key_input(vk: int, up: bool = False) -> INPUT:
    scan = user32.MapVirtualKeyW(vk, 0) & 0xFF  # MAPVK_VK_TO_VSC
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=MEROPE_SIGNATURE)
    return i


def unicode_inputs(text: str) -> list[INPUT]:
    """Key down/up pairs typing text with KEYEVENTF_UNICODE (newline -> Enter, tab -> Tab)."""
    out = []
    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n":
            out += [key_input(0x0D), key_input(0x0D, True)]
            continue
        if ch == "\t":
            out += [key_input(0x09), key_input(0x09, True)]
            continue
        data = ch.encode("utf-16-le")
        for k in range(0, len(data), 2):  # surrogate pairs become two code units
            unit = int.from_bytes(data[k:k + 2], "little")
            for up in (False, True):
                i = INPUT(type=INPUT_KEYBOARD)
                i.ki = KEYBDINPUT(wVk=0, wScan=unit, dwFlags=KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0),
                                  time=0, dwExtraInfo=MEROPE_SIGNATURE)
                out.append(i)
    return out


def combo_inputs(vks: list[int]) -> list[INPUT]:
    return [key_input(v) for v in vks] + [key_input(v, True) for v in reversed(vks)]


def mouse_input(flags: int, data: int = 0, dx: int = 0, dy: int = 0) -> INPUT:
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx=dx, dy=dy, mouseData=ctypes.c_uint32(data).value, dwFlags=flags, time=0,
                      dwExtraInfo=MEROPE_SIGNATURE)
    return i


BUTTONS = {"left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP), "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
           "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}


def click_inputs(button: str = "left") -> list[INPUT]:
    down, up = BUTTONS[button]
    return [mouse_input(down), mouse_input(up)]


def wheel_inputs(notches: int, horizontal: bool = False) -> list[INPUT]:
    """notches > 0 scrolls down (or right); < 0 up (or left)."""
    n = max(-50, min(50, int(notches)))
    if horizontal:
        return [mouse_input(MOUSEEVENTF_HWHEEL, n * WHEEL_DELTA)]
    return [mouse_input(MOUSEEVENTF_WHEEL, -n * WHEEL_DELTA)]


def virtual_screen() -> tuple[int, int, int, int]:
    """(left, top, width, height) of the whole virtual desktop in physical px (process must be DPI aware)."""
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


def absolute_move_input(x: int, y: int) -> INPUT:
    """A MOVE|ABSOLUTE|VIRTUALDESK event for physical point (x, y), normalised to 0..65535."""
    vl, vt, vw, vh = virtual_screen()
    nx = round((x - vl) * 65535 / max(vw - 1, 1))
    ny = round((y - vt) * 65535 / max(vh - 1, 1))
    return mouse_input(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, nx, ny)


def send(inputs: list[INPUT]) -> int:
    """SendInput; returns how many events were injected."""
    if not inputs:
        return 0
    arr = (INPUT * len(inputs))(*inputs)
    return user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))


def press_combo(combo: str) -> int:
    ins = combo_inputs(parse_combo(combo))
    n = send(ins)
    if n != len(ins):  # never leave a key stuck down
        send([key_input(v, True) for v in parse_combo(combo)])
    return n


def type_text(text: str, chunk: int = 40, gap_s: float = 0.01) -> int:
    ins = unicode_inputs(text)
    sent = 0
    for k in range(0, len(ins), chunk * 2):
        sent += send(ins[k:k + chunk * 2])
        time.sleep(gap_s)
    return sent


def cursor_pos() -> tuple[int, int]:
    p = wt.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def move_to(x: int, y: int, glide_s: float = 0.0):
    """Put the pointer at physical (x, y); optionally glide there so the user can follow it."""
    x, y = int(round(x)), int(round(y))
    if glide_s > 0:
        sx, sy = cursor_pos()
        steps = max(2, int(glide_s / 0.015))
        for k in range(1, steps):
            t = k / steps
            t = t * t * (3 - 2 * t)
            user32.SetCursorPos(int(sx + (x - sx) * t), int(sy + (y - sy) * t))
            time.sleep(glide_s / steps)
    user32.SetCursorPos(x, y)


def modifiers_held() -> bool:
    return any(user32.GetAsyncKeyState(v) & 0x8000 for v in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def wait_modifiers_released(timeout_s: float = 1.5) -> bool:
    end = time.time() + timeout_s
    while modifiers_held():
        if time.time() > end:
            return False
        time.sleep(0.03)
    return True


def release_modifiers():
    """Let go of modifiers that are down (safety net after a failed combo). Only keys that are actually held get
    a key-up, so a stray Alt/Win release can't open a menu or Start."""
    ups = [key_input(v, True) for v in (0x10, 0x11, 0x12, 0x5B) if user32.GetAsyncKeyState(v) & 0x8000]
    if ups:
        send(ups)


# ---------------------------------------------------------------- windows
user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.IsWindow.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
kernel32.GetCurrentThreadId.restype = wt.DWORD


def window_info(hwnd) -> dict:
    if not hwnd:
        return {"hwnd": None, "title": "", "pid": 0}
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return {"hwnd": hwnd, "title": buf.value, "pid": pid.value}


def foreground() -> dict:
    return window_info(user32.GetForegroundWindow())


def is_own_window(info: dict) -> bool:
    return bool(info.get("pid")) and info["pid"] == os.getpid()


def focus_window(hwnd, timeout_s: float = 0.6) -> bool:
    """Bring hwnd back to the front (e.g. after a consent card took focus). True if it is foreground."""
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    if user32.GetForegroundWindow() == hwnd:
        return True
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if not user32.SetForegroundWindow(hwnd):
        fg = user32.GetForegroundWindow()
        a = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        b = kernel32.GetCurrentThreadId()
        if a and a != b and user32.AttachThreadInput(b, a, True):
            try:
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
            finally:
                user32.AttachThreadInput(b, a, False)
    end = time.time() + timeout_s
    while time.time() < end:
        if user32.GetForegroundWindow() == hwnd:
            return True
        time.sleep(0.03)
    return user32.GetForegroundWindow() == hwnd


# ---------------------------------------------------------------- clipboard
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
# formats whose handle is not an HGLOBAL (GDI objects, owner display, private ranges): never copied
_SKIP_FORMATS = {2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E}
SNAPSHOT_CAP = 32 * 1024 * 1024

user32.OpenClipboard.argtypes = [wt.HWND]
user32.OpenClipboard.restype = wt.BOOL
user32.CloseClipboard.restype = wt.BOOL
user32.EmptyClipboard.restype = wt.BOOL
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
user32.EnumClipboardFormats.argtypes = [wt.UINT]
user32.EnumClipboardFormats.restype = wt.UINT
user32.RegisterClipboardFormatW.argtypes = [wt.LPCWSTR]
user32.RegisterClipboardFormatW.restype = wt.UINT
user32.GetClipboardSequenceNumber.restype = wt.DWORD
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wt.HGLOBAL
kernel32.GlobalLock.argtypes = [wt.HGLOBAL]
kernel32.GlobalLock.restype = wt.LPVOID
kernel32.GlobalUnlock.argtypes = [wt.HGLOBAL]
kernel32.GlobalSize.argtypes = [wt.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalFree.argtypes = [wt.HGLOBAL]
kernel32.GlobalFree.restype = wt.HGLOBAL

clip_lock = threading.RLock()
_formats: dict[str, int] = {}


def private_formats() -> dict[int, bytes]:
    """The registered formats that keep text out of clipboard history / cloud clipboard, with their data."""
    zero = (0).to_bytes(4, "little")
    out = {}
    for name, data in (("ExcludeClipboardContentFromMonitorProcessing", zero),
                       ("CanIncludeInClipboardHistory", zero), ("CanUploadToCloudClipboard", zero)):
        if name not in _formats:
            _formats[name] = user32.RegisterClipboardFormatW(name)
        if _formats[name]:
            out[_formats[name]] = data
    return out


class _Clipboard:
    """Open the clipboard with a message-only owner window, retrying while another app holds it."""

    def __enter__(self):
        self.hwnd = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, wt.HWND(-3), None, None, None)
        for _ in range(25):
            if user32.OpenClipboard(self.hwnd):
                return self
            time.sleep(0.02)
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
        raise OSError("the clipboard is busy (another app has it open)")

    def __exit__(self, *exc):
        user32.CloseClipboard()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)


def _put(fmt: int, data: bytes) -> bool:
    h = kernel32.GlobalAlloc(GMEM_MOVEABLE, max(len(data), 1))
    if not h:
        return False
    p = kernel32.GlobalLock(h)
    if not p:
        kernel32.GlobalFree(h)
        return False
    ctypes.memmove(p, data, len(data))
    kernel32.GlobalUnlock(h)
    if not user32.SetClipboardData(fmt, h):
        kernel32.GlobalFree(h)  # ownership only passes to the system on success
        return False
    return True


def _get(fmt: int) -> bytes | None:
    h = user32.GetClipboardData(fmt)
    if not h:
        return None
    size = kernel32.GlobalSize(h)
    p = kernel32.GlobalLock(h)
    if not p:
        return None
    try:
        return ctypes.string_at(p, size)
    finally:
        kernel32.GlobalUnlock(h)


def _text_bytes(text: str) -> bytes:
    return text.encode("utf-16-le") + b"\x00\x00"


def get_text() -> str | None:
    with clip_lock, _Clipboard():
        raw = _get(CF_UNICODETEXT)
    if raw is None:
        return None
    return raw.decode("utf-16-le", errors="replace").split("\x00", 1)[0]


def write(items: dict[int, bytes], private: bool = True) -> bool:
    """Replace the clipboard with items {format: bytes}; private adds the history/cloud exclusion formats."""
    with clip_lock, _Clipboard():
        user32.EmptyClipboard()
        ok = all(_put(f, d) for f, d in items.items())
        if private:
            for f, d in private_formats().items():
                _put(f, d)
    return ok


def set_text(text: str, private: bool = True) -> bool:
    return write({CF_UNICODETEXT: _text_bytes(text)}, private)


def snapshot() -> dict[int, bytes]:
    """Copy every HGLOBAL-backed format currently on the clipboard (text, HTML, DIB images, file lists...)."""
    out, total = {}, 0
    with clip_lock, _Clipboard():
        fmt = user32.EnumClipboardFormats(0)
        while fmt:
            if fmt not in _SKIP_FORMATS and not (0x200 <= fmt <= 0x3FF):
                try:
                    data = _get(fmt)
                except OSError:
                    data = None
                if data is not None:
                    total += len(data)
                    if total > SNAPSHOT_CAP:  # huge content: keep just the text
                        out = {f: d for f, d in out.items() if f == CF_UNICODETEXT}
                        t = _get(CF_UNICODETEXT)
                        if t is not None:
                            out[CF_UNICODETEXT] = t
                        break
                    out[fmt] = data
            fmt = user32.EnumClipboardFormats(fmt)
    return out


def restore(snap: dict[int, bytes]) -> bool:
    if not snap:
        with clip_lock, _Clipboard():
            return bool(user32.EmptyClipboard())
    # the restored copy is marked private too, so it doesn't appear twice in the history
    return write(snap, private=True)


def sequence() -> int:
    return user32.GetClipboardSequenceNumber()


def focused_text(max_chars: int = 20000) -> str | None:
    """The text of the focused field (UI Automation Value, else its TextPattern document), or None when it can't
    be read (no UIA, a password box, an app that doesn't say)."""
    try:
        from comtypes.gen import UIAutomationClient as UIA

        from . import snap
        el = snap._uia().GetFocusedElement()
        if el is None:
            return None
        p = el.GetCurrentPattern(UIA.UIA_ValuePatternId)
        if p:
            v = p.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
            if v is not None:
                return str(v)[-max_chars:]
        p = el.GetCurrentPattern(UIA.UIA_TextPatternId)
        if p:
            return str(p.QueryInterface(UIA.IUIAutomationTextPattern).DocumentRange.GetText(max_chars) or "")
    except Exception:  # noqa: BLE001
        return None
    return None


_P = {"is_password": 30019, "name": 30005, "automation_id": 30011, "class_name": 30012, "help": 30013,
      "aria_role": 30101, "aria_props": 30102, "localized": 30004}


def _uia_url_host(uia, el) -> str:
    """The host of the web page around el: Chromium and Firefox give their Document element the page's URL as its
    Value. Walks up at most 30 parents; "" outside a page."""
    from urllib.parse import urlsplit
    walker = uia.ControlViewWalker
    node = el
    for _ in range(30):
        if node is None:
            return ""
        try:
            if node.CurrentControlType == 50030:  # Document
                v = str(node.GetCurrentPropertyValue(30045) or "")
                if "://" in v:
                    return (urlsplit(v).hostname or "").lower()
            node = walker.GetParentElement(node)
        except Exception:  # noqa: BLE001
            return ""
    return ""


def focused_field(before_chars: int = 200, want_before: bool = True) -> dict:
    """The focused control's facts for dictation (merope/dictation_field.py props): app, exe, pid, own, host, role,
    labels, is_password, secure (the reason, "" if not) and up to before_chars of text before the caret. Nothing is
    read from a secure field. {} when UI Automation can't say."""
    try:
        from comtypes.gen import UIAutomationClient as UIA

        from . import dictation_field as DF
        from . import snap, winutil
        uia = snap._uia()
        el = uia.GetFocusedElement()
        if el is None:
            return {}
        pid = int(el.CurrentProcessId or 0)
        out = {"pid": pid, "own": pid == os.getpid(), "app": winutil.app_name(pid) if pid else ""}
        out["exe"] = (out["app"] + ".exe") if out["app"] else ""
        ct = int(el.CurrentControlType or 0)
        out["role"] = {50004: "Edit", 50030: "Document", 50003: "ComboBox"}.get(ct, str(ct))
        for k, pidn in _P.items():
            try:
                v = el.GetCurrentPropertyValue(pidn)
                out[k] = bool(v) if k == "is_password" else str(v or "")
            except Exception:  # noqa: BLE001
                pass
        ap = out.get("aria_props", "")
        m = [s.split("=", 1)[1] for s in ap.split(";") if s.strip().lower().startswith("autocomplete=")]
        if m:
            out["autocomplete"] = m[0]
        if DF.is_browser(out["app"]):
            out["host"] = _uia_url_host(uia, el)
        out["secure"] = DF.secure_reason(out)
        if out["secure"] or out["own"] or not want_before:
            return out
        before = ""
        p = el.GetCurrentPattern(UIA.UIA_TextPatternId)
        if p:
            tp = p.QueryInterface(UIA.IUIAutomationTextPattern)
            sel = tp.GetSelection()
            if sel and sel.Length:
                r = sel.GetElement(0).Clone()
                r.MoveEndpointByRange(1, r, 0)          # End -> Start: a caret at the selection's start
                r.MoveEndpointByUnit(0, 0, -int(before_chars))   # Start back by characters
                before = str(r.GetText(before_chars + 50) or "")
        if not before:
            p = el.GetCurrentPattern(UIA.UIA_ValuePatternId)
            if p:
                before = str(p.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue or "")
        out["before"] = before.replace("\r\n", "\n")[-before_chars:]
        return out
    except Exception:  # noqa: BLE001
        return {}


def _norm(s: str) -> str:
    return " ".join(str(s or "").split())


def landed(text: str, before: str | None, after: str | None) -> bool | None:
    """Did text land in the field? True (its tail is there now and the field changed), False (the field reads the
    same as before: nothing arrived), None (can't tell: unreadable field). Pure (tests)."""
    if after is None:
        return None
    a, needle = _norm(after), _norm(text)[-40:]
    if before is not None and a == _norm(before):
        return False
    if not needle:
        return None
    return True if needle in a else None


def paste_text(text: str, target_hwnd=None, settle_s: float = 0.45, restore_after: bool = True,
               verify: bool = True, type_fallback: bool = False) -> dict:
    """Paste text into the focused field: private clipboard write, Ctrl+V, then put the old clipboard back.

    HeyClicky's PasteTextVerifyingLandingAsync: the clipboard sequence number is checked right before Ctrl+V (another
    app wrote the clipboard in between: write ours again), and with verify the field is read back (UI Automation)
    before and after. type_fallback: when the read-back shows nothing arrived and the text is short, type it with
    Unicode SendInput instead.

    Returns {"ok": bool, "error": str|None, "restored": bool, "window": title, "landed": True|False|None,
    "typed": bool}.
    """
    res = {"ok": False, "error": None, "restored": False, "window": "", "landed": None, "typed": False}
    if not text:
        res["error"] = "empty text"
        return res
    with clip_lock:
        if target_hwnd and not focus_window(target_hwnd):
            res["error"] = "could not bring the target window back to the front"
            return res
        res["window"] = foreground().get("title", "")
        if not wait_modifiers_released():
            res["error"] = "a modifier key (Ctrl/Alt/Shift/Win) is still held down"
            return res
        try:
            old = snapshot()
        except OSError as e:
            old = None
            print(f"[winput] snapshot failed: {e}", flush=True)
        before = focused_text() if verify else None
        if not set_text(text, private=True):
            res["error"] = "could not write the clipboard"
            return res
        mine = sequence()
        if sequence() != mine or get_text() != text:   # a clipboard manager / another app got in between
            set_text(text, private=True)
            mine = sequence()
        ins = combo_inputs([0x11, key_vk("v")])
        sent = send(ins)
        if sent != len(ins):
            release_modifiers()
            res["error"] = f"SendInput injected {sent} of {len(ins)} key events (blocked by a higher-privilege app?)"
        else:
            res["ok"] = True
        time.sleep(settle_s)  # let the target read the clipboard before restoring
        if verify and res["ok"]:
            res["landed"] = landed(text, before, focused_text())
            if res["landed"] is False and type_fallback and len(text) <= 200:
                if type_text(text) > 0:
                    res["typed"] = True
                    time.sleep(0.1)
                    res["landed"] = landed(text, before, focused_text())
        if restore_after and old is not None and sequence() == mine:
            try:
                res["restored"] = restore(old)
            except OSError as e:
                print(f"[winput] restore failed: {e}", flush=True)
    return res


# ---------------------------------------------------------------- the last text Merope typed (edit_typed)
# insert_text and dictation record what they pasted, so "make that shorter" can replace exactly that text.
_last_insert: dict = {}
_insert_lock = threading.Lock()


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", wt.HWND), ("hwndFocus", wt.HWND),
                ("hwndCapture", wt.HWND), ("hwndMenuOwner", wt.HWND), ("hwndMoveSize", wt.HWND),
                ("hwndCaret", wt.HWND), ("rcCaret", wt.RECT)]


user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(_GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wt.BOOL


def caret_info(hwnd) -> tuple | None:
    """(caret window, left, top) of the system caret in hwnd's GUI thread, or None (no Win32 caret: browsers,
    many modern apps). Used to tell whether the caret still sits where a paste left it."""
    if not hwnd:
        return None
    tid = user32.GetWindowThreadProcessId(hwnd, None)
    gi = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
    if not tid or not user32.GetGUIThreadInfo(tid, ctypes.byref(gi)) or not gi.hwndCaret:
        return None
    return (int(gi.hwndCaret or 0), gi.rcCaret.left, gi.rcCaret.top)


def record_insert(hwnd, text: str, method: str = "paste", window: str = "", caret="auto"):
    """Remember text Merope just put into window hwnd (insert_text, dictation, edit_typed)."""
    if not text:
        return
    if caret == "auto":
        try:
            caret = caret_info(hwnd)
        except Exception:  # noqa: BLE001
            caret = None
    with _insert_lock:
        _last_insert.clear()
        _last_insert.update(hwnd=hwnd, text=text, time=time.time(), method=method,
                            window=window or (window_info(hwnd).get("title", "") if hwnd else ""), caret=caret)


def last_insert(max_age_s: float | None = None) -> dict:
    """A copy of the last insert ({hwnd, text, time, method, window, caret}), {} when none (or older)."""
    with _insert_lock:
        rec = dict(_last_insert)
    if rec and max_age_s is not None and time.time() - rec.get("time", 0) > max_age_s:
        return {}
    return rec


def forget_insert():
    with _insert_lock:
        _last_insert.clear()


def text_units(text: str) -> int:
    """How many Shift+Left presses select text that was pasted: UTF-16 units, a line break counted once."""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    return len(t.encode("utf-16-le")) // 2


def uia_select_text(text: str) -> bool:
    """Select the last occurrence of text in the focused element with UI Automation (TextPattern FindText
    backwards + Select), checking the selection afterwards. False when the app has no TextPattern or the text
    isn't found."""
    try:
        from . import snap
        from comtypes.gen.UIAutomationClient import IUIAutomationTextPattern
        uia = snap._uia()
        el = uia.GetFocusedElement()
        if not el or el.CurrentProcessId == os.getpid():
            return False
        p = el.GetCurrentPattern(10014)  # TextPattern
        if not p:
            return False
        tp = p.QueryInterface(IUIAutomationTextPattern)
        rng = tp.DocumentRange.FindText(text, True, False)  # backward: the newest copy
        if not rng:
            return False
        rng.Select()
        sel = tp.GetSelection()
        got = sel.GetElement(0).GetText(len(text) + 8) if sel and sel.Length else ""
        return got.replace("\r\n", "\n").replace("\r", "\n") == text.replace("\r\n", "\n").replace("\r", "\n")
    except Exception as e:  # noqa: BLE001
        print(f"[winput] UIA select failed: {e}", flush=True)
        return False


class EditOps:
    """The real input operations replace_inserted() uses; tests pass a fake with the same methods."""

    def focus(self, hwnd) -> bool:
        return focus_window(hwnd)

    def uia_select(self, text) -> bool:
        return uia_select_text(text)

    def caret(self, hwnd):
        return caret_info(hwnd)

    def press(self, combo, times=1) -> bool:
        if not wait_modifiers_released():
            return False
        vks = parse_combo(combo)
        ins = combo_inputs(vks) * max(1, int(times))
        sent = 0
        for k in range(0, len(ins), 200):  # long selections go in batches
            sent += send(ins[k:k + 200])
        if sent != len(ins):
            release_modifiers()
            return False
        return True

    def paste(self, text, hwnd) -> dict:
        return paste_text(text, hwnd)

    def sleep(self, s):
        time.sleep(s)


SHIFT_LEFT_MAX = 2000  # longer inserts are not selected key by key


def replace_inserted(rec: dict, new_text: str, ops=None) -> dict:
    """Replace the text recorded by record_insert() with new_text in its window.

    Strategies, in order: UI Automation finds the inserted text and selects it; else, when the caret is still
    where the paste left it, Shift+Left x len(text) selects it; else Ctrl+Z undoes the paste. Then new_text is
    pasted (history-excluded clipboard). Returns {"ok", "method", "error", "window"}.
    """
    ops = ops or EditOps()
    out = {"ok": False, "method": "", "error": None, "window": rec.get("window", "")}
    old, hwnd = rec.get("text") or "", rec.get("hwnd")
    if not old or not hwnd:
        out["error"] = "there is no text I typed to change"
        return out
    if not new_text:
        out["error"] = "new_text is empty"
        return out
    if not ops.focus(hwnd):
        out["error"] = "could not bring that window back to the front"
        return out
    ops.sleep(0.12)
    if ops.uia_select(old):
        method = "uia"
    else:
        caret, then = ops.caret(hwnd), rec.get("caret")
        if then and caret == tuple(then) and text_units(old) <= SHIFT_LEFT_MAX:
            if not ops.press("shift+left", text_units(old)):
                out["error"] = "could not select the text (keys were blocked or a modifier is held)"
                return out
            method = "shift_left"
        else:
            if not ops.press("ctrl+z"):
                out["error"] = "could not undo the text (keys were blocked or a modifier is held)"
                return out
            method = "undo"
        ops.sleep(0.08)
    res = ops.paste(new_text, hwnd)
    out["method"] = method
    if not res.get("ok"):
        out["error"] = res.get("error") or "paste failed"
        return out
    out.update(ok=True, window=res.get("window") or out["window"])
    return out


if sys.platform == "darwin":  # macOS: the same API through merope.plat (winput_mac.py)
    from .winput_mac import *  # noqa: E402,F401,F403
    from .winput_mac import (BUTTONS, EditOps, MEROPE_SIGNATURE, _last_insert, clip_lock,  # noqa: E402,F401
                             replace_inserted)
