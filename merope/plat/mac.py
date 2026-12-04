"""macOS backend of merope.plat (see base.py for the contract), written to Apple's documentation with pyobjc.

It can't be run on the Windows box where it was written, so every pyobjc import is guarded: the module imports
anywhere (the contract test loads it on Windows), and the pure helpers (combo parsing, blocker decisions, point /
pixel conversion, AX role names) are unit-tested with fakes. The README has a Mac smoke-test checklist.

Frameworks (pip: pyobjc-framework-Quartz, -ApplicationServices, -Cocoa):
  Quartz               CGEvent* input, CGEventTap input blocker, CGWindowList* windows and capture fallback,
                       CGPreflight/RequestScreenCaptureAccess
  ApplicationServices  AXUIElement* accessibility (HIServices), AXIsProcessTrustedWithOptions
  AppKit / Foundation  NSWorkspace (apps, URLs), NSPasteboard (clipboard, file URLs), NSScreen (Retina scale),
                       NSWindow flags for the overlay

Coordinates: the rest of Merope works in physical pixels with a top-left origin. macOS input, AX and CGWindow use
global *points* (top-left origin of the main display). `to_pixels` / `to_points` are the one place that converts:
pixel = point x backingScaleFactor of the screen that contains the point.

Key combos are written Windows-style by the callers ("ctrl+v", "ctrl+a"); here "ctrl" means Command (the Mac
equivalent of the shortcut), "cmd"/"win"/"meta" also mean Command, "alt"/"option" Option, and "macctrl" /
"control" the real Control key.
"""
from __future__ import annotations

import os
import plistlib
import re
import subprocess
import threading
import time
from pathlib import Path

from .base import Element, InputBlockerHandle, Monitor, Platform, Window

try:  # pragma: no cover - macOS only
    import Quartz
except Exception:  # noqa: BLE001
    Quartz = None
try:  # pragma: no cover - macOS only
    import ApplicationServices as AX
except Exception:  # noqa: BLE001
    AX = None
try:  # pragma: no cover - macOS only
    import AppKit
except Exception:  # noqa: BLE001
    AppKit = None
try:  # pragma: no cover - macOS only
    import Foundation
except Exception:  # noqa: BLE001
    Foundation = None
try:  # pragma: no cover - macOS only
    import objc
except Exception:  # noqa: BLE001
    objc = None

HAVE_PYOBJC = all(m is not None for m in (Quartz, AX, AppKit))
MEROPE_SIGNATURE = 0x4D45524F  # "MERO", stored in kCGEventSourceUserData so the event tap lets our events pass


# ---------------------------------------------------------------- never ask AX about ourselves
# A system-wide AX query (AXFocusedUIElement, AXUIElementCopyElementAtPosition) whose answer is one of OUR windows,
# or any query on AXUIElementCreateApplication(os.getpid()), is answered in-process on the calling thread. From a
# background thread that runs Qt's accessibility off the GUI thread and crashes (SIGSEGV in
# QQuickAccessibleAttached via QQuickScrollBar::accessibilityActiveChanged). So these checks run first, without AX.
def _front_is_self() -> bool:
    """The frontmost app is this process (True when unsure: then no AX query is made)."""
    try:
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return app is None or int(app.processIdentifier()) == os.getpid()
    except Exception:  # noqa: BLE001
        return True


def _point_is_self(px: float, py: float) -> bool:
    """The topmost on-screen window under (px, py) in points belongs to this process. Overlay layers (>= 1000) and
    invisible windows are skipped. True when unsure."""
    try:
        Q = Quartz
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        for d in Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or []:  # front to back
            if int(d.get("kCGWindowLayer", 0)) >= 1000 or float(d.get("kCGWindowAlpha", 1.0)) <= 0:
                continue
            b = d.get("kCGWindowBounds") or {}
            x, y, w, h = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
            if x <= px < x + w and y <= py < y + h:
                return int(d.get("kCGWindowOwnerPID", 0)) == os.getpid()
        return False
    except Exception:  # noqa: BLE001
        return True


def _sys_wide():
    """The system-wide AX element, or None while this process is frontmost."""
    return None if _front_is_self() else AX.AXUIElementCreateSystemWide()


def _ax_app(pid):
    """AXUIElementCreateApplication(pid), never for this process."""
    if not pid or int(pid) == os.getpid():
        return None
    return AX.AXUIElementCreateApplication(int(pid))

# ---------------------------------------------------------------- virtual key codes (Carbon kVK_*)
KEYCODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
    "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "=": 24, "9": 25,
    "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34, "p": 35, "enter": 36,
    "return": 36, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, "tab": 48, "space": 49, "`": 50, "backspace": 51, "esc": 53, "escape": 53, "cmd": 55, "shift": 56,
    "capslock": 57, "option": 58, "control": 59, "fn": 63, "volumeup": 72, "volumedown": 73, "volumemute": 74,
    "f5": 96, "f6": 97, "f7": 98, "f3": 99, "f8": 100, "f9": 101, "f11": 103, "f13": 105, "f16": 106,
    "f14": 107, "f10": 109, "f12": 111, "f15": 113, "help": 114, "insert": 114, "home": 115, "pageup": 116,
    "pgup": 116, "delete": 117, "del": 117, "f4": 118, "end": 119, "f2": 120, "pagedown": 121, "pgdn": 121,
    "f1": 122, "left": 123, "right": 124, "down": 125, "up": 126,
}
MOD_ALIASES = {"ctrl": "cmd", "cmd": "cmd", "command": "cmd", "win": "cmd", "windows": "cmd", "meta": "cmd",
               "super": "cmd", "shift": "shift", "alt": "option", "option": "option", "opt": "option",
               "macctrl": "control", "control": "control"}
MOD_KEYCODE = {"cmd": 55, "shift": 56, "option": 58, "control": 59}
# CGEventFlags masks (CGEventTypes.h)
MOD_FLAG = {"cmd": 1 << 20, "shift": 1 << 17, "option": 1 << 19, "control": 1 << 18}
ESC_KEYCODE = 53

AX_ROLES = {
    "AXButton": "Button", "AXTextField": "Edit", "AXTextArea": "Edit", "AXSearchField": "Edit",
    "AXSecureTextField": "Edit", "AXStaticText": "Text", "AXCheckBox": "CheckBox", "AXRadioButton": "RadioButton",
    "AXPopUpButton": "ComboBox", "AXComboBox": "ComboBox", "AXMenuItem": "MenuItem", "AXMenuBarItem": "MenuItem",
    "AXMenu": "Menu", "AXMenuBar": "MenuBar", "AXMenuButton": "Button", "AXLink": "Hyperlink", "AXImage": "Image",
    "AXList": "List", "AXTable": "Table", "AXOutline": "Tree", "AXRow": "ListItem", "AXCell": "DataItem",
    "AXTabGroup": "Tab", "AXScrollArea": "Pane", "AXGroup": "Group", "AXWindow": "Window", "AXSheet": "Window",
    "AXToolbar": "ToolBar", "AXSlider": "Slider", "AXWebArea": "Document", "AXSplitGroup": "Pane",
    "AXScrollBar": "ScrollBar", "AXProgressIndicator": "ProgressBar", "AXDisclosureTriangle": "Button",
    "AXHeading": "Text", "AXIncrementor": "Spinner", "AXSplitter": "Separator", "AXApplication": "Window",
    "AXLayoutArea": "Pane", "AXBrowser": "Tree", "AXColumn": "HeaderItem", "AXValueIndicator": "Thumb",
}
PLAIN_ROLES = {"Group", "Pane", "Window", "Separator", "ScrollBar", "Thumb", "ToolBar", "MenuBar"}
ACTION_PATTERNS = {"invoke", "value", "toggle", "select", "expand", "range"}
AX_ATTRS = ["AXRole", "AXTitle", "AXDescription", "AXValue", "AXPosition", "AXSize", "AXEnabled", "AXFocused",
            "AXChildren"]


def ax_role_name(role: str | None) -> str:
    """'AXButton' -> 'Button' (the same names the Windows backend uses), unknown roles lose the AX prefix."""
    r = str(role or "")
    return AX_ROLES.get(r) or (r[2:] if r.startswith("AX") else r)


