"""Is this meant for me? The addressee judge for calling Merope and Atlas by name (builder X, merope/wake.py).

Everything here is pure Python + numpy and runs in a few milliseconds; nothing touches the microphone.

    NameMatcher(names).find(text) -> [Hit]   names {key: [display name, aliases...]}; fuzzy phonetic matching
                                             ("Meropi", "Mirror P", "at last" -> Atlas only in a vocative slot)
    audio_features(audio, baseline_db)       loudness vs the user's baseline, pitch movement, held (sung) notes
    text_signals(text, hits, ...)            vocative vs mention, request shape, rhyme / repetition / metre /
                                             reading aloud, fillers
    Judge(store, ...).judge(text, hits, feats, window=..) -> Verdict(addressed, score 0-1, reasons)
    WakeStore(path)                          data/wake.json: corrections (+/- examples), threshold offset,
                                             loudness baseline. Never any audio.
    correction(text) -> "negative" | "positive" | None   "I wasn't talking to you" / "I was talking to you"

Scoring: signals add to a logit, score = sigmoid. Fast rules decide outside the ambiguous zone (threshold +-0.15);
inside it one tiny model call ({"addressed": bool}, 1.5 s limit, a timeout counts as "not addressed") decides
when a model is available.
"""
import json
import math
import re
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np

RATE = 16000

# ================================================================================================ names
INTERJECTIONS = {"hey", "hi", "hello", "ok", "okay", "so", "um", "uh", "oh", "yo", "well", "and", "but", "excuse",
                 "me", "sorry", "right", "alright", "hmm", "ah", "erm", "look", "listen", "dear"}
# extra mishearings on top of companions.ALIASES (multi-word ones count only at the start or end of a sentence)
VARIANTS = {"merope": ["meropi", "merrop", "meropy", "merope's", "mirror p", "mira pay", "mira p", "mary p",
                       "maro p", "mero p", "mero pe", "merow p", "mirropy", "meropie", "marropy"],
            "atlas": ["at last", "atless", "at las", "add lass", "atlus", "adlas", "atlis", "outlas", "at lus",
                      "at less", "atlases"],
            # the sisters (merope/soul): how Whisper tends to write them
            "maia": ["maya", "mya", "maiah", "mayah", "maja"],
            "electra": ["elektra", "alectra", "electrah", "electraa", "a lectra"],
            "alcyone": ["alcione", "alsione", "halcyone", "alcy one", "al cyone", "alseeonee", "alsiony", "alcyoni",
                        "al see oh nee", "alcyonee"],
            "taygete": ["taygeta", "tygety", "tie geti", "tai geti", "taigete", "taygetty", "taigeti", "tagete",
                        "tay geti", "tigity"],
            "celaeno": ["celeno", "seleno", "selino", "celino", "celaino", "salino", "sel eno", "celaenno"],
            "asterope": ["asteropi", "asteropy", "aster ope", "astrope", "sterope", "asterop", "aster opi"]}
# real words that sit one letter away from a name and must never count as it
NOT_NAMES = {"europe", "european", "alas", "atlantic", "atlanta", "maroon", "marine", "rope", "ropes", "metro",
             "mercy", "merit", "tells", "attack", "outlast", "elapse", "mirror", "mary", "atoms", "atlas_",
             "electric", "electrical", "electron", "electro", "major", "may", "salina", "selling", "stereo",
             "asteroid", "asteroids", "tagged", "target", "alcohol"}


def _norm_word(w: str) -> str:
    return re.sub(r"[^a-z]", "", w.lower().replace("’", "'").replace("'s", ""))


