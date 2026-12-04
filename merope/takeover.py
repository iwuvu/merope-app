"""The control halo's main-process side, the talking cursor, and "take over and teach" (CLAUDE.md §0.8, §5).

- halo(fx, ...)      turns the overlay's halo on/off ({"op": "halo"}, merope/fx_halo.py).
- CursorTalk         short human labels beside the cursor, at most one every 0.6 s.
- TakeoverWatch      while Merope drives, the input hooks (merope/inputblock.py, plat/mac.MacBlocker) feed it the
                     user's REAL input (not Merope's signed events, not other injected input). The first deliberate
                     input (a click, a key, the wheel, a burst of mouse moves) makes the user the leader: the hook lets
                     their input through and the drive waits. It records clicks (with the control under them), typed
                     text and hotkeys in the rea trace format (merope/rea/trace.py); after ~4 s of quiet the drive
                     goes on from the new screen.
- save_demo          the recorded steps as data/demos/<goal-slug>-<ts>.json for the skill system (rea.prune runs on
                     the same events).
"""
from __future__ import annotations

import collections
import json
import re
import sys
import threading
import time
from pathlib import Path

LEAD_LABEL = "You're leading — I'm watching"
IDLE_S = 4.0            # quiet this long after the user led: Merope goes on
MOVE_BURST = 6          # real mouse moves within MOVE_WINDOW_S that count as taking the mouse
MOVE_WINDOW_S = 0.6
TALK_GAP_S = 0.6        # at most one cursor line this often
LABEL_MAX = 40


# ------------------------------------------------------------------------------------------- halo + talking cursor
halo_listeners: list = []   # fn(on, label) on every halo change (merope/face_bus.py: the "working" face)


def halo(fx, on: bool, rect=None, label: str = "", step: int = 0):
    """Send the halo op through an FxClient (fx.halo) or anything with send(**cmd); never raises."""
    for fn in list(halo_listeners):
        try:
            fn(bool(on), str(label or ""))
        except Exception:  # noqa: BLE001
            pass
    if fx is None:
        return
    try:
        if hasattr(fx, "halo"):
            fx.halo(on, rect=rect, label=label, step=step)
        elif hasattr(fx, "send"):
            fx.send(**halo_cmd(on, rect, label, step))
    except Exception:  # noqa: BLE001
        pass


def halo_cmd(on: bool, rect=None, label: str = "", step: int = 0) -> dict:
    if not on:
        return {"op": "halo", "on": False}
    r = None
    if rect is not None:
        try:
            x, y, w, h = (int(v) for v in rect)
            r = [x, y, w, h] if w > 0 and h > 0 else None
        except (TypeError, ValueError):
            r = None
    return {"op": "halo", "on": True, "rect": r, "label": str(label or "")[:80], "step": int(step or 0)}


def human_label(text: str, limit: int = LABEL_MAX) -> str:
    """A log line -> a short line for the cursor: no brackets, ids or quotes, first letter up, under `limit`."""
    t = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", str(text or ""))
    t = re.sub(r"[\"'`“”‘’]", "", t)
    t = " ".join(t.split()).strip(" .:;,-")
    if not t:
        return ""
    t = t[0].upper() + t[1:]
    if len(t) > limit:
        cut = t[:limit - 1].rsplit(" ", 1)[0] if " " in t[:limit - 1] else t[:limit - 1]
        t = cut.rstrip(" ,.;:") + "…"
    return t


class CursorTalk:
    """One short line beside the cursor per step (fx op "cursor_say"); lines closer than `gap` s are dropped."""

    def __init__(self, fx, clock=time.monotonic, gap: float = TALK_GAP_S):
        self.fx, self.clock, self.gap = fx, clock, gap
        self.last = None
        self.said: list[str] = []

    def say(self, text: str) -> bool:
        line = human_label(text)
        if not line or self.fx is None:
            return False
        now = self.clock()
        if self.last is not None and now - self.last < self.gap:
            return False
        if self.said and self.said[-1] == line and self.last is not None and now - self.last < 3.0:
            return False
        self.last = now
        self.said.append(line)
        try:
            if hasattr(self.fx, "cursor_say"):
                self.fx.cursor_say(line)
            elif hasattr(self.fx, "send"):
                self.fx.send(op="cursor_say", text=line)
        except Exception:  # noqa: BLE001
            pass
        return True


