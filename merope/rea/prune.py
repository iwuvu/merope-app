"""Redundancy Elimination: raw input events -> a short list of intentional actions.

Rules (each one counted in PruneStats so the compression is visible in the Halo drawer):
- synthetic events (Merope's own) are dropped;
- mouse_move noise is dropped (kinematics are summarised per action, not replayed);
- down/up pairs become click / double-click / drag; wheel bursts become one scroll;
- keystrokes become text runs; Backspace corrections are folded into the final text; modifier chords -> key;
- wandering clicks are removed: clicks on non-interactive surfaces with no typing after them, clicks that were
  immediately dismissed with Esc, and repeated clicks on the same element;
- dead time disappears (no fixed sleeps); a long pause before a window change becomes a `settle` marker.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .trace import Event

DOUBLE_CLICK_S = 0.45
DOUBLE_CLICK_PX = 6
DRAG_PX = 8
SCROLL_GAP_S = 0.6
SETTLE_GAP_S = 1.5
NON_INTERACTIVE = {"pane", "window", "group", "text", "document", "image", "statictext", "axgroup", "axstatictext",
                   "axwindow", "axscrollarea", "axsplitgroup", "axlayoutarea", "custom", ""}
INTERACTIVE = {"button", "edit", "menuitem", "menubaritem", "listitem", "treeitem", "hyperlink", "checkbox",
               "radiobutton", "combobox", "tabitem", "splitbutton", "axbutton", "axtextfield", "axtextarea",
               "axmenuitem", "axmenubaritem", "axlink", "axcheckbox", "axradiobutton", "axpopupbutton", "axrow",
               "axcell", "axtab", "axcombobox", "axsearchfield", "axsecuretextfield"}
MODIFIERS = {"ctrl", "control", "alt", "option", "shift", "meta", "cmd", "command", "win", "super"}
PRINTABLE_NAMES = {"space": " ", "Space": " "}


@dataclass
class Action:
    kind: str                                 # click | double_click | drag | scroll | text | key | settle
    t: float
    x: float = 0.0
    y: float = 0.0
    x2: float = 0.0
    y2: float = 0.0
    button: str = "left"
    text: str = ""
    combo: str = ""
    dy: float = 0.0
    dx: float = 0.0
    mods: list[str] = field(default_factory=list)
    element: dict | None = None
    window: dict = field(default_factory=dict)
    keyframe: str | None = None
    secret: bool = False
    path_px: float = 0.0                      # cursor travel before this action (kinematics summary)
    dwell_s: float = 0.0                      # hover time before the action

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v not in (None, "", [], {}, 0.0) or k in ("kind", "t")}


@dataclass
class PruneStats:
    raw_events: int = 0
    synthetic_dropped: int = 0
    moves_dropped: int = 0
    wandering_clicks: int = 0
    dismissed: int = 0
    duplicate_clicks: int = 0
    corrections_folded: int = 0
    scroll_merged: int = 0
    actions: int = 0

    @property
    def compression(self) -> float:
        return round(self.raw_events / max(1, self.actions), 2)


def _role(el: dict | None) -> str:
    return str((el or {}).get("role") or "").replace(" ", "").lower()


def _same_element(a: dict | None, b: dict | None) -> bool:
    if not a or not b:
        return False
    keys = ("role", "name", "automation_id")
    return all(a.get(k) == b.get(k) for k in keys) and any(a.get(k) for k in keys[1:])


def is_interactive(el: dict | None) -> bool:
    r = _role(el)
    if r in INTERACTIVE:
        return True
    if r in NON_INTERACTIVE:
        return False
    return bool((el or {}).get("name"))


def _key_char(e: Event) -> str | None:
    if e.kind == "text":
        return e.text
    k = e.key
    if k in PRINTABLE_NAMES:
        return PRINTABLE_NAMES[k]
    if len(k) == 1:
        return k
    return None


def to_actions(events: list[Event], stats: PruneStats) -> list[Action]:
    """Pass 1: raw events -> primitive actions (clicks, drags, text runs, keys, scrolls)."""
    acts: list[Action] = []
    down: Event | None = None
    held_mods: set[str] = set()
    travel = 0.0
    last_move: Event | None = None
    last_activity = 0.0
    for e in events:
        if e.synthetic:
            stats.synthetic_dropped += 1
            continue
        if e.kind == "mouse_move":
            stats.moves_dropped += 1
            if last_move is not None:
                travel += math.hypot(e.x - last_move.x, e.y - last_move.y)
            last_move = e
            continue
        if acts and e.t - last_activity > SETTLE_GAP_S and e.window.get("title") != acts[-1].window.get("title"):
            acts.append(Action(kind="settle", t=e.t, window=e.window))
        last_activity = e.t
        if e.kind == "mouse_down":
            down = e
            continue
        if e.kind == "mouse_up" and down is not None:
            dist = math.hypot(e.x - down.x, e.y - down.y)
            dwell = max(0.0, down.t - (last_move.t if last_move else down.t))
            if dist > DRAG_PX:
                acts.append(Action(kind="drag", t=down.t, x=down.x, y=down.y, x2=e.x, y2=e.y, button=down.button,
                                   mods=sorted(held_mods), element=down.element, window=down.window,
                                   keyframe=down.keyframe, path_px=travel, dwell_s=dwell))
            else:
                prev = acts[-1] if acts else None
                if (prev and prev.kind == "click" and down.t - prev.t < DOUBLE_CLICK_S
                        and math.hypot(down.x - prev.x, down.y - prev.y) <= DOUBLE_CLICK_PX):
                    prev.kind = "double_click"
                else:
                    acts.append(Action(kind="click", t=down.t, x=down.x, y=down.y, button=down.button,
                                       mods=sorted(held_mods), element=down.element, window=down.window,
                                       keyframe=down.keyframe, path_px=travel, dwell_s=dwell))
            travel = 0.0
            down = None
            continue
        if e.kind == "wheel":
            prev = acts[-1] if acts else None
            if prev and prev.kind == "scroll" and e.t - prev.t < SCROLL_GAP_S:
                prev.dy += e.dy
                prev.dx += e.dx
                prev.t = e.t
                stats.scroll_merged += 1
            else:
                acts.append(Action(kind="scroll", t=e.t, x=e.x, y=e.y, dx=e.dx, dy=e.dy, element=e.element,
                                   window=e.window))
            continue
        if e.kind == "key_up":
            held_mods.discard(e.key.lower())
            continue
        if e.kind in ("key_down", "text"):
            k = e.key.lower()
            if e.kind == "key_down" and k in MODIFIERS:
                held_mods.add(k)
                continue
            ch = _key_char(e)
            chord = held_mods - {"shift"}
            if ch is not None and not chord:
                prev = acts[-1] if acts else None
                if prev and prev.kind == "text" and _same_element(prev.element, e.element or prev.element):
                    prev.text += ch
                    prev.secret = prev.secret or e.secret
                else:
                    acts.append(Action(kind="text", t=e.t, text=ch, element=e.element, window=e.window,
                                       secret=e.secret))
                continue
            if k == "backspace" and acts and acts[-1].kind == "text" and not chord:
                acts[-1].text = acts[-1].text[:-1]
                stats.corrections_folded += 1
                if not acts[-1].text:
                    acts.pop()
                continue
            combo = "+".join(sorted(chord) + [e.key if len(e.key) > 1 else e.key.lower()])
            acts.append(Action(kind="key", t=e.t, combo=combo, element=e.element, window=e.window))
    return acts


def eliminate(acts: list[Action], stats: PruneStats) -> list[Action]:
    """Pass 2: drop wandering, dismissed and duplicate clicks."""
    out: list[Action] = []
    i = 0
    while i < len(acts):
        a = acts[i]
        nxt = acts[i + 1] if i + 1 < len(acts) else None
        if a.kind == "click":
            # click then Esc = opened something and dismissed it
            if nxt and nxt.kind == "key" and nxt.combo.lower() in ("escape", "esc"):
                stats.dismissed += 1
                i += 2
                continue
            # wandering: non-interactive target and the next thing is another click (no typing/keys in between)
            if a.element is not None and not is_interactive(a.element) and (nxt is None or nxt.kind in (
                    "click", "double_click", "settle")):
                stats.wandering_clicks += 1
                i += 1
                continue
            # duplicate: same element clicked again right away
            if out and out[-1].kind == "click" and _same_element(out[-1].element, a.element):
                stats.duplicate_clicks += 1
                i += 1
                continue
        if a.kind == "settle" and out and out[-1].kind == "settle":
            i += 1
            continue
        out.append(a)
        i += 1
    while out and out[-1].kind == "settle":
        out.pop()
    return out


def prune(events: list[Event]) -> tuple[list[Action], PruneStats]:
    stats = PruneStats(raw_events=len(events))
    acts = eliminate(to_actions(events, stats), stats)
    stats.actions = len(acts)
    return acts, stats