def skeleton(word: str) -> str:
    """A tiny phonetic key: digraphs folded, voiced/unvoiced pairs merged, vowels dropped after the first letter,
    doubles collapsed. "Mirror P" -> "mrp", "Merope" -> "mrp", "at last" -> "atlst", "Atlas" -> "atls"."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    for a, b in (("ph", "f"), ("gh", "g"), ("ck", "k"), ("qu", "kw"), ("th", "t"), ("sh", "s"), ("ch", "k"),
                 ("wh", "w"), ("kn", "n"), ("wr", "r"), ("dg", "j"), ("x", "ks")):
        w = w.replace(a, b)
    w = re.sub(r"c(?=[eiy])", "s", w)
    trans = str.maketrans({"c": "k", "q": "k", "z": "s", "d": "t", "b": "p", "g": "k", "v": "f"})
    w = w.translate(trans)
    head, rest = w[0], re.sub(r"[aeiouyhw]", "", w[1:])
    out = head + rest
    return re.sub(r"(.)\1+", r"\1", out)


def lev(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a or not b:
        return max(len(a), len(b))
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def similarity(heard: str, name: str) -> float:
    """0..1: how much `heard` (one or more words) sounds like `name`."""
    h, n = re.sub(r"[^a-z]", "", heard.lower()), re.sub(r"[^a-z]", "", name.lower())
    if not h or not n:
        return 0.0
    raw = 1 - lev(h, n) / max(len(h), len(n))
    sh, sn = skeleton(h), skeleton(n)
    ph = 1 - lev(sh, sn) / max(len(sh), len(sn), 1)
    if sh == sn and h[0] == n[0]:
        ph = max(ph, 0.9)
    return max(raw, 0.55 * raw + 0.45 * ph)


@dataclass
class Hit:
    key: str              # companion key
    heard: str            # the words as transcribed
    start: int            # token index
    end: int              # token index (inclusive)
    score: float          # 1.0 exact name, ~0.8 fuzzy
    exact: bool
    position: str         # "only" | "start" | "end" | "middle"
    comma_before: bool = False
    comma_after: bool = False


_TOK = re.compile(r"[A-Za-z][A-Za-z'’]*")


def tokens(text: str) -> list[tuple[str, int, int]]:
    return [(m.group(0), m.start(), m.end()) for m in _TOK.finditer(text or "")]


class NameMatcher:
    """Finds companion names in a transcript, exact or misheard. names: {key: [display name, aliases...]}."""

    def __init__(self, names: dict):
        self.names, self.real = {}, {}
        for key, lst in names.items():
            seen, out = set(), []
            real = {" ".join(str(n).lower().replace("'s", "").split()) for n in lst}
            for n in list(lst) + VARIANTS.get(key, []):
                n = " ".join(str(n).lower().replace("'s", "").split())
                if n and n not in seen:
                    seen.add(n)
                    out.append(n)
            self.names[key], self.real[key] = out, real

    def display(self, key) -> str:
        return (self.names.get(key) or [key])[0].title()

    def find(self, text: str) -> list[Hit]:
        toks = tokens(text)
        if not toks:
            return []
        words = [_norm_word(t[0]) for t in toks]
        first = 0
        while first < len(words) - 1 and words[first] in INTERJECTIONS:
            first += 1
        last = len(words) - 1
        hits: list[Hit] = []
        used = set()
        for phase, size in ((0, 3), (0, 2), (0, 1), (1, 3), (1, 2), (1, 1)):   # exact spellings win first
            for i in range(len(words) - size + 1):
                j = i + size - 1
                if any(k in used for k in range(i, j + 1)):
                    continue
                heard = " ".join(words[i:j + 1])
                if not heard or (size == 1 and len(heard) < 4):
                    continue
                if size > 1 and re.search(r"[,;:!?.]", text[toks[i][2]:toks[j][1]]):
                    continue   # a name never spans a pause
                pos = ("only" if i <= first and j >= last else "start" if i <= first else
                       "end" if j >= last else "middle")
                best = None
                for key, variants in self.names.items():
                    for v in variants:
                        if heard == v:
                            exact = v in self.real[key]     # the name or a known alias; else a listed mishearing
                            s = 1.0 if exact else 0.92
                        elif phase == 0:
                            continue
                        elif size == 1 and heard not in NOT_NAMES and " " not in v and heard[0] == v[0]:
                            s, exact = similarity(heard, v), False
                            s = s if s >= 0.8 else 0.0
                        elif size > 1 and heard.replace(" ", "") == v.replace(" ", ""):
                            s, exact = 0.9, False
                        elif size > 1 and " " not in v and heard[0] == v[0]:
                            s, exact = similarity(heard.replace(" ", ""), v), False
                            s = s * 0.95 if s >= 0.78 else 0.0
                        else:
                            continue
                        if s and (best is None or s > best[1]):
                            best = (key, s, exact, v)
                if not best:
                    continue
                key, s, exact, v = best
                multi = size > 1 or " " in v
                if multi and not exact and pos == "middle":
                    continue   # "we finished at last and..." is not Atlas
                if multi and not exact and pos == "end":
                    gap = text[toks[i - 1][2]:toks[i][1]] if i > 0 else ""
                    if not re.search(r"[,;:!?.\-]", gap):
                        continue   # "...at last." needs a pause before it to be a call
                b = text[toks[i - 1][2]:toks[i][1]] if i > 0 else ""
                a = text[toks[j][2]:toks[j + 1][1]] if j + 1 < len(toks) else text[toks[j][2]:]
                hits.append(Hit(key, " ".join(t[0] for t in toks[i:j + 1]), i, j, round(s, 3), exact, pos,
                                bool(re.search(r"[,;:!?.\-]", b)), bool(re.search(r"[,;:!?.\-]", a))))
                used.update(range(i, j + 1))
        hits.sort(key=lambda h: h.start)
        return hits


# ================================================================================================ audio features
def frame_db(audio: np.ndarray) -> float:
    if audio is None or not len(audio):
        return -120.0
    a = np.asarray(audio, dtype=np.float32)
    n = len(a) // 512
    if n == 0:
        r = float(np.sqrt(np.mean(a * a)) + 1e-9)
        return 20 * math.log10(r)
    fr = a[:n * 512].reshape(n, 512)
    e = np.sqrt(np.mean(fr * fr, axis=1)) + 1e-9
    loud = np.sort(e)[n // 2:]          # the louder half: speech, not the pauses between words
    return float(20 * np.log10(np.mean(loud)))


def pitch_track(audio: np.ndarray, rate=RATE, frame=640, hop=320, fmin=70.0, fmax=450.0) -> np.ndarray:
    """f0 per 40 ms frame (20 ms hop) by normalized autocorrelation; 0 for unvoiced frames. Cheap: FFT based."""
    a = np.asarray(audio, dtype=np.float32)
    if len(a) < frame:
        return np.zeros(0)
    n = 1 + (len(a) - frame) // hop
    idx = np.arange(frame)[None, :] + hop * np.arange(n)[:, None]
    fr = a[idx] * np.hanning(frame)[None, :].astype(np.float32)
    energy = np.sqrt(np.mean(fr * fr, axis=1))
    gate = max(1e-4, float(np.percentile(energy, 90)) * 0.18)
    spec = np.fft.rfft(fr, 2 * frame, axis=1)
    ac = np.fft.irfft(np.abs(spec) ** 2, axis=1)[:, :frame]
    ac0 = ac[:, :1] + 1e-9
    acn = ac / ac0
    lo, hi = int(rate / fmax), int(rate / fmin)
    seg = acn[:, lo:hi]
    lag = np.argmax(seg, axis=1) + lo
    peak = seg[np.arange(n), lag - lo]
    f0 = np.where((peak > 0.45) & (energy > gate), rate / lag, 0.0)
    return f0


def pitch_stats(f0: np.ndarray) -> dict:
    """voiced ratio, pitch spread (semitones) and held ratio: share of voiced frames inside steady runs >= 200 ms
    (within half a semitone): sung notes hold still, speech glides."""
    if f0 is None or not len(f0):
        return {"voiced": 0.0, "spread": 0.0, "held": 0.0}
    v = f0 > 0
    voiced = float(v.mean())
    if v.sum() < 5:
        return {"voiced": voiced, "spread": 0.0, "held": 0.0}
    st = 12 * np.log2(f0[v] / 100.0)
    spread = float(np.std(st))
    semis = np.where(v, 12 * np.log2(np.maximum(f0, 1) / 100.0), np.nan)
    held, run, base = 0, 0, None
    for x in semis:
        if np.isnan(x):
            if run >= 10:
                held += run
            run, base = 0, None
            continue
        if base is not None and abs(x - base) <= 0.5:
            run += 1
            base = base + (x - base) * 0.2
        else:
            if run >= 10:
                held += run
            run, base = 1, x
    if run >= 10:
        held += run
    return {"voiced": voiced, "spread": spread, "held": held / max(1, int(v.sum()))}


def audio_features(audio, baseline_db=None) -> dict:
    """{db, rel_db (vs the user's baseline), voiced, spread, held, seconds}."""
    if audio is None or not len(audio):
        return {}
    db = frame_db(audio)
    f = {"db": round(db, 1), "seconds": round(len(audio) / RATE, 2)}
    f["rel_db"] = round(db - baseline_db, 1) if baseline_db is not None else 0.0
    f.update({k: round(v, 3) for k, v in pitch_stats(pitch_track(audio)).items()})
    return f


# ================================================================================================ text signals
_QUESTION = {"what", "what's", "whats", "where", "where's", "when", "why", "who", "who's", "how", "how's", "which",
             "whose", "is", "are", "am", "can", "could", "would", "will", "do", "does", "did", "should", "shall",
             "may", "have", "has", "isn't", "aren't", "don't", "doesn't", "won't", "wouldn't", "couldn't"}
_IMPERATIVE = {"show", "open", "tell", "find", "help", "explain", "read", "write", "make", "go", "click", "close",
               "check", "look", "search", "play", "stop", "remind", "give", "point", "draw", "start", "run", "turn",
               "set", "send", "save", "summarize", "summarise", "translate", "fix", "move", "scroll", "type",
               "call", "put", "take", "let's", "lets", "please", "describe", "list", "zoom", "switch", "copy",
               "paste", "pause", "resume", "skip", "repeat", "say", "listen", "wait", "hold", "keep", "try",
               "note", "add", "delete", "remove", "cancel", "book", "order", "compare", "pick", "choose", "teach"}
_POLITE = re.compile(r"\b(?:can|could|would|will|won't)\s+you\b|\bplease\b|\bhelp\s+me\b|\bi\s+need\s+(?:you|help)\b|"
                     r"\b(?:tell|show|give)\s+me\b|\bdo\s+you\s+know\b|\bwhat\s+do\s+you\b|\bi\s+want\s+you\b")
_MENTION_AFTER = {"said", "says", "told", "tells", "is", "was", "were", "has", "had", "does", "did", "thinks",
                  "thought", "wrote", "made", "gave", "and", "or", "the", "will", "would", "can't", "couldn't",
                  "seems", "seemed", "knows", "knew", "likes", "liked", "wants", "wanted", "holds", "held",
                  "went", "came", "got", "gets", "keeps", "kept", "carries", "carried", "never", "always",
                  "just", "really", "also", "isn't", "wasn't", "doesn't", "didn't", "from", "in", "on", "of"}
_MENTION_BEFORE = {"about", "with", "to", "of", "from", "like", "by", "for", "the", "and", "called", "named",
                   "than", "as", "that", "my", "his", "her", "their", "our", "your", "at", "in", "on", "an", "a"}
_FILLER = {"um", "uh", "hmm", "mm", "erm", "ah", "oh", "okay", "ok", "right", "yeah", "yes", "no", "so", "well",
           "huh", "hm", "mhm", "uhh", "umm", "like"}
_SECOND = re.compile(r"\b(?:you|your|you're|yours|yourself)\b")


@lru_cache(maxsize=1)
def _phonemizer():
    try:
        from kokoro_onnx.tokenizer import Tokenizer
        return Tokenizer()
    except Exception:  # noqa: BLE001
        return None


@lru_cache(maxsize=2048)
def rhyme_key(word: str) -> str:
    """The sound from the last stressed vowel to the end ("high" / "sky" -> "aɪ"), via espeak (kokoro's
    phonemizer) when available, else a spelling heuristic."""
    w = _norm_word(word)
    if not w:
        return ""
    tk = _phonemizer()
    if tk is not None:
        try:
            ph = tk.phonemize(w, "en-us").strip()
            ph = ph.replace("ɾ", "t").replace("ː", "")
            i = max(ph.rfind("ˈ"), ph.rfind("ˌ"))
            tail = ph[i + 1:] if i >= 0 else ph
            m = re.search(r"[aeiouæɑɐɒɔəɚɛɜɝɪʊʌʏøœɵɨʉ].*$", tail)
            return re.sub(r"[ˈˌ]", "", m.group(0) if m else tail)
        except Exception:  # noqa: BLE001
            pass
    w = re.sub(r"(igh|y)$", "ai", w) if re.search(r"[^aeiou](igh|y)$", w) or w in ("by", "my", "why") else w
    w = re.sub(r"e$", "", w) if len(w) > 3 else w
    m = re.search(r"[aeiou]+[^aeiou]*$", w)
    return m.group(0) if m else w[-2:]


def syllables(word: str) -> int:
    w = _norm_word(word)
    if not w:
        return 0
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def _phrases(text: str) -> list[list[str]]:
    out = []
    for part in re.split(r"[,.;:!?\n]+", text or ""):
        ws = [t[0] for t in tokens(part)]
        if ws:
            out.append(ws)
    return out


def rhyme_info(text: str, prior=()) -> dict:
    """Rhyming line endings, repeated phrases and a steady metre: a verse, a song or someone rehearsing.
    prior: what was heard just before (earlier segments, oldest first); only patterns that reach into `text`
    count, so a real question after a poem is still a question."""
    before = [p for t in prior for p in _phrases(t)][-6:]
    cur = _phrases(text)
    ph = before + cur
    first_cur = len(before)
    info = {"lines": len(ph), "rhymes": 0, "repeats": 0, "metre": False, "couplet": False, "across": False}
    if len(ph) >= 2 and cur:
        ends = [_norm_word(p[-1]) for p in ph]
        keys = [rhyme_key(e) if len(p) >= 2 else "" for e, p in zip(ends, ph)]
        pairs = 0
        for j in range(max(1, first_cur), len(ph)):
            for d in (1, 2):
                i = j - d
                if i >= 0 and keys[i] and keys[i] == keys[j] and ends[i] != ends[j]:
                    pairs += 1
        info["rhymes"] = pairs
        for j in range(max(1, first_cur), len(ph)):   # a couplet: rhyming ends on lines of about the same length
            for d in (1, 2):
                i = j - d
                if i >= 0 and keys[i] and keys[i] == keys[j] and ends[i] != ends[j]:
                    si, sj = (sum(syllables(w) for w in ph[k]) for k in (i, j))
                    if si >= 4 and sj >= 4 and abs(si - sj) <= 2:
                        info["couplet"] = True
                    if i < first_cur and si >= 3 and sj >= 3:
                        info["across"] = True   # the new segment picks up the last one's rhyme: the next line of a verse
        norm = [" ".join(_norm_word(w) for w in p) for p in ph]
        info["repeats"] = sum(1 for i, a in enumerate(norm) if i >= first_cur and len(a.split()) >= 2
                              and a in norm[:i])
        sy = [sum(syllables(w) for w in p) for p in ph]
        if len(sy) >= 3 and all(4 <= s <= 13 for s in sy) and float(np.std(sy)) <= 1.1:
            info["metre"] = True
    words = [_norm_word(t[0]) for t in tokens(text)]
    grams = [" ".join(words[i:i + 3]) for i in range(max(0, len(words) - 2))]
    if grams:
        top = max(grams.count(g) for g in set(grams))
        if top >= 3:
            info["repeats"] += 1
    return info


def _overlap(a: str, b: str) -> float:
    wa = [_norm_word(w) for w in a.split()]
    wb = [_norm_word(w) for w in b.split()]
    ga = {" ".join(wa[i:i + 3]) for i in range(max(0, len(wa) - 2))}
    gb = {" ".join(wb[i:i + 3]) for i in range(max(0, len(wb) - 2))}
    return len(ga & gb) / len(ga) if ga else 0.0


def jaccard(a: str, b: str) -> float:
    sa = {_norm_word(w) for w in a.split()} - {""}
    sb = {_norm_word(w) for w in b.split()} - {""}
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


def vocative_kind(text: str, hit: Hit) -> str:
    """"call" (just the name), "vocative" ("Merope, ..." / "..., Atlas?") or "mention" ("Merope told me")."""
    toks = tokens(text)
    words = [_norm_word(t[0]) for t in toks]
    nxt = words[hit.end + 1] if hit.end + 1 < len(words) else ""
    prv = words[hit.start - 1] if hit.start > 0 else ""
    if hit.position == "only":
        return "call"
    if hit.position == "start":
        if hit.comma_after:
            return "vocative"
        if nxt in _MENTION_AFTER or (nxt.endswith("s") and nxt not in _QUESTION and len(nxt) > 3
                                     and nxt not in _IMPERATIVE and not nxt.endswith("ss")):
            return "mention"
        return "vocative"
    if hit.position == "end":
        if hit.comma_before or text.rstrip().endswith("?"):
            return "vocative" if prv not in _MENTION_BEFORE else "mention"
        return "mention"
    if hit.comma_before and hit.comma_after and prv not in _MENTION_BEFORE:
        return "vocative"   # "sorry, Merope, can you..."
    return "mention"


def request_shape(text: str, skip_tokens=()) -> dict:
    t = " ".join(str(text or "").lower().replace("’", "'").split())
    words = [_norm_word(w[0]) if "'" not in w[0] else w[0].lower().replace("’", "'") for i, w in enumerate(tokens(t))
             if i not in skip_tokens]
    words = [w for w in words if w]
    while words and words[0] in INTERJECTIONS - {"look", "listen"}:
        words = words[1:]
    first = words[0] if words else ""
    out = {"question": t.rstrip().endswith("?") or first in _QUESTION or first.replace("'", "") in
           {x.replace("'", "") for x in _QUESTION if "'" in x},
           "imperative": first in _IMPERATIVE,
           "polite": bool(_POLITE.search(t)),
           "you": bool(_SECOND.search(t)),
           "words": len(words),
           "filler": bool(words) and all(w in _FILLER for w in words)}
    return out


# ================================================================================================ store
class WakeStore:
    """data/wake.json: corrections and the per-user loudness baseline. Never audio."""

    KEEP = 60

    def __init__(self, path=None):
        self.path = Path(path) if path else None
        self.lock = threading.Lock()
        self.data = {"negatives": [], "positives": [], "offset": 0.0, "baseline_db": None, "segments": 0}
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(d, dict):
                    self.data.update({k: d[k] for k in self.data if k in d})
            except (OSError, ValueError):
                pass

    @property
    def offset(self) -> float:
        return float(self.data.get("offset") or 0.0)

    @property
    def baseline_db(self):
        b = self.data.get("baseline_db")
        return float(b) if b is not None else None

    def note_loudness(self, db: float):
        """Running per-user baseline (slow EMA over speech segments; whispers and shouts move it little)."""
        with self.lock:
            b = self.data.get("baseline_db")
            n = int(self.data.get("segments") or 0)
            if b is None:
                b = db
            else:
                a = 0.2 if n < 10 else 0.05
                b = b + a * max(-6.0, min(6.0, db - b))
            self.data["baseline_db"] = round(float(b), 2)
            self.data["segments"] = n + 1
        if (n + 1) % 10 == 0:
            self.save()

    def add(self, kind: str, text: str):
        """kind "negative" (not for us: the threshold rises a little) or "positive" (missed: it drops a little)."""
        text = " ".join(str(text or "").split())[:240]
        with self.lock:
            lst = self.data["negatives" if kind == "negative" else "positives"]
            if text:
                lst.append({"text": text, "at": round(time.time())})
                del lst[:-self.KEEP]
            step = 0.06 if kind == "negative" else -0.03   # 3 "not for you"s lift a borderline line out of reach
            self.data["offset"] = round(max(-0.12, min(0.2, self.offset + step)), 3)
        self.save()

    def similar(self, text: str) -> tuple[float, float]:
        """(max similarity to a stored negative, to a stored positive)."""
        with self.lock:
            neg = max((jaccard(text, e["text"]) for e in self.data["negatives"]), default=0.0)
            pos = max((jaccard(text, e["text"]) for e in self.data["positives"]), default=0.0)
        return neg, pos

    def save(self):
        if not self.path:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            with self.lock:
                tmp.write_text(json.dumps(self.data, indent=1), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass


# ================================================================================================ corrections
_NEG = re.compile(r"\b(?:i\s+(?:was\s*n[o']?t|wasn't|was\s+not|am\s+not|'m\s+not)\s+(?:talking|speaking)\s+to\s+you|"
                  r"(?:i'm\s+)?not\s+(?:talking|speaking)\s+to\s+you|that\s+(?:was\s*n'?t|wasn't|was\s+not)\s+"
                  r"(?:for|to|meant\s+for)\s+you|i\s+(?:wasn't|was\s+not|didn't|did\s+not)\s+(?:ask|asking|mean)\s+you|"
                  r"not\s+you)\b")
_POS = re.compile(r"\bi\s+(?:was|am|'m)\s+(?:talking|speaking)\s+to\s+you\b|\bthat\s+was\s+(?:for|meant\s+for)\s+you\b|"
                  r"\bi\s+was\s+asking\s+you\b|\bwhy\s+didn'?t\s+you\s+answer\b")


def correction(text: str) -> str | None:
    t = " ".join(str(text or "").lower().replace("’", "'").split())
    if _NEG.search(t):
        return "negative"
    if _POS.search(t):
        return "positive"
    return None


# ================================================================================================ judge
SENSITIVITY = {"relaxed": 0.42, "balanced": 0.5, "strict": 0.6}
ZONE = 0.15
JUDGE_SYSTEM = ("You decide whether the user is speaking TO a voice assistant named {names}, or not (talking to "
                "someone else, on a call, reading aloud, singing, rehearsing, thinking aloud, or mentioning the name). "
                "Reply with JSON only: {{\"addressed\": true}} or {{\"addressed\": false}}.")


@dataclass
class Verdict:
    addressed: bool
    score: float
    reasons: list = field(default_factory=list)
    kind: str = ""        # call | hail | vocative | mention | follow-up | none
    key: str | None = None
    via: str = "rules"    # rules | model | timeout
    text: str = ""

    def summary(self) -> str:
        r = " · ".join(self.reasons) if self.reasons else "no clear signal"
        word = "addressed" if self.addressed else "ignored"
        via = {"model": " (asked the model)", "timeout": " (model too slow)"}.get(self.via, "")
        return f"{r} → {word} {self.score:.2f}{via}"

    def as_dict(self) -> dict:
        return {"addressed": self.addressed, "score": round(self.score, 3), "reasons": list(self.reasons),
                "kind": self.kind, "key": self.key, "via": self.via, "text": self.text, "summary": self.summary()}


def _sig(z: float) -> float:
    return 1 / (1 + math.exp(-z))


class Judge:
    """Combines the signals. complete(system, text, cancelled) -> str: the ambiguous-zone classifier (None = off).
    history() -> [{"role", "content"}]: the last exchanges for that call."""

    def __init__(self, store: WakeStore, complete=None, history=None, sensitivity=lambda: "balanced",
                 names=lambda: {"merope": "Merope", "atlas": "Atlas"}, timeout=1.5):
        self.store = store
        self.complete = complete
        self.history = history or (lambda: [])
        self.sensitivity = sensitivity
        self.names = names
        self.timeout = timeout

    def display(self, key) -> str:
        try:
            return self.names().get(key) or str(key).title()
        except Exception:  # noqa: BLE001
            return str(key).title()

    def threshold(self) -> float:
        return SENSITIVITY.get(str(self.sensitivity() or "balanced"), 0.5) + self.store.offset

    def signals(self, text, hits, feats=None, window=False, screen_text=None, prior=(), prior_names=0) \
            -> tuple[float, list, str, str | None]:
        """(logit, reasons, kind, key). prior: what was heard in the last seconds (oldest first); prior_names: how
        many times a name was in it. kind "hail": the name with a short statement and no request ("Merope, I'm
        back"), which the listener holds for a moment in case more follows."""
        feats = feats or {}
        reasons, z = [], -0.4
        kind, key = ("follow-up" if window else "none"), None
        voc = None
        for h in hits:
            k = vocative_kind(text, h)
            if voc is None or (k in ("call", "vocative") and voc[1] == "mention"):
                voc = (h, k)
        name_tokens = set()
        if voc:
            h, kind = voc
            key = h.key
            name_tokens = set(range(h.start, h.end + 1))
            where = {"only": "alone", "start": "at start", "end": "at the end", "middle": "mid-sentence"}[h.position]
            name = self.display(h.key)
            fuzzy = "" if h.exact else f" (as '{h.heard}')"
            if kind == "call":
                z += 2.6
                reasons.append(f"heard '{name}'{fuzzy} alone")
            elif kind == "vocative":
                z += 2.6 if h.position == "start" else 2.0
                reasons.append(f"heard '{name}'{fuzzy} {where}")
            else:
                z -= 2.4
                reasons.append(f"'{name}' mentioned {where}")
        elif window:
            z += 1.0
            reasons.append("follow-up in the open window")
        else:
            z -= 3.0
            reasons.append("no name")
        if kind != "call":
            rq = request_shape(text, name_tokens)
            shape = 0.0
            tags = []
            if rq["question"]:
                shape += 1.0
                tags.append("question")
            if rq["imperative"]:
                shape += 1.0
                tags.append("request")
            if rq["polite"]:
                shape += 0.6
                tags.append("asks you")
            elif rq["you"]:
                shape += 0.3
                tags.append("says 'you'")
            if shape:
                z += 1.2 * min(shape, 1.6)
                reasons.append(" + ".join(tags[:2]))
            if rq["filler"] or (window and not voc and rq["words"] <= 1 and not shape):
                z -= 1.5
                reasons.append("just a filler")
            ri = rhyme_info(text, prior)
            if ri["rhymes"] >= 2 or (ri["rhymes"] >= 1 and (ri["metre"] or ri["couplet"] or ri["across"])):
                z -= 2.8
                reasons.append("rhymes like a verse")
            elif ri["rhymes"] == 1 and ri["lines"] >= 2:
                z -= 1.0
                reasons.append("a rhyme")
            if ri["repeats"] or len(hits) + prior_names >= 3:
                z -= 1.6 if ri["repeats"] else 2.4
                reasons.append("repeated lines (rehearsing?)" if ri["repeats"] else "the name over and over")
            if ri["metre"] and ri["rhymes"] < 1:
                z -= 0.6
                reasons.append("steady metre")
            secs = float(feats.get("seconds") or 0)
            if screen_text and _overlap(text, screen_text) >= 0.5:
                z -= 1.8
                reasons.append("reading the screen aloud")
            elif secs > 6.0 and rq["words"] / max(secs, 0.1) > 2.3 and not shape:
                z -= 0.8
                reasons.append("long fluent passage (reading aloud?)")
            if kind == "vocative" and not shape and rq["words"] - len(name_tokens) < 6:
                kind = "hail"
        if feats:
            rel = float(feats.get("rel_db") or 0)
            if rel <= -9:
                z -= 1.0
                reasons.append("whispered / mumbled")
            elif rel >= 3:
                z += 0.3
                reasons.append("louder than usual")
            else:
                reasons.append("normal loudness")
            if feats.get("held", 0) >= 0.35 and feats.get("voiced", 0) >= 0.5:
                z -= 1.6
                reasons.append("sung (held notes)")
        neg, pos = self.store.similar(text)
        if neg >= 0.7:
            z -= 1.5
            reasons.append("like something you said wasn't for me")
        elif pos >= 0.7:
            z += 1.0
            reasons.append("like something you said was for me")
        return z, reasons, kind, key

    def judge(self, text, hits, feats=None, window=False, screen_text=None, ask_model=True, prior=(),
              prior_names=0) -> Verdict:
        z, reasons, kind, key = self.signals(text, hits, feats, window, screen_text, prior, prior_names)
        score = _sig(z)
        thr = self.threshold()
        v = Verdict(score >= thr, score, reasons, kind, key, "rules", text)
        if abs(score - thr) < ZONE and kind != "mention" and ask_model and self.complete is not None:
            ans = self._ask(text, reasons)
            if ans is None:
                v.addressed, v.via = False, "timeout"
            else:
                v.addressed, v.via = ans, "model"
                v.score = max(score, thr + 0.01) if ans else min(score, thr - 0.01)
        return v

    def _ask(self, text, reasons):
        names = " / ".join(self.names().values())
        hist = self.history()[-4:]
        ctx = "\n".join(f"{'User' if h.get('role') == 'user' else 'Assistant'}: {str(h.get('content'))[:200]}"
                        for h in hist)
        prompt = (f"Recent exchanges:\n{ctx or '(none)'}\n\nJust heard: \"{text}\"\n"
                  f"Signals: {', '.join(reasons)}")
        box = {}
        done = threading.Event()
        stop = {"v": False}

        def run():
            try:
                box["out"] = self.complete(JUDGE_SYSTEM.format(names=names), prompt, lambda: stop["v"])
            except Exception as e:  # noqa: BLE001
                box["err"] = e
            done.set()
        threading.Thread(target=run, daemon=True, name="wake-judge").start()
        if not done.wait(self.timeout):
            stop["v"] = True
            return None
        m = re.search(r'"?addressed"?\s*:\s*(true|false)', str(box.get("out") or ""), re.I)
        if not m:
            return None
        return m.group(1).lower() == "true"
