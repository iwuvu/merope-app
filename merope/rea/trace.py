"""Load a Motor recording (events.jsonl) into normalised Event objects."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

KINDS = {"mouse_move", "mouse_down", "mouse_up", "wheel", "key_down", "key_up", "text"}


@dataclass
class Event:
    t: float                                # seconds since recording start
    kind: str
    x: float = 0.0
    y: float = 0.0
    button: str = "left"
    key: str = ""                           # key name ("a", "Enter", "Backspace", "ctrl", ...)
    text: str = ""                          # for kind == "text" (IME / unicode input)
    mods: list[str] = field(default_factory=list)
    dx: float = 0.0
    dy: float = 0.0
    synthetic: bool = False
    window: dict = field(default_factory=dict)
    element: dict | None = None             # AX element under the pointer / focused element
    keyframe: str | None = None
    secret: bool = False                    # typed into a password field (already masked by Motor)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Event:
        t = float(d.get("t", 0.0))
        if t > 1e6:                          # absolute ms timestamps -> seconds (normalised later)
            t = t / 1000.0
        return cls(t=t, kind=str(d.get("kind", "")), x=float(d.get("x") or 0), y=float(d.get("y") or 0),
                   button=str(d.get("button") or "left"), key=str(d.get("key") or ""), text=str(d.get("text") or ""),
                   mods=list(d.get("mods") or []), dx=float(d.get("dx") or 0), dy=float(d.get("dy") or 0),
                   synthetic=bool(d.get("synthetic", False)), window=dict(d.get("window") or {}),
                   element=d.get("element"), keyframe=d.get("keyframe"), secret=bool(d.get("secret", False)))


def load(path: str | Path) -> list[Event]:
    p = Path(path)
    if p.is_dir():
        p = p / "events.jsonl"
    evs = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("kind") in KINDS:
            evs.append(Event.from_dict(d))
    return normalise(evs)


def normalise(evs: list[Event]) -> list[Event]:
    evs = sorted(evs, key=lambda e: e.t)
    if evs:
        t0 = evs[0].t
        for e in evs:
            e.t -= t0
    return evs
