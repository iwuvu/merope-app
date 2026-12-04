"""Face bus: one state for every surface (CLAUDE.md §7), published to the web shell over the Orchestrator.

Merope's signals already exist; this module only listens and folds them into one `face.state`:

    recorder blocks (app._rec_listeners)     -> listening + mic level (RMS, ~30 Hz)
    app "state" events (set_state)           -> listening / thinking / speaking / error
    tts Speaker (playing, mixer, line_words) -> speaking + amp + the word being said
    the halo (takeover.halo, drive steps)    -> working
    jobs (JobManager listeners)              -> working + jobs[] (sister, title, status)
    consent / question cards (ConsentQueue)  -> waiting_for_you (+ approval.request / approval.closed)
    chat "end" / "error" events, jobs ending -> done / error for a moment
    quiet hours (proactive.quiet_hours)      -> sleeping
    her mood (merope/mood.py, app.mood)      -> mood (optional: calm/focused/pleased/apologetic/tired)
    the pointer (plat cursor_pos)            -> cursor, only while a shell view window is visible

It also mirrors chat lines as `chat.message` (streaming: same id, growing text) and routes the shell's
`approval.answer` and `ask.send` back into the same paths the QML cards and the Ask bar use.

Cost: with no shell connected nothing is computed or sent (the ticker thread sleeps on an Event and every
`note_*` returns after a flag check). Connected, a tick runs at most 30 times a second and broadcasts only when
the face changed. Contract: protocol/merope-rpc.schema.json (e.face.state ...) and docs/adr/0004.
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from typing import Any, Callable

MOODS = ("calm", "focused", "pleased", "apologetic", "tired")      # merope/mood.py (schema: e.face.state.mood)
STATES = ("idle", "listening", "thinking", "speaking", "working", "waiting_for_you", "done", "error", "sleeping")
HZ = 30
TICK_S = 1.0 / HZ
DONE_HOLD_S = 1.6           # "done" shows this long after a turn or job finishes
ERROR_HOLD_S = 3.0
JOB_KEEP_S = 60.0           # finished jobs stay in jobs[] this long
QUIET_CHECK_S = 30.0
MONITORS_TTL_S = 5.0
MIC_GAIN = 4.0              # speech RMS ~0.02-0.25 -> 0..1
AMP_GAIN = 3.0
JOB_STATUS = {"Queued": "queued", "Working": "working", "NeedsYou": "needs_you", "Done": "done", "Check": "needs_you",
              "Failed": "failed", "Stopped": "stopped"}
APP_STATE = {"listening": "listening", "transcribing": "thinking", "thinking": "thinking", "speaking": "speaking",
             "error": "error", "working": "working", "idle": "idle"}
VERDICTS = {"allow_once": "allow", "always": "always", "deny": "deny"}


def rms(block) -> float:
    """RMS of an audio block (float -1..1 or int16), 0 on anything odd."""
    try:
        import numpy as np
        a = np.asarray(block)
        if a.size == 0:
            return 0.0
        f = a.astype(np.float32)
        if a.dtype.kind in "iu":
            f /= 32768.0
        return float(np.sqrt(np.mean(f * f)))
    except Exception:  # noqa: BLE001
        return 0.0


def level(x: float, gain: float) -> float:
    return round(max(0.0, min(1.0, x * gain)), 2)


class FaceBus:
    def __init__(self, broadcast: Callable[[str, dict], None] | None = None,
                 has_clients: Callable[[], bool] | None = None, clock: Callable[[], float] = time.monotonic,
                 cursor_fn: Callable[[], tuple | None] | None = None, quiet_fn: Callable[[], bool] | None = None,
                 speaker: Any = None, mood_fn: Callable[[], str] | None = None):
        self.broadcast = broadcast or (lambda m, p: None)
        self.has_clients = has_clients or (lambda: False)
        self.clock = clock
        self.cursor_fn = cursor_fn
        self.quiet_fn = quiet_fn
        self.speaker = speaker
        self.mood_fn = mood_fn
        self.app: Any = None
        self.lock = threading.RLock()
        self.app_state = "idle"
        self.halo_on = False
        self.mic = 0.0
        self.jobs: dict[str, dict] = {}         # id -> {id, sister, title, status, t}
        self.cards: dict[str, dict] = {}        # open consent/question cards by id
        self.asking = False
        self.speaking_sister = ""
        self.done_until = 0.0
        self.error_until = 0.0
        self.views_visible = False
        self._quiet = (False, -1e9)
        self._last: dict | None = None
        self._last_sent = -1e9
        self._turns: dict[Any, dict] = {}       # turn id -> chat.message being streamed
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._answer: Callable[[str, str], bool] | None = None
        self._ask: Callable[[str], None] | None = None
        self.extra_handlers: dict[str, Callable[[dict], Any]] = {}   # other plugins' shell requests (merope/boxes)
        self.orch: Any = None

    # ------------------------------------------------------------------ wiring
    @property
    def active(self) -> bool:
        try:
            return bool(self.has_clients())
        except Exception:  # noqa: BLE001
            return False

    def attach(self, app) -> FaceBus:
        """Subscribe to a running Merope app (main.App). Every hook is optional: a missing piece is skipped."""
        self.app = app
        self.speaker = self.speaker or getattr(app, "speaker", None)
        try:
            app.on("state", lambda state="", detail="", **_: self.note_state(state))
            app.on("chat", lambda **kw: self.note_chat(**kw))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        listeners = getattr(app, "_rec_listeners", None)
        if isinstance(listeners, list):
            listeners.append(self.note_mic)
        try:
            from . import takeover
            takeover.halo_listeners.append(self.note_halo)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        cq = getattr(app, "consents", None)
        if cq is not None and hasattr(cq, "changed"):
            try:
                cq.changed.connect(lambda: self.note_cards(list(getattr(cq, "_queue", []))))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self._answer = lambda rid, verdict: _answer_card(cq, rid, verdict)
        self._ask = lambda text: _ask(app, text)
        self._app = lambda: app
        if self.quiet_fn is None:
            self.quiet_fn = lambda: _quiet_hours(app)
        if self.cursor_fn is None:
            self.cursor_fn = _Cursor().normalized
        if self.mood_fn is None:
            self.mood_fn = lambda: _mood(app)
        self.hook_jobs()
        return self

    def hook_jobs(self):
        """The jobs plugin may load after us: hook its listeners when it exists (called again on connect)."""
        jm = getattr(self.app, "jobs", None)
        if jm is None or getattr(jm, "_face_hooked", False):
            return
        try:
            jm.listeners.append(lambda: self.note_jobs(jm.store.list()))
            jm._face_hooked = True
            self.note_jobs(jm.store.list())
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def start(self):
        """The ticker thread (sleeps while no shell is connected)."""
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="face-bus")
            self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def client_connected(self):
        """A shell said hello: send the whole face and every open card now, then keep ticking."""
        self.hook_jobs()
        self._last = None
        for card in list(self.cards.values()):
            self._send_card(card)
        self.tick(force=True)
        self._wake.set()

    def _run(self):
        while not self._stop.is_set():
            if not self.active:
                self._wake.clear()
                self._wake.wait(1.0)
                continue
            t0 = self.clock()
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self._stop.wait(max(0.0, TICK_S - (self.clock() - t0)))

    # ------------------------------------------------------------------ inputs (any thread)
    def note_state(self, state: str):
        s = APP_STATE.get(str(state or ""), None)
        if s is None:
            return
        with self.lock:
            self.app_state = s
            if s == "error":
                self.error_until = self.clock() + ERROR_HOLD_S
            if s != "listening":
                self.mic = 0.0

    def note_mic(self, block):
        if not self.active:
            return
        self.mic = level(rms(block), MIC_GAIN)

    def note_halo(self, on: bool, label: str = ""):
        self.halo_on = bool(on)

    def note_jobs(self, jobs: list[dict]):
        now = self.clock()
        with self.lock:
            seen = set()
            for j in jobs or ():
                jid = str(j.get("id") or "")
                if not jid:
                    continue
                seen.add(jid)
                status = JOB_STATUS.get(str(j.get("state") or ""), "")
                if not status:
                    continue
                old = self.jobs.get(jid)
                if old and old["status"] in ("queued", "working", "needs_you") and status in ("done", "failed"):
                    if status == "done":
                        self.done_until = now + DONE_HOLD_S
                    else:
                        self.error_until = now + ERROR_HOLD_S
                if old is None and status in ("done", "failed", "stopped"):
                    continue          # finished before we saw it: not news
                self.jobs[jid] = {"id": jid, "sister": str(j.get("agent") or "sister"),
                                  "title": str(j.get("title") or "")[:120], "status": status,
                                  "t": now if (old is None or old["status"] != status) else old["t"]}
                if j.get("where") in ("pc", "linux"):      # which computer she works on (merope/boxes)
                    self.jobs[jid]["where"] = j["where"]
                    if j["where"] == "linux" and j.get("box"):
                        self.jobs[jid]["box"] = str(j["box"])[:40]
            for jid in list(self.jobs):
                if jid not in seen:
                    del self.jobs[jid]

    def note_cards(self, queue: list[dict]):
        """ConsentQueue changed (GUI thread): new approval cards -> approval.request, gone ones -> approval.closed."""
        cur = {str(x.get("id")): x for x in queue or () if x.get("id")}
        with self.lock:
            new = [x for i, x in cur.items() if i not in self.cards]
            gone = [i for i in self.cards if i not in cur]
            self.cards = cur
            self.asking = any(x.get("kind") == "ask" for x in cur.values())
        if not self.active:
            return
        for x in new:
            self._send_card(x)
        for i in gone:
            self.broadcast("approval.closed", {"id": i})

    def _send_card(self, x: dict):
        if x.get("kind") == "ask":      # a question card: waiting_for_you, answered by voice/typing (ask.send)
            return
        self.broadcast("approval.request", {"id": str(x["id"]), "title": str(x.get("title") or "")[:300],
                                            "exact": str(x.get("detail") or "")[:4000],
                                            "can_always": bool(x.get("canAlways"))})

    def note_chat(self, kind: str = "", **kw):
        """A chat event (merope/ui/chat.py) -> chat.message; "end"/"error" also flash done/error."""
        now = self.clock()
        turn = kw.get("turn")
        who = str(kw.get("who") or "")
        sister = who if who and who != "merope" else ""
        if kind == "end":
            if not kw.get("cancelled"):
                self.done_until = now + DONE_HOLD_S
        elif kind == "error":
            self.error_until = now + ERROR_HOLD_S
        elif kind == "say":
            self.speaking_sister = sister
        if not self.active:
            if kind == "end":
                self._turns.pop(turn, None)
            return
        text = str(kw.get("text") or "")
        msg = None
        if kind == "user" and text.strip():
            msg = {"id": f"u-{turn}" if turn is not None else _mid(), "role": "user", "text": text, "done": True}
        elif kind in ("say", "error") and turn is not None and text.strip():
            m = self._turns.get(turn)
            if m is None:
                m = self._turns[turn] = {"id": f"t-{turn}", "role": "sister" if sister else "assistant",
                                         "text": "", "done": False, **({"sister": sister} if sister else {})}
            m["text"] = (m["text"] + (" " if m["text"] else "") + text).strip()
            m["done"] = kind == "error"
            msg = dict(m)
            if kind == "error":
                self._turns.pop(turn, None)
        elif kind in ("say", "error", "aside") and text.strip():
            msg = {"id": _mid(), "role": "sister" if sister or kind == "aside" else "assistant", "text": text,
                   "done": True}
            if sister or kind == "aside":
                msg["sister"] = sister or who or "sister"
        elif kind == "end" and turn is not None:
            m = self._turns.pop(turn, None)
            if m is not None:
                m["done"] = True
                msg = m
        if msg is not None:
            self.broadcast("chat.message", msg)

    # ------------------------------------------------------------------ the face
    def _speaker_now(self) -> tuple[bool, float, str]:
        sp = self.speaker
        if sp is None or not getattr(sp, "playing", False):
            return False, 0.0, ""
        amp = 0.0
        mx = getattr(sp, "mixer", None)
        if mx is not None:
            try:
                with mx.lock:
                    vals = [rms(s[p:p + 800]) for s, p in mx.clips if 0 <= p < len(s)]
                amp = max(vals) if vals else 0.0
            except Exception:  # noqa: BLE001
                amp = 0.0
        word = ""
        try:
            words = getattr(sp, "line_words", None) or []
            recent = getattr(sp, "recent", None) or []
            if words and recent:
                t = time.time() - recent[-1][0]
                for start, w in words:
                    if start <= t:
                        word = str(w)
                    else:
                        break
        except Exception:  # noqa: BLE001
            word = ""
        return True, level(amp, AMP_GAIN), word

    def _sleeping(self) -> bool:
        ok, t = self._quiet
        now = self.clock()
        if now - t >= QUIET_CHECK_S and self.quiet_fn is not None:
            try:
                ok = bool(self.quiet_fn())
            except Exception:  # noqa: BLE001
                ok = False
            self._quiet = (ok, now)
        return ok

    def _mood(self) -> str:
        if self.mood_fn is None:
            return ""
        try:
            m = str(self.mood_fn() or "")
        except Exception:  # noqa: BLE001
            return ""
        return m if m in MOODS else ""

    def snapshot(self) -> dict:
        now = self.clock()
        speaking, amp, word = self._speaker_now()
        with self.lock:
            for jid in [j for j, v in self.jobs.items()
                        if v["status"] in ("done", "failed", "stopped") and now - v["t"] > JOB_KEEP_S]:
                del self.jobs[jid]
            jobs = [{k: v[k] for k in ("id", "sister", "title", "status", "where", "box") if k in v}
                    for v in self.jobs.values()]
            live = [j for j in jobs if j["status"] in ("queued", "working")]
            needs = [j for j in jobs if j["status"] == "needs_you"]
            st = self.app_state
            sister = ""
            if self.cards or self.asking or needs:
                state = "waiting_for_you"
                sister = _card_sister(self.app, self.cards) or (needs[0]["sister"] if needs else "")
            elif now < self.error_until:
                state = "error"
            elif st == "listening":
                state = "listening"
            elif speaking or st == "speaking":
                state = "speaking"
                sister = self.speaking_sister
            elif st == "thinking":
                state = "thinking"
            elif now < self.done_until:
                state = "done"
            elif self.halo_on or live or st == "working":
                state = "working"
                sister = "" if self.halo_on else live[0]["sister"]
            elif self._sleeping():
                state = "sleeping"
            else:
                state = "idle"
            face: dict[str, Any] = {"state": state}
            if sister:
                face["sister"] = sister
            if state == "listening":
                face["mic"] = self.mic
            if state == "speaking":
                face["amp"] = amp
                if word:
                    face["word"] = word
            if jobs:
                face["jobs"] = jobs
        mood = self._mood()
        if mood:
            face["mood"] = mood
        if self.views_visible and self.cursor_fn is not None:
            try:
                c = self.cursor_fn()
            except Exception:  # noqa: BLE001
                c = None
            if c is not None:
                face["cursor"] = {"x": round(max(0.0, min(1.0, c[0])), 3), "y": round(max(0.0, min(1.0, c[1])), 3)}
        return face

    def tick(self, force: bool = False) -> dict | None:
        """Broadcast the face if it changed (and at most HZ times a second). Returns what was sent."""
        if not force and not self.active:
            return None
        now = self.clock()
        if not force and now - self._last_sent < TICK_S * 0.9:
            return None
        face = self.snapshot()
        if not force and face == self._last:
            return None
        self._last = face
        self._last_sent = now
        self.broadcast("face.state", face)
        return face

    # ------------------------------------------------------------------ requests from the shell
    def handle(self, method: str, params: dict) -> Any:
        if method == "approval.answer":
            rid, verdict = str(params.get("id") or ""), str(params.get("verdict") or "")
            if verdict not in VERDICTS:
                raise ValueError("verdict must be allow_once, always or deny")
            card = self.cards.get(rid)
            v = VERDICTS[verdict]
            if v == "always" and card is not None and not card.get("canAlways"):
                v = "allow"
            ok = bool(self._answer and self._answer(rid, v))
            return {"ok": ok}
        if method == "ask.send":
            text = str(params.get("text") or "").strip()
            if not text:
                raise ValueError("ask.send needs text")
            if self._ask is None:
                return {"queued": False}
            self._ask(text)
            return {"queued": True}
        if method == "face.hello":
            self.client_connected()
            return {"ok": True}
        if method == "view.show":
            view = str(params.get("view") or "")
            if view not in ("island", "ask", "chat", "voice"):
                raise ValueError("view must be island, ask, chat or voice")
            from . import web_shell
            app = self._app() if callable(getattr(self, "_app", None)) else None
            return {"ok": bool(app is not None and web_shell.take(app, view))}
        raise KeyError(method)

    def register(self, orch) -> FaceBus:
        """Plug into an Orchestrator: its broadcast/clients, its request table, its connect hook."""
        self.broadcast = orch.broadcast
        self.has_clients = lambda: bool(orch.clients)
        for m in ("approval.answer", "ask.send", "face.hello", "view.show"):
            orch.handlers[m] = lambda p, m=m: self.handle(m, p)
        orch.handlers.update(self.extra_handlers)
        orch.on_connect.append(self.client_connected)
        self.orch = orch
        return self

    def add_handler(self, method: str, fn: Callable[[dict], Any]):
        """Another plugin's shell request (box.list, ...): served now if the Orchestrator is up, else on register."""
        self.extra_handlers[method] = fn
        if self.orch is not None:
            self.orch.handlers[method] = fn