def parse_combo(combo: str) -> tuple[int, list]:
    """'ctrl+shift+s' -> (flags, [keycodes of the main keys]). Raises ValueError for unknown keys."""
    if not isinstance(combo, str) or not combo.strip():
        raise ValueError("empty key combination")
    s = combo.strip().lower().replace(" ", "")
    parts = ["+"] if s == "+" else [p for p in s.replace("++", "+plus").split("+") if p]
    parts = ["=" if p == "plus" else p for p in parts]  # shift+= types '+'
    flags, keys, mods = 0, [], []
    for p in parts:
        if p in MOD_ALIASES:
            m = MOD_ALIASES[p]
            flags |= MOD_FLAG[m]
            mods.append(m)
        elif p in KEYCODES:
            keys.append(KEYCODES[p])
        else:
            raise ValueError(f"unknown key {p!r}")
    if not keys and mods:  # a bare modifier press ("shift")
        keys = [MOD_KEYCODE[mods[-1]]]
    return flags, keys


def _need():
    if not HAVE_PYOBJC:
        raise RuntimeError("the macOS backend needs pyobjc (pip install pyobjc-framework-Quartz "
                           "pyobjc-framework-ApplicationServices pyobjc-framework-Cocoa)")


def _is_ax_error(v) -> bool:
    """AXUIElementCopyMultipleAttributeValues puts an AXValue of type kAXValueAXErrorType where an attribute
    failed; anything that isn't an AXValue is a real value."""
    if AX is None or "AXValue" not in type(v).__name__:
        return False
    try:
        return AX.AXValueGetType(v) == AX.kAXValueAXErrorType
    except Exception:  # noqa: BLE001
        return False


def _norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").replace("​", "")).strip().lower()


# ---------------------------------------------------------------- screens and scaling
def screens() -> list:
    """[(left_pt, top_pt, w_pt, h_pt, scale)] of every NSScreen, top-left origin (main display at 0, 0)."""
    _need()
    out = []
    scr = AppKit.NSScreen.screens()
    if not scr:
        return out
    main_h = scr[0].frame().size.height
    for s in scr:
        f = s.frame()
        top = main_h - (f.origin.y + f.size.height)  # Cocoa is bottom-left; CG/AX are top-left
        out.append((f.origin.x, top, f.size.width, f.size.height, float(s.backingScaleFactor())))
    return out


def _max_scale(scr_list) -> float:
    return max((s[4] for s in scr_list), default=1.0) or 1.0


def point_to_pixel(x, y, scr_list) -> tuple:
    """Points -> pixels. Each screen's pixel origin is its point origin x K (K = the largest backing scale) and
    inside it one point is that screen's own scale, so screens of mixed scale never overlap in pixel space and a
    single-scale setup is simply points x scale."""
    K = _max_scale(scr_list)
    sc = next((s for s in scr_list if s[0] <= x < s[0] + s[2] and s[1] <= y < s[1] + s[3]),
              scr_list[0] if scr_list else (0, 0, 0, 0, 1.0))
    l, t, k = sc[0], sc[1], sc[4]
    return (int(round(l * K + (x - l) * k)), int(round(t * K + (y - t) * k)))


def pixel_to_point(x, y, scr_list) -> tuple:
    """Inverse of point_to_pixel."""
    K = _max_scale(scr_list)
    for l, t, w, h, k in scr_list:
        if l * K <= x < l * K + w * k and t * K <= y < t * K + h * k:
            return (l + (x - l * K) / k, t + (y - t * K) / k)
    if scr_list:
        l, t, _w, _h, k = scr_list[0]
        return (l + (x - l * K) / k, t + (y - t * K) / k)
    return (float(x), float(y))


class MacBlocker(InputBlockerHandle):
    """A CGEventTap at the session level that swallows the user's mouse/keyboard while Merope drives.
    Our own events carry MEROPE_SIGNATURE in kCGEventSourceUserData and pass; Esc (down) calls on_escape and is
    swallowed; fail-open: a safety timer stops the tap after max_s, and a tap the system disables is let go.
    Needs the Accessibility (and on 10.15+ Input Monitoring) permission; without it the tap can't be created and
    start() leaves input alone."""

    def __init__(self, on_escape=None, max_s: float = 300.0, watch_only: bool = False):
        self.on_escape = on_escape
        self.max_s = max_s
        self.watch_only = bool(watch_only)   # app recipes: a listen-only tap that never holds input back
        self.paused = False
        self.escaped = False
        self.blocked_count = 0
        self.tap = None
        self.loop = None
        self.thread = None
        self.ready = threading.Event()
        self._t0 = 0.0
        self.on_user = None      # takeover.TakeoverWatch.feed: the user's real input; True = they lead now
        self.leading = False     # the user leads (take over and teach): their input passes, Esc still stops
        self._held = set()

    # ---- decisions (pure, testable)
    def _expired(self) -> bool:
        return bool(self._t0) and time.monotonic() - self._t0 > self.max_s

    def decide_key(self, keycode: int, extra: int, down: bool) -> str:
        if extra == MEROPE_SIGNATURE or self.paused or self._expired() or self.watch_only:
            return "pass"
        if keycode == ESC_KEYCODE:
            return "escape" if down else "pass"
        return "pass" if self.leading else "block"

    def decide_mouse(self, extra: int) -> str:
        if extra == MEROPE_SIGNATURE or self.paused or self._expired() or self.leading or self.watch_only:
            return "pass"
        return "block"

    def observe(self, etype, event, extra):  # pragma: no cover - macOS only
        """Hand the user's real input (not ours, posted from the HID system state) to on_user."""
        if self.on_user is None or extra == MEROPE_SIGNATURE or self.paused:
            return
        from .. import takeover as T
        Q = Quartz
        sid = Q.CGEventGetIntegerValueField(event, Q.kCGEventSourceStateID)
        if etype in (Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged):
            kc = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            kind = "flags" if etype == Q.kCGEventFlagsChanged else ("down" if etype == Q.kCGEventKeyDown else "up")
            chars = ""
            if kind == "down":
                try:
                    chars = Q.CGEventKeyboardGetUnicodeString(event, 4, None, None)[1] or ""
                except Exception:  # noqa: BLE001
                    chars = ""
            kw = T.mac_key(kind, kc, chars, Q.CGEventGetFlags(event), sid, self._held)
        else:
            names = {Q.kCGEventLeftMouseDown: "left_down", Q.kCGEventLeftMouseUp: "left_up",
                     Q.kCGEventRightMouseDown: "right_down", Q.kCGEventRightMouseUp: "right_up",
                     Q.kCGEventOtherMouseDown: "other_down", Q.kCGEventOtherMouseUp: "other_up",
                     Q.kCGEventMouseMoved: "move", Q.kCGEventLeftMouseDragged: "drag",
                     Q.kCGEventRightMouseDragged: "drag", Q.kCGEventOtherMouseDragged: "drag",
                     Q.kCGEventScrollWheel: "scroll"}
            loc = Q.CGEventGetLocation(event)
            dy = dx = 0
            if etype == Q.kCGEventScrollWheel:
                dy = Q.CGEventGetIntegerValueField(event, Q.kCGScrollWheelEventDeltaAxis1)
                dx = Q.CGEventGetIntegerValueField(event, Q.kCGScrollWheelEventDeltaAxis2)
            kw = T.mac_mouse(names.get(etype, ""), loc.x, loc.y, sid, dy, dx)
        if kw and self.on_user(**kw):
            self.leading = True

    # ---- the tap
    def _callback(self, proxy, etype, event, refcon):  # pragma: no cover - macOS only
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                return event  # fail-open: the system turned the tap off, leave it off
            extra = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData)
            try:
                self.observe(etype, event, extra)
            except Exception:  # noqa: BLE001 - watching must never trap input
                pass
            if etype in (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp, Quartz.kCGEventFlagsChanged):
                kc = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
                d = self.decide_key(kc, extra, etype == Quartz.kCGEventKeyDown)
                if d == "escape":
                    if not self.escaped:
                        self.escaped = True
                        if self.on_escape:
                            threading.Thread(target=self.on_escape, daemon=True, name="drive-esc").start()
                    return None
            else:
                d = self.decide_mouse(extra)
            if d == "block":
                self.blocked_count += 1
                return None
        except Exception:  # noqa: BLE001 - never trap the user's input
            pass
        return event

    def _run(self):  # pragma: no cover - macOS only
        Q = Quartz
        types = [Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged, Q.kCGEventLeftMouseDown,
                 Q.kCGEventLeftMouseUp, Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGEventMouseMoved,
                 Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged, Q.kCGEventScrollWheel,
                 Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGEventOtherMouseDragged]
        mask = 0
        for t in types:
            mask |= Q.CGEventMaskBit(t)
        opt = Q.kCGEventTapOptionListenOnly if self.watch_only else Q.kCGEventTapOptionDefault
        self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, opt, mask, self._callback, None)
        if not self.tap:
            print("[plat.mac] CGEventTapCreate failed (Accessibility / Input Monitoring not granted?)", flush=True)
            self.ready.set()
            return
        src = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        self.loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self.loop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        self.ready.set()
        Q.CFRunLoopRun()
        Q.CGEventTapEnable(self.tap, False)

    def start(self):
        if self.thread and self.thread.is_alive():
            return self
        _need()
        self._t0 = time.monotonic()
        self.escaped = False
        self.thread = threading.Thread(target=self._run, daemon=True, name="merope-input-block")
        self.thread.start()
        self.ready.wait(1.0)
        threading.Timer(self.max_s + 1.0, self.stop).start()
        return self

    def pause(self):
        self.paused = True

    def resume(self):
        self.paused = False

    def stop(self):
        if self.loop is not None and Quartz is not None:  # pragma: no cover - macOS only
            try:
                if self.tap:
                    Quartz.CGEventTapEnable(self.tap, False)
                Quartz.CFRunLoopStop(self.loop)
            except Exception:  # noqa: BLE001
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(1.0)
        self.thread = None
        self.loop = None


