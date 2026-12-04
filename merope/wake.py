"""Call them by name: "Merope, what's this?" / "Atlas, ..." without holding Ctrl (builder X).

Two-stage local listening plus an addressee judge (merope/addressee.py):

    mic (one shared 16 kHz stream, audio.InputHub; push-to-talk and dictation read the same stream)
      -> energy gate (a quiet room costs nothing: no VAD, no model)
      -> Silero VAD (faster-whisper's bundled silero_vad_v6.onnx via onnxruntime, ~0.06 ms per 32 ms frame)
      -> speech segments 0.3-8 s with a 0.4 s pre-roll; a segment ends after 0.32 s of silence
      -> stage B: a small faster-whisper model (small.en / small on the GPU, base.en on the CPU) spots the names
         (initial_prompt "Merope. Atlas."; fuzzy phonetic matching, names from app.companions so renames work)
      -> a name found: the main Transcriber (app.stt) re-transcribes the same audio for the real request
      -> the judge: vocative or mention, request shape, rhyme / song / rehearsal / reading aloud, loudness vs your
         baseline, held notes; the ambiguous zone asks one tiny model call (1.5 s limit)
      -> addressed: app.voice_turn(text) = exactly what a push-to-talk recording does once transcribed
         (screenshot, highlight, Chat "voice" source)

Conversation window: after the name, that companion stays listening for wake.follow_s (10 s) and the window is
extended after every reply, so follow-ups need no name. Saying the other name switches companion. "That's all" /
"thanks, bye" or silence ends it. Paused while push-to-talk is held, while Merope or Atlas speaks (echo guard: the
Speaker's playing flag + a 0.35 s tail + ignoring speech that matches the last spoken lines), in calls, full-screen
apps, quiet mode and when listening is paused. Corrections: "I wasn't talking to you" stores a negative example and
raises the threshold a little; "I was talking to you" after a miss stores a positive and answers the missed line.

Audio is never saved: segments live in memory until they are judged. data/wake.json keeps corrections (text only)
and your loudness baseline.

config.json "wake": {"enabled": true, "follow_s": 10, "sensitivity": "relaxed"|"balanced"|"strict", "chime": true,
                     "secret_enabled": true, "secret_word": "pineapple",
                     "pause_calls": true, "pause_fullscreen": true, "pause_quiet": true,
                     "spot_model": "auto", "judge_model": "auto"|"off"}
fx op "wake" {on, open, name, color}: the notch's mic dot and listening glow; tray "Listen for names"
(event tray_wake {on}). Bus events: "wake" (state dict), "wake_test" (a verdict while Settings > Calling tests).
"""
import collections
import os
import queue
import re
import threading
import time
import traceback
from dataclasses import dataclass

import numpy as np

from . import addressee as A
from . import audio as _audio
from .audio import BluetoothOnly, InputHub, rms, set_shared, shared

RATE = 16000
FRAME = 512
DEFAULTS = {"enabled": False, "follow_s": 10, "sensitivity": "balanced", "chime": True, "pause_calls": True,
            "pause_fullscreen": True, "pause_quiet": True, "spot_model": "auto", "judge_model": "auto",
            "secret_enabled": True, "secret_word": "pineapple", "mic_mode": "push"}
# mic_mode "push": hold the key to talk (the wake word and names still work). "open": the mic is always open and
# everything you say is for Merope (no word, no key); holding the push-to-talk key mutes it while held.
NOISE = re.compile(r"^(?:thanks?(?: you)?(?: (?:so|very) much)?(?: for watching)?|you|um+|uh+|hmm+|mm+|ah+|oh|"
                   r"m+-?h+m+|uh-?huh|"
                   r"[^a-z]*)[\s.!?,]*$", re.I)


def open_mic(cfg: dict) -> bool:
    return wcfg(cfg)["mic_mode"] == "open"
SECRET_WAIT_S = 8.0   # after the secret word alone, the next thing you say is the request
TTS_TAIL_S = 0.35
RECENT_S = 12.0      # what was heard this long ago still counts for rhymes and repeated names
HAIL_WAIT_S = 1.6    # "Merope, I'm back" is answered after this much quiet unless more follows
END_WINDOW = re.compile(r"^(?:(?:ok(?:ay)?|alright|right|great|cool)[\s,.]+)?(?:that'?s\s+(?:all|it|everything)|"
                        r"that\s+is\s+all|thanks?(?:\s+you)?[\s,.]*(?:bye|that'?s\s+all|that'?s\s+it)|bye(?:[\s-]+bye)?|"
                        r"good\s*bye|never\s*mind|nothing|go\s+to\s+sleep|we'?re\s+done|i'?m\s+done)\b[\s.!]*$", re.I)
STOP_LISTENING = re.compile(r"\bstop\s+listening\b|\bdon'?t\s+listen\b|\bstop\s+eavesdropping\b", re.I)
_DUR = re.compile(r"\b(\d+|an?|one|two|three|half\s+an?)\s*(hours?|minutes?|mins?)\b", re.I)
_NUMW = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3}


def wcfg(cfg: dict) -> dict:
    w = cfg.get("wake") if isinstance(cfg.get("wake"), dict) else {}
    return {k: (w.get(k) if w.get(k) is not None else v) for k, v in DEFAULTS.items()}


def find_secret(text: str, word: str):
    """Where the secret word sits in text (fuzzy, spaces ignored: "peek a boo", "peekaboo!"): (start, end) character
    span in text, or None."""
    w = re.sub(r"[^a-z]", "", (word or "").lower())
    if not w or not text:
        return None
    import difflib
    toks = [(m.start(), m.end(), re.sub(r"[^a-z]", "", m.group().lower())) for m in re.finditer(r"[^\s]+", text)]
    best = None
    for i in range(len(toks)):
        joined = ""
        for j in range(i, min(i + 4, len(toks))):
            joined += toks[j][2]
            if len(joined) > len(w) + 3:
                break
            if len(joined) >= len(w) - 2 and difflib.SequenceMatcher(None, joined, w).ratio() >= 0.8:
                if best is None or difflib.SequenceMatcher(None, joined, w).ratio() > best[0]:
                    best = (difflib.SequenceMatcher(None, joined, w).ratio(), toks[i][0], toks[j][1])
    return (best[1], best[2]) if best else None


