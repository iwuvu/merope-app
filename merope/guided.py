"""Walkthroughs that wait for the real click (findings/13 §4, HeyClicky's guided target loop).

A walkthrough step is one SAY plus a point mark with "wait": true on the real control (merope/protocol.py GUIDED
TOUR). Drawing it ARMS the walkthrough (App.add_mark_hook). The overlay's click ring hit test (fx.py: a left click on
or near the ring) emits {"event": "target_clicked", "wait": true, "label", "step"}; then Merope waits for the screen
to settle, waits for her own turn to finish, and asks the model for the next step as a new turn
("(guided step N of the walkthrough toward: <goal>; the user just clicked <label>) ..."). A turn takes a fresh
screenshot, so the next step is read off the screen as it is now. No separate Next button is needed; the prompt
still puts one as a fallback (typing steps, a click the ring missed).

It stops:
  - quietly when another app comes to the front (two looks in a row), on push-to-talk, or when the user asks
    something else;
  - when a turn ends with no waiting ring (the walkthrough is done) or after max_steps steps;
  - politely on time: after nudge_s she says once to take their time; after expire_s she lets it go.
Config "guided": {"nudge_s": 120, "expire_s": 600, "max_steps": 12, "follow_wait_s": 20}.

Box hand-off (BoxHandoff, merope/boxes): a sister working on a Linux box hits a sign-in, a code or a captcha and
asks for the user's hands. Merope says it once, the box view opens on that screen with the card "Sign in here, then
say done", and "done" (said, typed, or the card's Done button) gives the box back to the sister.
"""
from __future__ import annotations

import re
import threading
import time
import traceback

PREFIX = "(guided step"
NEXTISH = re.compile(r"^\s*(next|next step|next step of the tour|continue|go on|done|ok(ay)?|i did it|then\??)\b",
                     re.I)
DEFAULTS = {"nudge_s": 120.0, "expire_s": 600.0, "max_steps": 12, "follow_wait_s": 20.0, "poll_s": 1.0}
NUDGE = "Take your time. Click the ringed spot when you're ready, and I'll show you the next step."
EXPIRED = "I'll leave the walkthrough here. Say next when you want to carry on."
LAST = "That's as many steps as I guide in one go. Ask me to carry on if there's more."
HANDOFF_CARD = "Sign in here, then say done"
HANDOFF_SAY = "{who} needs you on the {box} screen: {reason}. Do it there, then say done."
DONEISH = re.compile(r"^\s*(ok(ay)?[,.]?\s+)?(i'?m\s+|i\s+am\s+|it'?s\s+|all\s+)?(done|finished|signed in|logged in)\b",
                     re.I)


class BoxHandoff:
    """Open hand-offs by box name. begin() says it and keeps the card; "done" (or the card's button) ends it."""

    def __init__(self, app, say=None):
        self.app = app
        self.say = say or (lambda text: _say_to(app, text))
        self.open: dict[str, dict] = {}
        self._lock = threading.RLock()

    def begin(self, box: str, reason: str, who: str = "Your helper", end=None) -> dict:
        card = {"box": box, "title": HANDOFF_CARD, "reason": (reason or "Please take over").strip()[:300],
                "who": who or "Your helper", "since": time.time()}
        with self._lock:
            self.open[box] = dict(card, end=end)
        self.say(HANDOFF_SAY.format(who=card["who"], box=box, reason=card["reason"].rstrip(".")))
        return card

    def close(self, box: str):
        with self._lock:
            self.open.pop(box, None)

    def cards(self) -> list[dict]:
        with self._lock:
            return [{k: v for k, v in c.items() if k != "end"} for c in self.open.values()]

    def on_user_text(self, text: str) -> bool:
        """"done" while a box waits: give it back (the most recent one). True when it was used."""
        with self._lock:
            if not self.open or not DONEISH.match(str(text or "")):
                return False
            box, card = sorted(self.open.items(), key=lambda kv: kv[1]["since"])[-1]
        end = card.get("end")
        ok = False
        try:
            ok = bool(end()) if end else False
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.close(box)
        return ok or end is None


def _say_to(app, text):
    try:
        if hasattr(app, "speak"):
            app.speak(text)
        elif hasattr(app, "log"):
            app.log("merope", text)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


