"""How long drawings stay: beats, walkthrough steps and the crowding cap (merope/protocol.py has the prompt rules).

Every SAY line is a beat; main.py tags each of its marks with "beat" (turn.line) and draws them through
Retention.draw instead of fx.draw. The rules, enforced here:
  - {"type":"clear","keep":"badges"} (a WALKTHROUGH step starting): every earlier mark goes except the small numbered
    badges (num) and marks with "keep":true. {"type":"clear"} alone clears everything.
  - at most MAX_BEATS beats live: when a 4th beat draws, the oldest beat's marks fade (fx op fade_beat).
  - crowding: when live marks cover more than MAX_COVER of the monitor, the oldest beats fade until they don't
    (never the beat being drawn).
Marks with "keep":true, num badges, and pinned board pieces (cards, figures, charts, notes, papers, buttons and anything
drawn "in" a card) are never faded by the caps: they are the picture being built, and fx keeps them pinned.
"""
import threading

MAX_BEATS = 3
MAX_COVER = 0.35
BADGES = frozenset({"num"})
PINNED = frozenset({"card", "spotlight", "legend", "graph", "plot", "timeline", "flow", "steps", "figure", "chart",
                    "note", "button", "sketch", "svg", "paper"})


def _area(m: dict) -> float:
    """Share of the 0-1000 grid a mark covers (rough: its box, a ring's radius, a stroke's thin band)."""
    try:
        if isinstance(m.get("w"), (int, float)) and isinstance(m.get("h"), (int, float)):
            return max(0.0, float(m["w"])) * max(0.0, float(m["h"])) / 1e6
        if isinstance(m.get("r"), (int, float)):
            d = 2 * float(m["r"])
            return d * d / 1e6
        if all(isinstance(m.get(k), (int, float)) for k in ("x1", "y1", "x2", "y2")):
            dx, dy = abs(m["x2"] - m["x1"]), abs(m["y2"] - m["y1"])
            return (max(dx, dy) * 20) / 1e6
        fr = m.get("for")
        if isinstance(fr, (list, tuple)) and len(fr) == 4:
            return max(0.0, float(fr[2])) * max(0.0, float(fr[3])) / 1e6
    except (TypeError, ValueError):
        return 0.0
    return 0.0


def exempt(m: dict) -> bool:
    """Never faded by the caps (and kept by a walkthrough clear when a badge or keep:true)."""
    t = str(m.get("type") or "")
    return bool(m.get("keep") is True or t in BADGES or t in PINNED or m.get("in"))


class Retention:
    def __init__(self, fx, max_beats: int = MAX_BEATS, max_cover: float = MAX_COVER):
        self.fx = fx
        self.max_beats = max_beats
        self.max_cover = max_cover
        self.lock = threading.Lock()
        self.beats: list[str] = []          # live beat ids, oldest first
        self.marks: dict[str, list] = {}    # beat id -> its capped marks
        self.turn_marks: list[dict] = []    # every mark drawn since the last reset (merope/progress.py reads them)
        self.walkthrough = False            # a walkthrough step (clear keep badges / num badges) is on screen

    def reset(self):
        """The screen was cleared (new turn, Esc, progress finishing a walkthrough)."""
        with self.lock:
            self.beats, self.marks, self.turn_marks, self.walkthrough = [], {}, [], False

    def draw(self, m: dict):
        t = m.get("type")
        if t == "clear":
            self._clear(m)
            return
        beat = str(m.get("beat") or "")
        fade: list[str] = []
        with self.lock:
            self.turn_marks.append(m)
            if t in BADGES:
                self.walkthrough = True
            if beat and not exempt(m):
                if beat not in self.marks:
                    self.marks[beat] = []
                    self.beats.append(beat)
                self.marks[beat].append(m)
                fade = self._over(beat)
        self.fx.draw(m)
        for b in fade:
            self._fade(b)

    def _over(self, current: str) -> list[str]:
        """Beats to fade now (oldest first): past the beat cap, then while the live marks crowd the screen."""
        out = []
        live = list(self.beats)
        while len(live) > self.max_beats:
            out.append(live.pop(0))
        while len(live) > 1 and self.cover(live) > self.max_cover and live[0] != current:
            out.append(live.pop(0))
        for b in out:
            self.beats.remove(b)
            self.marks.pop(b, None)
        return out

    def cover(self, beats=None) -> float:
        return min(1.0, sum(_area(m) for b in (beats if beats is not None else self.beats)
                            for m in self.marks.get(b, ())))

    def _fade(self, beat: str):
        print(f"[retention] fade beat {beat}", flush=True)
        send = getattr(self.fx, "send", None)
        if send is not None:
            send(op="fade_beat", beat=beat)

    def _clear(self, m: dict):
        if m.get("keep") == "badges":
            with self.lock:
                self.beats, self.marks = [], {}
                self.walkthrough = True
            send = getattr(self.fx, "send", None)
            if send is not None:
                send(op="clear_keep")
            print("[retention] walkthrough step: cleared all but the badges", flush=True)
            return
        with self.lock:
            self.beats, self.marks, self.walkthrough = [], {}, False
        self.fx.clear()