# ------------------------------------------------------------------------------------------- the watcher
class TakeoverWatch:
    """Fed from the OS input hook (keep feed() tiny); the drive thread reads `leading` and waits on idle()."""

    def __init__(self, clock=time.monotonic, idle_s: float = IDLE_S, locate=None, focused=None):
        self.clock = clock
        self.idle_s = idle_s
        self.locate = locate          # (x, y) -> {name, role, automation_id} of the control there
        self.focused = focused        # () -> the focused control, for typing with no click first
        self.leading = False
        self.events: list[dict] = []  # this lead's input, rea trace format
        self.leads = 0
        self.last_input = 0.0
        self.t0 = 0.0
        self._moves: collections.deque = collections.deque()
        self._pending: collections.deque = collections.deque()
        self._lock = threading.Lock()
        self._worker = None
        self._stop = threading.Event()

    def feed(self, kind: str, injected: bool = False, x: float = 0, y: float = 0, key: str = "", text: str = "",
             button: str = "left", dx: float = 0, dy: float = 0) -> bool:
        """One raw event. True when the user leads now (the hook should let it through)."""
        if injected or key == "Escape":     # Esc is the stop key, never part of a lesson
            return False
        now = self.clock()
        with self._lock:
            if kind == "mouse_move":
                self._moves.append(now)
                while self._moves and now - self._moves[0] > MOVE_WINDOW_S:
                    self._moves.popleft()
                if not self.leading:
                    if len(self._moves) < MOVE_BURST:
                        return False
                    self._begin(now)
                self.last_input = now
                return True
            if not self.leading:
                if kind in ("mouse_up", "key_up"):
                    return False            # the release of a press from before
                self._begin(now)
            self.last_input = now
            ev = {"t": round(now - self.t0, 3), "kind": kind, "x": x, "y": y}
            if kind in ("mouse_down", "mouse_up"):
                ev["button"] = button
            if key:
                ev["key"] = key
            if text:
                ev["text"] = text
            if kind == "wheel":
                ev["dx"], ev["dy"] = dx, dy
            self.events.append(ev)
            if kind == "mouse_down" or (kind == "key_down" and not any(e["kind"] == "mouse_down" for e in self.events)
                                        and not self._pending):
                self._pending.append(ev)
        return True

    def _begin(self, now):
        self.leading = True
        self.leads += 1
        self.t0 = now
        self.events = []
        self._pending.clear()

    def idle(self) -> bool:
        """The user led and has been quiet for idle_s."""
        return self.leading and self.clock() - self.last_input >= self.idle_s

    def resolve_pending(self):
        """Look up the control under each new click (and the focused one for typing): off the hook thread."""
        while True:
            with self._lock:
                ev = self._pending.popleft() if self._pending else None
            if ev is None:
                return
            el = None
            try:
                if ev["kind"] == "mouse_down" and self.locate:
                    el = self.locate(ev["x"], ev["y"])
                elif self.focused:
                    el = self.focused()
            except Exception:  # noqa: BLE001
                el = None
            ev["element"] = dict(el or {})

    def start_worker(self, every_s: float = 0.05):
        """Resolve clicks as they come (the drive thread may be busy waiting on the model)."""
        if self._worker is not None:
            return self

        def loop():
            while not self._stop.wait(every_s):
                if self._pending:
                    self.resolve_pending()
        self._worker = threading.Thread(target=loop, daemon=True, name="merope-takeover")
        self._worker.start()
        return self

    def stop(self):
        self._stop.set()

    def finish(self) -> list[dict]:
        """End this lead: the recorded events (each key carries the control it typed into)."""
        self.resolve_pending()
        with self._lock:
            evs, self.events = self.events, []
            self.leading = False
            self._moves.clear()
        el = None
        for e in evs:
            if e["kind"] == "mouse_down" or (e["kind"] == "key_down" and e.get("element")):
                el = e.get("element") or el
            elif e["kind"] in ("key_down", "key_up", "text"):
                e["element"] = el or {"name": "(focused)", "role": "focus"}
            pw = e.get("element") or {}
            if (pw.get("is_password") or "password" in str(pw.get("name", "")).lower()) \
                    and e["kind"] in ("key_down", "text") and len(e.get("key", "x")) == 1:
                e["secret"] = True
                if len(e.get("key", "")) == 1:
                    e["key"] = "*"
                if e.get("text"):
                    e["text"] = "*"
        return evs


