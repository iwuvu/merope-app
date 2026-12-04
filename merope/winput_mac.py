"""winput's API on macOS, through merope.plat (plat/mac.py: Quartz CGEvent input, NSPasteboard, AX).

winput.py imports this at its end on darwin, so every caller (drive, dictation, system_tools, the UI shell) keeps
calling `winput.<fn>` unchanged. Differences from Windows:

- A "hwnd" is the owning app's pid (foreground()["hwnd"] == foreground()["pid"]); focus_window(pid) activates that
  app and raises the window whose title was last seen for it.
- The low-level "inputs" (click_inputs, mouse_input, wheel_inputs, absolute_move_input, combo_inputs) are small
  tuples; send() posts them as CGEvents at the pointer and returns how many it posted, like SendInput.
- Key combos are written Windows-style by the callers; "ctrl" means Command (see plat/mac.py parse_combo).
"""
from __future__ import annotations

import os
import threading
import time

from . import plat
from .plat import mac as _mac

MEROPE_SIGNATURE = _mac.MEROPE_SIGNATURE
WHEEL_DELTA = 120
BUTTONS = {"left": (("down", "left"), ("up", "left")), "right": (("down", "right"), ("up", "right")),
           "middle": (("down", "middle"), ("up", "middle"))}
_titles: dict[int, str] = {}           # pid -> last window title seen (focus_window raises that one)
_held: set = set()                     # buttons we pressed and haven't released (drags post *Dragged moves)
_last_click = {"t": 0.0, "xy": (0, 0), "n": 0, "button": ""}
clip_lock = threading.RLock()


def _p():
    return plat.get()


# ---------------------------------------------------------------- inputs
def mouse_input(flags, data: int = 0, dx: int = 0, dy: int = 0):
    """flags: one of BUTTONS[...] halves (("down", "left")); the other args exist for Windows parity."""
    return ("btn",) + tuple(flags)


def click_inputs(button: str = "left") -> list:
    down, up = BUTTONS[button]
    return [mouse_input(down), mouse_input(up)]


def wheel_inputs(notches: int, horizontal: bool = False) -> list:
    """notches > 0 scrolls down (or right); < 0 up (or left)."""
    n = max(-50, min(50, int(notches)))
    return [("wheel", n, bool(horizontal))]


def absolute_move_input(x: int, y: int):
    return ("move", int(x), int(y))


def parse_combo(combo: str):
    """Validates like winput.parse_combo (ValueError for unknown keys); returns the combo string."""
    _mac.parse_combo(combo)
    return combo


def combo_inputs(combo) -> list:
    return [("combo", combo)]


def key_vk(name: str):
    _mac.parse_combo(name)
    return name


def virtual_screen() -> tuple:
    mons = _p().monitors()
    if not mons:
        return (0, 0, 0, 0)
    l = min(m.left for m in mons)
    t = min(m.top for m in mons)
    r = max(m.left + m.width for m in mons)
    b = max(m.top + m.height for m in mons)
    return (l, t, r - l, b - t)


def _button_event(kind: str, button: str):  # pragma: no cover - macOS only
    Q = _mac.Quartz
    p = _p()
    x, y = p.to_points(*p.cursor_pos())
    types = {"left": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
             "right": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight),
             "middle": (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp, Q.kCGMouseButtonCenter)}[button]
    if kind == "down":
        now = time.monotonic()
        lc = _last_click
        same = lc["button"] == button and now - lc["t"] < 0.5 and abs(lc["xy"][0] - x) + abs(lc["xy"][1] - y) < 6
        lc.update(t=now, xy=(x, y), n=(lc["n"] + 1 if same else 1), button=button)
        _held.add(button)
    else:
        _held.discard(button)
    p._mouse(types[0] if kind == "down" else types[1], x, y, types[2], clicks=_last_click["n"])


def send(inputs) -> int:
    """Post the inputs; returns how many were posted (0 when Quartz/permissions are missing). The first time
    Accessibility is missing, Merope asks for it with its reason (merope/jit_perms.py)."""
    n = 0
    p = _p()
    try:
        from . import jit_perms
        jit_perms.need("accessibility", platform=p)
    except Exception:  # noqa: BLE001
        pass
    for ev in inputs:
        try:
            kind = ev[0]
            if kind == "btn":
                _button_event(ev[1], ev[2])
            elif kind == "move":
                Q = _mac.Quartz
                x, y = p.to_points(ev[1], ev[2])
                if "left" in _held:
                    p._mouse(Q.kCGEventLeftMouseDragged, x, y, Q.kCGMouseButtonLeft)
                elif "right" in _held:
                    p._mouse(Q.kCGEventRightMouseDragged, x, y, Q.kCGMouseButtonRight)
                else:
                    p._mouse(Q.kCGEventMouseMoved, x, y)
            elif kind == "wheel":
                cx, cy = p.cursor_pos()
                p.scroll(cx, cy, dy=0 if ev[2] else ev[1], dx=ev[1] if ev[2] else 0)
            elif kind == "combo":
                if not p.press_combo(ev[1]):
                    continue
            else:
                continue
            n += 1
        except Exception as e:  # noqa: BLE001
            print(f"[winput.mac] {ev!r}: {e}", flush=True)
    return n


