"""Match a name across Arabic and Latin spelling: "Alwarith" / "Al Warith" / "alwareth" <-> "الوارث".

Both sides are reduced to a consonant skeleton: the article (al-/el-/ال) goes, short vowels go, long-vowel letters
(ا و ي and Latin a e i o u, and w/y inside a word) go, and letters that sound alike share one class (ث/ذ/th/dh, ص/س/s,
ط/ت/t, ح/ه/h, ق/ك/k/q/c, ض/د/d, ظ/ز/z, ج/j/g ...). Equal skeletons = the same name; one letter apart = maybe.

    same(a, b) -> 2 sure, 1 likely / 0.5 maybe (ask the user), 0 different
    best(query, names) -> [(score, name)] best first
    arabic_queries(latin) -> short Arabic search strings to type into an app's search box
"""
import re
import unicodedata

_AR = {
    "ب": "b", "ت": "t", "ط": "t", "ث": "θ", "ذ": "θ", "ج": "j", "ح": "h", "ه": "h", "ة": "", "خ": "χ",
    "د": "d", "ض": "d", "ر": "r", "ز": "z", "ظ": "z", "س": "s", "ص": "s", "ش": "ʃ", "ع": "", "غ": "ɣ",
    "ف": "f", "ق": "k", "ك": "k", "ل": "l", "م": "m", "ن": "n", "و": "w", "ي": "y", "ى": "", "ا": "",
    "أ": "", "إ": "", "آ": "", "ء": "", "ئ": "y", "ؤ": "w", "پ": "b", "چ": "j", "گ": "k", "ڤ": "f",
}
_LAT2 = [("th", "θ"), ("dh", "θ"), ("sh", "ʃ"), ("kh", "χ"), ("gh", "ɣ"), ("ch", "ʃ"), ("ph", "f"), ("ou", "w"),
         ("oo", "w"), ("ee", "y")]
_LAT1 = {"b": "b", "p": "b", "t": "t", "j": "j", "g": "j", "h": "h", "d": "d", "r": "r", "z": "z", "s": "s",
         "f": "f", "v": "f", "q": "k", "k": "k", "c": "k", "l": "l", "m": "m", "n": "n", "w": "w", "y": "y", "x": "ks",
         "a": "", "e": "", "i": "", "o": "", "u": "", "'": "", "`": ""}
_TO_AR = {"b": "ب", "t": "ت", "θ": "ث", "j": "ج", "h": "ح", "χ": "خ", "d": "د", "r": "ر", "z": "ز", "s": "س",
          "ʃ": "ش", "ɣ": "غ", "f": "ف", "k": "ك", "l": "ل", "m": "م", "n": "ن", "w": "و", "y": "ي"}
_ARTICLE_AR = re.compile(r"^(ال|أل)")
# "al-"/"el-", and a bare "l" before a consonant: speech-to-text often drops the a ("Lwarth" = Al-Warith)
_ARTICLE_LAT = re.compile(r"^(al|el|l(?=[^aeiouy\s'-]))[\s'-]?(?=\w{3,})")
_ARABIC = re.compile(r"[؀-ۿ]")


def is_arabic(s: str) -> bool:
    return bool(_ARABIC.search(s or ""))


def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).lower()
    s = re.sub(r"[ً-ٰٟـ]", "", s)        # harakat, tatweel
    return re.sub(r"[^\w\s'-]", " ", s)


def _word(w: str) -> str:
    if is_arabic(w):
        w = _ARTICLE_AR.sub("", w) if len(w) > 3 else w
        out = [_AR.get(c, "") for c in w]
    else:
        w = _ARTICLE_LAT.sub("", w)
        for a, b in _LAT2:
            w = w.replace(a, b)
        out = [_LAT1.get(c, c if c in "θʃχɣ" else "") for c in w]
    s = "".join(out)
    if len(s) > 1:      # w / y inside a word are long vowels as often as consonants: keep only a leading one
        s = s[0] + s[1:].replace("w", "").replace("y", "")
    return re.sub(r"(.)\1+", r"\1", s)


def skeleton(s: str) -> str:
    words = [w for w in re.split(r"[\s_-]+", _clean(s)) if w and w not in ("al", "el", "ال")]
    return "".join(_word(w) for w in words)


def _dist(a: str, b: str) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb))
        prev = cur
    return prev[-1]


def same(a: str, b: str) -> float:
    """2 sure (same letters), 1 likely (same sound skeleton, e.g. across scripts: ask once), 0.5 maybe (one sound
    apart), 0 different."""
    ca, cb = " ".join(_clean(a).split()), " ".join(_clean(b).split())
    if not ca or not cb:
        return 0
    if ca == cb:
        return 2
    sa, sb = skeleton(a), skeleton(b)
    if not sa or not sb:
        return 0
    if sa == sb:
        return 1
    if min(len(sa), len(sb)) >= 4 and _dist(sa, sb) <= 1:
        return 0.5
    return 0


def best(query: str, names) -> list:
    out = []
    for n in dict.fromkeys(str(x) for x in names if str(x).strip()):
        s = same(query, n)
        if not s and " " not in query.strip():      # one word asked: "Alwarith" may be the first name of two
            words = [w for w in re.split(r"[\s_-]+", _clean(n)) if w and w not in ("al", "el", "ال")]
            if len(words) > 1:
                s = min(1, same(query, words[0])) * 0.5
        if s:
            out.append((s, n))
    out.sort(key=lambda t: -t[0])
    return out


def arabic_queries(latin: str) -> list:
    """Short Arabic strings for an app's search box (it matches the start of words): 'Alwarith' -> ['الو', 'و']."""
    sk = skeleton(latin)
    if not sk or is_arabic(latin):
        return []
    first = _TO_AR.get(sk[0], "")
    if not first:
        return []
    out = []
    if _ARTICLE_LAT.match(_clean(latin).strip()) or _clean(latin).startswith(("al ", "el ")):
        out.append("ال" + first)
    out.append(first)
    return out