class MacPlatform(Platform):
    name = "mac"

    def __init__(self):
        # constructing must not touch pyobjc (the contract test builds one on Windows)
        self._live: dict[str, object] = {}
        self._live_lock = threading.Lock()
        self._n = 0
        self._apps_cache: tuple[float, list] = (0.0, [])

    # ================================================================== scaling
    def to_pixels(self, x, y):
        return point_to_pixel(x, y, screens())

    def to_points(self, x, y):
        return pixel_to_point(x, y, screens())

    def _rect_px(self, x, y, w, h, scr=None) -> tuple:
        scr = scr if scr is not None else screens()
        x0, y0 = point_to_pixel(x, y, scr)
        x1, y1 = point_to_pixel(x + w, y + h, scr)
        return (x0, y0, x1 - x0, y1 - y0)

    # ================================================================== input
    def _post(self, ev):  # pragma: no cover - macOS only
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGEventSourceUserData, MEROPE_SIGNATURE)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    def _mouse(self, etype, x_pt, y_pt, button=None, clicks=0):  # pragma: no cover - macOS only
        btn = button if button is not None else Quartz.kCGMouseButtonLeft
        ev = Quartz.CGEventCreateMouseEvent(None, etype, (x_pt, y_pt), btn)
        if clicks:
            Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, clicks)
        self._post(ev)

    def cursor_pos(self):
        _need()
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))  # points, top-left origin
        return self.to_pixels(p.x, p.y)

    def move_to(self, x, y, glide_s=0.0):
        _need()
        tx, ty = self.to_points(x, y)
        if glide_s > 0:
            sx, sy = self.to_points(*self.cursor_pos())
            steps = max(2, int(glide_s / 0.015))
            for k in range(1, steps):
                t = k / steps
                t = t * t * (3 - 2 * t)
                self._mouse(Quartz.kCGEventMouseMoved, sx + (tx - sx) * t, sy + (ty - sy) * t)
                time.sleep(glide_s / steps)
        self._mouse(Quartz.kCGEventMouseMoved, tx, ty)

    def _buttons(self, button):
        Q = Quartz
        return {"left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
                "right": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight),
                "middle": (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGMouseButtonCenter)}[button]

    def click(self, x, y, button="left", count=1):
        _need()
        down, up, btn = self._buttons(button)
        self.move_to(x, y)
        px, py = self.to_points(x, y)
        time.sleep(0.03)
        for k in range(1, max(1, int(count)) + 1):  # click state 1, 2, 3 makes a real double/triple click
            self._mouse(down, px, py, btn, k)
            self._mouse(up, px, py, btn, k)
        return True

    def drag(self, x1, y1, x2, y2, duration_s=0.35, button="left"):
        _need()
        Q = Quartz
        down, up, btn = self._buttons(button)
        dragged = {"left": Q.kCGEventLeftMouseDragged, "right": Q.kCGEventRightMouseDragged,
                   "middle": Q.kCGEventOtherMouseDragged}[button]
        a, b = self.to_points(x1, y1), self.to_points(x2, y2)
        self.move_to(x1, y1)
        self._mouse(down, a[0], a[1], btn, 1)
        steps = max(4, int(duration_s / 0.015))
        try:
            for k in range(1, steps + 1):
                t = k / steps
                t = t * t * (3 - 2 * t)
                self._mouse(dragged, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, btn)
                time.sleep(duration_s / steps)
        finally:
            self._mouse(up, b[0], b[1], btn, 1)
        return True

    def scroll(self, x, y, dy=0, dx=0):
        _need()
        self.move_to(x, y)
        # wheel1 > 0 scrolls up and wheel2 > 0 scrolls left in Quartz; Merope's dy > 0 means down, dx > 0 right
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, -int(dy) * 3,
                                                  -int(dx) * 3)
        self._post(ev)
        return True

    def type_text(self, text):
        _need()
        n = 0
        t = text.replace("\r\n", "\n").replace("\r", "\n")
        for chunk in re.findall(r"\n|\t|[^\n\t]{1,20}", t):  # CGEventKeyboardSetUnicodeString takes <= 20 units
            if chunk in ("\n", "\t"):
                self.press_combo("enter" if chunk == "\n" else "tab")
                n += 2
                continue
            for down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(chunk.encode("utf-16-le")) // 2, chunk)
                self._post(ev)
                n += 1
            time.sleep(0.01)
        return n

    def press_combo(self, combo):
        _need()
        flags, keys = parse_combo(combo)
        for kc in keys:
            ev = Quartz.CGEventCreateKeyboardEvent(None, kc, True)
            Quartz.CGEventSetFlags(ev, flags)
            self._post(ev)
        for kc in reversed(keys):
            ev = Quartz.CGEventCreateKeyboardEvent(None, kc, False)
            Quartz.CGEventSetFlags(ev, 0)  # nothing stays held
            self._post(ev)
        return True

    def release_modifiers(self):
        _need()
        held = Quartz.CGEventSourceFlagsState(Quartz.kCGEventSourceStateHIDSystemState)
        for m, flag in MOD_FLAG.items():
            if held & flag:
                ev = Quartz.CGEventCreateKeyboardEvent(None, MOD_KEYCODE[m], False)
                Quartz.CGEventSetFlags(ev, 0)
                self._post(ev)

    def release_stranded_keys(self):
        _need()
        held = [kc for kc in range(128)
                if Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, kc)]
        for kc in held:
            ev = Quartz.CGEventCreateKeyboardEvent(None, kc, False)
            Quartz.CGEventSetFlags(ev, 0)
            self._post(ev)
        return held

    def paste_text(self, text, verify=True):
        _need()
        if not text:
            return False
        before = self._focused_value() if verify else None
        pb = AppKit.NSPasteboard.generalPasteboard()
        saved = self._pb_snapshot(pb)
        if not self.set_clipboard_text(text, private=True):
            return False
        mine = pb.changeCount()
        self.press_combo("cmd+v")
        time.sleep(0.45)  # let the target read the pasteboard before restoring
        if pb.changeCount() == mine:
            self._pb_restore(pb, saved)
        if not verify:
            return True
        after = self._focused_value()
        if after is None or (not after and not before):
            return True
        return _norm_text(text)[:60] in _norm_text(after)

    @staticmethod
    def _pb_snapshot(pb) -> list:  # pragma: no cover - macOS only
        out = []
        for item in pb.pasteboardItems() or []:
            out.append({t: item.dataForType_(t) for t in item.types() if item.dataForType_(t) is not None})
        return out

    @staticmethod
    def _pb_restore(pb, saved):  # pragma: no cover - macOS only
        pb.clearContents()
        items = []
        for d in saved:
            it = AppKit.NSPasteboardItem.alloc().init()
            for t, data in d.items():
                it.setData_forType_(data, t)
            items.append(it)
        if items:
            pb.writeObjects_(items)

    # ================================================================== screen
    def monitors(self):
        out = []
        scr = screens()
        K = _max_scale(scr)
        for i, (l, t, w, h, k) in enumerate(scr, start=1):  # pixel layout of point_to_pixel
            out.append(Monitor(index=i, left=int(l * K), top=int(t * K), width=int(w * k), height=int(h * k),
                               primary=(i == 1), scale=k))
        return out

    def monitor_at(self, x, y):
        mons = self.monitors()
        return next((m for m in mons if m.contains(x, y)), mons[0] if mons else Monitor())

    def grab_image(self, monitor):
        """Full-resolution PIL image of one Monitor (pixel layout of point_to_pixel), None when the grab failed
        (no Screen Recording permission)."""
        from PIL import Image
        k = monitor.scale or 1.0
        l_pt, t_pt = self.to_points(monitor.left, monitor.top)
        pt_box = {"left": int(round(l_pt)), "top": int(round(t_pt)), "width": int(monitor.width / k),
                  "height": int(monitor.height / k)}
        img = None
        try:
            import mss
            with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
                raw = sct.grab(pt_box)  # mss on macOS takes points and returns the Retina pixels
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception:  # noqa: BLE001
            img = self._cg_capture(pt_box)
        if img is not None and img.size != (monitor.width, monitor.height):
            img = img.resize((monitor.width, monitor.height))
        return img

    def capture(self, monitor=None, max_width=1280, quality=80, mode="full"):
        from .. import capture as cap
        if monitor is None:
            monitor = self.monitor_at(*self.cursor_pos())
        elif isinstance(monitor, int):
            monitor = next(m for m in self.monitors() if m.index == monitor)
        img = self.grab_image(monitor)
        if img is None:
            return cap.Shot()
        cx, cy = self.cursor_pos()
        cursor = (cx - monitor.left, cy - monitor.top) if monitor.contains(cx, cy) else None
        fitted = cap._fit(img, max_width if mode == "full" or cursor is None else 768)
        return cap.Shot(images=cap.build_images(img, cursor, mode, max_width=max_width, quality=quality),
                        left=monitor.left, top=monitor.top, width=monitor.width, height=monitor.height,
                        img_w=fitted.width, img_h=fitted.height)

    @staticmethod
    def _cg_capture(pt_box):  # pragma: no cover - macOS only
        """CGWindowListCreateImage fallback (needs Screen Recording permission)."""
        if Quartz is None:
            return None
        from PIL import Image
        rect = Quartz.CGRectMake(pt_box["left"], pt_box["top"], pt_box["width"], pt_box["height"])
        cg = Quartz.CGWindowListCreateImage(rect, Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID,
                                            Quartz.kCGWindowImageDefault)
        if cg is None:
            return None
        w, h = Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)
        bpr = Quartz.CGImageGetBytesPerRow(cg)
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(cg))
        return Image.frombuffer("RGBA", (w, h), bytes(data), "raw", "BGRA", bpr, 1).convert("RGB")

    def wait_screen_settle(self, region=None, timeout=1.0, threshold=1.5, interval=0.08):
        from PIL import ImageChops, ImageStat
        if region is None:
            m = self.monitor_at(*self.cursor_pos())
            region = (m.left, m.top, m.width, m.height)
        x, y, w, h = region
        p0, p1 = self.to_points(x, y), self.to_points(x + w, y + h)
        box = {"left": int(p0[0]), "top": int(p0[1]), "width": max(1, int(p1[0] - p0[0])),
               "height": max(1, int(p1[1] - p0[1]))}
        end = time.monotonic() + timeout
        prev = None
        while True:
            im = self._grab_small(box)
            if im is None:
                return False
            if prev is not None and ImageStat.Stat(ImageChops.difference(im, prev)).mean[0] <= threshold:
                return True
            prev = im
            if time.monotonic() >= end:
                return False
            time.sleep(interval)

    def _grab_small(self, box):
        from PIL import Image
        try:
            import mss
            with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
                raw = sct.grab(box)
            im = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        except Exception:  # noqa: BLE001
            im = self._cg_capture(box)
        if im is None:
            return None
        im = im.convert("L")
        if im.width > 200:
            im = im.resize((200, max(1, round(im.height * 200 / im.width))))
        return im

    # ================================================================== windows and apps
    def _windows_info(self) -> list:  # pragma: no cover - macOS only
        Q = Quartz
        opts = Q.kCGWindowListOptionOnScreenOnly | Q.kCGWindowListExcludeDesktopElements
        return list(Q.CGWindowListCopyWindowInfo(opts, Q.kCGNullWindowID) or [])

    def screen_looks_blind(self) -> bool:  # pragma: no cover - macOS only
        """True when a screenshot now can only show the wallpaper (no Screen Recording for this process: macOS
        hides every other app's window name). Pure test: mac_screen_perm.looks_blind."""
        from .. import mac_screen_perm
        if Quartz is None:
            return False
        try:
            return mac_screen_perm.looks_blind(self._windows_info(), own_pids=(os.getpid(),))
        except Exception:  # noqa: BLE001
            return False

    def _window_from_info(self, d, scr=None) -> Window:  # pragma: no cover - macOS only
        b = d.get("kCGWindowBounds") or {}
        rect = self._rect_px(b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0), scr)
        return Window(handle=int(d.get("kCGWindowNumber", 0)), title=str(d.get("kCGWindowName") or ""),
                      app=str(d.get("kCGWindowOwnerName") or ""), pid=int(d.get("kCGWindowOwnerPID", 0)),
                      rect=rect)

    def foreground(self):
        _need()
        app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return Window()
        pid = int(app.processIdentifier())
        scr = screens()
        for d in self._windows_info():  # front to back
            if int(d.get("kCGWindowOwnerPID", 0)) == pid and int(d.get("kCGWindowLayer", 0)) == 0:
                w = self._window_from_info(d, scr)
                if not w.title:  # titles need Screen Recording; AX has them with Accessibility
                    w.title = self._ax_str(self._ax_focused_window(pid), "AXTitle")
                return w
        return Window(handle=0, title="", app=str(app.localizedName() or ""), pid=pid)

    def _pid_of(self, w) -> int:
        if isinstance(w, Window):
            return int(w.pid or 0)
        if isinstance(w, dict):
            return int(w.get("pid") or 0)
        try:  # a CGWindowID
            for d in self._windows_info():
                if int(d.get("kCGWindowNumber", 0)) == int(w):
                    return int(d.get("kCGWindowOwnerPID", 0))
        except Exception:  # noqa: BLE001
            pass
        return 0

    def focus_window(self, w, timeout_s=0.6):
        _need()
        pid = self._pid_of(w)
        if not pid:
            return False
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is None:
            return False
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        title = w.title if isinstance(w, Window) else ""
        if title:  # raise the right window of a multi-window app
            for win in self._ax_get(_ax_app(pid), "AXWindows") or []:
                if self._ax_str(win, "AXTitle") == title:
                    AX.AXUIElementPerformAction(win, "AXRaise")
                    break
        end = time.time() + timeout_s
        while time.time() < end:
            fa = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
            if fa is not None and int(fa.processIdentifier()) == pid:
                return True
            time.sleep(0.03)
        return False

    def is_own_window(self, w):
        pid = self._pid_of(w)
        return bool(pid) and pid == os.getpid()

    def window_elevated(self, w):
        """macOS has no UIPI; input to another app is blocked only without the Accessibility grant."""
        try:
            return not bool(self._ax_trusted(prompt=False))
        except Exception:  # noqa: BLE001
            return False

    def list_apps(self):
        t, apps = self._apps_cache
        if apps and time.monotonic() - t < 600:
            return list(apps)
        roots = ["/Applications", "/System/Applications", "/System/Applications/Utilities",
                 "/Applications/Utilities", str(Path.home() / "Applications")]
        seen, out = set(), []
        for r in roots:
            try:
                kids = sorted(Path(r).glob("*.app"))
            except OSError:
                continue
            for app in kids:
                bid = ""
                try:
                    with open(app / "Contents" / "Info.plist", "rb") as f:
                        bid = plistlib.load(f).get("CFBundleIdentifier", "")
                except Exception:  # noqa: BLE001
                    pass
                key = bid or str(app)
                if key not in seen:
                    seen.add(key)
                    out.append({"name": app.stem, "id": bid or str(app)})
        self._apps_cache = (time.monotonic(), out)
        return list(out)

    @staticmethod
    def _is_uri(s: str) -> bool:
        return bool(re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]{1,}:", s)) and not s.startswith("/")

    def _start(self, target: str) -> dict | None:
        t = target.strip().strip('"')
        if not t:
            return None
        if self._is_uri(t):
            ok = self.open_url(t)
            return {"how": "uri", "match": t.split(":", 1)[0]} if ok else None
        if os.path.exists(t):
            subprocess.Popen(["open", t])
            return {"how": "path", "match": Path(t).stem}
        n = t.lower()
        apps = self.list_apps()
        hit = (next((a for a in apps if a["name"].lower() == n or a["id"].lower() == n), None)
               or next((a for a in apps if a["name"].lower().startswith(n)), None)
               or next((a for a in apps if n in a["name"].lower()), None))
        if hit and "." in hit["id"] and "/" not in hit["id"]:
            subprocess.Popen(["open", "-b", hit["id"]])
            return {"how": "bundle", "match": hit["name"]}
        if hit:
            subprocess.Popen(["open", hit["id"]])
            return {"how": "app", "match": hit["name"]}
        r = subprocess.run(["open", "-a", t], capture_output=True, timeout=10)
        return {"how": "open-a", "match": t} if r.returncode == 0 else None

    def launch_app(self, name_or_id_or_uri, wait_s=8.0):
        _need()
        how = self._start(name_or_id_or_uri)
        if not how:
            return None
        words = [w for w in re.split(r"[^a-z0-9]+", how["match"].lower()) if len(w) > 2] or [how["match"].lower()]
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            fg = self.foreground()
            hay = f"{fg.app} {fg.title}".lower()
            if fg and any(w in hay for w in words) and not self.is_own_window(fg):
                return fg
            time.sleep(0.15)
        fg = self.foreground()
        return fg if fg and not self.is_own_window(fg) else None

    def open_url(self, url):
        try:
            if AppKit is not None and Foundation is not None:
                u = Foundation.NSURL.URLWithString_(url)
                if u is not None and AppKit.NSWorkspace.sharedWorkspace().openURL_(u):
                    return True
            return subprocess.run(["open", url], capture_output=True, timeout=10).returncode == 0
        except Exception:  # noqa: BLE001
            return False

    def open_path(self, path):
        try:
            return subprocess.run(["open", os.path.abspath(path)], capture_output=True, timeout=10).returncode == 0
        except Exception:  # noqa: BLE001
            return False

    # ================================================================== clipboard
    def clipboard_text(self):
        _need()
        s = AppKit.NSPasteboard.generalPasteboard().stringForType_(AppKit.NSPasteboardTypeString)
        return None if s is None else str(s)

    def set_clipboard_text(self, text, private=True):
        _need()
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()
        ok = bool(pb.setString_forType_(text, AppKit.NSPasteboardTypeString))
        if private:  # nspasteboard.org markers: clipboard managers skip transient / concealed content
            for t in ("org.nspasteboard.TransientType", "org.nspasteboard.ConcealedType"):
                pb.setString_forType_("", t)
        return ok

    def clipboard_files(self):
        _need()
        pb = AppKit.NSPasteboard.generalPasteboard()
        opts = {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True}
        urls = pb.readObjectsForClasses_options_([Foundation.NSURL], opts) or []
        return [str(u.path()) for u in urls]

    def set_clipboard_files(self, paths):
        _need()
        if isinstance(paths, (str, os.PathLike)):
            paths = [paths]
        paths = [os.path.abspath(str(p)) for p in paths]
        if not paths or not all(os.path.exists(p) for p in paths):
            return False
        pb = AppKit.NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.writeObjects_([Foundation.NSURL.fileURLWithPath_(p) for p in paths])
        got = {os.path.realpath(p) for p in self.clipboard_files()}
        return {os.path.realpath(p) for p in paths} <= got

    def clipboard_seq(self):
        _need()
        return int(AppKit.NSPasteboard.generalPasteboard().changeCount())

    # ================================================================== accessibility
    @staticmethod
    def _ax_get(el, attr):  # pragma: no cover - macOS only
        if el is None:
            return None
        err, val = AX.AXUIElementCopyAttributeValue(el, attr, None)
        return val if err == 0 else None

    def _ax_str(self, el, attr) -> str:
        v = self._ax_get(el, attr)
        return "" if v is None else str(v)

    def _ax_focused_window(self, pid):  # pragma: no cover - macOS only
        return self._ax_get(_ax_app(pid), "AXFocusedWindow")

    @staticmethod
    def _ax_point(v):  # pragma: no cover - macOS only
        ok, p = AX.AXValueGetValue(v, AX.kAXValueCGPointType, None)
        return (p.x, p.y) if ok else None

    @staticmethod
    def _ax_size(v):  # pragma: no cover - macOS only
        ok, s = AX.AXValueGetValue(v, AX.kAXValueCGSizeType, None)
        return (s.width, s.height) if ok else None

    def _ax_element(self, el, el_id, depth=0, parent="", scr=None, values=None):  # pragma: no cover - macOS only
        """Element from an AXUIElementRef; values = the batch from AXUIElementCopyMultipleAttributeValues."""
        if values is None:
            err, values = AX.AXUIElementCopyMultipleAttributeValues(el, AX_ATTRS, 0, None)
            if err != 0 or values is None:
                values = [None] * len(AX_ATTRS)
        vals = dict(zip(AX_ATTRS, values))
        ok = lambda v: v is not None and not _is_ax_error(v)  # noqa: E731
        role = str(vals["AXRole"]) if ok(vals["AXRole"]) else ""
        pos = self._ax_point(vals["AXPosition"]) if ok(vals["AXPosition"]) else None
        size = self._ax_size(vals["AXSize"]) if ok(vals["AXSize"]) else None
        rect = self._rect_px(pos[0], pos[1], size[0], size[1], scr) if pos and size else (0, 0, 0, 0)
        name = next((str(vals[a]) for a in ("AXTitle", "AXDescription") if ok(vals[a]) and str(vals[a])), "")
        value = vals["AXValue"]
        value = str(value) if ok(value) and isinstance(value, (str, int, float)) else ""
        pats = []
        err, actions = AX.AXUIElementCopyActionNames(el, None)
        for a in (actions or []) if err == 0 else []:
            pats.append({"AXPress": "invoke", "AXConfirm": "invoke", "AXPick": "select", "AXShowMenu": "expand",
                         "AXIncrement": "range", "AXDecrement": "range"}.get(str(a), str(a)))
        err, settable = AX.AXUIElementIsAttributeSettable(el, "AXValue", None)
        if err == 0 and settable:
            pats.append("value")
        if role in ("AXTextField", "AXTextArea", "AXSearchField", "AXWebArea", "AXStaticText"):
            pats.append("text")
        if role in ("AXCheckBox", "AXRadioButton"):
            pats.append("toggle")
        err, pid = AX.AXUIElementGetPid(el, None)
        e = Element(id=el_id, name=name[:200], role=ax_role_name(role), rect=rect, value=value[:500],
                    enabled=bool(vals["AXEnabled"]) if ok(vals["AXEnabled"]) else True,
                    patterns=sorted(set(pats)), pid=int(pid) if err == 0 else 0, hwnd_or_ref=el, depth=depth,
                    parent=parent, focused=bool(vals["AXFocused"]) if ok(vals["AXFocused"]) else False)
        kids = vals["AXChildren"] if ok(vals["AXChildren"]) else None
        return e, list(kids or [])

    def _register(self, el, prefix="x") -> str:
        with self._live_lock:
            self._n += 1
            k = f"{prefix}{self._n}"
            self._live[k] = el
        return k

    def _listed(self, e: Element) -> bool:
        if e.name.strip() or any(p in ACTION_PATTERNS for p in e.patterns):
            return True
        return e.role not in PLAIN_ROLES and e.role not in ("Text", "Image")

    def ax_tree(self, window=None, max_nodes=150, visible_only=True, deadline_s=1.5, max_visit=None):
        """Breadth-first over kAXChildren; each node's attributes come in one
        AXUIElementCopyMultipleAttributeValues call. window: a Window (its pid), an AXUIElementRef, or None
        (the frontmost app's focused window)."""
        _need()
        t0 = time.perf_counter()
        if window is None or isinstance(window, (Window, dict, int)):
            pid = self._pid_of(window) if window is not None else self.foreground().pid
            if not pid:
                return []
            root = self._ax_focused_window(pid) or _ax_app(pid)
            if root is None:
                return []
        else:
            root = window
        scr = screens()
        desk = None
        if scr:
            xs = [(l * k, t * k, (l + w) * k, (t + h) * k) for l, t, w, h, k in scr]
            desk = (min(a[0] for a in xs), min(a[1] for a in xs), max(a[2] for a in xs), max(a[3] for a in xs))
        with self._live_lock:
            self._live = {k: v for k, v in self._live.items() if not k.startswith("e")}
        max_visit = max_visit or max(600, 6 * max_nodes)
        out, live = [], {}
        e0, kids0 = self._ax_element(root, "e0", scr=scr)
        live["e0"] = root
        if self._listed(e0):
            out.append(e0)
        queue = [(kids0, "e0", 0)]
        n = visited = 0
        while queue and len(out) < max_nodes and visited < max_visit and time.perf_counter() - t0 < deadline_s:
            kids, pid_, depth = queue.pop(0)
            for k in kids:
                n += 1
                visited += 1
                eid = f"e{n}"
                e, sub = self._ax_element(k, eid, depth + 1, pid_, scr)
                x, y, w, h = e.rect
                empty = w <= 0 or h <= 0
                if visible_only and not empty and desk and not (x < desk[2] and y < desk[3] and x + w > desk[0]
                                                                and y + h > desk[1]):
                    continue
                live[eid] = k
                if self._listed(e) and len(out) < max_nodes and not (visible_only and empty):
                    out.append(e)
                if sub:
                    queue.append((sub, eid, depth + 1))
        with self._live_lock:
            self._live.update(live)
        self.last_tree_ms = (time.perf_counter() - t0) * 1000
        return out

    def _live_el(self, el):
        if isinstance(el, Element):
            with self._live_lock:
                return self._live.get(el.id) or el.hwnd_or_ref
        with self._live_lock:
            return self._live.get(str(el))

    def _wrap(self, raw):
        if raw is None:
            return None
        e, _ = self._ax_element(raw, self._register(raw), scr=screens())
        return e

    def ax_element_at(self, x, y):
        _need()
        px, py = self.to_points(x, y)
        if _point_is_self(px, py):
            return None
        err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateSystemWide(), px, py, None)
        return self._wrap(el) if err == 0 else None

    def ax_focused(self):
        _need()
        return self._wrap(self._ax_get(_sys_wide(), "AXFocusedUIElement"))

    def _focused_value(self):
        try:
            el = self._ax_get(_sys_wide(), "AXFocusedUIElement")
            if el is None:
                return None
            err, pid = AX.AXUIElementGetPid(el, None)
            if err == 0 and pid == os.getpid():
                return None
            v = self._ax_get(el, "AXValue")
            return None if v is None else str(v)
        except Exception:  # noqa: BLE001
            return None

    def ax_find(self, name=None, role=None, window=None, contains=False):
        n, r = (name or "").strip().lower(), (role or "").strip().lower()
        out = []
        for e in self.ax_tree(window, max_nodes=400):
            if r and e.role.lower() != r:
                continue
            if n and not ((n in e.name.lower()) if contains else e.name.strip().lower() == n):
                continue
            out.append(e)
        return out

    def ax_invoke(self, el):
        _need()
        raw = self._live_el(el)
        if raw is not None:
            if AX.AXUIElementPerformAction(raw, "AXPress") == 0:
                return "invoke"
            if AX.AXUIElementSetAttributeValue(raw, "AXSelected", True) == 0:
                return "select"
            for a, label in (("AXConfirm", "default"), ("AXPick", "default")):
                if AX.AXUIElementPerformAction(raw, a) == 0:
                    return label
        e = el if isinstance(el, Element) else self._wrap(raw)
        if e is not None and e.rect[2] > 0 and e.rect[3] > 0:
            return "click" if self.click(*e.center) else ""
        return ""

    def ax_set_value(self, el, text):
        _need()
        raw = self._live_el(el)
        if raw is None:
            return False
        if AX.AXUIElementSetAttributeValue(raw, "AXValue", text) == 0:
            if _norm_text(text) in _norm_text(self._ax_str(raw, "AXValue")):
                return True
        if AX.AXUIElementSetAttributeValue(raw, "AXFocused", True) != 0:
            e = el if isinstance(el, Element) else self._wrap(raw)
            if e is None or not self.click(*e.center):
                return False
        time.sleep(0.08)
        self.press_combo("cmd+a")
        self.paste_text(text, verify=False)
        time.sleep(0.1)
        return _norm_text(text) in _norm_text(self._ax_str(raw, "AXValue"))

    def ax_text(self, el):
        raw = self._live_el(el)
        if raw is None:
            return (el.value or el.name) if isinstance(el, Element) else ""
        for a in ("AXValue", "AXTitle", "AXDescription"):
            v = self._ax_get(raw, a)
            if isinstance(v, str) and v:
                return v
        return ""

    def ax_text_range_rects(self, el, substring):
        _need()
        raw = self._live_el(el)
        if raw is None or not substring:
            return []
        text = self._ax_str(raw, "AXValue")
        i = text.find(substring)
        if i < 0:
            return []
        loc = len(text[:i].encode("utf-16-le")) // 2  # AX ranges count UTF-16 units
        ln = len(substring.encode("utf-16-le")) // 2
        rng = AX.AXValueCreate(AX.kAXValueCFRangeType, (loc, ln))
        err, v = AX.AXUIElementCopyParameterizedAttributeValue(raw, "AXBoundsForRange", rng, None)
        if err != 0 or v is None:
            return []
        ok, r = AX.AXValueGetValue(v, AX.kAXValueCGRectType, None)
        if not ok:
            return []
        return [self._rect_px(r.origin.x, r.origin.y, r.size.width, r.size.height)]

    # ---- macOS-only AX extras (the port's page reader, snapping, guard and texthug use these; not in base.py)
    def ax_attr(self, el, attr):
        """A raw AX attribute of el (Element, snapshot id or AXUIElementRef), None when it can't be read."""
        try:
            raw = self._live_el(el) if isinstance(el, (Element, str)) else el
            return self._ax_get(raw, attr)
        except Exception:  # noqa: BLE001
            return None

    def ax_parent(self, el):
        """The parent Element of el (AXParent), None at the top."""
        try:
            return self._wrap(self.ax_attr(el, "AXParent"))
        except Exception:  # noqa: BLE001
            return None

    def ax_raw_role(self, el) -> tuple:
        """(AXRole, AXSubrole) strings of el."""
        return (str(self.ax_attr(el, "AXRole") or ""), str(self.ax_attr(el, "AXSubrole") or ""))

    def ax_selected_text(self) -> str:
        """The selected text in the focused element of the frontmost app ("" when none or unreadable)."""
        try:
            _need()
            el = self._ax_get(_sys_wide(), "AXFocusedUIElement")
            v = self._ax_get(el, "AXSelectedText") if el is not None else None
            return str(v) if isinstance(v, str) else ""
        except Exception:  # noqa: BLE001
            return ""

    TEXT_ROLES = {"AXStaticText", "AXTextArea", "AXTextField", "AXHeading", "AXLink", "AXCell", "AXComboBox",
                  "AXSearchField", "AXMenuItem", "AXButton", "AXCheckBox", "AXRadioButton", "AXTab"}

    def ax_window_text(self, pid: int, cap: int = 4000, deadline_s: float = 0.35) -> str:
        """Visible text of an app's focused window: a breadth-first walk collecting AXValue (static text, text
        areas) and titles of text-ish elements, de-duplicated, password fields skipped, capped at cap chars."""
        _need()
        t0 = time.perf_counter()
        root = self._ax_focused_window(pid) or _ax_app(pid)
        if root is None:
            return ""
        attrs = ["AXRole", "AXSubrole", "AXValue", "AXTitle", "AXDescription", "AXChildren"]
        queue, seen, pieces, total, visited = [root], set(), [], 0, 0
        while queue and total < cap and visited < 4000 and time.perf_counter() - t0 < deadline_s:
            el = queue.pop(0)
            visited += 1
            err, vals = AX.AXUIElementCopyMultipleAttributeValues(el, attrs, 0, None)
            if err != 0 or vals is None:
                continue
            v = {a: (None if _is_ax_error(x) else x) for a, x in zip(attrs, vals)}
            role, sub = str(v["AXRole"] or ""), str(v["AXSubrole"] or "")
            if "Secure" in role or "Secure" in sub:
                continue
            if role in self.TEXT_ROLES:
                for a in ("AXValue", "AXTitle", "AXDescription"):
                    s = v[a]
                    if isinstance(s, str) and s.strip():
                        s = " ".join(s.split()) if role != "AXTextArea" else s.strip()
                        if s not in seen:
                            seen.add(s)
                            pieces.append(s[:cap - total])
                            total += len(s) + 1
                        break
            queue.extend(list(v["AXChildren"] or []))
        return "\n".join(pieces)[:cap]

    def ax_text_lines(self, box, deadline_s=0.25) -> list | None:
        """Line rectangles (x, y, w, h) in physical px of the text under box (l, t, r, b): the element under the
        box centre (or an ancestor) answering AXRangeForPosition, the range from the box's top-left to its
        bottom-right word, AXBoundsForRange per line (AXRangeForLine). None when the control has no text API."""
        t0 = time.perf_counter()
        try:
            _need()
            l, t, r, b = box
            cx, cy = self.to_points((l + r) / 2, (t + b) / 2)
            if _point_is_self(cx, cy):
                return None
            err, el = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateSystemWide(), cx, cy, None)
            if err != 0 or el is None:
                return None

            def pos_index(raw, x_px, y_px):
                px, py = self.to_points(x_px, y_px)
                pt = AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPointMake(px, py))
                e, rng = AX.AXUIElementCopyParameterizedAttributeValue(raw, "AXRangeForPosition", pt, None)
                if e != 0 or rng is None:
                    return None
                ok, cf = AX.AXValueGetValue(rng, AX.kAXValueCFRangeType, None)
                return cf if ok else None

            for _ in range(6):
                if el is None or time.perf_counter() - t0 > deadline_s:
                    return None
                a = pos_index(el, l + min(4.0, (r - l) / 4), t + min(4.0, (b - t) / 4))
                if a is not None:
                    break
                el = self._ax_get(el, "AXParent")
            else:
                return None
            z = pos_index(el, r - min(4.0, (r - l) / 4), b - min(4.0, (b - t) / 4))
            if z is None:
                return None
            start, end = a.location, z.location + max(1, z.length)
            if end <= start:
                return None
            out = []
            line = None
            i = start
            while i < end and time.perf_counter() - t0 < deadline_s and len(out) < 40:
                e, ln = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXLineForIndex", i, None)
                if e != 0 or ln is None or ln == line:
                    break
                line = ln
                e, lr = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXRangeForLine", ln, None)
                ok, cf = AX.AXValueGetValue(lr, AX.kAXValueCFRangeType, None) if e == 0 and lr is not None else (0, 0)
                if not ok:
                    break
                s0, s1 = max(start, cf.location), min(end, cf.location + cf.length)
                if s1 > s0:
                    rng = AX.AXValueCreate(AX.kAXValueCFRangeType, (s0, s1 - s0))
                    e, v = AX.AXUIElementCopyParameterizedAttributeValue(el, "AXBoundsForRange", rng, None)
                    if e == 0 and v is not None:
                        ok, rc = AX.AXValueGetValue(v, AX.kAXValueCGRectType, None)
                        if ok and rc.size.width > 0 and rc.size.height > 0:
                            out.append(self._rect_px(rc.origin.x, rc.origin.y, rc.size.width, rc.size.height))
                i = cf.location + max(1, cf.length)
            return out or None
        except Exception:  # noqa: BLE001
            return None

    # ================================================================== input blocker
    def input_blocker(self, on_escape=None, max_s=300.0):
        return MacBlocker(on_escape, max_s)

    # ================================================================== overlay windows
    @staticmethod
    def nswindow(qwidget):
        """The NSWindow behind a Qt widget: winId() is an NSView pointer on macOS."""
        _need()
        if objc is None:
            return None
        view = objc.objc_object(c_void_p=int(qwidget.winId()))
        return view.window() if view is not None else None

    def click_through(self, qwidget, on=True):
        try:
            w = self.nswindow(qwidget)
            if w is None:
                return False
            w.setIgnoresMouseEvents_(bool(on))
            if on:
                w.setHidesOnDeactivate_(False)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[plat.mac] click_through failed: {e}", flush=True)
            return False

    def exclude_from_capture(self, qwidget, on=True):
        try:
            w = self.nswindow(qwidget)
            if w is None:
                return False
            w.setSharingType_(AppKit.NSWindowSharingNone if on else AppKit.NSWindowSharingReadOnly)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[plat.mac] exclude_from_capture failed: {e}", flush=True)
            return False

    def set_topmost(self, qwidget):
        try:
            w = self.nswindow(qwidget)
            if w is None:
                return False
            w.setLevel_(AppKit.NSScreenSaverWindowLevel)
            w.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
                                     | AppKit.NSWindowCollectionBehaviorStationary)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[plat.mac] set_topmost failed: {e}", flush=True)
            return False

    # ================================================================== permissions
    @staticmethod
    def _ax_trusted(prompt: bool) -> bool:
        _need()
        return bool(AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: bool(prompt)}))

    def permissions(self):
        if not HAVE_PYOBJC:
            return {"accessibility": False, "screen_recording": False, "input": False}
        out = {"accessibility": self._ax_trusted(False)}
        try:
            pre = bool(Quartz.CGPreflightScreenCaptureAccess())
        except AttributeError:  # macOS < 10.15 has no screen recording gate
            pre = True
        # preflight can say "no" on newer macOS while access is on: mac_screen_perm then asks Merope.app's host
        # (SCShareableContent), but only after the system was asked once
        from .. import mac_screen_perm
        out["screen_recording"] = mac_screen_perm.screen_state(pre) == "granted"
        try:
            out["input"] = bool(Quartz.CGPreflightListenEventAccess())  # Input Monitoring (event taps)
        except AttributeError:
            out["input"] = out["accessibility"]
        return out

    def request_permissions(self):
        """Shows the system prompts for whatever is missing (System Settings > Privacy & Security)."""
        if not HAVE_PYOBJC:
            return self.permissions()
        have = self.permissions()
        if not have["accessibility"]:
            self._ax_trusted(True)
        if not have["screen_recording"]:
            try:
                Quartz.CGRequestScreenCaptureAccess()
            except AttributeError:
                pass
        if not have["input"]:
            try:
                Quartz.CGRequestListenEventAccess()
            except AttributeError:
                pass
        return self.permissions()


