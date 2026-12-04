"""Barge-in: talk over Merope and she stops where she was (Grok Bot's honest interruption, findings/18).

While Merope speaks, a Silero VAD (wake.Vad) watches the shared microphone stream (audio.InputHub; when name
listening is off, a private hub is opened only while she talks). About 250 ms of the user's speech that is louder
than her own echo stops playback right there:

  - the speaker's heard_report(): a piece counts as heard once 85% of it played; the rest and everything still queued
    is "not heard";
  - the turn is cancelled (no more lines), the bus event "barge_in" {heard, unheard} lets jobs drop queued chatter
    and settle results (results are never dropped: unheard ones are said again later);
  - what the user says is captured until they pause, transcribed and run as the next voice turn, which carries a
    one-off note: "You were cut off. They heard: ... Not heard: ...".

Echo guard (no echo canceller): the first WARM_S of each burst only learns how loud her own voice is in the mic; after
that a frame counts as the user only when it's speech (VAD) and `level` times louder than that echo. A transcript that
matches what she just said (Speaker.recent, like wake.py) or is only noise is a false alarm: the unheard part is said
again and the echo bar goes up a little.

config "voice": {"barge_in": true, "barge_in_ms": 250, "barge_in_level": 3.0}. Off by itself when the microphone is
Bluetooth hands-free (her voice comes straight back into it; ClearVoice also lets go of that mic while she speaks).
Settings > Voice has the toggle.
"""
import collections
import queue
import re
import sys
import threading
import time
import traceback

import numpy as np

from . import audio as A

RATE = 16000
FRAME = 512
FRAME_S = FRAME / RATE
DEFAULTS = {"barge_in": True, "barge_in_ms": 250, "barge_in_level": 3.0}
START_P = 0.6          # VAD probability for a speech frame
END_P = 0.35           # below this the user is pausing
MIN_LEVEL = 0.012      # never trigger below this RMS (a quiet room, headphones)
WARM_S = 0.6           # each burst starts by learning the echo level only
END_SILENCE_S = 0.6    # the user's words end after this much quiet
MAX_CAPTURE_S = 15.0
PRE_FRAMES = 14        # ~0.45 s kept from before the trigger (the start of their words)
NOTE_MAX_AGE_S = 90.0
_MAC_BT = re.compile(r"airpods|beats|bluetooth|hands-?free", re.I)


def vcfg(cfg: dict) -> dict:
    v = (cfg or {}).get("voice") if isinstance((cfg or {}).get("voice"), dict) else {}
    return {k: (v.get(k) if v.get(k) is not None else d) for k, d in DEFAULTS.items()}


def is_bt(name: str) -> bool:
    if not name:
        return False
    if sys.platform == "darwin" and _MAC_BT.search(name):
        return True
    try:
        return A.is_bluetooth(name)
    except Exception:  # noqa: BLE001
        return bool(re.search(r"hands-?free|bluetooth", name, re.I))


def mic_name(cfg: dict) -> str:
    """The microphone barge-in would listen to (the open shared stream's, else the one a new stream would open)."""
    hub = A.shared()
    if hub is not None and getattr(hub, "opened_name", ""):
        return hub.opened_name
    picked = ((cfg or {}).get("audio") or {}).get("input_device") or ""
    if picked:
        return picked
    try:
        alt = A.wired_alternative() if A.PREFER_WIRED else None
        return alt[1] if alt else A.default_input_name()
    except Exception:  # noqa: BLE001
        return ""


def cut_note(heard: list, unheard: list, limit: int = 220) -> str:
    """The one-off note for the next turn: what the user did and didn't hear before they talked over her."""
    h = " ".join(" ".join(heard).split())
    u = " ".join(" ".join(unheard).split())
    if len(h) > limit:
        h = "..." + h[-limit:]
    if len(u) > limit:
        u = u[:limit] + "..."
    return (f'You were cut off. They heard: "{h or "nothing"}". Not heard: "{u or "nothing"}". Answer what they just '
            "said; don't repeat what they heard, and bring back the unheard part only if it still matters.")


