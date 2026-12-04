"""Snap marks to real on-screen controls with Windows UI Automation.

Follows the rules the REA teardown recovered from HeyClicky's ControlFrameNearAsync / Agrees:
  - query UI Automation at the centre of the model's box
  - walk up the control tree at most 8 levels within 300 ms
  - accept Button, Hyperlink, MenuItem, SplitButton, CheckBox, RadioButton, Edit, ComboBox, Slider, Spinner,
    TabItem, ListItem, TreeItem, or any other control that is invokable; walk past containers
    (Window, Document, Pane, ScrollBar, List, Table, Tree, DataGrid, TitleBar, AppBar)
  - the first control found must agree with the model: >= 8 DIP each side, <= 25 % of the display,
    area 0.1-8x the model's box (when the model gave a size), and contain the model's centre within 12 DIP
  - otherwise the model's own mark is kept
  - when the step names its target ("click the Send button"), a control whose name clearly disagrees (no shared
    word) is not snapped to either: the raw point is kept (snap_mark(..., target=...))
"""
import ctypes
import os
import re
import sys
import threading
import time

_tls = threading.local()
_last = threading.local()   # .name: the name of the control control_frame_near() found last
STOP_WORDS = {"the", "a", "an", "to", "on", "in", "of", "for", "and", "button", "box", "field", "icon", "tab", "link",
              "menu", "item", "option", "bar", "area", "it", "this", "that", "my", "your"}


def _words(s: str) -> set:
    return {w for w in re.findall(r"\w+", (s or "").lower()) if len(w) > 1 and w not in STOP_WORDS}


def names_disagree(target: str, name: str) -> bool:
    """True when both say something and share no word (or a 4+ letter prefix): 'Send' vs 'Attach' disagree,
    'Send' vs 'Send 1 selected' and 'search' vs 'Search or start a new chat' agree."""
    t, n = _words(target), _words(name)
    if not t or not n:
        return False
    for a in t:
        for b in n:
            if a == b or (len(a) >= 4 and len(b) >= 4 and (a.startswith(b[:4]) or b.startswith(a[:4]))):
                return False
    return True
skip_pids = {os.getpid()}

ACCEPT = {50000, 50005, 50011, 50031, 50002, 50013, 50004, 50003, 50015, 50016, 50019, 50007, 50024}
CONTAINERS = {50032, 50030, 50033, 50014, 50008, 50036, 50023, 50028, 50037, 50040}
UIA_IsInvokePatternAvailable = 30031


def _uia():
    u = getattr(_tls, "uia", None)
    if u is None:
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # this thread already has a COM apartment
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen.UIAutomationClient import CUIAutomation, IUIAutomation
        u = comtypes.client.CreateObject(CUIAutomation, interface=IUIAutomation)
        _tls.uia = u
    return u


def _scale():
    if sys.platform == "darwin":   # pixels per point of the main display (backingScaleFactor)
        try:
            from .plat import mac
            scr = mac.screens()
            return float(scr[0][4]) if scr else 1.0
        except Exception:  # noqa: BLE001
            return 1.0
    try:
        return ctypes.windll.user32.GetDpiForSystem() / 96.0
    except Exception:  # noqa: BLE001
        return 1.0


# macOS AX roles (plat.mac.ax_role_name) that play the part of ACCEPT / CONTAINERS
MAC_ACCEPT = {"Button", "Hyperlink", "MenuItem", "CheckBox", "RadioButton", "Edit", "ComboBox", "Slider", "Spinner",
              "Tab", "ListItem", "DataItem", "TreeItem"}
MAC_CONTAINERS = {"Window", "Document", "Pane", "ScrollBar", "List", "Table", "Tree", "Group", "ToolBar", "MenuBar",
                  "Text", "Image"}


def _control_frame_near_mac(cx, cy, model_wh, display_wh, deadline_s=0.3):
    """control_frame_near through the AX tree (plat.mac): the same walk and the same Agrees() rules."""
    t0 = time.perf_counter()
    try:
        from . import plat
        p = plat.get()
        el = p.ax_element_at(int(cx), int(cy))
    except Exception:  # noqa: BLE001
        return None
    s = _scale()
    dw, dh = display_wh
    for _ in range(8):
        if el is None or time.perf_counter() - t0 > deadline_s:
            return None
        if el.pid in skip_pids:
            return None
        is_control = el.role in MAC_ACCEPT or "invoke" in el.patterns
        if el.role in MAC_CONTAINERS and "invoke" not in el.patterns or not is_control:
            el = p.ax_parent(el)
            continue
        l, t, w, h = el.rect
        rr, b = l + w, t + h
        if w < 8 * s or h < 8 * s or w * h > 0.25 * dw * dh:
            return None
        if model_wh:
            mw, mh = model_wh
            if not 0.1 <= (w * h) / max(mw * mh, 1) <= 8:
                return None
        tol = 12 * s
        if not (l - tol <= cx <= rr + tol and t - tol <= cy <= b + tol):
            return None
        _last.name = el.name or ""
        return l, t, rr, b
    return None


