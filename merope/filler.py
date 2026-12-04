"""Instant first sound and backchannels (Sesame-style conversation, TODO-next "Next" 3).

First sound: right after the user stops talking (key let go, second tap, quiet after a tap, a called name), a short
cached clip in the active voice ("mm", "okay", "hmm, let me see") plays while the model thinks. It is skipped when the
first real line is ready within FIRST_WAIT_S (~600 ms), when the turn was cancelled or came back empty, and the same
clip never plays twice in a row. A real line that arrives while it plays is scheduled right after it (tts.Mixer).

Backchannels: in the user's long pauses a quiet "mhm", at most once per BC_GAP_S (~8 s), never while they are
speaking. Only where a long monologue happens: the always-open mic (wake mic_mode "open") and a long push-to-talk hold.
Never in tap mode (the clip would reach the mic and keep the recording from ending on silence).

The clips: VoiceCache renders each phrase once per voice and engine (Kokoro / Edge / ElevenLabs through
tts.Speaker.render) and keeps them in data/voice_cache/<engine-voice>/ (float32 .npy + meta.json), so later runs
play them with no synthesis at all. ElevenLabs pays for a few characters once per voice.

config "voice": {"first_sound": true, "backchannels": false}. Settings > Voice has both rows.
"""
import hashlib
import json
import random
import re
import threading
import time
import traceback
from pathlib import Path

import numpy as np

DEFAULTS = {"first_sound": True, "backchannels": False}
FIRST_WAIT_S = 0.6       # the first real line ready within this: no filler
FILLER_GAIN = 0.9
PHRASES = {               # clip name -> what is said
    "mm": "Mm.",
    "okay": "Okay.",
    "let_me_see": "Hmm, let me see.",
    "right": "Right, okay.",
    "mhm": "Mhm.",
}
FIRST = ("mm", "okay", "let_me_see", "right")
BACK = ("mhm", "mm")
BC_GAP_S = 8.0            # at most one backchannel per this long
BC_PAUSE = (0.7, 1.4)     # a pause this long (seconds of quiet after speech) gets the "mhm"
BC_SPEECH_S = 1.5         # the user has said at least this much since the last one
BC_HOLD_S = 4.0           # a push-to-talk hold counts as long after this
BC_GAIN = 0.45            # quiet
BC_DEAF_S = 0.8           # frames this soon after our own "mhm" are ignored (its echo in the mic)
THINKING = ("transcribing", "thinking")


def fcfg(cfg: dict) -> dict:
    v = (cfg or {}).get("voice") if isinstance((cfg or {}).get("voice"), dict) else {}
    return {k: (v.get(k) if v.get(k) is not None else d) for k, d in DEFAULTS.items()}


def default_dir() -> Path:
    from .config import ROOT
    return ROOT / "data" / "voice_cache"


def voice_key(speaker, voice=None) -> str:
    """Which engine and voice a clip for `voice` (None = the speaker's default) would be spoken in. "" = no cache
    (the Windows/macOS system voice: it can't render to a clip)."""
    if speaker is None:
        return ""
    engine = str(getattr(speaker, "engine", "") or "")
    speed = round(float(getattr(speaker, "speed", 1.0) or 1.0), 2)
    has_kokoro = getattr(speaker, "kokoro", None) is not None
    if isinstance(voice, dict):
        if not has_kokoro:
            return ""
        h = hashlib.sha1(json.dumps(voice, sort_keys=True, default=str).encode()).hexdigest()[:10]
        return f"kokoro-fx:{h}:{speed}"
    from . import tts
    plain = voice if isinstance(voice, str) and voice else ""
    if engine == "eleven":
        try:
            from . import eleven
            if plain and eleven.is_voice(plain):
                return f"eleven:{plain}:{speed}"
        except Exception:  # noqa: BLE001
            pass
        if not plain or not has_kokoro:
            return f"eleven:{getattr(speaker, 'eleven_voice', '') or 'default'}:{speed}"
    if engine in ("edge", "eleven"):
        if plain and tts.is_edge_voice(plain):
            return f"edge:{plain}:{speed}"
        if not plain or not has_kokoro:
            return f"edge:{getattr(speaker, 'edge_voice', '')}:{speed}"
    if has_kokoro:
        return f"kokoro:{plain or getattr(speaker, 'voice', '')}:{speed}"
    return ""


def _slug(key: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9]+", "-", key).strip("-")[:48]
    return f"{base}-{hashlib.sha1(key.encode()).hexdigest()[:8]}"


