"""ElevenLabs voices (Settings > Voice > ElevenLabs): the user's own API key(s), stored encrypted (secrets "elevenlabs",
or the ELEVENLABS_API_KEY environment variable).

Several accounts: paste more than one key (separated by spaces, commas or new lines). Merope uses the first one that
still has characters; when ElevenLabs says a key's quota is used up (or the key stopped working) she moves to the next
and leaves the spent one alone for EXHAUSTED_S. A voice must exist on the account that speaks it: premade voices are on
every account, a cloned voice only on its own (another account then falls back to its first voice).

synth(text, voice_id, ...) -> (float32 mono samples, 24000), using the REST endpoint
POST /v1/text-to-speech/{voice_id}/with-timestamps?output_format=pcm_24000, which returns the audio (base64 PCM) and
a per-character alignment. The alignment becomes [(start_s, word)] so marks are still drawn on their word
(merope/wordsync.py), exactly as with Edge's WordBoundary events.

Models: "eleven_flash_v2_5" (fastest, the default), "eleven_multilingual_v2" (richest), "eleven_v3" (most expressive;
audio tags like [laughs] [whispers] are spoken as performance cues). For other models the tags are stripped.
Any failure raises; tts.Speaker then says the line with Edge or Kokoro, so Merope never goes silent.
"""
import base64
import json
import re
import time
import urllib.error
import urllib.request

import numpy as np

API = "https://api.elevenlabs.io/v1"
SECRET = "elevenlabs"
SR = 24000
TIMEOUT_S = 15.0
MODELS = ("eleven_flash_v2_5", "eleven_multilingual_v2", "eleven_v3")
DEFAULT_MODEL = "eleven_flash_v2_5"
SPEED = (0.7, 1.2)            # the API's voice_settings.speed range
_ID = re.compile(r"^[A-Za-z0-9]{18,32}$")
_TAG = re.compile(r"\[[a-zA-Z][a-zA-Z ,'-]{0,30}\]\s*")
_WORD = re.compile(r"[\w'’-]+", re.UNICODE)
EXHAUSTED_S = 6 * 3600
_key_cache = [0.0, ""]
_spent: dict = {}        # key -> time.monotonic() when it ran out / was refused
_first_voice: dict = {}  # key -> that account's first voice id (when a voice isn't on it)


def is_voice(v) -> bool:
    """ElevenLabs voice ids are ~20 letters and digits (Kokoro ids have "_", Edge names end in "Neural")."""
    return isinstance(v, str) and bool(_ID.match(v)) and not v.endswith("Neural")


def get_key() -> str:
    now = time.monotonic()
    if now - _key_cache[0] > 5:      # read the encrypted store at most every few seconds
        try:
            from . import secrets
            _key_cache[1] = secrets.get_key(SECRET) or ""
        except Exception:  # noqa: BLE001
            _key_cache[1] = ""
        _key_cache[0] = now
    return _key_cache[1]


def forget_key():
    _key_cache[0] = 0.0


def get_keys() -> list[str]:
    """Every pasted key, in order, without duplicates."""
    out = []
    for k in re.split(r"[\s,;]+", get_key() or ""):
        if k and k not in out:
            out.append(k)
    return out


def usable_keys(now: float | None = None) -> list[str]:
    """Keys to try, freshest first: ones not marked spent, then spent ones (in case the month rolled over)."""
    now = time.monotonic() if now is None else now
    ks = get_keys()
    fresh = [k for k in ks if now - _spent.get(k, -1e12) > EXHAUSTED_S]
    return fresh + [k for k in ks if k not in fresh]


def _spent_error(msg: str) -> bool:
    m = msg.lower()
    return any(w in m for w in ("quota", "401", "402", "credits", "limit", "invalid_api_key", "unusual activity"))


def clean(text: str, model: str) -> str:
    return text if model == "eleven_v3" else _TAG.sub("", text).strip()


def words_from_alignment(al: dict | None) -> list[tuple[float, str]]:
    """[(start_s, word)] from ElevenLabs' per-character alignment."""
    if not isinstance(al, dict):
        return []
    chars = al.get("characters") or []
    starts = al.get("character_start_times_seconds") or []
    out, cur, t0 = [], "", None
    for ch, t in zip(chars, starts):
        if _WORD.fullmatch(ch or ""):
            if not cur:
                t0 = float(t)
            cur += ch
        elif cur:
            out.append((round(t0, 3), cur))
            cur = ""
    if cur:
        out.append((round(t0, 3), cur))
    return out