# ------------------------------------------------------------------------------------------- one lead, shared
task_listeners: list = []   # fn(goal, demos, ending, source) when a task the user took part in ends (learn_offer.py)


def task_ended(goal: str, demos, ending: str = "", source: str = "") -> int:
    """A drive or recipe in which the user took over has ended: tell the listeners about the demos it saved.
    Never raises; returns how many listeners were told."""
    demos = [d for d in (demos or []) if d]
    if not demos:
        return 0
    n = 0
    for fn in list(task_listeners):
        try:
            fn(goal, list(demos), ending, source)
            n += 1
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
    return n


SHOW_ME = "I'll show you"   # the extra option on every question a task asks: "go ahead, take the mouse"
SHOW_WAIT_S = 180.0         # after "I'll show you": how long to wait for the first real input before asking again


class Lead:
    """Take over and teach, shared by the drive (merope/drive.py) and the app recipes (merope/macros run()).

    It ties a TakeoverWatch to an input hook (inputblock.InputBlocker / plat.mac.MacBlocker): the hook's on_user is
    the watch's feed. The drive's hook blocks the user's input until they lead; a recipe's hook only watches
    (watch_only: nothing is ever held back). follow() waits while the user leads, finish() ends the lesson and
    saves it as data/demos/<goal>-<ts>.json."""

    def __init__(self, watch, blocker=None, goal: str = "", demo_dir=None, sleep=None):
        self.watch, self.blocker = watch, blocker
        self.goal, self.demo_dir = goal, demo_dir
        self.sleep = sleep or time.sleep
        self.lessons: list[str] = []      # the summary line of each lesson ("you showed me: ...")
        self.demos: list = []             # their demo files
        self.count = 0                    # lessons finished (with or without steps)
        if blocker is not None:
            blocker.on_user = watch.feed

    @classmethod
    def watching(cls, p=None, goal: str = "", max_s: float = 900.0, demo_dir=None, on_escape=None):
        """A watch-only lead for a recipe: the OS hook passes every event and only reports the user's real input."""
        from .inputblock import InputBlocker
        blocker = InputBlocker(on_escape=on_escape, max_s=max_s, watch_only=True)
        watch = TakeoverWatch(locate=lambda x, y: element_at(x, y, p), focused=lambda: focused_element(p))
        lead = cls(watch, blocker, goal, demo_dir)
        blocker.start()
        watch.start_worker()
        return lead

    @property
    def leading(self) -> bool:
        return bool(self.watch is not None and self.watch.leading)

    def follow(self, cancelled=None, poll: float = 0.1) -> bool:
        """Wait while the user leads, until they are quiet for idle_s. False when the task was cancelled meanwhile."""
        cancelled = cancelled or (lambda: False)
        while self.leading and not self.watch.idle() and not cancelled():
            self.sleep(poll)
        return not cancelled()

    def wait_for_user(self, cancelled=None, start_s: float = SHOW_WAIT_S, poll: float = 0.1) -> bool:
        """After "I'll show you": wait for the user to start (up to start_s), then while they lead.
        True when they showed something (a lesson was recorded)."""
        cancelled = cancelled or (lambda: False)
        clock = self.watch.clock
        t0 = clock()
        while not self.leading and not cancelled() and clock() - t0 < start_s:
            self.sleep(poll)
        if not self.leading:
            return False
        self.follow(cancelled, poll)
        return bool(self.finish())

    def forget(self):
        """Drop input that wasn't a lesson (a click on Merope's own question or consent card)."""
        if self.watch is not None and (self.watch.leading or self.watch.events):
            self.watch.finish()
        if self.blocker is not None:
            self.blocker.leading = False

    def finish(self) -> str:
        """End the lesson: save the demo and return its summary line ("" when nothing was done)."""
        evs = self.watch.finish() if self.watch is not None else []
        if self.blocker is not None:
            self.blocker.leading = False
        self.count += 1
        if not evs:
            return ""
        try:
            path = save_demo(self.goal, evs, self.demo_dir)
            if path:
                self.demos.append(path)
                print(f"[takeover] the user's demo: {path}", flush=True)
        except Exception:  # noqa: BLE001
            import traceback
            traceback.print_exc()
        line = summary(evs) or "you showed me something"
        self.lessons.append(line)
        return line

    def close(self):
        if self.watch is not None:
            self.watch.stop()
        if self.blocker is not None:
            self.blocker.on_user = None
            try:
                self.blocker.stop()
            except Exception:  # noqa: BLE001
                pass