# ====================================================================== macOS-only helpers for the port
# (not part of the Platform contract: the overlay, hotkeys, scroll follower and UI call these directly on darwin)
def on_main(fn, wait_s: float = 0.25):
    """Run fn() on the main (AppKit) thread: NSWindow properties must only change there. Runs inline when
    already on it; otherwise queues it with performSelectorOnMainThread (Qt's Cocoa event loop serves it) and
    waits up to wait_s. Returns fn's result, or None when it didn't run in time."""
    if Foundation is None or Foundation.NSThread.isMainThread():
        return fn()
    done = threading.Event()
    box = {}

    def run():
        try:
            box["v"] = fn()
        finally:
            done.set()
    try:
        from PyObjCTools import AppHelper
        AppHelper.callAfter(run)
    except Exception:  # noqa: BLE001
        return None
    done.wait(wait_s)
    return box.get("v")


def nswindow_from_handle(h):
    """The NSWindow of a Qt winId() (an NSView pointer on macOS)."""
    if objc is None or not h:
        return None
    view = objc.objc_object(c_void_p=int(h))
    return view.window() if view is not None else None


def set_sharing(handles, hidden: bool) -> bool:
    """Hide (NSWindowSharingNone) or show (ReadOnly) windows by Qt winId in screen captures, on the main thread."""
    if AppKit is None:
        return False

    def go():
        n = 0
        for h in handles:
            try:
                w = nswindow_from_handle(h)
                if w is not None:
                    w.setSharingType_(AppKit.NSWindowSharingNone if hidden else AppKit.NSWindowSharingReadOnly)
                    n += 1
            except Exception:  # noqa: BLE001
                pass
        return n
    return bool(on_main(go))


