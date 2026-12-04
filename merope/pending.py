"""The user's unfinished request, kept on disk so a restart or crash never loses it.

  data/pending/request.json   {state, text, t, followed_up}: state is listening | transcribing | pending
  data/pending/speech.f32     the raw microphone audio (16 kHz mono float32), appended while the user talks
  data/pending/speaking.flag  touched about once a second while the user is speaking (restart.finish waits on it)

Flow: key down -> begin(); every mic block -> append_audio(); key up -> end_listening(); words known -> set_text();
the answer finished (or the user cancelled) -> clear(). Whatever is still there at the next start is an
unfinished request: recover(app) works out what was said and follows up with the user about it.
"""
import json
import os
import threading
import time

import numpy as np

from .config import ROOT

DIR = ROOT / "data" / "pending"
REQUEST = DIR / "request.json"
AUDIO = DIR / "speech.f32"
FLAG = DIR / "speaking.flag"
RATE = 16000
MAX_AGE_S = 6 * 3600     # an older leftover is not worth bringing up
FLAG_FRESH_S = 4.0       # the flag counts only while it keeps being touched
_lock = threading.Lock()
_fh = None
_last_touch = 0.0


def _write(rec: dict):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = REQUEST.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, REQUEST)


def load() -> dict | None:
    try:
        return json.loads(REQUEST.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _close():
    global _fh
    if _fh is not None:
        try:
            _fh.close()
        except OSError:
            pass
        _fh = None


def _rm(path):
    try:
        path.unlink()
    except OSError:
        pass


def begin():
    """The user starts talking: a fresh request, a fresh audio spool."""
    global _fh, _last_touch
    try:
        with _lock:
            _close()
            DIR.mkdir(parents=True, exist_ok=True)
            _fh = open(AUDIO, "wb")
            _write({"state": "listening", "text": "", "t": time.time()})
            _last_touch = 0.0
    except OSError:
        pass


def append_audio(block):
    """Called for every microphone block while the key is down (any thread)."""
    global _last_touch
    if _fh is None:
        return
    try:
        with _lock:
            if _fh is None:
                return
            _fh.write(np.asarray(block, dtype=np.float32).tobytes())
            _fh.flush()
        now = time.time()
        if now - _last_touch > 1.0:
            _last_touch = now
            FLAG.write_text(str(now), encoding="utf-8")
    except (OSError, ValueError):
        pass


def end_listening():
    """The key is up: the audio is complete, the words are not known yet."""
    with _lock:
        _close()
    _rm(FLAG)
    rec = load()
    if rec and rec.get("state") == "listening":
        rec["state"] = "transcribing"
        try:
            _write(rec)
        except OSError:
            pass


def set_text(text: str):
    """The request in words (transcribed speech, typed or called by name): from now on it is pending."""
    text = str(text or "").strip()
    if not text:
        return
    try:
        _write({"state": "pending", "text": text[:2000], "t": time.time()})
    except OSError:
        pass
    _rm(AUDIO)   # the words are safe; the audio is not needed any more


def clear():
    """Answered, or cancelled by the user: nothing is pending."""
    with _lock:
        _close()
    for f in (REQUEST, AUDIO, FLAG):
        _rm(f)


def user_speaking() -> bool:
    """True while some Merope process is recording the user (the flag is fresh)."""
    try:
        return time.time() - FLAG.stat().st_mtime < FLAG_FRESH_S
    except OSError:
        return False


def wait_until_quiet(max_s=90.0, poll=0.4) -> float:
    """Let a restart wait for the user to finish a sentence (returns the seconds waited)."""
    t0 = time.time()
    while user_speaking() and time.time() - t0 < max_s:
        time.sleep(poll)
    return time.time() - t0


def _transcribe_leftover(app) -> str:
    try:
        raw = np.frombuffer(AUDIO.read_bytes(), dtype=np.float32)
    except OSError:
        return ""
    if raw.size < RATE * 0.6 or getattr(app, "stt", None) is None:
        return ""
    try:
        return str(app.stt.transcribe(raw) or "").strip()
    except Exception:  # noqa: BLE001
        return ""


def recover(app) -> str | None:
    """At start-up: an unfinished request from before a restart or crash -> tell the user and offer to go on.
    Returns the request text it followed up on (None when nothing was pending)."""
    rec = load()
    if not rec:
        return None
    if time.time() - float(rec.get("t", 0)) > MAX_AGE_S or rec.get("followed_up"):
        clear()
        return None
    text = str(rec.get("text") or "").strip()
    if not text:
        text = _transcribe_leftover(app)
    if not text:
        if rec.get("state") in ("listening", "transcribing"):
            line = "I restarted while you were talking, and I lost what you said. Could you say it again?"
        else:
            clear()
            return None
    else:
        short = text if len(text) <= 140 else text[:137].rstrip() + "..."
        line = f'I was restarted before I could answer: "{short}". Shall I carry on with that?'
    rec["followed_up"] = True
    rec["text"] = text
    try:
        _write(rec)
    except OSError:
        pass
    _rm(AUDIO)
    try:
        app.log("sys", "Unfinished request from before the restart: " + (text or "(speech lost)"))
        app.speak(line)
    except Exception:  # noqa: BLE001
        pass
    return text or None