# ------------------------------------------------------------------------------------------- summary + demo file
def actions_of(events: list[dict]) -> list:
    from .rea.prune import to_actions, PruneStats
    from .rea.trace import Event, normalise
    return to_actions(normalise([Event.from_dict(e) for e in events]), PruneStats(raw_events=len(events)))


def _name(el) -> str:
    el = el or {}
    n = " ".join(str(el.get("name") or "").split())[:40]
    if n and n != "(focused)":
        return n
    return str(el.get("role") or "").lower() or "there"


def summary(events: list[dict]) -> str:
    """"you showed me: click 'Search' → type 'الوارث' → click 'الوارث'" ("" when nothing was done)."""
    parts = []
    for a in actions_of(events):
        if a.kind in ("click", "double_click"):
            what = "double-click" if a.kind == "double_click" else ("right-click" if a.button == "right" else "click")
            parts.append(f"{what} '{_name(a.element)}'")
        elif a.kind == "text" and a.text.strip():
            parts.append("type '••••'" if a.secret else f"type '{a.text[:40]}'")
        elif a.kind == "key":
            parts.append(f"press {a.combo}")
        elif a.kind == "scroll":
            parts.append("scroll")
        elif a.kind == "drag":
            parts.append(f"drag from '{_name(a.element)}'")
    return ("you showed me: " + " → ".join(parts[:16])) if parts else ""


def slug(goal: str) -> str:
    s = re.sub(r"[^\w]+", "-", str(goal or "").lower(), flags=re.UNICODE).strip("-_")
    return s[:40].strip("-_") or "demo"


def save_demo(goal: str, events: list[dict], folder=None, now=None, source: str = "takeover") -> Path | None:
    """data/demos/<goal-slug>-<ts>.json: the raw events (rea trace format), the actions and the summary line.
    source: "takeover" (the user took over a task) or "watch" ("watch me", merope/teach.py)."""
    if not events:
        return None
    if folder is None:
        from .config import ROOT
        folder = ROOT / "data" / "demos"
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    t = time.localtime(now if now is not None else time.time())
    path = folder / f"{slug(goal)}-{time.strftime('%Y%m%d-%H%M%S', t)}.json"
    n = 1
    while path.exists():
        n += 1
        path = folder / f"{slug(goal)}-{time.strftime('%Y%m%d-%H%M%S', t)}-{n}.json"
    try:
        acts = [a.to_dict() for a in actions_of(events)]
    except Exception:  # noqa: BLE001
        acts = []
    data = {"version": 1, "source": str(source or "takeover"), "goal": str(goal or ""), "platform": sys.platform,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S", t), "summary": summary(events), "actions": acts,
            "events": events}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


# ------------------------------------------------------------------------------------------- OS hook adapters
WIN_KEYS = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Escape", 0x20: "space", 0x21: "PageUp",
            0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "Left", 0x26: "Up", 0x27: "Right", 0x28: "Down",
            0x2E: "Delete", 0x2D: "Insert"}
WIN_MODS = {0x10: "shift", 0xA0: "shift", 0xA1: "shift", 0x11: "ctrl", 0xA2: "ctrl", 0xA3: "ctrl", 0x12: "alt",
            0xA4: "alt", 0xA5: "alt", 0x5B: "win", 0x5C: "win"}
LLKHF_INJECTED, LLMHF_INJECTED = 0x10, 0x01