class Guided:
    def __init__(self, app, clock=time.monotonic, front=None, settle=None, spawn=None, sleep=time.sleep):
        self.app = app
        self.clock, self.sleep = clock, sleep
        self.front = front or _front_app          # () -> (app id, is_own) of the foreground window
        self.settle = settle or _settle
        self.spawn = spawn or (lambda fn, *a: threading.Thread(target=fn, args=a, daemon=True,
                                                                  name="merope-guided").start())
        cfg = dict(DEFAULTS)
        cfg.update(((getattr(app, "cfg", None) or {}).get("guided") or {}))
        self.cfg = cfg
        self.goal = ""
        self.step = 0              # clicks so far in this walkthrough
        self.label = ""
        self.armed_at = None
        self.nudged = False
        self.front_app = ""
        self.moved = 0             # looks in a row with another app in front
        self.last_user = ""
        self.following = False     # a follow-up turn is on its way
        self._lock = threading.RLock()

    @property
    def armed(self) -> bool:
        return self.armed_at is not None

    # ------------------------------------------------------------------ inputs
    def on_user_text(self, text: str):
        """The words of a turn (chat "user" event). A new request ends the walkthrough; "next" keeps it."""
        t = str(text or "").strip()
        if not t or t.startswith(PREFIX):
            return
        hb = getattr(self.app, "box_handoff", None)
        if isinstance(hb, BoxHandoff) and hb.on_user_text(t):
            return
        with self._lock:
            if NEXTISH.match(t) and (self.goal or self.armed):
                self.disarm()
                return
            self.reset()
            self.last_user = t

    def on_mark(self, m: dict):
        if not isinstance(m, dict) or m.get("type") not in ("point", "target") or not m.get("wait"):
            return
        with self._lock:
            if not self.goal:
                self.goal = self.last_user or "the walkthrough the user asked for"
            self.label = str(m.get("label") or m.get("find") or "the ringed control")[:60]
            self.armed_at = self.clock()
            self.nudged = False
            self.moved = 0
            self.following = False
            try:
                fa, own = self.front()
                self.front_app = "" if own else fa
            except Exception:  # noqa: BLE001
                self.front_app = ""
        print(f"[guided] armed step {self.step + 1}: {self.label}", flush=True)

    def on_fx(self, ev: dict):
        if (ev or {}).get("event") != "target_clicked":
            return
        with self._lock:
            if not self.armed:          # not a waiting walkthrough (or it was let go): nothing to follow
                return
            if self.clock() - self.armed_at > float(self.cfg["expire_s"]):
                self.disarm()
                return
            label = str(ev.get("label") or self.label or "the ringed control")[:60]
            self.disarm()
            self.step += 1
            n = self.step
            if n >= int(self.cfg["max_steps"]):
                self.reset()
                self._say(LAST)
                return
            self.following = True
        print(f"[guided] clicked {label!r}: step {n + 1} next", flush=True)
        self.spawn(self._follow, n, label)

    def on_ptt(self, down=False, **_):
        if down and self.armed:
            with self._lock:
                self.disarm()       # the user talks: the next turn decides (a waiting ring arms it again)

    def on_turn(self, text, reply_text, shot):
        """A turn ended. No waiting ring and no follow-up on its way: the walkthrough is over."""
        with self._lock:
            if not self.armed and not self.following:
                self.reset()

    # ------------------------------------------------------------------ the next step
    def follow_prompt(self, n: int, label: str) -> str:
        return (f"{PREFIX} {n + 1} of the walkthrough toward: {self.goal}; the user just clicked \"{label}\".) "
                "Look at the screen as it is now. If that worked, give the next single step the same way (SAY it, one "
                "waiting point on the control); if the screen shows it didn't, say how to fix it; when the goal is "
                "reached, say it's done (no waiting point).")

    def _follow(self, n: int, label: str):
        try:
            self.settle()
            end = self.clock() + float(self.cfg["follow_wait_s"])
            idle = getattr(self.app, "is_idle", None)
            while idle is not None and not idle() and self.clock() < end:
                self.sleep(0.1)
            with self._lock:
                if not self.following:
                    return          # something else took over meanwhile (push-to-talk, a new request)
                self.following = False
            self.app.ask(self.follow_prompt(n, label), typed=False)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            with self._lock:
                self.following = False

    # ------------------------------------------------------------------ time and app switch
    def tick(self):
        """Called about once a second (the watcher thread; tests call it)."""
        with self._lock:
            if not self.armed:
                return
            waited = self.clock() - self.armed_at
            if waited > float(self.cfg["expire_s"]):
                self.reset()
                say = EXPIRED
            elif waited > float(self.cfg["nudge_s"]) and not self.nudged:
                self.nudged = True
                say = NUDGE
            else:
                say = ""
                try:
                    fa, own = self.front()
                except Exception:  # noqa: BLE001
                    fa, own = "", True
                if not own and fa:
                    if not self.front_app:
                        self.front_app = fa
                    elif fa != self.front_app:
                        self.moved += 1
                        if self.moved >= 2:
                            print(f"[guided] {fa} came to the front: walkthrough ends", flush=True)
                            self.reset()
                    else:
                        self.moved = 0
        if say:
            self._say(say)

    def disarm(self):
        self.armed_at = None
        self.moved = 0

    def reset(self):
        self.disarm()
        self.goal, self.step, self.label, self.following = "", 0, "", False

    def _say(self, text):
        try:
            if hasattr(self.app, "speak"):
                self.app.speak(text)
            elif hasattr(self.app, "log"):
                self.app.log("merope", text)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def watch(self):
        def loop():
            while True:
                time.sleep(float(self.cfg["poll_s"]))
                try:
                    self.tick()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        threading.Thread(target=loop, daemon=True, name="merope-guided-watch").start()
        return self


def _front_app():
    """(process / bundle name, is it Merope's own window) of the foreground window."""
    from . import plat
    p = plat.get()
    w = p.foreground()
    if not w:
        return "", True
    return str(getattr(w, "app", "") or "").lower(), bool(p.is_own_window(w))


def _settle():
    try:
        from . import plat
        plat.get().wait_screen_settle(timeout=1.5)
    except Exception:  # noqa: BLE001
        time.sleep(0.4)


def setup(app):
    g = Guided(app)
    app.guided = g
    app.box_handoff = BoxHandoff(app)
    if hasattr(app, "add_mark_hook"):
        app.add_mark_hook(g.on_mark)
    app.on_fx_event(g.on_fx)
    app.add_turn_hook(g.on_turn)
    if hasattr(app, "on"):
        app.on("chat", lambda kind="", text="", **_: g.on_user_text(text) if kind == "user" else None)
        app.on("ptt", g.on_ptt)
    g.watch()