def order_front_all(handles) -> None:
    """Raise overlay windows (Qt winIds) in the given order without activating (orderFrontRegardless)."""
    def go():
        for h in handles:
            try:
                w = nswindow_from_handle(h)
                if w is not None and w.isVisible():
                    w.orderFrontRegardless()
            except Exception:  # noqa: BLE001
                pass
    on_main(go)


def set_accessory_app() -> bool:
    """No Dock icon and no menu bar for this process (the overlay process): NSApplicationActivationPolicyAccessory."""
    try:
        app = AppKit.NSApplication.sharedApplication()
        return bool(app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory))
    except Exception:  # noqa: BLE001
        return False


def activate_self() -> None:
    """Bring this app and its visible windows to the front (a window shown by a background app otherwise opens
    behind the active one). activateIgnoringOtherApps_ does nothing on macOS 14+, so NSApp.activate() is used when
    the system has it, then every visible window is ordered front and the key (or main) window made key."""
    try:
        app = AppKit.NSApplication.sharedApplication()
        if hasattr(app, "activate"):
            app.activate()
        else:
            app.activateIgnoringOtherApps_(True)
        for w in list(app.windows() or []):
            if w.isVisible():
                w.orderFrontRegardless()
        key = app.keyWindow() or app.mainWindow()
        if key is None:
            vis = [w for w in list(app.windows() or []) if w.isVisible() and w.canBecomeKeyWindow()]
            key = vis[0] if vis else None
        if key is not None:
            key.makeKeyAndOrderFront_(None)
    except Exception:  # noqa: BLE001
        pass