def win_key(vk: int, scan: int, flags: int, down: bool, held: set, char_of=None) -> dict:
    """A WH_KEYBOARD_LL event -> feed() kwargs. held: the modifiers down now (kept by the caller)."""
    kind = "key_down" if down else "key_up"
    injected = bool(flags & LLKHF_INJECTED)
    if vk in WIN_MODS:
        m = WIN_MODS[vk]
        (held.add if down else held.discard)(m)
        return {"kind": kind, "injected": injected, "key": m}
    if 0x70 <= vk <= 0x87:
        return {"kind": kind, "injected": injected, "key": f"F{vk - 0x6F}"}
    if vk in WIN_KEYS:
        return {"kind": kind, "injected": injected, "key": WIN_KEYS[vk]}
    if held & {"ctrl", "alt", "win"}:      # a hotkey: the key's own letter, not a control character
        ch = chr(vk).lower() if 0x30 <= vk <= 0x5A else f"vk{vk}"
        return {"kind": kind, "injected": injected, "key": ch}
    ch = ""
    if down and char_of is not None:
        try:
            ch = char_of(vk, scan, "shift" in held) or ""
        except Exception:  # noqa: BLE001
            ch = ""
    if not ch:
        ch = chr(vk).lower() if 0x30 <= vk <= 0x5A else f"vk{vk}"
    return {"kind": kind, "injected": injected, "key": ch[:1] if len(ch) == 1 else ch}


WM_MOUSE = {0x0200: ("mouse_move", "left"), 0x0201: ("mouse_down", "left"), 0x0202: ("mouse_up", "left"),
            0x0204: ("mouse_down", "right"), 0x0205: ("mouse_up", "right"), 0x0207: ("mouse_down", "middle"),
            0x0208: ("mouse_up", "middle"), 0x020A: ("wheel", ""), 0x020E: ("wheel", "")}


def win_mouse(msg: int, x: int, y: int, flags: int, data: int) -> dict | None:
    """A WH_MOUSE_LL event -> feed() kwargs (None for messages we don't record)."""
    k = WM_MOUSE.get(int(msg))
    if k is None:
        return None
    kind, button = k
    out = {"kind": kind, "injected": bool(flags & LLMHF_INJECTED), "x": int(x), "y": int(y)}
    if button:
        out["button"] = button
    if kind == "wheel":
        delta = ctypes_short(data >> 16) / 120.0
        out["dx" if msg == 0x020E else "dy"] = delta
    return out