# ---------------------------------------------------------------------------------------------- helpers
def _mid() -> str:
    return "m-" + uuid.uuid4().hex[:10]


def _card_sister(app, cards: dict) -> str:
    """A live approval card (live_approval.py) names the sister who asked."""
    broker = getattr(app, "live_approvals", None) if app is not None else None
    if broker is None:
        return ""
    for c in cards.values():
        p = broker.open.get(str(c.get("live") or "")) if c.get("live") else None
        if p is not None:
            return str(p.sister or "")
    return ""


def _answer_card(cq, rid: str, verdict: str) -> bool:
    """Answer a ConsentQueue card from the shell. First answer wins: False when it was already answered
    (QML card, Telegram, timeout). The live-approval watcher then resolves its Pending as "desktop"."""
    if rid not in getattr(cq, "_waits", {}):
        return False
    cq.close_card(rid, verdict)
    return True


def _ask(app, text: str):
    """The same path as the chat composer and the Ask bar (quickask.send)."""
    try:
        app.ask(text, typed=True, source="shell")
    except TypeError:
        app.ask(text)


def _mood(app) -> str:
    mood = getattr(app, "mood", None)
    return mood.current() if mood is not None else ""


def _quiet_hours(app) -> bool:
    try:
        from .proactive import in_window
        import datetime as dt
        qh = (app.cfg.get("proactive") or {}).get("quiet_hours") or []
        if len(qh) == 2 and in_window(dt.datetime.now(), qh[0], qh[1]):
            return True
        comp = getattr(app, "companions", None)
        return bool(comp is not None and getattr(comp, "quiet", lambda: False)())
    except Exception:  # noqa: BLE001
        return False


class _Cursor:
    """Pointer position as 0..1 of the monitor it is on (monitor list cached a few seconds)."""

    def __init__(self):
        self._mons: list = []
        self._t = -1e9

    def normalized(self) -> tuple | None:
        from . import plat
        p = plat.get()
        x, y = p.cursor_pos()
        now = time.monotonic()
        if now - self._t > MONITORS_TTL_S:
            self._mons = p.monitors()
            self._t = now
        for m in self._mons:
            if m.left <= x < m.left + m.width and m.top <= y < m.top + m.height:
                return (x - m.left) / max(1, m.width), (y - m.top) / max(1, m.height)
        return None