def reduce_motion() -> bool:
    """System Settings > Accessibility > Display > Reduce motion."""
    try:
        return bool(AppKit.NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:  # noqa: BLE001
        return False


def idle_seconds() -> float:
    """Seconds since the last keyboard/mouse input (CGEventSourceSecondsSinceLastEventType)."""
    try:
        return float(Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateCombinedSessionState,
                                                                    Quartz.kCGAnyInputEventType))
    except Exception:  # noqa: BLE001
        return 0.0


def app_name_of(pid: int) -> str:
    try:
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(int(pid))
        return str(app.localizedName() or "") if app is not None else ""
    except Exception:  # noqa: BLE001
        return ""


def pid_alive(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def cursor_visible() -> bool:
    try:
        return bool(Quartz.CGCursorIsVisible())
    except Exception:  # noqa: BLE001
        return True


class ListenTap:
    """A listen-only CGEventTap on its own thread (CFRunLoop) for the given CGEventTypes. callback(etype, event)
    runs on that thread and must be quick; events always pass on. A tap the system disables for being slow is
    turned back on. Needs Input Monitoring (System Settings > Privacy & Security); without it start() returns
    False and nothing is watched."""

    def __init__(self, types, callback, name: str = "merope-listen-tap"):
        self.types = list(types)
        self.callback = callback
        self.name = name
        self.tap = None
        self.loop = None
        self.thread = None
        self.ok = False
        self._ready = threading.Event()

    def _cb(self, proxy, etype, event, refcon):  # pragma: no cover - macOS only
        try:
            if etype in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                if self.tap is not None:
                    Quartz.CGEventTapEnable(self.tap, True)
                return event
            self.callback(etype, event)
        except Exception:  # noqa: BLE001 - never break the user's input
            pass
        return event

    def _run(self):  # pragma: no cover - macOS only
        Q = Quartz
        mask = 0
        for t in self.types:
            mask |= Q.CGEventMaskBit(t)
        self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly,
                                      mask, self._cb, None)
        if not self.tap:
            print(f"[plat.mac] {self.name}: CGEventTapCreate failed (Input Monitoring not granted?)", flush=True)
            self._ready.set()
            return
        src = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
        self.loop = Q.CFRunLoopGetCurrent()
        Q.CFRunLoopAddSource(self.loop, src, Q.kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        self.ok = True
        self._ready.set()
        Q.CFRunLoopRun()
        Q.CGEventTapEnable(self.tap, False)
        self.ok = False

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def start(self) -> bool:
        if self.active:
            return self.ok
        if Quartz is None:
            return False
        self._ready.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name=self.name)
        self.thread.start()
        self._ready.wait(1.0)
        return self.ok

    def stop(self):
        if self.loop is not None and Quartz is not None:  # pragma: no cover - macOS only
            try:
                if self.tap:
                    Quartz.CGEventTapEnable(self.tap, False)
                Quartz.CFRunLoopStop(self.loop)
            except Exception:  # noqa: BLE001
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(0.5)
        self.thread = None
        self.loop = None
        self.tap = None


