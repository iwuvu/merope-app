"""Offer to learn after a take-over (Grok Bot's "learn from demonstration", asked once; rea-grokbot findings/3).

When a task ends in which the user did part of it by hand while Merope watched (the drive handed a step over with
"Your turn", or they took the mouse; a do_app recipe's "I'll show you"), takeover.task_ended() brings the demos
that task saved (data/demos/*.json) here. If the recording looks repeatable she asks ONE question, after the task,
once she is idle:
    "Want me to learn that so I can do it next time?"  [Yes, No]
Yes -> teach.queue + teach's background learn: learn_demo on that recording (it still asks before saving the
skill). No -> counted per kind of task (the goal's first words); after NO_LIMIT no's for the same kind she never
asks about it again. Never asked twice about one recording; never while another question is open.

Looks repeatable: at least MIN_STEPS actions, most of them on named controls or keys (something a skill can name),
not mostly secrets, the task wasn't stopped with Esc, and no taught skill already covers it.
State: data/learn_offers.json {"kinds": {kind: {"no": n, "yes": n, "asked": epoch}}, "demos": [file names]}.
Windows and macOS share all of it (the demos come from the same takeover.Lead on both).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

from .config import ROOT

QUESTION = "Want me to learn that so I can do it next time?"
YES, NO = "Yes", "No"
NO_LIMIT = 2
MIN_STEPS = 2
NAMED_SHARE = 0.5
IDLE_WAIT_S = 300.0
_YES = ("yes", "yeah", "yep", "sure", "ok", "okay", "please", "learn", "do it", "نعم", "ايوه")
_STOP = {"the", "a", "an", "to", "for", "and", "my", "on", "in", "of", "with", "please", "can", "you", "me", "it",
         "this", "that"}


def kind_of(goal: str, demo: dict | None = None) -> str:
    """The kind of task: the goal's first four content words (no digits, no filler words)."""
    words = [w for w in re.findall(r"[^\W\d_]+", str(goal or "").lower(), flags=re.UNICODE) if w not in _STOP]
    if not words and demo:
        words = re.findall(r"[^\W\d_]+", str(demo.get("goal") or "").lower(), flags=re.UNICODE)
    return "-".join(words[:4]) or "task"


def repeatable(demo: dict) -> tuple[bool, str]:
    from .teach import _actions, own_ui
    acts = [a for a in _actions(demo) if not own_ui(a.get("element"))]
    acts = [a for a in acts if a.get("kind") in ("click", "double_click", "text", "key", "drag", "scroll")]
    if len(acts) < MIN_STEPS:
        return False, "too short"
    secret = sum(1 for a in acts if a.get("secret") or (a.get("element") or {}).get("is_password"))
    if secret * 2 >= len(acts):
        return False, "mostly secrets"

    def named(a):
        el = a.get("element") or {}
        n = str(el.get("name") or "").strip()
        return a.get("kind") == "key" or (n and n != "(focused)") or str(el.get("automation_id") or "")
    if sum(1 for a in acts if named(a)) / len(acts) < NAMED_SHARE:
        return False, "no named controls"
    return True, ""


def _read(path: Path, default):
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


