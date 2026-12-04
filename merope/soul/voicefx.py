"""Character voices on Kokoro (free, local): blended voice styles, a pitch shift that keeps the tempo, and small
room effects. Numpy only.

A voice spec (soul/characters.py "voice"):
    {"blend": {"bm_george": 0.6, "am_onyx": 0.4}, "speed": 0.92, "pitch": -1.5, "fx": "hall", "desc": "..."}

    style(kokoro, blend)        weighted sum of Kokoro style vectors (cached)
    synth_speed(speed, pitch)   Kokoro speed to synthesize at, so the pitch shift keeps the requested tempo
    pitch(audio, semitones)     resample: f = 2**(st/12); the clip gets 1/f longer and f higher in pitch
    fx(audio, sr, kind)         echo | hall | room | shimmer | none
"""
import numpy as np

_styles: dict = {}


def style(kokoro, blend: dict):
    key = tuple(sorted((str(k), round(float(w), 3)) for k, w in blend.items()))
    hit = _styles.get(key)
    if hit is not None:
        return hit
    total = sum(max(0.0, float(w)) for _, w in key) or 1.0
    vec = None
    for name, w in key:
        s = np.asarray(kokoro.get_voice_style(name), dtype=np.float32) * (max(0.0, w) / total)
        vec = s if vec is None else vec + s
    _styles[key] = vec
    return vec


def ratio(semitones: float) -> float:
    return float(2.0 ** (float(semitones or 0) / 12.0))


def synth_speed(speed: float, semitones: float) -> float:
    """Resampling by f slows the clip by f, so synthesize f times faster."""
    return max(0.5, min(2.0, float(speed or 1.0) * ratio(semitones)))


def pitch(audio: np.ndarray, semitones: float) -> np.ndarray:
    f = ratio(semitones)
    if abs(f - 1.0) < 1e-3 or audio.size < 2:
        return audio
    n = max(2, int(round(audio.size / f)))
    x = np.linspace(0, audio.size - 1, n, dtype=np.float64)
    return np.interp(x, np.arange(audio.size), audio).astype(np.float32)


def _lowpass(a: np.ndarray, k: float) -> np.ndarray:
    """A moving-average low-pass (smaller k = darker), vectorised: a few ms per line."""
    n = max(1, int(round(1.0 / max(k, 0.05))))
    if n == 1:
        return a
    return np.convolve(a, np.ones(n, dtype=np.float32) / n, mode="same").astype(np.float32)


def _taps(a, sr, taps, tail_s):
    out = np.zeros(a.size + int(sr * tail_s), dtype=np.float32)
    out[:a.size] += a
    for delay_s, gain in taps:
        d = int(sr * delay_s)
        out[d:d + a.size] += a * gain
    return out


def fx(audio: np.ndarray, sr: int, kind: str | None) -> np.ndarray:
    a = np.asarray(audio, dtype=np.float32)
    if not kind or kind == "none" or a.size == 0:
        return a
    if kind == "echo":        # calm and eerie: a soft, darker repeating echo
        dark = _lowpass(a, 0.25)
        out = _taps(dark, sr, [(0.14, 0.32), (0.28, 0.18), (0.42, 0.09)], 0.5)
        out[:a.size] += a - dark          # the voice itself stays clear; only the echoes are darker
    elif kind == "hall":      # authority: early reflections of a big stone room
        out = _taps(a, sr, [(0.023, 0.22), (0.041, 0.18), (0.067, 0.14), (0.11, 0.10), (0.17, 0.06)], 0.25)
    elif kind == "room":      # gentle: a small warm room
        out = _taps(_lowpass(a, 0.5), sr, [(0.012, 0.15), (0.027, 0.10), (0.045, 0.06)], 0.08)
        out[:a.size] = out[:a.size] * 0.4 + a * 0.75
    elif kind == "shimmer":   # starry: a faint, short, bright echo
        out = _taps(a, sr, [(0.06, 0.10), (0.12, 0.06), (0.18, 0.03)], 0.22)
    else:
        return a
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    return (out / peak * 0.95).astype(np.float32) if peak > 0.98 else out.astype(np.float32)