# UI Automation control type ids for the AX role names above, so code written against UIA ids (guard,
# driveverify) reads the same numbers on macOS
UIA_CONTROL_TYPE = {
    "Button": 50000, "CheckBox": 50002, "ComboBox": 50003, "Edit": 50004, "Hyperlink": 50005, "Image": 50006,
    "ListItem": 50007, "List": 50008, "Menu": 50009, "MenuBar": 50010, "MenuItem": 50011, "ProgressBar": 50012,
    "RadioButton": 50013, "ScrollBar": 50014, "Slider": 50015, "Spinner": 50016, "Tab": 50018, "Text": 50020,
    "ToolBar": 50021, "Tree": 50023, "TreeItem": 50024, "Group": 50026, "Thumb": 50027, "DataItem": 50029,
    "Document": 50030, "Window": 50032, "Pane": 50033, "HeaderItem": 50035, "Table": 50036, "Separator": 50038,
}


def element_info(p, el) -> dict:
    """guard/driveverify's UIA element facts from a plat Element: {ok, name, is_password, control_type, rect
    (l, t, r, b), value}."""
    if el is None:
        return {"ok": False}
    try:
        role, sub = p.ax_raw_role(el)
    except Exception:  # noqa: BLE001
        role, sub = "", ""
    x, y, w, h = el.rect
    return {"ok": True, "name": (el.name or "")[:120], "is_password": "Secure" in role or "Secure" in sub,
            "control_type": UIA_CONTROL_TYPE.get(el.role, 0), "rect": (x, y, x + w, y + h), "value": el.value or ""}
