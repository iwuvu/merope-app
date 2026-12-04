"""Overlay sounds: the pencil scratch and Merope's earcons, synthesized with numpy (no audio files).

Earcons are small glass-bell chimes tuned to B major pentatonic (B, C#, D#, F#, G#), because Merope is a B-type
star. Every cue is under 0.6 s and quiet. A tiny mixer sums overlapping sounds into one output stream, which is
opened on demand and closed again after a second of silence.
"""
import threading

import numpy as np

SR = 44100
NOTE = {  # Hz, B major pentatonic around B5
    "B5": 987.77, "C#6": 1108.73, "D#6": 1244.51, "F#6": 1479.98, "G#6": 1661.22,
    "B6": 1975.53, "C#7": 2217.46, "D#7": 2489.02, "F#5": 739.99, "G#5": 830.61,
}

# name -> list of (note, start s, length s, gain). Shapes, not melodies: up = opening/arriving, down = closing.
EARCONS = {
    "agent-launch": [("F#5", 0.0, 0.32, 0.7), ("B5", 0.07, 0.34, 0.8), ("F#6", 0.14, 0.38, 0.6)],
    "agent-done": [("D#6", 0.0, 0.3, 0.6), ("F#6", 0.09, 0.3, 0.65), ("B6", 0.18, 0.4, 0.75)],
    "agent-needs-you": [("G#6", 0.0, 0.26, 0.75), ("G#6", 0.2, 0.34, 0.6)],
    "agent-close": [("B6", 0.0, 0.26, 0.55), ("F#6", 0.09, 0.3, 0.6), ("B5", 0.18, 0.36, 0.55)],
    "text-open": [("B6", 0.0, 0.22, 0.45), ("F#6", 0.0, 0.22, 0.25)],
    "text-send": [("F#6", 0.0, 0.14, 0.45), ("B6", 0.05, 0.24, 0.55)],
    "text-receive": [("B6", 0.0, 0.2, 0.5), ("G#6", 0.08, 0.3, 0.55)],
    "question": [("F#6", 0.0, 0.24, 0.6), ("C#7", 0.12, 0.36, 0.55)],
    "skill-up": [("B5", 0.0, 0.2, 0.5), ("D#6", 0.05, 0.2, 0.5), ("F#6", 0.1, 0.22, 0.55), ("B6", 0.15, 0.36, 0.6)],
    "skill-down": [("B6", 0.0, 0.2, 0.5), ("F#6", 0.05, 0.2, 0.5), ("D#6", 0.1, 0.22, 0.5), ("B5", 0.15, 0.36, 0.55)],
    "reveal": "sparkle",
    # the task ring's completion glow (fx_tasks.py): two quick soft bells, ~0.28 s
    "glow": [("F#6", 0.0, 0.2, 0.5), ("B6", 0.06, 0.22, 0.55)],
    # name calling (merope/wake.py): a soft rising fifth, "I'm listening"
    "wake": [("B5", 0.0, 0.24, 0.42), ("F#6", 0.07, 0.34, 0.5)],
    # voice hand-off (Grok's status chimes, merope/results.py): a job was handed off, its result is about to be
    # spoken, it needs your decision, it failed. Language-free, so they work with the screen off.
    "task-sent": [("B5", 0.0, 0.14, 0.5)],                                     # one soft blip
    "result-arriving": [("D#6", 0.0, 0.24, 0.6), ("B6", 0.1, 0.38, 0.65)],    # up: something arrives
    "needs-decision": [("C#6", 0.0, 0.18, 0.6), ("C#6", 0.17, 0.3, 0.55)],    # the same note twice: your turn
    "error": [("D#6", 0.0, 0.24, 0.55), ("F#5", 0.12, 0.4, 0.6)],             # a falling sixth
}
PEAK = 0.11      # earcon peak level (quiet)
GAIN = {"task-sent": 0.6, "result-arriving": 0.85, "needs-decision": 0.85, "error": 0.8}   # quieter than PEAK
MAX_S = 0.58     # every cue ends before 0.6 s


def _bell(freq, dur, gain):
    """Glass-bell partials (slightly inharmonic) with a 3 ms attack and exponential decay."""
    n = int(SR * dur)
    t = np.arange(n, dtype=np.float32) / SR
    out = np.zeros(n, np.float32)
    for ratio, amp, decay in ((1.0, 1.0, 7.0), (2.01, 0.32, 11.0), (2.76, 0.16, 15.0), (5.4, 0.06, 24.0)):
        f = freq * ratio
        if f > SR / 2.2:
            continue
        out += amp * np.exp(-decay * t) * np.sin(2 * np.pi * f * t + ratio)
    out *= np.minimum(1.0, t / 0.003)
    out *= np.minimum(1.0, (t[-1] - t) / 0.02 + 1e-3)  # tail ramp to zero, no click
    return out * gain