class VoiceCache:
    """name -> (samples float32, sr) for one voice key; renders what is missing once, on a thread."""

    def __init__(self, root=None):
        self.root = Path(root) if root is not None else default_dir()
        self.mem = {}             # key -> {name: (samples, sr)}
        self._busy = set()
        self._lock = threading.Lock()

    def folder(self, key: str) -> Path:
        return self.root / _slug(key)

    def load(self, key: str) -> dict:
        with self._lock:
            if key in self.mem:
                return self.mem[key]
        clips = {}
        d = self.folder(key)
        try:
            meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
            if meta.get("key") == key:
                for name, sr in (meta.get("clips") or {}).items():
                    f = d / f"{name}.npy"
                    if name in PHRASES and f.exists():
                        clips[name] = (np.load(f).astype(np.float32), int(sr))
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        with self._lock:
            self.mem[key] = clips
        return clips

    def get(self, key: str, name: str):
        return self.load(key).get(name) if key else None

    def ready(self, key: str, names=FIRST) -> bool:
        clips = self.load(key) if key else {}
        return bool(key) and all(n in clips for n in names)

    def ensure(self, speaker, voice=None, threaded=True) -> str:
        """Render the missing clips for this voice (once; on a thread). Returns the voice key."""
        key = voice_key(speaker, voice)
        if not key:
            return ""
        clips = self.load(key)
        missing = [n for n in PHRASES if n not in clips]
        if not missing:
            return key
        with self._lock:
            if key in self._busy:
                return key
            self._busy.add(key)

        def work():
            try:
                self._render(speaker, voice, key, missing)
            finally:
                with self._lock:
                    self._busy.discard(key)
        if threaded:
            threading.Thread(target=work, daemon=True, name="voice-cache").start()
        else:
            work()
        return key

    def _render(self, speaker, voice, key, names):
        d = self.folder(key)
        persist = True
        for name in names:
            try:
                audio = speaker.render(PHRASES[name], voice=voice)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                audio = None
            if audio is None:
                continue
            if key.startswith("eleven:") and not getattr(speaker, "eleven_ok", True):
                persist = False    # ElevenLabs failed and another engine spoke: keep it for now, don't store it
            if key.startswith("edge:") and not getattr(speaker, "edge_ok", True):
                persist = False
            samples, sr = np.asarray(audio[0], np.float32).reshape(-1), int(audio[1])
            samples = trim(samples, sr)
            with self._lock:
                self.mem.setdefault(key, {})[name] = (samples, sr)
            if persist:
                try:
                    d.mkdir(parents=True, exist_ok=True)
                    np.save(d / f"{name}.npy", samples)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    persist = False
        if persist:
            with self._lock:
                have = {n: sr for n, (_s, sr) in self.mem.get(key, {}).items()}
            try:
                (d / "meta.json").write_text(json.dumps({"key": key, "clips": have, "made": time.time()}, indent=1),
                                             encoding="utf-8")
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        print(f"[filler] voice cache ready: {key}", flush=True)


def trim(samples: np.ndarray, sr: int, floor: float = 0.01, pad_s: float = 0.03) -> np.ndarray:
    """Cut the silence before and after a clip (an "mm" must start at once)."""
    if samples.size == 0:
        return samples
    loud = np.flatnonzero(np.abs(samples) >= floor)
    if loud.size == 0:
        return samples
    pad = int(pad_s * sr)
    return samples[max(0, loud[0] - pad):min(samples.size, loud[-1] + pad + 1)].astype(np.float32)


def pick(names, last: str | None, rng=random) -> str:
    """A clip name from names, never `last` again (unless it is the only one)."""
    pool = [n for n in names if n != last] or list(names)
    return rng.choice(pool)


def _voice_for(app):
    """The voice the lead companion speaks in now (what App._say_as would use)."""
    try:
        from .companions import ensure
        comp = ensure(app)
        key = comp.lead()
        soul = getattr(app, "soul", None)
        if soul is not None:
            spec = soul.voice_spec(key or "merope")
            if spec:
                return spec
        p = comp.persona(key)
        return (p or {}).get("voice") or None
    except Exception:  # noqa: BLE001
        return None