def press_combo(combo: str) -> int:
    return 2 if _p().press_combo(combo) else 0


def type_text(text: str, chunk: int = 40, gap_s: float = 0.01) -> int:
    return _p().type_text(text)


def cursor_pos() -> tuple:
    return tuple(_p().cursor_pos())


def move_to(x: int, y: int, glide_s: float = 0.0):
    _p().move_to(int(round(x)), int(round(y)), glide_s=glide_s)


def modifiers_held() -> bool:
    try:
        Q = _mac.Quartz
        held = Q.CGEventSourceFlagsState(Q.kCGEventSourceStateCombinedSessionState)
        return any(held & f for f in _mac.MOD_FLAG.values())
    except Exception:  # noqa: BLE001
        return False


def wait_modifiers_released(timeout_s: float = 1.5) -> bool:
    end = time.time() + timeout_s
    while modifiers_held():
        if time.time() > end:
            return False
        time.sleep(0.03)
    return True


def release_modifiers():
    try:
        _p().release_modifiers()
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- windows (hwnd = pid)
def window_info(hwnd) -> dict:
    if not hwnd:
        return {"hwnd": None, "title": "", "pid": 0}
    pid = int(hwnd)
    return {"hwnd": pid, "title": _titles.get(pid, ""), "pid": pid}


def foreground() -> dict:
    try:
        w = _p().foreground()
    except Exception:  # noqa: BLE001
        return {"hwnd": None, "title": "", "pid": 0}
    if not w.pid:
        return {"hwnd": None, "title": "", "pid": 0}
    _titles[int(w.pid)] = w.title
    return {"hwnd": int(w.pid), "title": w.title, "pid": int(w.pid), "app": w.app}


def is_own_window(info: dict) -> bool:
    return bool(info.get("pid")) and info["pid"] == os.getpid()


def focus_window(hwnd, timeout_s: float = 0.6) -> bool:
    if not hwnd:
        return False
    pid = int(hwnd)
    return bool(_p().focus_window(plat.Window(handle=None, pid=pid, title=_titles.get(pid, "")), timeout_s))


# ---------------------------------------------------------------- clipboard
def get_text() -> str | None:
    return _p().clipboard_text()


def set_text(text: str, private: bool = True) -> bool:
    return bool(_p().set_clipboard_text(text, private=private))


def sequence() -> int:
    return int(_p().clipboard_seq())


def focused_text(max_chars: int = 20000) -> str | None:
    try:
        v = _p()._focused_value()
        return None if v is None else str(v)[-max_chars:]
    except Exception:  # noqa: BLE001
        return None


def _ax_url_host(p, raw) -> str:
    """The host of the web page around raw: Safari / Chrome / Firefox give their AXWebArea an AXURL."""
    from urllib.parse import urlsplit
    node = raw
    for _ in range(40):
        if node is None:
            return ""
        if str(p._ax_get(node, "AXRole") or "") == "AXWebArea":
            u = p._ax_get(node, "AXURL")
            s = str(u.absoluteString()) if hasattr(u, "absoluteString") else str(u or "")
            return (urlsplit(s).hostname or "").lower() if "://" in s else ""
        node = p._ax_get(node, "AXParent")
    return ""


def focused_field(before_chars: int = 200, want_before: bool = True) -> dict:
    """winput.focused_field on macOS (AX): the same props; AXSecureTextField counts as a password box and nothing
    is read from it. {} when Accessibility can't say."""
    try:
        from . import dictation_field as DF
        from . import never_list
        p = _p()
        raw = p._ax_get(_mac._sys_wide(), "AXFocusedUIElement")
        if raw is None:
            return {}
        err, pid = _mac.AX.AXUIElementGetPid(raw, None)
        pid = int(pid or 0) if err == 0 else 0
        out = {"pid": pid, "own": pid == os.getpid(), "bundle": never_list.mac_bundle(pid)}
        try:
            import AppKit
            ra = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            out["app"] = str(ra.localizedName() or "") if ra is not None else ""
        except Exception:  # noqa: BLE001
            out["app"] = ""
        g = lambda a: str(p._ax_get(raw, a) or "")  # noqa: E731
        out.update(role=g("AXRole"), subrole=g("AXSubrole"), name=g("AXTitle") or g("AXDescription"),
                   placeholder=g("AXPlaceholderValue"), automation_id=g("AXDOMIdentifier") or g("AXIdentifier"),
                   help=g("AXHelp"), autocomplete=g("AXAutocompleteValue"))
        if DF.is_browser(out["app"]):
            out["host"] = _ax_url_host(p, raw)
        out["secure"] = DF.secure_reason(out)
        if out["secure"] or out["own"] or not want_before:
            return out
        value = p._ax_get(raw, "AXValue")
        value = value if isinstance(value, str) else ""
        before = value
        rng = p._ax_get(raw, "AXSelectedTextRange")
        if rng is not None:
            ok, cf = _mac.AX.AXValueGetValue(rng, _mac.AX.kAXValueCFRangeType, None)
            if ok:
                units = value.encode("utf-16-le")[:2 * int(cf.location)]
                before = units.decode("utf-16-le", errors="ignore")
        out["before"] = before[-before_chars:]
        return out
    except Exception:  # noqa: BLE001
        return {}


