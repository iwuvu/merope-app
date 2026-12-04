"""Cloud speech-to-text in front of the local Whisper, with failover (config stt.engine):

    auto        the first cloud engine with a key (groq, elevenlabs, openai), then this PC
    groq        Groq's Whisper large-v3 (free tier; key from console.groq.com, secret "groq")
    elevenlabs  ElevenLabs Scribe (free tier minutes; the same key(s) as the ElevenLabs voice, secret "elevenlabs")
    openai      OpenAI gpt-4o-transcribe (paid; secret "openai")
    local       only the Whisper on this PC (merope/stt.py)

A cloud engine that fails or runs out is skipped for a while (5 min; 1 h for a used-up quota or a bad key) and the next
one is tried; the local model always answers last. Names the user uses (WhatsApp names they confirmed, the sisters'
names, dictation words) are sent as a hint where the engine takes one, and close misspellings ("Lwarth") are put
back to the known name afterwards (merope/names.py). Audio only leaves the PC when a cloud key is set.
"""
import io
import json
import re
import threading
import time
import wave

import numpy as np

ENGINES = ("groq", "elevenlabs", "openai")
SECRETS = {"groq": "groq", "elevenlabs": "elevenlabs", "openai": "openai"}
TIMEOUT_S = 12
COOL_S = 300
COOL_QUOTA_S = 3600
NAMES = {"groq": "Groq Whisper large-v3", "elevenlabs": "ElevenLabs Scribe", "openai": "OpenAI gpt-4o-transcribe"}


