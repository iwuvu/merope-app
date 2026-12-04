# Copyright (c) 2026 OpenHands contributors. MIT License: merope/third_party/openhands/LICENSE.
# Adapted from OpenHands software-agent-sdk openhands/sdk/conversation/stuck_detector.py (StuckDetector: a scan window
# since the last user input, repeating action/observation, the A-B-A-B loop with pairwise equal observations, and
# mark_resumed() so a resumed run is not flagged again at once). Merope changes: drive steps instead of conversation
# events, an observation is a small screen fingerprint, a third rule "the screen did not change after N actions",
# lower thresholds (3 / 3 / 4) because every drive step costs a screenshot and a model call, and a plain-words reason.
"""Is the drive stuck? (merope/drive.py asks after every look, before the next model call.)

    same action on the same target >= 3 times in a row, landing   "I tried the same thing (...) 3 times"
      on the same screen each time (a wizard's Next on new pages
      is not stuck; OpenHands also wants equal observations)
    the screen did not change at all after the last 3 actions    "the screen hasn't changed after my last 3 tries"
      (strict: one changed thumbnail cell, a typed letter or a
      ticked box, counts as a change)
    an A/B/A/B loop with the screen going back and forth          "I keep going back and forth between X and Y"

Waits and zooms are never steps here (waiting for a slow page is not being stuck).
"""
from __future__ import annotations

import base64
import io

SAME_ACTION = 3
UNCHANGED = 3
ALTERNATING = 4          # actions: A B A B
SCAN = 20                # like OpenHands' MAX_EVENTS_TO_SCAN_FOR_STUCK_DETECTION
FP_W, FP_H = 128, 72     # ~10x10 screen pixels per cell at 1280 wide: a typed letter changes a cell
FP_TOL = 3.0             # mean grey-level difference (0-255): still "the same screen" (rules 1 and 3)
FP_STRICT = 12           # largest cell difference that is still "nothing changed" (rule 2; JPEG noise is ~1-3)
SKIP = {"wait", "zoom", "move", "done", "cannot"}


def fingerprint(b64: str | None):
    """A JPEG/PNG (base64) -> a tiny greyscale thumbnail (bytes), or None."""
    if not b64:
        return None
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("L").resize((FP_W, FP_H))
        return img.tobytes()
    except Exception:  # noqa: BLE001
        return None


def same_screen(a, b, tol: float = FP_TOL) -> bool:
    if a is None or b is None or len(a) != len(b):
        return False
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a) <= tol


def unchanged(a, b, strict: int = FP_STRICT) -> bool:
    """Nothing at all changed (a blinking caret or a clock counts as a change: that errs towards not stuck)."""
    if a is None or b is None or len(a) != len(b):
        return False
    return max(abs(x - y) for x, y in zip(a, b)) <= strict


SAME_SPOT = 15.0         # pixel/grid actions this close count as the same target


def signature(a: dict) -> tuple:
    """(what, on what) for one parsed drive action, ignoring the model's wording (summary, expect).
    A pixel target is an (x, y) tuple; same_target() compares those within SAME_SPOT."""
    act = str(a.get("action", ""))
    if "id" in a:
        target = f"#{a.get('id')}"
    elif "x" in a and "y" in a:
        target = (float(a.get("x") or 0), float(a.get("y") or 0))
    else:
        target = str(a.get("app") or a.get("url") or a.get("path") or a.get("keys") or "")
    extra = str(a.get("text") or a.get("keys") or a.get("dy") or "")
    return f"{act}|{extra}", target


def same_target(a, b) -> bool:
    if isinstance(a, tuple) and isinstance(b, tuple):
        return abs(a[0] - b[0]) <= SAME_SPOT and abs(a[1] - b[1]) <= SAME_SPOT
    return a == b


def same_step(s1: dict, s2: dict) -> bool:
    return s1["sig"] == s2["sig"] and same_target(s1["target"], s2["target"])


class StuckDetector:
    def __init__(self, same_action: int = SAME_ACTION, unchanged: int = UNCHANGED, alternating: int = ALTERNATING):
        self.same_action, self.unchanged, self.alternating = same_action, unchanged, alternating
        self.steps: list[dict] = []     # {"sig", "target", "label", "before", "after"}
        self._start = 0                 # mark_resumed(): only steps after this count

    # -- feeding
    def acted(self, a: dict, before_fp, label: str = ""):
        """An action was performed on the screen whose fingerprint is before_fp."""
        if str(a.get("action", "")) in SKIP:
            return
        sig, target = signature(a)
        self.steps.append({"sig": sig, "target": target, "label": label or sig.split("|")[0],
                           "before": before_fp, "after": None})
        if len(self.steps) > SCAN * 2:
            drop = len(self.steps) - SCAN
            self.steps = self.steps[drop:]
            self._start = max(0, self._start - drop)

    def observed(self, fp):
        """The next look's screen: the result of the last action (once)."""
        if self.steps and self.steps[-1]["after"] is None:
            self.steps[-1]["after"] = fp

    def mark_resumed(self):
        """The user helped, took over or picked another route: start a fresh window."""
        self._start = len(self.steps)

    # -- checking
    def _window(self) -> list[dict]:
        return [s for s in self.steps[self._start:][-SCAN:] if s["after"] is not None]

    def why(self) -> str | None:
        """A plain reason when stuck, else None."""
        w = self._window()
        n = self.same_action
        if len(w) >= n and all(same_step(w[-1], s) and same_screen(w[-1]["after"], s["after"]) for s in w[-n:]):
            return f"I tried the same thing ({w[-1]['label'][:60]}) {n} times and it isn't getting me anywhere"
        n = self.unchanged
        if len(w) >= n and all(unchanged(s["before"], s["after"]) for s in w[-n:]):
            return f"the screen hasn't changed after my last {n} tries"
        n = self.alternating
        if len(w) >= n:
            last = w[-n:]
            loop = all(same_step(last[i], last[i + 2]) for i in range(n - 2)) and not same_step(last[0], last[1])
            back = all(same_screen(last[i]["after"], last[i + 2]["after"]) for i in range(n - 2))
            if loop and back:
                return (f"I keep going back and forth between {last[-2]['label'][:40]} and "
                        f"{last[-1]['label'][:40]}")
        return None

    def is_stuck(self) -> bool:
        return self.why() is not None