def _norm(s: str) -> str:
    return " ".join(str(s or "").split())


def landed(text: str, before: str | None, after: str | None) -> bool | None:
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
    """Same contract as winput.paste_text (Cmd+V through a private pasteboard entry, old contents restored)."""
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
            res["error"] = "a modifier key (Cmd/Option/Shift/Control) is still held down"
            return res
        before = focused_text() if verify else None
        try:
            ok = _p().paste_text(text, verify=False)
        except Exception as e:  # noqa: BLE001
            res["error"] = f"paste failed: {e}"
            return res
        if not ok:
            res["error"] = "could not write the clipboard or post Cmd+V (Accessibility permission?)"
            return res
        res["ok"] = res["restored"] = True
        if verify:
            res["landed"] = landed(text, before, focused_text())
            if res["landed"] is False and type_fallback and len(text) <= 200:
                if type_text(text) > 0:
                    res["typed"] = True
                    time.sleep(0.1)
                    res["landed"] = landed(text, before, focused_text())
    return res


# ---------------------------------------------------------------- the last text Merope typed (edit_typed)
_last_insert: dict = {}
_insert_lock = threading.Lock()
SHIFT_LEFT_MAX = 2000


def caret_info(hwnd):
    """macOS has no Win32 caret; the AX selection range of the focused element stands in for it."""
    try:
        p = _p()
        el = p.ax_focused()
        if el is None:
            return None
        rng = p.ax_attr(el, "AXSelectedTextRange")
        if rng is None:
            return None
        ok, cf = _mac.AX.AXValueGetValue(rng, _mac.AX.kAXValueCFRangeType, None)
        return (int(el.pid), int(cf.location), int(cf.length)) if ok else None
    except Exception:  # noqa: BLE001
        return None


def record_insert(hwnd, text: str, method: str = "paste", window: str = "", caret="auto"):
    if not text:
        return
    if caret == "auto":
        caret = caret_info(hwnd)
    with _insert_lock:
        _last_insert.clear()
        _last_insert.update(hwnd=hwnd, text=text, time=time.time(), method=method,
                            window=window or (window_info(hwnd).get("title", "") if hwnd else ""), caret=caret)


def last_insert(max_age_s: float | None = None) -> dict:
    with _insert_lock:
        rec = dict(_last_insert)
    if rec and max_age_s is not None and time.time() - rec.get("time", 0) > max_age_s:
        return {}
    return rec


def forget_insert():
    with _insert_lock:
        _last_insert.clear()


def text_units(text: str) -> int:
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    return len(t.encode("utf-16-le")) // 2


def uia_select_text(text: str) -> bool:
    """Select the last occurrence of text in the focused element (AXSelectedTextRange), checking it after."""
    try:
        p = _p()
        el = p.ax_focused()
        if el is None or el.pid == os.getpid():
            return False
        value = p.ax_text(el)
        i = value.rfind(text)
        if i < 0:
            return False
        loc = len(value[:i].encode("utf-16-le")) // 2
        rng = _mac.AX.AXValueCreate(_mac.AX.kAXValueCFRangeType, (loc, text_units(text)))
        raw = p._live_el(el)
        if _mac.AX.AXUIElementSetAttributeValue(raw, "AXSelectedTextRange", rng) != 0:
            return False
        got = p.ax_attr(el, "AXSelectedText")
        return isinstance(got, str) and got.replace("\r", "\n") == text.replace("\r\n", "\n").replace("\r", "\n")
    except Exception as e:  # noqa: BLE001
        print(f"[winput.mac] AX select failed: {e}", flush=True)
        return False


class EditOps:
    def focus(self, hwnd) -> bool:
        return focus_window(hwnd)

    def uia_select(self, text) -> bool:
        return uia_select_text(text)

    def caret(self, hwnd):
        return caret_info(hwnd)

    def press(self, combo, times=1) -> bool:
        if not wait_modifiers_released():
            return False
        p = _p()
        for _ in range(max(1, int(times))):
            if not p.press_combo(combo):
                release_modifiers()
                return False
        return True

    def paste(self, text, hwnd) -> dict:
        return paste_text(text, hwnd)

    def sleep(self, s):
        time.sleep(s)


def replace_inserted(rec: dict, new_text: str, ops=None) -> dict:
    """winput.replace_inserted on macOS: AX selection, else Shift+Left when the selection is where the paste
    left it, else Cmd+Z; then paste new_text."""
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
            if not ops.press("ctrl+z"):   # ctrl = Command here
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