def wav_bytes(audio: np.ndarray, rate: int = 16000) -> bytes:
    a = np.clip(np.asarray(audio, dtype=np.float32), -1, 1)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((a * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def _key(engine: str) -> str:
    try:
        from . import secrets
        k = secrets.get_key(SECRETS[engine]) or ""
    except Exception:  # noqa: BLE001
        k = ""
    return k.split()[0] if k.strip() else ""   # elevenlabs may hold several keys (space separated): any one works


def _keys(engine: str) -> list:
    try:
        from . import secrets
        return (secrets.get_key(SECRETS[engine]) or "").split()
    except Exception:  # noqa: BLE001
        return []


class QuotaError(RuntimeError):
    pass


def _post(url, headers, files, data, http=None):
    import requests
    r = (http or requests).post(url, headers=headers, files=files, data=data, timeout=TIMEOUT_S)
    if r.status_code in (401, 402, 403, 429):
        raise QuotaError(f"{r.status_code}: {r.text[:160]}")
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code}: {r.text[:160]}")
    return r


def call(engine: str, audio, key: str, language=None, prompt="", http=None) -> str:
    wav = wav_bytes(audio)
    if engine == "groq":
        data = {"model": "whisper-large-v3", "response_format": "json", "temperature": "0"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:800]
        r = _post("https://api.groq.com/openai/v1/audio/transcriptions", {"Authorization": f"Bearer {key}"},
                  {"file": ("speech.wav", wav, "audio/wav")}, data, http)
        return str(r.json().get("text") or "").strip()
    if engine == "openai":
        data = {"model": "gpt-4o-transcribe", "response_format": "json"}
        if language:
            data["language"] = language
        if prompt:
            data["prompt"] = prompt[:800]
        r = _post("https://api.openai.com/v1/audio/transcriptions", {"Authorization": f"Bearer {key}"},
                  {"file": ("speech.wav", wav, "audio/wav")}, data, http)
        return str(r.json().get("text") or "").strip()
    if engine == "elevenlabs":
        data = {"model_id": "scribe_v1", "tag_audio_events": "false"}
        if language:
            data["language_code"] = language
        r = _post("https://api.elevenlabs.io/v1/speech-to-text", {"xi-api-key": key},
                  {"file": ("speech.wav", wav, "audio/wav")}, data, http)
        return str(r.json().get("text") or "").strip()
    raise ValueError(engine)


# ------------------------------------------------------------------------------------------------ names
def known_names(app=None) -> list:
    out = []
    try:
        from .macros import whatsapp
        out += [k for k in whatsapp.aliases() if k and not re.search(r"[؀-ۿ]", k)]
    except Exception:  # noqa: BLE001
        pass
    try:
        comp = getattr(app, "companions", None)
        out += [p.get("name", "") for p in (getattr(comp, "all", lambda: [])() or [])]
    except Exception:  # noqa: BLE001
        pass
    try:
        out += list(((getattr(app, "cfg", None) or {}).get("dictation") or {}).get("words") or [])[:40]
    except Exception:  # noqa: BLE001
        pass
    out = ["Merope"] + [str(n).strip() for n in out if str(n).strip()]
    return list(dict.fromkeys(n.title() if n.islower() else n for n in out))[:60]


def fix_names(text: str, names_list) -> str:
    """'Lwarth' -> 'Alwarith' when the user confirmed that name before (same sound skeleton)."""
    if not text or not names_list:
        return text
    from . import names as N
    latin = [n for n in names_list if not N.is_arabic(n) and len(n) >= 4]

    def sub(m):
        w = m.group(0)
        if len(w) < 4 or any(w.lower() == n.lower() for n in latin):
            return w
        best = [n for n in latin if N.same(w, n) >= 1]
        return best[0] if len(best) == 1 else w
    return re.sub(r"[A-Za-z][A-Za-z'-]{3,}", sub, text)


# ------------------------------------------------------------------------------------------------ the wrapper
class CloudSTT:
    """Looks like stt.Transcriber (transcribe(audio, initial_prompt), language, desc, model) for every caller."""

    def __init__(self, local, cfg_fn, app=None, call_fn=call, key_fn=_key, clock=time.monotonic):
        self.local = local
        self.cfg_fn = cfg_fn
        self.app = app
        self.call = call_fn
        self.key = key_fn
        self.clock = clock
        self.cool: dict = {}
        self.last = ""
        self._lock = threading.Lock()

    # pass-throughs the rest of the app uses
    @property
    def language(self):
        return getattr(self.local, "language", None)

    @language.setter
    def language(self, v):
        if self.local is not None:
            self.local.language = v

    @property
    def model(self):
        return getattr(self.local, "model", None)

    @property
    def desc(self):
        order = self.order()
        local = getattr(self.local, "desc", "local Whisper")
        return f"{NAMES[order[0]]}, then {local}" if order else local

    def engine(self) -> str:
        s = (self.cfg_fn() or {}).get("stt") or {}
        return str(s.get("engine") or "auto")

    def order(self) -> list:
        e = self.engine()
        if e == "local":
            return []
        cands = [e] if e in ENGINES else list(ENGINES)
        now = self.clock()
        return [c for c in cands if self.key(c) and self.cool.get(c, 0) <= now]

    def transcribe(self, audio, initial_prompt=None) -> str:
        audio = np.asarray(audio, dtype=np.float32)
        if audio.size < 16000 * 0.3:
            return ""
        names_list = known_names(self.app)
        hint = (initial_prompt or "") + (" Names: " + ", ".join(names_list) + "." if names_list else "")
        for eng in self.order():
            t0 = time.perf_counter()
            try:
                text = self.call(eng, audio, self.key(eng), self.language, hint.strip())
                self.last = eng
                print(f"[stt] {eng} {time.perf_counter() - t0:.2f}s", flush=True)
                return fix_names(text, names_list)
            except QuotaError as e:
                self.cool[eng] = self.clock() + COOL_QUOTA_S
                print(f"[stt] {eng} unavailable for an hour ({e})", flush=True)
            except Exception as e:  # noqa: BLE001 - offline, timeout: the next engine answers
                self.cool[eng] = self.clock() + COOL_S
                print(f"[stt] {eng} failed, using the next one: {type(e).__name__}: {str(e)[:120]}", flush=True)
        if self.local is None:
            return ""
        self.last = "local"
        try:
            text = self.local.transcribe(audio, initial_prompt=(hint.strip() or None))
        except TypeError:
            text = self.local.transcribe(audio)
        return fix_names(text, names_list)


def wrap(local, app):
    return CloudSTT(local, lambda: getattr(app, "cfg", {}) or {}, app)


def status(app=None) -> dict:
    """For Settings: which engines have a key and which one answers first."""
    have = {e: bool(_key(e)) for e in ENGINES}
    stt = getattr(app, "stt", None)
    return {"keys": have, "first": (stt.order()[0] if isinstance(stt, CloudSTT) and stt.order() else "local"),
            "json": json.dumps(have)}