def synth(name: str) -> np.ndarray | None:
    spec = EARCONS.get(name)
    if spec is None:
        return None
    if spec == "sparkle":  # "reveal": a short shower of high pentatonic bells, deterministic
        rng = np.random.default_rng(23)
        pool = ["F#6", "G#6", "B6", "C#7", "D#7"]
        spec = [(pool[int(rng.integers(len(pool)))], 0.035 * i + float(rng.uniform(0, 0.015)), 0.22,
                 0.55 - 0.04 * i) for i in range(8)]
    total = min(MAX_S, max(s + d for _, s, d, _ in spec))
    buf = np.zeros(int(SR * total) + 1, np.float32)
    for note, start, dur, gain in spec:
        i0 = int(start * SR)
        if i0 >= buf.size:
            continue
        b = _bell(NOTE[note], min(dur, total - start), gain)
        buf[i0:i0 + b.size] += b[:buf.size - i0]
    fade = int(0.03 * SR)
    buf[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    # a touch of warmth: one-pole low-pass
    y = np.empty_like(buf)
    acc = 0.0
    a = 0.55
    for i in range(0, buf.size, 1):  # short buffers; plain loop is fine (~25k samples)
        acc += a * (buf[i] - acc)
        y[i] = acc
    return (y * (PEAK * GAIN.get(name, 1.0) / (np.abs(y).max() + 1e-6))).astype(np.float32)


class Mixer:
    """Sums overlapping one-shot buffers into one mono output stream (opened lazily, closed when idle)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.voices: list = []  # [buffer, position]
        self.stream = None
        self.idle_blocks = 0
        self.device = None  # sounddevice output index (None = the Windows default)
        try:
            import sounddevice as sd
            self.sd = sd
            self.ok = True
        except Exception:  # noqa: BLE001
            self.sd, self.ok = None, False

    def play(self, buf: np.ndarray):
        if not self.ok or buf is None or not buf.size:
            return
        with self.lock:
            self.voices.append([buf, 0])
            if self.stream is None or not self.stream.active:
                try:
                    if self.stream is not None:
                        self.stream.close()
                    self.idle_blocks = 0
                    try:
                        self.stream = self.sd.OutputStream(samplerate=SR, channels=1, dtype="float32",
                                                           blocksize=1024, callback=self._cb, device=self.device)
                    except Exception:  # noqa: BLE001 - the chosen device is gone: use the default one
                        if self.device is None:
                            raise
                        self.stream = self.sd.OutputStream(samplerate=SR, channels=1, dtype="float32",
                                                           blocksize=1024, callback=self._cb)
                    self.stream.start()
                except Exception:  # noqa: BLE001
                    self.stream = None
                    self.voices.clear()

    def _cb(self, out, frames, _time, _status):
        out.fill(0)
        with self.lock:
            keep = []
            for v in self.voices:
                buf, pos = v
                n = min(frames, buf.size - pos)
                out[:n, 0] += buf[pos:pos + n]
                v[1] = pos + n
                if v[1] < buf.size:
                    keep.append(v)
            self.voices = keep
            if keep:
                self.idle_blocks = 0
            else:
                self.idle_blocks += 1
                if self.idle_blocks > SR // 1024:  # ~1 s of silence: let the device go
                    raise self.sd.CallbackStop
        np.clip(out, -1, 1, out=out)


class Sounds:
    def __init__(self):
        self.mixer = Mixer()
        self.pen_enabled = self.mixer.ok
        self.earcons_enabled = self.mixer.ok
        self.volume = 1.0
        self._cache: dict = {}

    def set_device(self, name: str | None):
        """Play the overlay's sounds on this output device (a name from Settings; "" = the Windows default)."""
        idx = None
        if name:
            try:
                from .audio import resolve_device
                idx = resolve_device(name, "output", self.mixer.sd)
            except Exception:  # noqa: BLE001
                idx = None
        if idx != self.mixer.device:
            with self.mixer.lock:
                self.mixer.device = idx
                if self.mixer.stream is not None:
                    try:
                        self.mixer.stream.close()
                    except Exception:  # noqa: BLE001
                        pass
                    self.mixer.stream = None

    def glow(self):
        """The completion-glow chime; several glows within 0.5 s make just one sound."""
        import time
        now = time.monotonic()
        if now - getattr(self, "_glow_t", -9.0) < 0.5:
            return
        self._glow_t = now
        self.earcon("glow")

    def earcon(self, name: str):
        if not self.earcons_enabled or self.volume <= 0:
            return
        threading.Thread(target=self._earcon, args=(name,), daemon=True).start()

    def _earcon(self, name):
        buf = self._cache.get(name)
        if buf is None:
            buf = synth(name)
            if buf is None:
                return
            self._cache[name] = buf
        self.mixer.play(buf * self.volume if self.volume != 1.0 else buf)

    def pen(self, seconds, loud=0.08):
        if self.pen_enabled:
            threading.Thread(target=self._pen, args=(seconds, loud), daemon=True).start()

    def _pen(self, seconds, loud):
        n = int(SR * min(seconds, 2.0))
        if n < 400:
            return
        rng = np.random.default_rng()
        noise = rng.standard_normal(n).astype(np.float32)
        hp = np.diff(noise, prepend=0.0)
        lp = np.convolve(hp, np.ones(6, np.float32) / 6, mode="same")
        t = np.arange(n) / SR
        grain = 0.65 + 0.35 * np.sin(2 * np.pi * (11 + 6 * rng.random()) * t) ** 2
        env = np.minimum(1.0, t / 0.03) * np.minimum(1.0, (t[-1] - t) / 0.08)
        out = lp * grain * env
        self.mixer.play((out * loud * self.volume / (np.abs(out).max() + 1e-6)).astype(np.float32))