def stop_minutes(text: str) -> float:
    m = _DUR.search(text or "")
    if not m:
        return 60.0
    n, unit = m.group(1).lower(), m.group(2).lower()
    v = 0.5 if n.startswith("half") else float(_NUMW.get(n, n) if not n.isdigit() else n)
    return v * (60 if unit.startswith("h") else 1)


# ================================================================================================ stage A: VAD
class Vad:
    """Silero VAD v6 (the ONNX file faster-whisper ships) as a streaming 512-sample frame classifier."""
    CTX = 64

    def __init__(self, path=None):
        import onnxruntime as ort
        if path is None:
            from faster_whisper.vad import get_assets_path
            path = os.path.join(get_assets_path(), "silero_vad_v6.onnx")
        o = ort.SessionOptions()
        o.inter_op_num_threads = 1
        o.intra_op_num_threads = 1
        o.enable_cpu_mem_arena = False
        o.log_severity_level = 4
        self.session = ort.InferenceSession(path, providers=["CPUExecutionProvider"], sess_options=o)
        self.calls = 0
        self.reset()

    def reset(self):
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.ctx = np.zeros(self.CTX, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        self.calls += 1
        x = np.concatenate([self.ctx, frame.astype(np.float32, copy=False)])[None, :]
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.ctx = frame[-self.CTX:].astype(np.float32, copy=True)
        return float(np.asarray(out).reshape(-1)[0])


@dataclass
class Segment:
    audio: np.ndarray
    speech_s: float
    hang_s: float          # audio time between the last speech frame and the close (the end-of-speech wait)
    closed_at: float       # perf_counter when the segment was closed
    db: float


class Segmenter:
    """Frames in, speech segments out. Below `gate` RMS nothing runs (the cheap silence path)."""

    def __init__(self, vad, on_segment, start_p=0.5, end_p=0.35, hang_frames=10, pre_frames=12, min_s=0.3,
                 max_s=8.0, gate=0.002):
        self.vad, self.on_segment = vad, on_segment
        self.start_p, self.end_p, self.hang = start_p, end_p, hang_frames
        self.min_frames = int(min_s * RATE / FRAME)
        self.max_frames = int(max_s * RATE / FRAME)
        self.gate = gate
        self.ring = collections.deque(maxlen=pre_frames)
        self.skipped = 0
        self.last_level = 0.0
        self.reset()

    def reset(self):
        self.active = False
        self.buf: list = []
        self.rise = self.silence = self.speech = 0
        self.quiet_run = 0
        self.ring.clear()

    def push(self, frame: np.ndarray):
        r = rms(frame)
        self.last_level = r
        if not self.active and r < self.gate:
            self.ring.append(frame)
            self.skipped += 1
            self.quiet_run += 1
            self.rise = 0
            if self.quiet_run == 30:
                self.vad.reset()   # a fresh state after a second of silence
            return
        self.quiet_run = 0
        p = self.vad(frame)
        if not self.active:
            self.ring.append(frame)
            self.rise = self.rise + 1 if p >= self.start_p else 0
            if self.rise >= 2:
                self.active, self.buf = True, list(self.ring)
                self.speech, self.silence = self.rise, 0
            return
        self.buf.append(frame)
        if p >= self.end_p:
            self.silence = 0
            self.speech += 1
        else:
            self.silence += 1
        if self.silence >= self.hang or len(self.buf) >= self.max_frames:
            self._close()

    def flush(self):
        if self.active:
            self._close()

    def _close(self):
        buf, speech, silence = self.buf, self.speech, self.silence
        self.active, self.buf, self.rise, self.silence, self.speech = False, [], 0, 0, 0
        self.ring.clear()
        if speech < self.min_frames:
            return
        keep = max(0, silence - 4)     # keep ~130 ms of the trailing silence
        audio = np.concatenate(buf[:len(buf) - keep] if keep else buf).astype(np.float32)
        seg = Segment(audio, speech * FRAME / RATE, silence * FRAME / RATE, time.perf_counter(), A.frame_db(audio))
        self.on_segment(seg)


# ================================================================================================ stage B: spotting
class Spotter:
    """A small faster-whisper model kept apart from the big one, for spotting names in every speech segment."""

    def __init__(self, choice="auto"):
        self.choice = choice or "auto"
        self.model = None
        self.desc = ""
        self.error = ""
        self.calls = 0
        self.lock = threading.Lock()

    def candidates(self):
        if self.choice != "auto":
            name, _, dev = self.choice.partition("@")
            return [(name, dev or "cuda", "float16" if (dev or "cuda") == "cuda" else "int8", False),
                    (name, "cpu", "int8", False)]
        return [("small.en", "cuda", "float16", True), ("small", "cuda", "float16", True),
                ("base.en", "cpu", "int8", True), ("base", "cpu", "int8", True),
                ("small.en", "cuda", "float16", False), ("base.en", "cpu", "int8", False)]

    def load(self):
        from faster_whisper import WhisperModel
        from .stt import _add_cuda_dll_dirs
        try:
            _add_cuda_dll_dirs()
        except Exception:  # noqa: BLE001
            pass
        last = None
        for name, dev, ctype, local in self.candidates():
            try:
                m = WhisperModel(name, device=dev, compute_type=ctype, local_files_only=local)
                list(m.transcribe(np.zeros(RATE, np.float32), language="en")[0])
                self.model, self.desc = m, f"{name} on {dev}"
                print(f"[wake] spotter: {self.desc}", flush=True)
                return True
            except Exception as e:  # noqa: BLE001
                last = e
        self.error = str(last)
        print(f"[wake] no spotting model: {last}", flush=True)
        return False

    def transcribe(self, audio, prompt=None) -> str:
        if self.model is None:
            return ""
        with self.lock:
            self.calls += 1
            segs, _ = self.model.transcribe(audio, language="en", beam_size=1, initial_prompt=prompt or None,
                                            without_timestamps=True, condition_on_previous_text=False,
                                            vad_filter=False)
            return " ".join(s.text.strip() for s in segs).strip()


# ================================================================================================ the listener
class Listener:
    """Frames -> segments -> spotting -> judge -> turn. Everything app-specific is read through small methods,
    so tests can drive it with fakes (feed() / handle() run inline; start() runs the threads)."""

    def __init__(self, app, store: A.WakeStore | None = None, spotter=None, vad=None, threaded=True):
        self.app = app
        self.store = store or A.WakeStore(None)
        self.spotter = spotter
        self.vad = vad
        self.threaded = threaded
        self.judge = A.Judge(self.store, complete=self._judge_complete, history=lambda: list(getattr(app, "history", [])),
                             sensitivity=lambda: self.cfg["sensitivity"], names=self.display_names)
        self.segmenter = None
        self.hub = None
        self._tok = None
        self._frames = queue.Queue(maxsize=400)
        self._segs = queue.Queue(maxsize=3)
        self._pending = np.zeros(0, np.float32)
        self._stop = threading.Event()
        self._threads = []
        self.window_key = None
        self.window_until = 0.0
        self.secret_until = 0.0      # the secret word was said: the next segment is the request
        self.turn_pending = False
        self.test_until = 0.0
        self.last_missed = None      # (text, time) of the last speech judged "not for us"
        self.last_turn = None        # (text, time) of the last turn we started
        self.hail = None             # (text, time, stt_s, seg): "Merope, <short statement>" waiting for more
        self.hail_wait = HAIL_WAIT_S
        self.recent = collections.deque(maxlen=12)   # (time, text, names heard) of recent segments
        self.ctx_reason = None       # call / fullscreen (polled)
        self.reason = ""             # why it isn't listening right now ("" = listening)
        self.last = {}               # the last verdict as a dict (Settings > Calling)
        self.stats = collections.Counter()
        self.latencies = []
        self.on_turn = self._default_turn
        self.screen_text = self._screen_text
        self.listeners = []          # fn(state dict) on changes
        self.test_listeners = []     # fn(verdict dict) while testing
        self._sent = None
        self._ptt_down = False
        self.running = False
        if hasattr(app, "on"):
            try:
                app.on("ptt", self._on_ptt)
                app.on("state", self._on_state)
            except Exception:  # noqa: BLE001
                pass

    # ---- config & names
    @property
    def cfg(self) -> dict:
        return wcfg(getattr(self.app, "cfg", {}) or {})

    def companions(self):
        return getattr(self.app, "companions", None)

    def display_names(self) -> dict:
        """Everyone you can call by name: Merope and Atlas (merope/companions.py) and the six sisters (merope/soul)."""
        c = self.companions()
        try:
            names = dict(c.names()) if c is not None else {"merope": "Merope", "atlas": "Atlas"}
        except Exception:  # noqa: BLE001
            names = {"merope": "Merope", "atlas": "Atlas"}
        soul = getattr(self.app, "soul", None)
        if soul is not None:
            for k in soul.chars:
                if k not in names:
                    try:
                        names[k] = soul.persona(k).get("name") or soul.chars[k]["name"]
                    except Exception:  # noqa: BLE001
                        names[k] = soul.chars[k]["name"]
        return names

    def companion_keys(self) -> set:
        c = self.companions()
        try:
            return {k for k, _ in c.names()} if c is not None else {"merope", "atlas"}
        except Exception:  # noqa: BLE001
            return {"merope", "atlas"}

    def _direct(self, key):
        """A sister was called by name: she answers this turn (merope/soul.Soul.direct)."""
        soul = getattr(self.app, "soul", None)
        if soul is not None and key and key not in self.companion_keys():
            try:
                soul.direct(key)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def matcher(self) -> A.NameMatcher:
        c = self.companions()
        names = self.display_names()
        try:
            al = c.aliases() if c is not None else {}
        except Exception:  # noqa: BLE001
            al = {}
        return A.NameMatcher({k: [n] + list(al.get(k, [])) for k, n in names.items()})

    def prompt(self) -> str:
        p = " ".join(f"{n}." for n in self.display_names().values())
        w = self.cfg
        return p + (f" {w['secret_word'].title()}." if w["secret_enabled"] and w["secret_word"] else "")

    def lead(self) -> str:
        c = self.companions()
        try:
            return c.lead() if c is not None else "merope"
        except Exception:  # noqa: BLE001
            return "merope"

    def persona(self, key) -> dict:
        soul = getattr(self.app, "soul", None)
        if soul is not None and key and key not in self.companion_keys() and key in getattr(soul, "chars", {}):
            try:
                return soul.persona(key)
            except Exception:  # noqa: BLE001
                pass
        c = self.companions()
        try:
            return c.persona(key)
        except Exception:  # noqa: BLE001
            return {"key": key, "name": str(key).title(), "color": "#9DB8FF"}

    # ---- what stops listening
    def _tts_busy(self) -> bool:
        sp = getattr(self.app, "speaker", None)
        if sp is None:
            return False
        if getattr(sp, "playing", False):
            return True
        return time.time() - float(getattr(sp, "last_end", 0.0) or 0.0) < TTS_TAIL_S

    def _ptt_busy(self) -> bool:
        if self._ptt_down:
            return True
        rec = getattr(self.app, "recorder", None)
        if rec is not None and getattr(rec, "_stream", None):
            return True
        d = (getattr(self.app, "plugins", {}) or {}).get("dictation")
        dd = getattr(d, "_d", None) if d is not None else None
        return bool(getattr(dd, "recording", False))

    def pause_reason(self) -> str:
        """"" while listening, else why not (cheap: called for every frame)."""
        if getattr(self.app, "paused", False):
            return "paused"
        if self._ptt_down and self.cfg["mic_mode"] == "open":
            return "muted"
        if self._ptt_busy():
            return "push_to_talk"
        if self._tts_busy():
            return "speaking"
        bi = getattr(self.app, "bargein", None)
        if bi is not None and getattr(bi, "capturing", False):
            return "barge_in"     # merope/bargein.py is taking the user's words that cut Merope off
        r = self.ctx_reason
        if r:
            return r
        return ""

    def poll_context(self):
        """Calls, full-screen apps and quiet mode (proactive.quiet_reason's checks), every ~2 s."""
        w = self.cfg
        reason = None
        c = self.companions()
        try:
            if w["pause_quiet"] and c is not None and c.quiet():
                reason = "quiet"
        except Exception:  # noqa: BLE001
            pass
        if reason is None and (w["pause_calls"] or w["pause_fullscreen"]):
            try:
                from . import proactive
                q = proactive.quiet_reason(None, {"respect_focus_assist": False}, meeting=True)
            except Exception:  # noqa: BLE001
                q = None
            if q == "on_call" and w["pause_calls"]:
                reason = "on_call"
            elif q and q != "on_call" and w["pause_fullscreen"]:
                reason = "fullscreen"
        self.ctx_reason = reason
        self._notify()

    # ---- window
    def app_busy(self) -> bool:
        b = getattr(self.app, "busy", None)
        try:
            return bool(b is not None and b.locked())
        except Exception:  # noqa: BLE001
            return False

    def window_open(self) -> bool:
        if self.window_key is None:
            return False
        return time.time() < self.window_until or self.turn_pending or self.app_busy() or self._tts_busy()

    def open_window(self, key, chime=True):
        fresh = self.window_key is None or not self.window_open()
        self.window_key = key
        self.window_until = time.time() + float(self.cfg["follow_s"])
        if fresh and chime and self.cfg["chime"]:
            try:
                self.app.earcon("wake")
            except Exception:  # noqa: BLE001
                pass
        self._notify()

    def close_window(self):
        self.hail = None
        if self.window_key is not None:
            self.window_key, self.turn_pending = None, False
            self._notify()

    def tick(self):
        h = self.hail
        if h is not None and time.time() - h[1] >= self.hail_wait and not (self.segmenter and self.segmenter.active) \
                and self._segs.empty():
            self.hail = None
            if not self.pause_reason():
                self._start_turn(h[0], h[3], h[2])
        if self.window_key is not None and not self.window_open():
            self.close_window()

    def _on_ptt(self, down=False, **_):
        self._ptt_down = bool(down)
        if down and self.segmenter is not None:
            self.segmenter.reset()

    def _on_state(self, state="", **_):
        if state == "idle" and self.window_key is not None and self.turn_pending:
            self.turn_pending = False
            self.window_until = time.time() + float(self.cfg["follow_s"])   # extended after each reply
            self._notify()

    # ---- state out (notch, tray, settings)
    def state(self) -> dict:
        p = self.persona(self.window_key) if self.window_key else None
        # the live reason (a call found by poll_context counts at once, not at the next audio frame); "off" and
        # "error" come only from start/stop and the device poll
        reason = self.reason
        if self.running and reason not in ("off", "error"):
            try:
                reason = self.pause_reason()
            except Exception:  # noqa: BLE001
                pass
        on = self.running and reason not in ("paused", "quiet", "on_call", "fullscreen", "error", "muted")
        return {"enabled": bool(self.cfg["enabled"]), "running": self.running, "on": on,
                "open": self.window_key is not None, "key": self.window_key or "",
                "name": p["name"] if p else "", "color": p["color"] if p else "", "reason": reason,
                "model": getattr(self.spotter, "desc", "") or "", "testing": time.time() < self.test_until}

    def _notify(self):
        st = self.state()
        sent = (st["on"], st["open"], st["name"], st["color"], st["enabled"], st["reason"], st["testing"],
                st["model"])
        if sent == self._sent:
            return
        self._sent = sent
        fx = getattr(self.app, "fx", None)
        if fx is not None:
            try:
                fx.send(op="wake", on=st["on"], open=st["open"], name=st["name"], color=st["color"],
                        enabled=st["enabled"])
            except Exception:  # noqa: BLE001
                pass
        try:
            self.app.emit("wake", **st)
        except Exception:  # noqa: BLE001
            pass
        for fn in list(self.listeners):
            try:
                fn(st)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    # ---- audio in
    def _on_block(self, data, frames=None, t=None, status=None):
        """The hub callback: never blocks; frames go to the VAD thread."""
        try:
            self._frames.put_nowait(np.asarray(data, np.float32).reshape(-1).copy())
        except queue.Full:
            self.stats["frames_dropped"] += 1

    def feed(self, block: np.ndarray):
        """Run blocks through the segmenter on this thread (the VAD thread, or a test)."""
        x = np.asarray(block, np.float32).reshape(-1)
        if self._pending.size:
            x = np.concatenate([self._pending, x])
        n = len(x) // FRAME
        self._pending = x[n * FRAME:]
        for i in range(n):
            self._frame(x[i * FRAME:(i + 1) * FRAME])

    def _frame(self, frame):
        reason = self.pause_reason()
        testing = time.time() < self.test_until
        if reason and not (testing and reason not in ("speaking", "push_to_talk")):
            if self.segmenter.active or self.segmenter.buf:
                self.segmenter.reset()
            self.stats["paused_frames"] += 1
            if reason != self.reason:
                if reason not in ("speaking", "push_to_talk"):     # the noisy ones stay out of the log
                    print(f"[wake] paused: {reason}", flush=True)
                self.reason = reason
                self._notify()
            self.tick()
            return
        if self.reason:
            if self.reason not in ("speaking", "push_to_talk"):
                print(f"[wake] listening again (was {self.reason})", flush=True)
            self.reason = ""
            self._notify()
        was = self.segmenter.active
        self.segmenter.push(frame)
        if self.segmenter.active and not was and (self.cfg["mic_mode"] == "open" or self.window_open()
                                                  or self.cfg["secret_enabled"]):
            pw = getattr(self.app, "prewarm", None)    # speech started: warm the model while it's being said
            if pw is not None:
                try:
                    pw()
                except Exception:  # noqa: BLE001
                    pass
        self.tick()

    def _segment(self, seg: Segment):
        if not self.threaded:
            self.handle(seg)
            return
        try:
            self._segs.put_nowait(seg)
        except queue.Full:
            try:
                self._segs.get_nowait()
            except queue.Empty:
                pass
            self._segs.put_nowait(seg)
            self.stats["segments_dropped"] += 1

    # ---- transcription
    def spot(self, audio) -> str:
        sp = self.spotter
        return sp.transcribe(audio, self.prompt()) if sp is not None else ""

    def full(self, audio) -> str:
        stt = getattr(self.app, "stt", None)
        if stt is None:
            return self.spot(audio)
        try:
            return stt.transcribe(audio, initial_prompt=self.prompt())
        except TypeError:
            return stt.transcribe(audio)

    def _screen_text(self, seg) -> str | None:
        if seg.speech_s < 5.0:
            return None
        try:
            from . import page_reader
            info = page_reader.read_foreground(True, 3000, 0.3)
            return (info or {}).get("text") or None
        except Exception:  # noqa: BLE001
            return None

    def _echo(self, text) -> bool:
        sp = getattr(self.app, "speaker", None)
        now = time.time()
        for at, line in list(getattr(sp, "recent", []) or []):
            if now - at < 20 and A.jaccard(text, str(line)) >= 0.6:
                return True
        return False

    # ---- one segment
    def handle(self, seg: Segment):
        """Judge one speech segment and act on it. Returns the Verdict (or None when nothing was judged)."""
        testing = time.time() < self.test_until
        reason = self.pause_reason()
        if reason and not (testing and reason not in ("speaking", "push_to_talk")):
            self.stats["dropped_" + reason] += 1
            print(f"[wake] speech ignored: {reason}", flush=True)
            return None
        self.stats["segments"] += 1
        w = self.cfg
        if w["secret_enabled"] and w["secret_word"] and not testing:
            done = self._secret(seg, w["secret_word"])
            if done:
                return None
        if w["mic_mode"] == "open" and not testing:
            return self._open_mic(seg)
        if not w["enabled"] and not testing:
            return None       # only the secret word is on: names are not listened for
        matcher = self.matcher()
        window = self.window_open()
        t0 = time.perf_counter()
        if window:
            text = self.full(seg.audio)
            hits = matcher.find(text)
        else:
            small = self.spot(seg.audio)
            hits = matcher.find(small)
            if not hits and not testing:
                self.stats["no_name"] += 1
                if small:
                    self.last_missed = (small, time.time())
                return None
            text = self.full(seg.audio) if hits else small
            h2 = matcher.find(text)
            if hits and not h2:
                text = small        # the big model lost the name: keep the spotter's words
            else:
                hits = h2
        stt_s = time.perf_counter() - t0
        if not text:
            return None
        feats = A.audio_features(seg.audio, self.store.baseline_db)
        if self._echo(text):
            self.stats["echo"] += 1
            return None
        corr = A.correction(text)
        if corr and (hits or window) and not testing:
            return self._correction(corr, text)
        if window and END_WINDOW.match(text.strip()) and not testing:
            self.close_window()
            self.stats["window_end"] += 1
            return None
        if (hits or window) and STOP_LISTENING.search(text) and not testing:
            c = self.companions()
            if c is not None:
                c.be_quiet(stop_minutes(text))
            self.close_window()
            try:
                self.app.earcon("agent-close")
            except Exception:  # noqa: BLE001
                pass
            return None
        screen = self.screen_text(seg) if callable(self.screen_text) else None
        now = time.time()
        recent = [r for r in self.recent if now - r[0] < RECENT_S]
        v = self.judge.judge(text, hits, feats, window=window, screen_text=screen, prior=[r[1] for r in recent],
                             prior_names=sum(r[2] for r in recent))
        self.recent.append((now, text, len(hits)))
        self.store.note_loudness(feats.get("db", -60.0))
        self.last = v.as_dict()
        self.last.update(heard=text, feats=feats, window=window)
        if testing:
            for fn in list(self.test_listeners):
                try:
                    fn(self.last)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            try:
                self.app.emit("wake_test", **self.last)
            except Exception:  # noqa: BLE001
                pass
            return v
        print(f"[wake] {text!r}: {v.summary()}", flush=True)
        hail, self.hail = self.hail, None
        if not v.addressed:
            self.stats["ignored"] += 1
            self.last_missed = (text, time.time())
            return v      # a held "Merope, ..." followed by a rhyme or a mention was a verse, not a call
        key = v.key or self.window_key or self.lead()
        self._switch(key)
        if v.kind == "call":
            self.open_window(key)
            self.stats["calls"] += 1
            return v
        if v.kind == "hail" and not hail:
            self.open_window(key)
            self.stats["hails"] += 1
            self.hail = (text, time.time(), stt_s, seg)   # answered in a moment unless more follows
            return v
        if hail:
            text = hail[0].rstrip(" ,") + (". " if not hail[0].rstrip().endswith((".", "?", "!")) else " ") + text
        self._start_turn(text, seg, stt_s, key=key)
        return v

    def _open_mic(self, seg):
        """Always-open mic: every phrase is a turn (no name, no word). Noise, fillers, Whisper's "thank you"
        hallucinations and Merope's own voice coming back are dropped."""
        t0 = time.perf_counter()
        text = self.full(seg.audio).strip()
        if not text or NOISE.match(text) or self._echo(text):
            self.stats["open_dropped"] += 1
            if text:
                print(f"[wake] open mic ignored {text!r}", flush=True)
            return None
        if STOP_LISTENING.search(text):
            set_mic_mode(self.app, "push")
            try:
                self.app.earcon("agent-close")
            except Exception:  # noqa: BLE001
                pass
            return None
        print(f"[wake] open mic {text!r}", flush=True)
        self.stats["open_turns"] += 1
        self._start_turn(text, seg, time.perf_counter() - t0)
        return None

    def _secret(self, seg, word) -> bool:
        """The secret word (default "pineapple"): starts a turn like holding Right Ctrl. Said alone, it chimes and the
        next segment (within SECRET_WAIT_S) is the request; said with a request ("pineapple, what's this") the rest
        is the request. True when the segment was used."""
        t0 = time.perf_counter()
        now = time.time()
        if now < self.secret_until:
            self.secret_until = 0.0
            text = self.full(seg.audio)
            hit = find_secret(text, word)
            if hit:
                text = (text[:hit[0]] + " " + text[hit[1]:]).strip(" ,.!?-")
            if text:
                print(f"[wake] secret request {text!r}", flush=True)
                self._start_turn(text, seg, time.perf_counter() - t0)
            return True
        small = self.spot(seg.audio)
        print(f"[wake] heard {small!r}", flush=True)
        hit = find_secret(small, word)
        if not hit:
            return False
        self.stats["secret"] += 1
        rest = (small[:hit[0]] + " " + small[hit[1]:]).strip(" ,.!?-")
        if len(rest.split()) >= 2 and seg.speech_s > 1.2:
            text = self.full(seg.audio)
            h2 = find_secret(text, word)
            if h2:
                text = (text[:h2[0]] + " " + text[h2[1]:]).strip(" ,.!?-")
            print(f"[wake] secret word + request {text!r}", flush=True)
            if text:
                self._start_turn(text, seg, time.perf_counter() - t0)
                return True
        print("[wake] secret word heard, listening", flush=True)
        self.secret_until = now + SECRET_WAIT_S
        try:
            self.app.cancel()
            self.app.earcon("wake")
        except Exception:  # noqa: BLE001
            pass
        return True

    def _start_turn(self, text, seg, stt_s, key=None):
        """key: who the verdict named ("Atlas, ..." while Merope's window was open moves the window to Atlas)."""
        self.open_window(key or self.window_key or self.lead(), chime=self.window_key is None)
        self._direct(self.window_key)        # a sister's window: her follow-ups stay with her
        self.turn_pending = True
        self.stats["turns"] += 1
        self.last_turn = (text, time.time())
        if seg is not None:
            self.latencies.append(seg.hang_s + (time.perf_counter() - seg.closed_at))
        self.on_turn(text, seg, stt_s)

    def _switch(self, key):
        c = self.companions()
        if c is None or not key:
            return
        if key not in self.companion_keys():    # a sister: she answers, the companion stays as it is
            return
        try:
            if c.active != key and c.active != "both":
                c.switch(key)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _correction(self, kind, text):
        if kind == "negative":
            lt = self.last_turn
            self.store.add("negative", lt[0] if lt and time.time() - lt[1] < 120 else "")
            self.close_window()
            try:
                self.app.cancel()
            except Exception:  # noqa: BLE001
                pass
            self.stats["corrections_neg"] += 1
            return A.Verdict(False, 0.0, ["correction: not for me"], "correction", None, "rules", text)
        lm = self.last_missed
        missed = lm[0] if lm and time.time() - lm[1] < 90 else ""
        self.store.add("positive", missed)
        self.stats["corrections_pos"] += 1
        key = self.window_key or self.lead()
        self.open_window(key)
        if missed:
            self.turn_pending = True
            self.last_turn = (missed, time.time())
            self.on_turn(missed, None, 0.0)
        return A.Verdict(True, 1.0, ["correction: that was for me"], "correction", key, "rules", missed)

    def _default_turn(self, text, seg, stt_s):
        started = (seg.closed_at - seg.hang_s) if seg is not None else time.perf_counter()
        vt = getattr(self.app, "voice_turn", None)
        if vt is not None:
            vt(text, started=started, stt_s=max(stt_s, 0.01))
        else:
            self.app.ask(text)

    # ---- the tiny judge model
    def _judge_complete(self, system, text, cancelled):
        if self.cfg["judge_model"] == "off":
            raise RuntimeError("judge model off")
        prov = _ollama_provider(getattr(self.app, "cfg", {}))
        if prov is not None:
            return "".join(prov.stream(system, [], text, [], cancelled))
        if self.app_busy() or getattr(self.app, "provider", None) is None:
            raise RuntimeError("no free model")
        return self.app.complete(system, text, max_chars=200, cancelled=cancelled)

    # ---- testing (Settings > Calling)
    def start_test(self, seconds=20.0):
        self.test_until = time.time() + seconds
        self._notify()

    def stop_test(self):
        self.test_until = 0.0
        self._notify()

    # ---- threads
    def ensure_models(self):
        if self.vad is None:
            self.vad = Vad()
        if self.segmenter is None:
            self.segmenter = Segmenter(self.vad, self._segment)
        if self.spotter is None:
            self.spotter = Spotter(self.cfg["spot_model"])
        if self.spotter.model is None and not getattr(self.spotter, "_loading", False):
            self.spotter._loading = True
            threading.Thread(target=self._load_spotter, daemon=True, name="wake-load").start()

    def _load_spotter(self):
        try:
            self.spotter.load()
        finally:
            self.spotter._loading = False
            self._notify()

    def start(self):
        if self.running:
            return
        self.ensure_models()
        self._stop.clear()
        cfg = getattr(self.app, "cfg", {}) or {}
        dev = _audio.picked_input(cfg) or None
        try:        # a Bluetooth mic is never held open in the background (its headset's sound goes quiet)
            plan = _audio.listen_plan(cfg)
        except Exception:  # noqa: BLE001
            plan = {"device": dev, "bt": "", "paused": False}
        if plan["paused"]:
            self._bt_pause(plan["bt"])
            return
        if plan["bt"]:
            dev = plan["device"]
        hub = shared()
        if hub is None or not hub.matches(dev) or (_audio.is_bluetooth(hub.opened_name) and hub.running):
            hub = InputHub(dev, background=True)
            try:
                hub.start()
            except BluetoothOnly:
                self._bt_pause(plan["bt"] or dev or "")
                return
            set_shared(hub)
        self._bt_stop_wait()
        self.hub = hub
        self._tok = hub.subscribe(self._on_block)
        self.running = True
        self.reason = ""
        if self.threaded:
            for target, name in ((self._vad_loop, "wake-vad"), (self._work_loop, "wake-work"),
                                 (self._poll_loop, "wake-poll")):
                t = threading.Thread(target=target, daemon=True, name=name)
                t.start()
                self._threads.append(t)
        print(f"[wake] listening for {', '.join(self.display_names().values())}", flush=True)
        self._notify()

    # ---- a Bluetooth-only mic: listen only while the talk key is held
    def _bt_pause(self, name: str):
        """Only a Bluetooth mic: name listening waits (push-to-talk opens the headset only while held). A one-time
        notice; a quiet check every few seconds starts listening once another mic is plugged in or picked."""
        self.running = False
        self.reason = "bluetooth"
        print(f"[wake] not listening in the background: {name or 'the mic'} is Bluetooth (its sound would go quiet)",
              flush=True)
        if not getattr(self, "_bt_told", False):
            self._bt_told = True
            note = _audio.bt_pause_notice()
            try:
                self.app.speak(note)
            except Exception:  # noqa: BLE001
                print(f"[wake] {note}", flush=True)
        ev = getattr(self, "_bt_wait", None)
        if ev is None or ev.is_set():
            ev = self._bt_wait = threading.Event()
            if self.threaded:
                threading.Thread(target=self._bt_wait_loop, args=(ev,), daemon=True, name="wake-btwait").start()
        self._notify()

    def _bt_wait_loop(self, ev, every: float = 5.0):
        while not ev.wait(every):
            if self.bt_recheck():
                return

    def bt_recheck(self) -> bool:
        """True when it started listening (another mic appeared or was picked)."""
        if self.running or self.reason != "bluetooth":
            return True
        try:
            if _audio.listen_plan(getattr(self.app, "cfg", {}) or {})["paused"]:
                return False
            self.start()
        except Exception:  # noqa: BLE001
            return False
        return self.running

    def _bt_stop_wait(self):
        ev = getattr(self, "_bt_wait", None)
        if ev is not None:
            ev.set()

    def stop(self):
        if not self.running and self.reason == "bluetooth":
            self._bt_stop_wait()
            self.reason = "off"
            self._notify()
            return
        if not self.running:
            return
        self.running = False
        self._stop.set()
        if self.hub is not None and self._tok is not None:
            self.hub.unsubscribe(self._tok)
        rec = getattr(self.app, "recorder", None)
        if self.hub is not None and not (rec is not None and getattr(rec, "_stream", None)):
            self.hub.stop()
            if shared() is self.hub:
                set_shared(None)
        self.hub, self._tok = None, None
        self._threads = []
        self.close_window()
        self.reason = "off"
        self._notify()

    def restart_device(self):
        if self.running or self.reason == "bluetooth":
            self.stop()
            self.start()

    def _vad_loop(self):
        while not self._stop.is_set():
            try:
                block = self._frames.get(timeout=0.25)
            except queue.Empty:
                self.tick()
                continue
            try:
                self.feed(block)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _work_loop(self):
        while not self._stop.is_set():
            try:
                seg = self._segs.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.handle(seg)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _poll_loop(self):
        while not self._stop.is_set():
            try:
                self.poll_context()
                cv = getattr(self.app, "clear_voice", None)
                if cv is not None and cv.tick():
                    print("[wake] took the mic back (it was still released after speech)", flush=True)
                hub = self.hub
                if hub is not None:
                    try:
                        hub.revive()   # the mic came back / was re-plugged (atomic: never races ClearVoice)
                    except BluetoothOnly:   # it came back as the Bluetooth headset: don't hold that one open
                        self.stop()
                        self._bt_pause(hub.device or "")
                        return
                    except Exception as e:  # noqa: BLE001
                        self.reason = "error"
                        hub.error = str(e)
                        self._notify()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            self._stop.wait(2.0)


_OLLAMA = {"at": 0.0, "ok": False, "prov": None}


def _ollama_provider(cfg):
    """The local model when Ollama answers within 0.2 s (checked once a minute): the cheapest judge."""
    now = time.time()
    if now - _OLLAMA["at"] > 60:
        _OLLAMA["at"] = now
        try:
            import requests
            from .providers import make_provider, settings_for
            s = settings_for(cfg, "Local (Ollama)")
            base = s.get("base_url", "http://localhost:11434/v1").rstrip("/")
            requests.get(base.rsplit("/v1", 1)[0] + "/api/tags", timeout=0.2)
            _OLLAMA["ok"], _OLLAMA["prov"] = True, make_provider(cfg, "Local (Ollama)")
        except Exception:  # noqa: BLE001
            _OLLAMA["ok"], _OLLAMA["prov"] = False, None
    return _OLLAMA["prov"] if _OLLAMA["ok"] else None


# ================================================================================================ app glue
def ensure(app) -> Listener:
    lst = getattr(app, "wake", None)
    if lst is None:
        from .config import ROOT
        lst = Listener(app, A.WakeStore(ROOT / "data" / "wake.json"))
        try:
            app.wake = lst
        except AttributeError:
            pass
    return lst


def set_enabled(app, on: bool):
    """Tray "Listen for names" (any thread): saved like a Settings change, then applied."""
    def go():
        cb = getattr(app, "config_bridge", None)
        if cb is not None:
            cb.set("wake.enabled", bool(on))   # saves after 300 ms; the "wake.enabled" hook applies it
        else:
            app.cfg.setdefault("wake", {})["enabled"] = bool(on)
        apply(app)
    try:
        app.ui(go)
    except Exception:  # noqa: BLE001
        go()


def apply(app):
    """Start or stop listening to match config (needs the microphone; never in --selftest)."""
    lst = getattr(app, "wake", None)
    if lst is None:
        return
    c = wcfg(app.cfg)
    want = bool(c["enabled"] or (c["secret_enabled"] and c["secret_word"]) or c["mic_mode"] == "open")         and bool(getattr(app, "need_mic", False))
    try:
        if want and not lst.running:
            lst.start()
        elif not want and lst.running:
            lst.stop()
    except Exception as e:  # noqa: BLE001
        print(f"[wake] couldn't open the microphone: {e}", flush=True)
        lst.reason = "error"
    lst._notify()


def register_ui(app):
    """Settings > Calling (merope/ui/qml/settings/Calling.qml, backend merope/ui/calling_backend.py)."""
    def factory(a):
        from .ui.calling_backend import CallingBackend
        return CallingBackend(a)

    def add():
        try:
            ids = app.pages.ids("settings")
            if "calling" in ids:
                return
            after = "microphone" if "microphone" in ids else None
            app.pages.add_settings_page("calling", "Calling", "Wake word and names, no key needed", "Calling.qml",
                                        None, factory, after, "mic")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    pages = getattr(app, "pages", None)
    if pages is None:
        return
    add()
    try:
        app.ui(add)
    except Exception:  # noqa: BLE001
        pass


def clean_word(word) -> str:
    """A wake word as it is stored: letters, spaces, hyphens and apostrophes, 2-30 characters, lower case."""
    w = " ".join(re.sub(r"[^A-Za-z' -]", " ", str(word or "")).split()).strip(" -'").lower()
    return w if 2 <= len(w.replace(" ", "")) <= 30 else ""


def set_secret_word(app, word=None, enabled=None) -> str:
    """Change the wake word and/or turn it on or off (Settings > Calling and the set_wake_word tool). "" or an error."""
    def put(key, value):
        app.cfg.setdefault("wake", {})[key] = value     # now, so the answer can read it back
        cb = getattr(app, "config_bridge", None)
        if cb is not None:
            def save():
                cb.notify(f"wake.{key}")
                cb._save.start()
            try:
                app.ui(save)                             # Qt timers live on the GUI thread
            except Exception:  # noqa: BLE001
                pass
    if word is not None:
        w = clean_word(word)
        if not w:
            return "error: a wake word needs 2 to 30 letters"
        names = [n.lower() for n in (ensure(app).display_names().values())]
        if w in names:
            return f"error: {w.title()} is already a companion's name; pick a different word"
        put("secret_word", w)
    if enabled is not None:
        put("secret_enabled", bool(enabled))
    apply(app)
    return ""


def set_mic_mode(app, mode: str) -> str:
    """ "push" (hold the key) or "open" (always listening; hold the key to mute). "" or an error."""
    if mode not in ("push", "open"):
        return "error: mode is push or open"
    app.cfg.setdefault("wake", {})["mic_mode"] = mode
    cb = getattr(app, "config_bridge", None)
    if cb is not None:
        def save():
            cb.notify("wake.mic_mode")
            cb._save.start()
        try:
            app.ui(save)
        except Exception:  # noqa: BLE001
            pass
    apply(app)
    return ""


def prompt_line(app) -> str:
    w = wcfg(app.cfg)
    mic = ("Microphone: always open (everything the user says is for you; holding the key mutes)."
           if w["mic_mode"] == "open" else "Microphone: hold the key to talk.")
    mic += " They can switch by asking you (set_mic_mode) or in Settings > Calling."
    return mic + " " + _word_line(w)


def _word_line(w) -> str:
    if w["secret_enabled"] and w["secret_word"]:
        return (f"Wake word: the user can say \"{w['secret_word']}\" instead of holding the key (alone, then the request; "
                f"or \"{w['secret_word']}, <request>\"). If they ask, tell them the word; they can change it by asking "
                "you (set_wake_word) or in Settings > Calling.")
    return "Wake word: off. The user can turn one on by asking you (set_wake_word) or in Settings > Calling."


def _tool_set_wake_word(args, ctx):
    app = ctx["app"]
    on = args.get("enabled")
    word = args.get("word")
    err = set_secret_word(app, word if word else None, None if on is None else bool(on))
    if err:
        return err
    w = wcfg(app.cfg)
    if not w["secret_enabled"]:
        return "OK: the wake word is off"
    return f"OK: the wake word is now \"{w['secret_word']}\" (listening on this PC)"


def setup(app):
    lst = ensure(app)
    app.cfg.setdefault("wake", {})
    register_ui(app)
    try:
        from .tools import Tool
        app.tools.register(Tool(
            "set_wake_word", "change the word the user says to wake you (instead of holding the key), or turn it "
            "on/off. Tell them the new word after", '{"word"?: str, "enabled"?: bool}', "safe", _tool_set_wake_word))
        app.tools.register(Tool(
            "set_mic_mode", "switch the microphone: open = always listening, the user just talks (holding the key "
            "mutes); push = hold the key to talk", '{"mode": "open|push"}', "safe",
            lambda args, ctx: set_mic_mode(ctx["app"], str(args.get("mode", "")).lower())
            or f"OK: microphone is now {'always open' if open_mic(ctx['app'].cfg) else 'hold-to-talk'}"))
        app.add_prompt_extra(lambda: prompt_line(app))
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    sp = getattr(app, "speaker", None)
    if sp is not None and hasattr(sp, "before_play"):
        from .audio import ClearVoice
        cv = ClearVoice(lambda: app.cfg, sp)
        sp.before_play, sp.after_line = cv.before_play, cv.after_line
        app.clear_voice = cv      # the poll loop's safety net (ClearVoice.tick)

    def on_fx(ev):
        if ev.get("event") == "tray_wake":
            set_enabled(app, bool(ev.get("on", not wcfg(app.cfg)["enabled"])))
    app.on_fx_event(on_fx)
    try:
        app.config_bridge.add_hook("wake.enabled", lambda key: apply(app))
        app.config_bridge.add_hook("wake.secret_enabled", lambda key: apply(app))
        app.config_bridge.add_hook("wake.secret_word", lambda key: apply(app))
        app.config_bridge.add_hook("wake.mic_mode", lambda key: apply(app))
        app.config_bridge.add_hook("audio.input_device", lambda key: lst.restart_device())
    except Exception:  # noqa: BLE001
        pass
    apply(app)


def shutdown(app):
    lst = getattr(app, "wake", None)
    if lst is not None:
        lst.stop()
        lst.store.save()