def ctypes_short(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


def win_char_of(vk: int, scan: int, shift: bool) -> str:  # pragma: no cover - Windows only
    """The character a key makes in the foreground window's keyboard layout (Arabic too). Flag 4: the call
    doesn't change the keyboard state, so dead keys still work for the user."""
    import ctypes
    import ctypes.wintypes as wt
    u = ctypes.windll.user32
    tid = u.GetWindowThreadProcessId(u.GetForegroundWindow(), None)
    hkl = u.GetKeyboardLayout(tid)
    state = (ctypes.c_ubyte * 256)()
    if shift:
        state[0x10] = 0x80
    if u.GetKeyState(0x14) & 1:
        state[0x14] = 1
    buf = ctypes.create_unicode_buffer(8)
    n = u.ToUnicodeEx(wt.UINT(vk), wt.UINT(scan), state, buf, 8, wt.UINT(4), wt.HKL(hkl))
    return buf.value[:n] if n > 0 and buf.value[:1].isprintable() else ""


# macOS: CGEventTap events (plat/mac.MacBlocker). A real keyboard/mouse event comes from the HID system state
# (kCGEventSourceStateID == kCGEventSourceStateHIDSystemState == 1); anything else was posted by a program.
MAC_HID_STATE = 1
MAC_KEYS = {36: "Enter", 76: "Enter", 48: "Tab", 51: "Backspace", 53: "Escape", 49: "space", 117: "Delete",
            123: "Left", 124: "Right", 125: "Down", 126: "Up", 115: "Home", 119: "End", 116: "PageUp",
            121: "PageDown"}
MAC_MOD_KEYS = {55: "cmd", 54: "cmd", 56: "shift", 60: "shift", 58: "alt", 61: "alt", 59: "ctrl", 62: "ctrl"}
MAC_MOD_FLAGS = {"shift": 1 << 17, "ctrl": 1 << 18, "alt": 1 << 19, "cmd": 1 << 20}


def mac_injected(state_id: int) -> bool:
    return int(state_id) != MAC_HID_STATE


def mac_key(kind: str, keycode: int, chars: str, flags: int, state_id: int, held: set) -> dict | None:
    """A CGEvent key event -> feed() kwargs. kind: "down", "up" or "flags" (kCGEventFlagsChanged)."""
    injected = mac_injected(state_id)
    if kind == "flags":
        m = MAC_MOD_KEYS.get(int(keycode))
        if m is None:
            return None
        down = bool(int(flags) & MAC_MOD_FLAGS[m])
        (held.add if down else held.discard)(m)
        return {"kind": "key_down" if down else "key_up", "injected": injected, "key": m}
    ev = "key_down" if kind == "down" else "key_up"
    if int(keycode) in MAC_KEYS:
        return {"kind": ev, "injected": injected, "key": MAC_KEYS[int(keycode)]}
    ch = str(chars or "")
    if held & {"cmd", "ctrl"}:          # a hotkey: the plain letter
        return {"kind": ev, "injected": injected, "key": ch[:1].lower() or f"kc{keycode}"}
    if len(ch) == 1 and ch.isprintable():
        return {"kind": ev, "injected": injected, "key": ch}
    return {"kind": ev, "injected": injected, "key": f"kc{keycode}"}


MAC_MOUSE = {"left_down": ("mouse_down", "left"), "left_up": ("mouse_up", "left"),
             "right_down": ("mouse_down", "right"), "right_up": ("mouse_up", "right"),
             "other_down": ("mouse_down", "middle"), "other_up": ("mouse_up", "middle"),
             "move": ("mouse_move", ""), "drag": ("mouse_move", ""), "scroll": ("wheel", "")}


def mac_mouse(kind: str, x: float, y: float, state_id: int, dy: float = 0, dx: float = 0) -> dict | None:
    """A CGEvent mouse event -> feed() kwargs. x, y in points; locate() converts to pixels on the Mac."""
    k = MAC_MOUSE.get(kind)
    if k is None:
        return None
    out = {"kind": k[0], "injected": mac_injected(state_id), "x": x, "y": y}
    if k[1]:
        out["button"] = k[1]
    if k[0] == "wheel":
        out["dy"], out["dx"] = dy, dx
    return out


def element_at(x: int, y: int, p=None) -> dict:
    """The control under a point: {name, role, automation_id, is_password} (UI Automation / AX).
    macOS: x, y are the tap's points; ax_element_at takes pixels."""
    if sys.platform == "darwin":
        try:
            px, py = p.to_pixels(x, y)
            el = p.ax_element_at(int(px), int(py))
            return {"name": el.name, "role": el.role, "is_password": "secure" in str(el.role).lower()} if el else {}
        except Exception:  # noqa: BLE001
            return {}
    try:
        from .snap import _uia
        from .plat.win import CONTROL_TYPES
        from comtypes.gen.UIAutomationClient import tagPOINT
        raw = _uia().ElementFromPoint(tagPOINT(int(x), int(y)))
        g = raw.GetCurrentPropertyValue
        return {"name": str(g(30005) or "")[:120], "role": CONTROL_TYPES.get(int(g(30003) or 0), ""),
                "automation_id": str(g(30011) or "")[:80], "is_password": bool(g(30019))}
    except Exception:  # noqa: BLE001
        return {}


def focused_element(p=None) -> dict:
    if sys.platform == "darwin":
        try:
            el = p.ax_focused() if p is not None else None
            return {"name": el.name, "role": el.role, "is_password": "secure" in str(el.role).lower()} if el else {}
        except Exception:  # noqa: BLE001
            return {}
    try:
        from .snap import _uia
        from .plat.win import CONTROL_TYPES
        raw = _uia().GetFocusedElement()
        g = raw.GetCurrentPropertyValue
        return {"name": str(g(30005) or "")[:120], "role": CONTROL_TYPES.get(int(g(30003) or 0), ""),
                "automation_id": str(g(30011) or "")[:80], "is_password": bool(g(30019))}
    except Exception:  # noqa: BLE001
        return {}
