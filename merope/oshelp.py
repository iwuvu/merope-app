"""Small OS helpers shared by the Windows and macOS code paths (no third-party deps at import time).

- NO_WINDOW / NEW_CONSOLE / DETACHED / NEW_GROUP: subprocess creationflags on Windows, 0 elsewhere (POSIX Popen
  raises ValueError for any non-zero creationflags).
- startfile(target): os.startfile on Windows; `open` on macOS (files, folders, URLs, URI schemes).
- reveal(path): show a file selected in Explorer / Finder.
- open_terminal(cmdline): a visible console window running cmdline (cmd /c on Windows, Terminal.app on macOS).
- nowin_dll(name): ctypes.windll.<name> on Windows; on other systems a stub that accepts the argtypes/restype
  prototypes modules set at import time and raises OSError when a function is actually called. Lets the
  Windows-only helper modules import on macOS, where their public API is replaced by macOS implementations.
- vk_down(vk): GetAsyncKeyState-style "is this Windows virtual key / mouse button down", on macOS through Quartz.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

NO_WINDOW = 0x08000000 if IS_WIN else 0          # CREATE_NO_WINDOW
NEW_CONSOLE = 0x00000010 if IS_WIN else 0        # CREATE_NEW_CONSOLE
DETACHED = 0x00000008 if IS_WIN else 0           # DETACHED_PROCESS
NEW_GROUP = 0x00000200 if IS_WIN else 0          # CREATE_NEW_PROCESS_GROUP


def detach_kw(win_flags: int) -> dict:
    """Popen kwargs for a process that outlives us: Windows creationflags, POSIX its own session."""
    return {"creationflags": win_flags} if IS_WIN else {"start_new_session": True}


# ------------------------------------------------------------------------------------------------ opening things
def startfile(target) -> None:
    """Open a file, folder, URL or URI with its default handler. Raises OSError when it can't."""
    if IS_WIN:
        os.startfile(str(target))  # noqa: S606
        return
    cmd = ["open", str(target)] if IS_MAC else ["xdg-open", str(target)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise OSError((r.stderr or r.stdout or f"{cmd[0]} failed").strip())


def reveal(path) -> None:
    """Show path selected in its folder (Explorer /select, Finder `open -R`)."""
    if IS_WIN:
        subprocess.Popen(["explorer", "/select,", str(path)], creationflags=NO_WINDOW)
    elif IS_MAC:
        subprocess.Popen(["open", "-R", str(path)])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(str(path)) or "."])


def applescript_quote(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


def open_terminal(cmdline: str, env: dict | None = None) -> None:
    """A visible console running cmdline that stays open so its messages can be read."""
    if IS_WIN:
        comspec = os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe")
        subprocess.Popen(f'"{comspec}" /c "{cmdline} || pause"', env=env, creationflags=NEW_CONSOLE)
        return
    if IS_MAC:
        script = f'tell application "Terminal" to do script {applescript_quote(cmdline)}\n' \
                 'tell application "Terminal" to activate'
        subprocess.Popen(["osascript", "-e", script], env=env)
        return
    subprocess.Popen(["x-terminal-emulator", "-e", cmdline], env=env)


# ------------------------------------------------------------------------------------------------ ctypes stubs
class _NoWinFn:
    argtypes = None
    restype = None
    errcheck = None

    def __init__(self, name):
        self.__name__ = name

    def __call__(self, *a, **k):
        raise OSError(f"{self.__name__} is Windows-only")


class NoWinDLL:
    """Stands in for ctypes.windll.<dll> off Windows: prototypes can be set, calls raise OSError."""

    def __init__(self, name: str):
        self._name = name
        self._fns: dict = {}

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        f = self._fns.get(n)
        if f is None:
            f = self._fns[n] = _NoWinFn(f"{self._name}.{n}")
        return f


def nowin_dll(name: str, use_last_error: bool = False):
    if IS_WIN:
        if use_last_error:
            return ctypes.WinDLL(name, use_last_error=True)
        return getattr(ctypes.windll, name)
    return NoWinDLL(name)


WINFUNCTYPE = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)


# ------------------------------------------------------------------------------------------------ key state
# Windows virtual keys -> macOS virtual key codes (Carbon kVK_*), for the polling callers (fx, island, fx_scroll)
VK_TO_MAC = {
    0x08: 51, 0x09: 48, 0x0D: 36, 0x1B: 53, 0x20: 49, 0x21: 116, 0x22: 121, 0x23: 119, 0x24: 115,
    0x25: 123, 0x26: 126, 0x27: 124, 0x28: 125, 0x2E: 117,
    0x10: 56, 0x11: 55, 0x12: 58,                       # Shift, Ctrl (= Command on a Mac), Alt (= Option)
    0xA0: 56, 0xA1: 60, 0xA2: 59, 0xA3: 62, 0xA4: 58, 0xA5: 61, 0x5B: 55, 0x5C: 54,
}
VK_BUTTON = {0x01: 0, 0x02: 1, 0x04: 2}                 # mouse buttons -> CGMouseButton


def vk_down(vk: int) -> bool:
    """True while the Windows virtual key (or mouse button 0x01/0x02/0x04) is held."""
    try:
        if IS_WIN:
            return bool(ctypes.windll.user32.GetAsyncKeyState(int(vk)) & 0x8000)
        if IS_MAC:
            import Quartz
            st = Quartz.kCGEventSourceStateCombinedSessionState
            if vk in VK_BUTTON:
                return bool(Quartz.CGEventSourceButtonState(st, VK_BUTTON[vk]))
            kc = VK_TO_MAC.get(int(vk))
            return kc is not None and bool(Quartz.CGEventSourceKeyState(st, kc))
    except Exception:  # noqa: BLE001
        pass
    return False


# ------------------------------------------------------------------------------------------------ fonts
# Windows font families used by the UI and the overlay -> what a Mac has (Qt tries the list in order)
MAC_FONT_SUBSTITUTES = {
    "Segoe UI Variable Text": ["Helvetica Neue", "Helvetica"],
    "Segoe UI Variable Display": ["Helvetica Neue", "Helvetica"],
    "Segoe UI Variable Small": ["Helvetica Neue", "Helvetica"],
    "Segoe UI Variable": ["Helvetica Neue", "Helvetica"],
    "Segoe UI": ["Helvetica Neue", "Helvetica"],
    "Segoe Print": ["Noteworthy", "Bradley Hand", "Marker Felt"],
    "Ink Free": ["Noteworthy", "Bradley Hand", "Marker Felt"],
    "Cascadia Mono": ["SF Mono", "Menlo", "Monaco"],
    "Consolas": ["Menlo", "Monaco"],
}


def install_font_substitutes() -> None:
    """On macOS map the Windows font names to Mac fonts (call after the Qt application exists)."""
    if not IS_MAC:
        return
    try:
        from PySide6.QtGui import QFont
        for fam, subs in MAC_FONT_SUBSTITUTES.items():
            QFont.insertSubstitutions(fam, subs)
    except Exception:  # noqa: BLE001
        pass
