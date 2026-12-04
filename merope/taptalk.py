"""Tap to talk: a quick tap of the push-to-talk key starts recording, the next tap stops and sends (TODO-next "Next" 1).

Holding the key still works exactly as before. The key layer reports a tap (hotkeys.HoldPTT.on_tap: down and up
before the hold delay, no other key, no mouse button) and App.toggle_talk() starts or finishes the recording. A
key that isn't a modifier (F8...) starts recording at once; App.on_release turns a press shorter than TAP_HOLD_S
into tap mode too, so a tap works for every key on Windows and macOS.

While tap mode records, an EndPointer reads the same audio blocks (Recorder.on_chunk) and stops the recording after
`tap_silence_s` (1.6 s) of quiet following speech, or after `tap_max_s` (60 s). Speech is the Silero VAD of
wake.py (wake.Vad, faster-whisper's bundled ONNX); until it is loaded, or without onnxruntime, a level threshold.

config "voice": {"tap_to_talk": true, "tap_silence_s": 1.6, "tap_max_s": 60}.
"""
import threading
import time
import traceback

import numpy as np

RATE = 16000
FRAME = 512
FRAME_S = FRAME / RATE
DEFAULTS = {"tap_to_talk": True, "tap_silence_s": 1.6, "tap_max_s": 60.0}
TAP_HOLD_S = 0.35      # a press shorter than this (key up within it) is a tap, not a hold
START_P = 0.5          # VAD probability that counts as speech
END_P = 0.35           # below this the user is pausing
SPEECH_MIN_S = 0.25    # this much speech before a pause can end the recording
ENERGY_SPEECH = 0.02   # the fallback without a VAD: RMS above this is speech


def tcfg(cfg: dict) -> dict:
    v = (cfg or {}).get("voice") if isinstance((cfg or {}).get("voice"), dict) else {}
    return {k: (v.get(k) if v.get(k) is not None else d) for k, d in DEFAULTS.items()}


def rms(x) -> float:
    x = np.asarray(x, np.float32)
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


_VAD = {"vad": None, "loading": False, "failed": False}
_VAD_LOCK = threading.Lock()


def shared_vad(load: bool = True):
    """The tap EndPointer's Silero VAD (one instance; one tap session at a time). Loaded on a thread the first time,
    so the audio callback never waits for onnxruntime; None until then."""
    with _VAD_LOCK:
        if _VAD["vad"] is not None or _VAD["failed"] or _VAD["loading"] or not load:
            return _VAD["vad"]
        _VAD["loading"] = True

    def _load():
        try:
            from .wake import Vad
            v = Vad()
            with _VAD_LOCK:
                _VAD["vad"] = v
        except Exception as e:  # noqa: BLE001
            with _VAD_LOCK:
                _VAD["failed"] = True
            print(f"[tap] no voice detector, using the level ({type(e).__name__}: {e})", flush=True)
        finally:
            with _VAD_LOCK:
                _VAD["loading"] = False
    threading.Thread(target=_load, daemon=True, name="tap-vad").start()
    return None


class EndPointer:
    """Audio blocks in; says when the user has finished. push(block) -> None | "silence" | "max".
    Also tracks speaking / pause_s / speech_s (backchannels read them)."""

    def __init__(self, vad=None, silence_s=1.6, max_s=60.0, vad_fn=None):
        self.vad = vad
        self.vad_fn = vad_fn          # () -> a VAD or None (picked up once it has loaded)
        self.silence_s, self.max_s = float(silence_s), float(max_s)
        self._pending = np.zeros(0, np.float32)
        self.frames = 0
        self.speech_frames = 0        # all speech so far
        self.silence_frames = 0       # quiet since the last speech frame
        self.speaking = False
        self.done = None

    @property
    def elapsed_s(self) -> float:
        return self.frames * FRAME_S

    @property
    def speech_s(self) -> float:
        return self.speech_frames * FRAME_S

    @property
    def pause_s(self) -> float:
        return self.silence_frames * FRAME_S if self.speech_frames else 0.0

    def _p(self, frame) -> float:
        if self.vad is None and self.vad_fn is not None:
            self.vad = self.vad_fn()
            if self.vad is not None and hasattr(self.vad, "reset"):
                self.vad.reset()
        if self.vad is not None:
            try:
                return float(self.vad(frame))
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                self.vad, self.vad_fn = None, None
        return 1.0 if rms(frame) >= ENERGY_SPEECH else 0.0

    def push(self, block):
        if self.done:
            return None
        x = np.asarray(block, np.float32).reshape(-1)
        if self._pending.size:
            x = np.concatenate([self._pending, x])
        n = len(x) // FRAME
        self._pending = x[n * FRAME:]
        for i in range(n):
            frame = x[i * FRAME:(i + 1) * FRAME]
            self.frames += 1
            p = self._p(frame)
            if p >= START_P or (self.speaking and p >= END_P):
                self.speaking = True
                self.speech_frames += 1
                self.silence_frames = 0
            else:
                self.speaking = False
                self.silence_frames += 1
            if self.speech_s >= SPEECH_MIN_S and self.silence_frames * FRAME_S >= self.silence_s:
                self.done = "silence"
            elif self.elapsed_s >= self.max_s:
                self.done = "max"
            if self.done:
                return self.done
        return None


class TapSession:
    """One tap-mode recording: feed() runs on the audio thread; on_done(reason) is called once (on its own thread)
    when the user went quiet ("silence") or time ran out ("max"). close() stops it without calling on_done."""

    def __init__(self, cfg: dict, on_done, vad=None, timer=None, threaded=True):
        c = tcfg(cfg)
        self.on_done = on_done
        self.threaded = threaded
        self.ep = EndPointer(vad=vad, silence_s=float(c["tap_silence_s"]), max_s=float(c["tap_max_s"]),
                             vad_fn=None if vad is not None else (lambda: shared_vad(load=False)))
        if vad is None:
            shared_vad()
        self.started = time.time()
        self._fired = False
        self._lock = threading.Lock()
        self._timer = None
        if timer is not False:      # the backstop if no audio arrives at all (a dead stream)
            t = (timer or threading.Timer)(float(c["tap_max_s"]) + 1.0, lambda: self._fire("max"))
            t.daemon = True
            t.start()
            self._timer = t

    def feed(self, block):
        r = self.ep.push(block)
        if r:
            self._fire(r)

    def _fire(self, reason):
        with self._lock:
            if self._fired:
                return
            self._fired = True
        self._cancel_timer()
        print(f"[tap] auto-stop ({reason}) after {self.ep.elapsed_s:.1f}s", flush=True)
        if self.threaded:   # never stop the recorder from inside its own audio callback
            threading.Thread(target=self.on_done, args=(reason,), daemon=True, name="tap-stop").start()
        else:
            self.on_done(reason)

    def _cancel_timer(self):
        t, self._timer = self._timer, None
        if t is not None:
            try:
                t.cancel()
            except Exception:  # noqa: BLE001
                pass

    def close(self):
        with self._lock:
            self._fired = True
        self._cancel_timer()


def setup(app):
    if tcfg(getattr(app, "cfg", {}) or {})["tap_to_talk"]:
        shared_vad()    # load the VAD now, so the first tap already ends on silence


def shutdown(app):
    tap = getattr(app, "_tap", None)
    if tap is not None:
        tap.close()