def _request(method: str, path: str, key: str, body: dict | None = None, timeout: float = TIMEOUT_S):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"xi-api-key": key, "Content-Type": "application/json",
                                          "Accept": "application/json", "User-Agent": "Merope"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get("detail")
            msg = detail.get("message") if isinstance(detail, dict) else str(detail or "")
        except Exception:  # noqa: BLE001
            msg = ""
        raise RuntimeError(f"ElevenLabs {e.code}: {msg or e.reason}") from None


def synth(text: str, voice_id: str, key: str | None = None, model: str = DEFAULT_MODEL, speed: float = 1.0,
          words: list | None = None, timeout: float = TIMEOUT_S):
    """(samples float32 mono, 24000) for one line. Raises on any failure (no key, no voice, quota, offline)."""
    if key is None:   # every account in turn, the spent ones last
        keys = usable_keys()
        if not keys:
            raise RuntimeError("no ElevenLabs key (Settings > Voice)")
        last = None
        for k in keys:
            try:
                return synth(text, voice_id, k, model, speed, words, timeout)
            except RuntimeError as e:
                last = e
                if "404" in str(e) or "voice_not_found" in str(e):   # a cloned voice from another account
                    try:
                        alt = _first_voice.get(k) or (voices(k) or [{}])[0].get("id")
                    except Exception:  # noqa: BLE001
                        alt = None
                    if alt and alt != voice_id:
                        _first_voice[k] = alt
                        try:
                            return synth(text, alt, k, model, speed, words, timeout)
                        except RuntimeError as e2:
                            last = e2
                if _spent_error(str(last)):
                    _spent[k] = time.monotonic()
                    continue
                raise
        raise last
    if not key:
        raise RuntimeError("no ElevenLabs key (Settings > Voice)")
    if not is_voice(voice_id):
        raise RuntimeError("no ElevenLabs voice picked (Settings > Voice)")
    model = model if model in MODELS else DEFAULT_MODEL
    text = clean(text, model)
    if not text:
        raise RuntimeError("nothing to say")
    body = {"text": text, "model_id": model,
            "voice_settings": {"stability": 0.5, "similarity_boost": 0.75,
                               "speed": round(min(max(float(speed or 1.0), SPEED[0]), SPEED[1]), 2)}}
    res = _request("POST", f"/text-to-speech/{voice_id}/with-timestamps?output_format=pcm_{SR}", key, body, timeout)
    pcm = base64.b64decode(res.get("audio_base64") or b"")
    if len(pcm) < 4:
        raise RuntimeError("ElevenLabs sent no audio")
    samples = np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
    if words is not None:
        words.extend(words_from_alignment(res.get("alignment") or res.get("normalized_alignment")))
    return samples, SR


def voices(key: str | None = None) -> list[dict]:
    """The voices on the user's account: [{id, name, tag}] (premade, cloned and library voices they added)."""
    key = key if key is not None else (usable_keys() or [""])[0]
    if not key:
        return []
    res = _request("GET", "/voices", key, timeout=10)
    out = []
    for v in res.get("voices") or []:
        lab = v.get("labels") or {}
        tag = " · ".join(str(x).replace("_", " ").title() for x in (lab.get("gender"), lab.get("accent")) if x)
        desc = str(lab.get("description") or lab.get("descriptive") or v.get("category") or "")
        out.append({"id": str(v.get("voice_id") or ""), "name": str(v.get("name") or "Voice")[:40],
                    "tag": tag, "traits": desc.replace("_", " ")[:40]})
    return [v for v in out if is_voice(v["id"])]


def usage(key: str | None = None) -> dict:
    """{"used", "limit", "accounts"}: characters this period, summed over every key (or the one given); {} without."""
    keys = [key] if key is not None else get_keys()
    used = limit = n = 0
    for k in keys:
        if not k:
            continue
        try:
            res = _request("GET", "/user/subscription", k, timeout=10)
        except RuntimeError:
            continue
        used += int(res.get("character_count") or 0)
        limit += int(res.get("character_limit") or 0)
        n += 1
    return {"used": used, "limit": limit, "accounts": n} if n else {}
