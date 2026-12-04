"""The OS boundary: one interface that drive, macros, the overlay and the Mac port talk to.

Named `plat` (not `platform`): mcp_google.py / mcp_mail.py can be run as scripts, which puts merope/merope/ on
sys.path, and a `platform` package there would shadow the stdlib module that requests, uuid etc. import.

Coordinates are always physical pixels of the virtual desktop (Windows: the process is per-monitor DPI aware;
macOS: points are converted with `Platform.to_pixels` / `to_points`, see mac.py).

Backends: plat/win.py (ctypes + comtypes UI Automation, wrapping winput/capture/snap/driveverify/inputblock) and
plat/mac.py (pyobjc: Quartz, ApplicationServices AX, AppKit). Pick one with `merope.plat.get()`.
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class Element:
    """One accessibility node from a snapshot (UI Automation on Windows, AX on macOS).

    id is stable for one ax_tree() snapshot ("e1", "e2", ...) and maps to the live element the backend keeps, so
    ax_invoke("e7") works until the next snapshot. rect is (x, y, w, h) in physical px.
    """
    id: str
    name: str = ""
    role: str = ""                 # "Button", "Edit", "ListItem", ... (Windows control type name / AX role)
    rect: tuple = (0, 0, 0, 0)     # (x, y, w, h) physical px
    value: str = ""
    enabled: bool = True
    patterns: list = field(default_factory=list)  # "invoke", "value", "toggle", "select", "expand", "text", ...
    pid: int = 0
    hwnd_or_ref: Any = None        # Windows: native window handle of the node (0 if none); macOS: AXUIElementRef
    depth: int = 0
    parent: str = ""               # id of the parent node in the same snapshot ("" for the root)
    focused: bool = False

    @property
    def center(self) -> tuple:
        x, y, w, h = self.rect
        return (x + w // 2, y + h // 2)

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "role": self.role, "rect": list(self.rect), "value": self.value,
                "enabled": self.enabled, "patterns": list(self.patterns), "pid": self.pid}


@dataclass
class Window:
    """A top-level window. handle: HWND (int) on Windows, CGWindowID on macOS."""
    handle: Any = None
    title: str = ""
    app: str = ""                  # process image name ("notepad.exe") / bundle or localized app name
    pid: int = 0
    rect: tuple = (0, 0, 0, 0)     # (x, y, w, h) physical px

    def __bool__(self):
        return bool(self.handle) or bool(self.pid)


@dataclass
class Monitor:
    """A display in physical px. index 1.. like mss (0 would be the whole virtual desktop)."""
    index: int = 1
    left: int = 0
    top: int = 0
    width: int = 0
    height: int = 0
    primary: bool = False
    scale: float = 1.0             # pixels per point/DIP (Windows: dpi/96, macOS: backingScaleFactor)

    def contains(self, x, y) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height

    def as_mss(self) -> dict:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}


class InputBlockerHandle(abc.ABC):
    """What input_blocker() returns. While started, the user's mouse/keyboard are swallowed (Merope's own
    injected events pass); Esc calls on_escape. Always fail-open: a safety timer releases after max_s."""

    @abc.abstractmethod
    def start(self): ...

    @abc.abstractmethod
    def pause(self): ...

    @abc.abstractmethod
    def resume(self): ...

    @abc.abstractmethod
    def stop(self): ...

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *exc):
        self.stop()


class Platform(abc.ABC):
    """Every method must be safe to call: on failure return False / None / [] rather than raise, unless noted."""

    name = "base"

    # ------------------------------------------------------------------ input
    @abc.abstractmethod
    def move_to(self, x: int, y: int, glide_s: float = 0.0) -> None:
        """Put the pointer at physical (x, y). glide_s > 0 eases it there so the user can follow it."""

    @abc.abstractmethod
    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> bool:
        """Move to (x, y) and click button ("left" | "right" | "middle") count times (2 = double click).
        True when every event was injected."""

    @abc.abstractmethod
    def drag(self, x1: int, y1: int, x2: int, y2: int, duration_s: float = 0.35, button: str = "left") -> bool:
        """Press at (x1, y1), move in steps to (x2, y2) over duration_s, release. True when injected."""

    @abc.abstractmethod
    def scroll(self, x: int, y: int, dy: int = 0, dx: int = 0) -> bool:
        """Scroll at (x, y) by wheel notches: dy > 0 scrolls down, dx > 0 scrolls right."""

    @abc.abstractmethod
    def type_text(self, text: str) -> int:
        """Type text as Unicode key events (no clipboard). Returns how many events were injected."""

    @abc.abstractmethod
    def press_combo(self, combo: str) -> bool:
        """Press a combination like "ctrl+shift+s", "enter", "cmd+v". Modifiers are always released after."""

    @abc.abstractmethod
    def paste_text(self, text: str, verify: bool = True) -> bool:
        """Put text into the focused field via the clipboard (history-excluded where the OS allows) and restore
        the old clipboard. verify=True reads the focused control back and returns True only when the text landed
        (when the control can't be read, a clean injection counts as landed)."""

    @abc.abstractmethod
    def release_modifiers(self) -> None:
        """Send key-ups for Ctrl/Alt/Shift/Win(Cmd) that are currently held."""

    @abc.abstractmethod
    def release_stranded_keys(self) -> list:
        """Send key-ups for every key the OS reports as down (after a crash mid-combo). Returns the key codes."""

    # ------------------------------------------------------------------ screen
    @abc.abstractmethod
    def monitors(self) -> list:
        """All displays as [Monitor], primary first is not guaranteed; index matches mss."""

    @abc.abstractmethod
    def monitor_at(self, x: int, y: int) -> Monitor:
        """The monitor containing (x, y), else the primary one."""

    @abc.abstractmethod
    def cursor_pos(self) -> tuple:
        """(x, y) of the pointer in physical px."""

    @abc.abstractmethod
    def capture(self, monitor: Monitor | int | None = None, max_width: int = 1280, quality: int = 80,
                mode: str = "full"):
        """Screenshot as capture.Shot. monitor None = the monitor under the pointer (capture.grab);
        mode "full" | "lean" | "text" as in capture.build_images."""

    @abc.abstractmethod
    def wait_screen_settle(self, region: tuple | None = None, timeout: float = 1.0, threshold: float = 1.5,
                           interval: float = 0.08) -> bool:
        """Grab region (x, y, w, h) (None = monitor under the pointer) until two consecutive small grabs are
        nearly equal (mean abs difference <= threshold on 0-255 grey). True if it settled within timeout."""

    # ------------------------------------------------------------------ windows and apps
    @abc.abstractmethod
    def foreground(self) -> Window:
        """The window that has the keyboard focus (an empty Window when none)."""

    @abc.abstractmethod
    def focus_window(self, w: Window | Any, timeout_s: float = 0.6) -> bool:
        """Bring w (a Window or a raw handle) to the front. True if it is foreground afterwards."""

    @abc.abstractmethod
    def is_own_window(self, w: Window | Any) -> bool:
        """True when w belongs to this process (Merope's own windows)."""

    @abc.abstractmethod
    def window_elevated(self, w: Window | Any) -> bool:
        """True when input to w will be blocked by privilege isolation: Windows UIPI (w's process is elevated and
        we are not); macOS: we lack the Accessibility permission."""

    @abc.abstractmethod
    def launch_app(self, name_or_id_or_uri: str, wait_s: float = 8.0) -> Window | None:
        """Open an app by display name ("WhatsApp"), id (AUMID / bundle id), shortcut, executable or URI
        ("whatsapp:", "ms-settings:"), then wait up to wait_s for its window. Returns the Window or None."""

    @abc.abstractmethod
    def list_apps(self) -> list:
        """Installed launchable apps as [{"name": ..., "id": ...}] (Windows: Get-StartApps; macOS: /Applications)."""

    @abc.abstractmethod
    def open_url(self, url: str) -> bool:
        """Open url in the default handler (browser for http(s))."""

    @abc.abstractmethod
    def open_path(self, path: str) -> bool:
        """Open a file or folder with its default app."""

    # ------------------------------------------------------------------ clipboard
    @abc.abstractmethod
    def clipboard_text(self) -> str | None:
        """Text on the clipboard, None when there is none."""

    @abc.abstractmethod
    def set_clipboard_text(self, text: str, private: bool = True) -> bool:
        """Replace the clipboard with text; private keeps it out of clipboard history / cloud sync."""

    @abc.abstractmethod
    def clipboard_files(self) -> list:
        """Absolute paths of the files on the clipboard (a copied file list), [] when none."""

    @abc.abstractmethod
    def set_clipboard_files(self, paths) -> bool:
        """Put files on the clipboard as if copied in Explorer/Finder (paste attaches them). paths: a path or a
        list. True only when reading the clipboard back shows them."""

    @abc.abstractmethod
    def clipboard_seq(self) -> int:
        """A number that changes on every clipboard write (GetClipboardSequenceNumber / changeCount)."""

    # ------------------------------------------------------------------ accessibility
    @abc.abstractmethod
    def ax_tree(self, window: Window | Any = None, max_nodes: int = 150, visible_only: bool = True) -> list:
        """Snapshot of the window's controls (None = foreground) as [Element], parents before children. Pure
        layout containers without a name are walked through but not listed. Ids map to live elements until the
        next snapshot."""

    @abc.abstractmethod
    def ax_element_at(self, x: int, y: int) -> Element | None:
        """The element under physical (x, y)."""

    @abc.abstractmethod
    def ax_focused(self) -> Element | None:
        """The element with keyboard focus."""

    @abc.abstractmethod
    def ax_find(self, name: str | None = None, role: str | None = None, window: Window | Any = None,
                contains: bool = False) -> list:
        """Elements of a fresh ax_tree(window) whose name equals (or contains, case-insensitive) name and whose
        role matches role (case-insensitive). Both None returns the whole snapshot."""

    @abc.abstractmethod
    def ax_invoke(self, el: Element | str) -> str:
        """Activate el (Element or snapshot id). Tries Invoke, SelectionItem.Select, Toggle,
        LegacyIAccessible.DoDefaultAction (macOS: AXPress, AXConfirm), then a real click at its centre.
        Returns the method used ("invoke", "select", "toggle", "default", "click"), "" on failure."""

    @abc.abstractmethod
    def ax_set_value(self, el: Element | str, text: str) -> bool:
        """Set el's text: ValuePattern.SetValue (macOS kAXValueAttribute), else focus + paste. Reads the value
        back; True when it now holds text."""

    @abc.abstractmethod
    def ax_text(self, el: Element | str) -> str:
        """The element's text: TextPattern document text, else Value, else Name."""

    @abc.abstractmethod
    def ax_text_range_rects(self, el: Element | str, substring: str) -> list:
        """Rectangles [(x, y, w, h)] of the first occurrence of substring inside el (one per line), for
        highlights. [] when the control has no text pattern or the text isn't there."""

    # ------------------------------------------------------------------ input blocker
    @abc.abstractmethod
    def input_blocker(self, on_escape: Callable | None = None, max_s: float = 300.0) -> InputBlockerHandle:
        """A blocker for the user's input during a drive (not started yet: call .start())."""

    # ------------------------------------------------------------------ overlay windows
    @abc.abstractmethod
    def click_through(self, qwidget, on: bool = True) -> bool:
        """Let mouse events pass through the widget's native window (and never take focus) or stop that."""

    @abc.abstractmethod
    def exclude_from_capture(self, qwidget, on: bool = True) -> bool:
        """Hide the widget's window from screenshots and recordings (on) or show it again."""

    @abc.abstractmethod
    def set_topmost(self, qwidget) -> bool:
        """Keep the widget's window above normal windows (Windows HWND_TOPMOST, macOS screen-saver level, all
        spaces), without activating it."""

    # ------------------------------------------------------------------ permissions / scaling (defaults)
    def permissions(self) -> dict:
        """{"accessibility": bool, "screen_recording": bool, "input": bool}. Windows needs no grants."""
        return {"accessibility": True, "screen_recording": True, "input": True}

    def request_permissions(self) -> dict:
        """Ask the OS for whatever permissions() lacks (macOS shows the system prompts). Returns permissions()."""
        return self.permissions()

    def to_pixels(self, x: float, y: float) -> tuple:
        """Convert OS-native coordinates to physical px (identity on Windows; points * backing scale on macOS)."""
        return (int(round(x)), int(round(y)))

    def to_points(self, x: float, y: float) -> tuple:
        """Inverse of to_pixels."""
        return (x, y)


def interface_methods() -> list:
    """Names of every abstract method a backend must implement (used by the contract test and plat.__getattr__)."""
    return sorted(n for n in Platform.__abstractmethods__)


PUBLIC = interface_methods() + ["permissions", "request_permissions", "to_pixels", "to_points"]