class LearnOffer:
    def __init__(self, app, data=None, *, ask=None, learn=None, wait_idle=None, clock=time.time, threaded=True):
        self.app = app
        self.data = Path(data) if data else ROOT / "data"
        self.path = self.data / "learn_offers.json"
        self.ask = ask
        self.learn = learn                # fn(demo_path) -> str: teach.queue + background learn
        self.wait_idle = wait_idle
        self.clock = clock
        self.threaded = threaded
        self.lock = threading.Lock()

    def _state(self) -> dict:
        d = _read(self.path, {})
        d.setdefault("kinds", {})
        d.setdefault("demos", [])
        return d

    def muted(self, kind: str) -> bool:
        return int(self._state()["kinds"].get(kind, {}).get("no", 0)) >= NO_LIMIT

    def on_task_end(self, goal: str, demos, ending: str = "", source: str = ""):
        """takeover.task_ended listener. Picks the recording, then asks (in the background, once idle)."""
        paths = [Path(str(p)) for p in demos or [] if p]
        paths = [p for p in paths if p.is_file()]
        if not paths:
            return None
        prog = getattr(self.app, "progress", None)
        if prog is not None and hasattr(prog, "demos_seen"):
            for p in paths:                   # progress' own "faster way?" question must not ask about it too
                prog.demos_seen.add(p.name)
        if str(ending) in ("UserTookOver", "Cancelled") and source == "drive":
            return None                      # they stopped her with Esc: not a finished task
        if self.threaded:
            t = threading.Thread(target=self._go, args=(goal, paths), daemon=True, name="merope-learn-offer")
            t.start()
            return t
        return self._go(goal, paths)

    def _go(self, goal, paths):
        try:
            if self.wait_idle is not None:
                self.wait_idle()
            else:
                t0 = time.time()
                while hasattr(self.app, "is_idle") and not self.app.is_idle() and time.time() - t0 < IDLE_WAIT_S:
                    time.sleep(1.0)
            return self.offer(goal, paths)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return None

    def _pick(self, paths):
        """The recording to learn from: the longest repeatable one."""
        best, n = None, -1
        for p in paths:
            demo = _read(p, {})
            ok, _ = repeatable(demo) if demo else (False, "")
            if ok:
                k = len(demo.get("actions") or demo.get("events") or [])
                if k > n:
                    best, n = (p, demo), k
        return best

    def offer(self, goal: str, paths) -> str | None:
        """Ask once. Returns "yes", "no" or None (not asked)."""
        from . import teach
        with self.lock:
            st = self._state()
            fresh = [p for p in paths if p.name not in st["demos"] and p.name not in teach._learned(self.data)]
            if not fresh:
                return None
            pick = self._pick(fresh)
            if pick is None:
                return None
            path, demo = pick
            kind = kind_of(goal, demo)
            if self.muted(kind):
                return None
            try:
                if teach.matching(goal or demo.get("goal") or "", self.data / "skills"):
                    return None             # a taught skill covers it already
            except Exception:  # noqa: BLE001
                pass
            asks = getattr(self.app, "asks", None)
            if asks is not None and hasattr(asks, "pending") and asks.pending():
                return None
            st["demos"] = (st["demos"] + [p.name for p in fresh])[-200:]
            e = st["kinds"].setdefault(kind, {"no": 0, "yes": 0})
            e["asked"] = self.clock()
            _write(self.path, st)
        ask = self.ask or (lambda q, o: _ask(self.app, q, o))
        try:
            ans = ask(QUESTION, [YES, NO])
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            ans = None
        if ans is None:
            return None
        a = " ".join(str(ans).lower().split())
        yes = any(a == y or a.startswith(y + " ") or a.startswith(y + ",") for y in _YES)
        with self.lock:
            st = self._state()
            e = st["kinds"].setdefault(kind, {"no": 0, "yes": 0})
            e["yes" if yes else "no"] = int(e.get("yes" if yes else "no", 0)) + 1
            _write(self.path, st)
        if not yes:
            if self.muted(kind):
                print(f"[learn-offer] '{kind}': no twice, won't ask again", flush=True)
            return "no"
        (self.learn or (lambda p: _learn(self.app, p, self.data)))(path)
        return "yes"


def _ask(app, q, o):
    from . import askuser
    return askuser.ask(app, q, o)


def _learn(app, demo_path, data=None):
    """learn_demo on that recording: the durable hand-off, then the background learn (asks before saving)."""
    from . import teach
    entry = teach.queue(demo_path, data if data and Path(data) != ROOT / "data" else None)
    teach._background(app, entry, data if data and Path(data) != ROOT / "data" else None)
    return f"Learning from {Path(str(demo_path)).name}"


def setup(app):
    from . import takeover as T
    lo = LearnOffer(app)
    app.learn_offer = lo
    T.task_listeners.append(lo.on_task_end)