def play_clip(speaker, clip, gain=1.0, text="") -> bool:
    """Schedule a cached clip on the speaker's mixer (a real line queued after it plays right after it). The words go
    into speaker.recent, so the name listener and barge-in take the clip coming back through the mic as her echo."""
    mx = getattr(speaker, "mixer", None)
    if mx is None or clip is None:
        return False
    samples, sr = clip
    vol = float(getattr(speaker, "volume", 1.0) or 1.0) * float(gain)
    try:
        mx.schedule(np.clip(np.asarray(samples, np.float32) * vol, -1, 1), sr)
    except Exception as e:  # noqa: BLE001
        print(f"[filler] {e}", flush=True)
        return False
    if text:
        try:
            speaker.recent = (list(getattr(speaker, "recent", None) or []) + [(time.time(), text)])[-6:]
        except Exception:  # noqa: BLE001
            pass
    return True


class Filler:
    def __init__(self, app, cache=None, timer=None, voice_fn=None, rng=None, clock=time.time):
        self.app = app
        self.cache = cache or VoiceCache()
        self.timer = timer or self._thread_timer
        self.voice_fn = voice_fn or (lambda: _voice_for(app))
        self.rng = rng or random.Random()
        self.clock = clock
        self.state = "idle"
        self.token = 0
        self.last = None          # the last clip played (never twice in a row)
        self.last_back = None
        self.played = []          # names played (log / tests)
        self.bc_at = 0.0          # when the last backchannel played
        self._lock = threading.Lock()
        self._bc_reset()
        self.ep = None
        self._hub = self._tok = None
        self._recording = False
        self._rec_t0 = 0.0
        self._stop = threading.Event()

    @staticmethod
    def _thread_timer(delay, fn):
        t = threading.Timer(delay, fn)
        t.daemon = True
        t.start()
        return t

    @property
    def cfg(self) -> dict:
        """The voice settings, each also behind its kill switch (merope/flags.py: filler, backchannels)."""
        from . import flags
        app_cfg = getattr(self.app, "cfg", {}) or {}
        c = fcfg(app_cfg)
        c["first_sound"] = bool(c["first_sound"]) and flags.on(app_cfg, "filler")
        c["backchannels"] = bool(c["backchannels"]) and flags.on(app_cfg, "backchannels")
        return c

    @property
    def speaker(self):
        return getattr(self.app, "speaker", None)

    def on_state(self, state="", **_):
        self.state = state or ""

    def warm(self, threaded=True):
        """Render this voice's clips now (setup, and after the voice changes)."""
        sp = self.speaker
        if sp is not None and hasattr(sp, "render"):
            return self.cache.ensure(sp, self.voice_fn(), threaded=threaded)
        return ""

    # ---- first sound
    def arm(self):
        if not self.cfg["first_sound"]:
            return
        with self._lock:
            self.token += 1
            tok = self.token
        self.timer(FIRST_WAIT_S, lambda: self.fire(tok))

    def disarm(self):
        with self._lock:
            self.token += 1

    def _busy_speaking(self) -> bool:
        sp = self.speaker
        if sp is None:
            return True
        if getattr(sp, "playing", False):
            return True
        try:
            if sp.queued_texts():
                return True        # the first real line is ready (synthesizing or about to play)
        except Exception:  # noqa: BLE001
            pass
        mx = getattr(sp, "mixer", None)
        return bool(mx is not None and not mx.idle())

    def fire(self, tok) -> str | None:
        """FIRST_WAIT_S after the user stopped: play a filler if the answer isn't there yet. Returns the clip name."""
        with self._lock:
            if tok != self.token:
                return None
            self.token += 1       # once per turn
        if self.state not in THINKING or self._busy_speaking():
            return None
        rec = getattr(self.app, "recorder", None)
        if rec is not None and getattr(rec, "_stream", None):
            return None            # they started talking again
        sp = self.speaker
        key = voice_key(sp, self.voice_fn())
        if not self.cache.ready(key):
            self.warm()
            return None
        name = pick(FIRST, self.last, self.rng)
        if not play_clip(sp, self.cache.get(key, name), FILLER_GAIN, PHRASES[name]):
            return None
        self.last = name
        self.played.append(name)
        print(f"[filler] {PHRASES[name]!r}", flush=True)
        return name

    # ---- backchannels
    def _bc_reset(self):
        self._spoken_since = 0.0      # speech seconds since the last backchannel
        self._pause_done = False      # this pause already got one
        self._deaf_until = 0.0

    def _new_ep(self):
        from .taptalk import EndPointer
        return EndPointer(vad=None, silence_s=1e9, max_s=1e9, vad_fn=_bc_vad)

    def on_ptt(self, down=False, **_):
        self._recording = bool(down)
        self._rec_t0 = self.clock()
        self.ep = self._new_ep() if down else None
        self._bc_reset()

    def _long_hold(self) -> bool:
        return self._recording and getattr(self.app, "_tap", None) is None \
            and self.clock() - self._rec_t0 >= BC_HOLD_S

    def feed(self, block, source="ptt"):
        """Audio from a held recording (source "ptt") or the open mic ("open")."""
        if not self.cfg["backchannels"]:
            return None
        if source == "ptt" and not self._recording:
            return None
        if self.ep is None:
            self.ep = self._new_ep()
        before = self.ep.speech_frames
        if self.clock() < self._deaf_until:
            return None
        self.ep.push(block)
        if self.ep.speech_frames > before:
            self._spoken_since += (self.ep.speech_frames - before) * (512 / 16000)
        if self.ep.speaking:
            self._pause_done = False
            return None
        return self.maybe_backchannel(source)

    def maybe_backchannel(self, source="ptt") -> str | None:
        ep = self.ep
        if ep is None or ep.speaking or self._pause_done:
            return None
        if not (BC_PAUSE[0] <= ep.pause_s <= BC_PAUSE[1]):
            return None
        if self._spoken_since < BC_SPEECH_S or self.clock() - self.bc_at < BC_GAP_S:
            return None
        if source == "ptt" and not self._long_hold():
            return None
        if source == "open" and self.state not in ("idle", "listening", ""):
            return None
        if self._busy_speaking():
            return None
        sp = self.speaker
        key = voice_key(sp, self.voice_fn())
        name = pick([n for n in BACK if self.cache.get(key, n) is not None] or BACK, self.last_back, self.rng)
        clip = self.cache.get(key, name)
        if clip is None:
            self.warm()
            return None
        if not play_clip(sp, clip, BC_GAIN, PHRASES[name]):
            return None
        self.last_back = name
        self.bc_at = self.clock()
        self._pause_done = True
        self._spoken_since = 0.0
        self._deaf_until = self.clock() + BC_DEAF_S
        self.played.append(name)
        print(f"[filler] backchannel {PHRASES[name]!r}", flush=True)
        return name

    # ---- the open mic (wake mic_mode "open"): listen on the shared stream while backchannels are on
    def poll(self):
        want = bool(self.cfg["backchannels"])
        if want:
            try:
                from .wake import open_mic
                want = open_mic(getattr(self.app, "cfg", {}) or {})
            except Exception:  # noqa: BLE001
                want = False
        from . import audio as A
        hub = A.shared()
        want = want and hub is not None and hub.running
        if want and self._tok is None:
            self._hub, self._tok = hub, hub.subscribe(lambda data, *a, **k: self.feed(data, "open"))
        elif not want and self._tok is not None:
            h, t = self._hub, self._tok
            self._hub = self._tok = None
            try:
                h.unsubscribe(t)
            except Exception:  # noqa: BLE001
                pass

    def _loop(self):
        while not self._stop.wait(1.0):
            try:
                self.poll()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="filler").start()

    def stop(self):
        self._stop.set()
        if self._tok is not None:
            try:
                self._hub.unsubscribe(self._tok)
            except Exception:  # noqa: BLE001
                pass
            self._hub = self._tok = None


_BCV = {"vad": None, "tried": False}


def _bc_vad():
    """A VAD of its own for backchannels (not shared with the tap end-pointer: they can run on different threads)."""
    if _BCV["vad"] is None and not _BCV["tried"]:
        _BCV["tried"] = True

        def load():
            try:
                from .wake import Vad
                _BCV["vad"] = Vad()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=load, daemon=True, name="bc-vad").start()
    return _BCV["vad"]


def setup(app):
    f = Filler(app)
    app.filler = f
    app.on("state", f.on_state)
    app.on("ptt", f.on_ptt)
    lst = getattr(app, "_rec_listeners", None)
    if lst is not None:
        lst.append(lambda block: f.feed(block, "ptt"))

    def warm_later():
        for _ in range(120):           # the speaker is made after the plugins on some starts
            if getattr(app, "speaker", None) is not None:
                break
            time.sleep(0.5)
        try:
            if f.cfg["first_sound"] or f.cfg["backchannels"]:
                f.warm(threaded=False)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    threading.Thread(target=warm_later, daemon=True, name="filler-warm").start()
    f.start()


def shutdown(app):
    f = getattr(app, "filler", None)
    if f is not None:
        f.stop()