def control_frame_near(cx, cy, model_wh, display_wh, deadline_s=0.3):
    """(left, top, right, bottom) of the control the model meant, in physical px, or None."""
    if sys.platform == "darwin":
        return _control_frame_near_mac(cx, cy, model_wh, display_wh, deadline_s)
    t0 = time.perf_counter()
    try:
        uia = _uia()
        from comtypes.gen.UIAutomationClient import tagPOINT
        el = uia.ElementFromPoint(tagPOINT(int(cx), int(cy)))
        walker = uia.ControlViewWalker
    except Exception:  # noqa: BLE001
        return None
    s = _scale()
    dw, dh = display_wh
    for _ in range(8):
        if el is None or time.perf_counter() - t0 > deadline_s:
            return None
        try:
            if el.CurrentProcessId in skip_pids:
                return None
            ct = el.CurrentControlType
            if ct in CONTAINERS:
                el = walker.GetParentElement(el)
                continue
            is_control = ct in ACCEPT or bool(el.GetCurrentPropertyValue(UIA_IsInvokePatternAvailable))
            if not is_control:
                el = walker.GetParentElement(el)
                continue
            r = el.CurrentBoundingRectangle
        except Exception:  # noqa: BLE001
            return None
        l, t, rr, b = r.left, r.top, r.right, r.bottom
        w, h = rr - l, b - t
        # Agrees(): the first control found decides; no further walking
        if w < 8 * s or h < 8 * s or w * h > 0.25 * dw * dh:
            return None
        if model_wh:
            mw, mh = model_wh
            ratio = (w * h) / max(mw * mh, 1)
            if not 0.1 <= ratio <= 8:
                return None
        tol = 12 * s
        if not (l - tol <= cx <= rr + tol and t - tol <= cy <= b + tol):
            return None
        try:
            _last.name = str(el.CurrentName or "")
        except Exception:  # noqa: BLE001
            _last.name = ""
        return l, t, rr, b
    return None


def last_name() -> str:
    """Name of the control the last successful control_frame_near() on this thread snapped to."""
    return getattr(_last, "name", "")


def snap_mark(mark: dict, mon: tuple[int, int, int, int], target: str = "") -> dict:
    """mark uses the 0-1000 grid of monitor mon=(left, top, w, h). Returns a snapped copy, or the mark as is.
    target: what the step says it aims at ("Send button"); a control whose name disagrees keeps the raw point."""
    t = mark.get("type")
    if t not in ("point", "target", "ring", "box", "highlight"):
        return mark
    left, top, w, h = mon
    try:
        if t in ("box", "highlight") or t == "ring" and "w" in mark and "r" not in mark:
            mx, my = float(mark["x"]), float(mark["y"])
            mw, mh = float(mark.get("w", 0)), float(mark.get("h", 0))
            cx, cy = mx + mw / 2, my + mh / 2
            model_wh = (mw / 1000 * w, mh / 1000 * h) if mw and mh else None
        else:
            cx, cy = float(mark["x"]), float(mark["y"])
            r = float(mark["r"]) / 1000 * w if "r" in mark else None
            if r and t == "ring":
                model_wh = (2 * r, 2 * r)
            else:  # a bare point still implies "a button-sized thing" (HeyClicky targets always carry a box)
                model_wh = (60 * _scale(), 40 * _scale())
    except (KeyError, TypeError, ValueError):
        return mark
    px, py = left + cx / 1000 * w, top + cy / 1000 * h
    _last.name = ""
    frame = control_frame_near(px, py, model_wh, (w, h))
    if not frame:
        return mark
    if target and names_disagree(target, last_name()):
        return dict(mark, snap_refused=last_name()[:60])
    l, tp, rr, b = frame
    g = lambda vx, vy: ((vx - left) * 1000 / w, (vy - top) * 1000 / h)  # noqa: E731
    out = dict(mark, snapped=True)
    (fx0, fy0), (fx1, fy1) = g(l, tp), g(rr, b)
    if t in ("point", "target"):
        out["x"], out["y"] = (fx0 + fx1) / 2, (fy0 + fy1) / 2
        out["frame"] = [fx0, fy0, fx1 - fx0, fy1 - fy0]
    elif t == "ring" and "r" in mark:
        out["x"], out["y"] = (fx0 + fx1) / 2, (fy0 + fy1) / 2
        out["r"] = (max(rr - l, b - tp) / 2 + 10) * 1000 / w
    else:
        out.update(x=fx0, y=fy0, w=fx1 - fx0, h=fy1 - fy0)
    return out