class BargeIn:
    def __init__(self, app, vad=None, clock=time.time, threaded=True):
        self.app = app
        self.vad = vad
        self.clock = clock
        self.threaded = threaded
        self.capturing = False
        self.note = None            # (time, text) for the next turn
        self.report = ([], [])      # (heard, unheard) of the last barge-in
        self.level = None           # the echo bar (barge_in_level, raised after false alarms)
        self.stats = collections.Counter()
        self._q = queue.Queue(maxsize=400)
        self._stop = threading.Event()
        self._hub = None
        self._own_hub = False
        self._tok = None
        self._bt = (0.0, False)     # (checked at, bluetooth?)
        self._last_play = 0.0
        self._vad_failed = False
        self._reset_burst()

    # ---- settings
    @property
    def cfg(self) -> dict:
        return vcfg(getattr(self.app, "cfg", {}) or {})

    def bluetooth_only(self) -> bool:
        now = self.clock()
        if now - self._bt[0] > 30:
            try:
                self._bt = (now, is_bt(mic_name(getattr(self.app, "cfg", {}) or {})))
            except Exception:  # noqa: BLE001
                self._bt = (now, False)
        return self._bt[1]

    def enabled(self) -> bool:
        from . import flags   # flags.barge_in: the kill switch on top of voice.barge_in
        return bool(self.cfg["barge_in"]) and flags.on(getattr(self.app, "cfg", {}) or {}, "barge_in")             and not self.bluetooth_only() and not getattr(self.app, "paused", False)

    def _speaking(self) -> bool:
        sp = getattr(self.app, "speaker", None)
        return bool(sp is not None and getattr(sp, "playing", False))

    # ---- per burst
    def _reset_burst(self):
        self.burst_t0 = None
        self.echo = 0.0
        self.run = 0
        self.miss = 0
        self.ring = collections.deque(maxlen=PRE_FRAMES)

    def threshold(self) -> float:
        k = float(self.level if self.level is not None else self.cfg["barge_in_level"])
        return max(MIN_LEVEL, k * self.echo)

    # ---- frames
    def feed(self, block):
        """Run a block of 16 kHz samples (any length) through the detector on this thread (worker or test)."""
        x = np.asarray(block, np.float32).reshape(-1)
        pend = getattr(self, "_pending", None)
        if pend is not None and pend.size:
            x = np.concatenate([pend, x])
        n = len(x) // FRAME
        self._pending = x[n * FRAME:]
        for i in range(n):
            self._frame(x[i * FRAME:(i + 1) * FRAME])

    def _frame(self, frame):
        if self.capturing:
            self._capture_frame(frame)
            return
        if not self._speaking():
            if self.burst_t0 is not None:
                self._reset_burst()
            return
        now = self.clock()
        if self.burst_t0 is None:
            self.burst_t0 = now
            if self.vad is not None and hasattr(self.vad, "reset"):
                self.vad.reset()
        r = A.rms(frame)
        p = float(self.vad(frame)) if self.vad is not None else 0.0
        self.ring.append(frame)
        if now - self.burst_t0 < WARM_S:           # learn her own level in the mic first
            self.echo = max(self.echo, r) if self.echo == 0 else 0.7 * self.echo + 0.3 * r
            return
        if p >= START_P and r >= self.threshold():
            self.run += 1
            self.miss = 0
        else:
            if self.run:
                self.miss += 1
                if self.miss > 1:                   # one odd frame is forgiven, two end the run
                    self.run, self.miss = 0, 0
            self.echo = 0.95 * self.echo + 0.05 * r  # her voice (and the room) between the user's words
        if self.run * FRAME_S >= float(self.cfg["barge_in_ms"]) / 1000.0:
            self.trigger()

    # ---- the barge-in
    def trigger(self):
        """The user is talking over her: stop where she is, tell the others, start capturing their words."""
        sp = getattr(self.app, "speaker", None)
        heard, unheard = sp.heard_report() if sp is not None and hasattr(sp, "heard_report") else ([], [])
        self.report = (heard, unheard)
        self.capturing = True
        self.stats["barge_ins"] += 1
        self._cap = list(self.ring)
        self._cap_silence = 0
        self._cap_t0 = self.clock()
        self._trigger_t = time.perf_counter()
        self.run = self.miss = 0
        print(f"[barge-in] stopped; heard {len(heard)} piece(s), not heard {len(unheard)}", flush=True)
        try:
            cancel = getattr(self.app, "cancel", None)
            if cancel is not None:
                cancel()             # no more lines from this turn; interrupts the speaker
            elif sp is not None:
                sp.interrupt()
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        self.note = (self.clock(), cut_note(heard, unheard))
        try:
            self.app.emit("barge_in", heard=list(heard), unheard=list(unheard))
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        try:
            self.app.set_state("listening")
        except Exception:  # noqa: BLE001
            pass

    def _capture_frame(self, frame):
        self._cap.append(frame)
        p = float(self.vad(frame)) if self.vad is not None else 0.0
        self._cap_silence = self._cap_silence + 1 if p < END_P else 0
        if self._cap_silence * FRAME_S >= END_SILENCE_S or len(self._cap) * FRAME_S >= MAX_CAPTURE_S:
            audio = np.concatenate(self._cap).astype(np.float32)
            self._cap = []
            if self.threaded:
                threading.Thread(target=self.finish, args=(audio,), daemon=True, name="barge-in-stt").start()
            else:
                self.finish(audio)

    def _echo(self, text) -> bool:
        sp = getattr(self.app, "speaker", None)
        now = time.time()
        try:
            from .addressee import jaccard
        except Exception:  # noqa: BLE001
            return False
        lines = [line for at, line in list(getattr(sp, "recent", []) or []) if now - at < 20]
        lines += list(self.report[0]) + list(self.report[1])
        return any(jaccard(text, str(line)) >= 0.6 for line in lines)

    def finish(self, audio):
        """The user's words are in: run them as the next voice turn, or, for an echo / noise, say the rest again."""
        try:
            text = ""
            stt = getattr(self.app, "stt", None)
            t0 = time.perf_counter()
            if stt is not None:
                try:
                    text = (stt.transcribe(audio) or "").strip()
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            stt_s = time.perf_counter() - t0
            if stt is None:            # no speech model: stopping was all we could do
                return
            from .wake import NOISE
            if not text or NOISE.match(text) or self._echo(text):
                self.false_alarm(text)
                return
            print(f"[barge-in] you: {text!r}", flush=True)
            self.app.voice_turn(text, started=getattr(self, "_trigger_t", None), stt_s=stt_s)
        finally:
            self.capturing = False
            self._reset_burst()

    def false_alarm(self, text=""):
        """Her own voice (or a cough) set it off: raise the echo bar and say what wasn't heard."""
        self.stats["false_alarms"] += 1
        base = float(self.cfg["barge_in_level"])
        self.level = min(base * 3, (self.level or base) * 1.4)
        self.note = None
        print(f"[barge-in] false alarm ({text!r}); echo bar now x{self.level:.1f}", flush=True)
        sp = getattr(self.app, "speaker", None)
        unheard = list(self.report[1])
        if sp is not None and unheard:
            for line in unheard:
                sp.say(line)
        try:
            self.app.set_state("idle")
        except Exception:  # noqa: BLE001
            pass

    def take_note(self) -> str:
        """A dynamic prompt extra: the cut-off note, once, for the turn right after a barge-in."""
        n, self.note = self.note, None
        if n is None or self.clock() - n[0] > NOTE_MAX_AGE_S:
            return ""
        return n[1]

    # ---- the microphone (attached only while she speaks)
    def _on_block(self, data, frames=None, t=None, status=None):
        if not (self.capturing or self._speaking()):
            return
        try:
            self._q.put_nowait(np.asarray(data, np.float32).reshape(-1).copy())
        except queue.Full:
            self.stats["frames_dropped"] += 1

    def _load_vad(self) -> bool:
        if self.vad is not None:
            return True
        if self._vad_failed:
            return False
        try:
            from .wake import Vad
            self.vad = Vad()
            return True
        except Exception as e:  # noqa: BLE001
            self._vad_failed = True
            print(f"[barge-in] off: no voice detector ({type(e).__name__}: {e})", flush=True)
            return False

    def poll(self):
        """Attach to the microphone while she speaks (and barge-in is on); let it go 2 s after she stops."""
        speaking = self._speaking()
        if speaking:
            self._last_play = self.clock()
        want = (speaking or self.capturing or self.clock() - self._last_play < 2.0) and self.enabled()
        if want and self._tok is None:
            if not self._load_vad():
                return
            hub = A.shared()
            own = False
            if hub is None or not hub.running:
                if hub is not None and getattr(hub, "held", False):
                    return     # ClearVoice let go of the mic while she speaks: nothing to listen to
                dev = ((getattr(self.app, "cfg", {}) or {}).get("audio") or {}).get("input_device") or None
                hub = A.InputHub(dev)
                try:
                    hub.start()
                except Exception as e:  # noqa: BLE001
                    print(f"[barge-in] no microphone: {e}", flush=True)
                    self._last_play = 0.0
                    return
                own = True
            self._hub, self._own_hub = hub, own
            self._tok = hub.subscribe(self._on_block)
        elif not want and self._tok is not None and not self.capturing:
            self.detach()

    def detach(self):
        hub, tok, own = self._hub, self._tok, self._own_hub
        self._hub, self._tok, self._own_hub = None, None, False
        if hub is not None and tok is not None:
            hub.unsubscribe(tok)
            if own:
                hub.stop()

    def _loop(self):
        while not self._stop.is_set():
            try:
                block = self._q.get(timeout=0.05)
            except queue.Empty:
                block = None
            try:
                if block is not None:
                    self.feed(block)
                self.poll()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="barge-in").start()

    def stop(self):
        self._stop.set()
        self.detach()


def setup(app):
    bi = BargeIn(app)
    app.bargein = bi
    app.add_prompt_extra(bi.take_note, dynamic=True)
    bi.start()


def shutdown(app):
    bi = getattr(app, "bargein", None)
    if bi is not None:
        bi.stop()
