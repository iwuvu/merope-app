"""Drawing in time with the words: each MARK may name the word of its SAY line it illustrates ("at"), and is drawn
when that word is spoken, its pen time stretched or squeezed to last until the next named word.

Timings come from the TTS: Edge sends WordBoundary events (tts.edge_synth); Kokoro and the Windows voice don't, so
estimate() spreads the clip's real length over the words by their share of the characters.

plan(marks, words, beat, elapsed) -> [(delay_s, mark)]: delay from now, and the mark with "pace_s" (its share of
the line) and "sync" (fx may squeeze earlier queued pieces so drawing never lags the voice). A mark without "at"
goes with the previous mark (the first one at the line's start), so old replies draw exactly as before.
Clicky clones checked (findings/15): none times drawing to words; poinky gates per sentence on playback.
"""
import re

LEAD_S = 0.15        # start the pen a moment before the word: the eye expects the line as the word lands
FILL = 0.9           # a piece uses this share of the time until the next named word (a small breath after)
PACE_TYPES = frozenset({"flow", "graph", "plot", "timeline", "steps", "write", "chart", "legend", "sketch", "svg"})

_WORD = re.compile(r"[\w'’-]+", re.UNICODE)


def norm(w: str) -> str:
    return re.sub(r"[^\w]", "", str(w or "").casefold().replace("’", "'"))


def tokens(text: str) -> list[str]:
    return [t for t in (norm(w) for w in _WORD.findall(str(text or ""))) if t]


def estimate(text: str, seconds: float, t0: float = 0.0) -> list[tuple[float, str]]:
    """[(start_s, word)] spread over `seconds` by each word's share of the characters (no TTS timings)."""
    ws = _WORD.findall(str(text or ""))
    if not ws or seconds <= 0:
        return []
    total = sum(len(w) + 1 for w in ws)
    out, acc = [], 0
    for w in ws:
        out.append((round(t0 + seconds * acc / total, 3), w))
        acc += len(w) + 1
    return out


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    if min(len(a), len(b)) >= 4:   # "kidney" ~ "kidneys", "draws" ~ "drawing"
        return a.startswith(b[:4]) and b.startswith(a[:4]) and abs(len(a) - len(b)) <= 3
    return False


def anchor_time(at, words, after: float = 0.0):
    """Start time of the first run of spoken words matching `at` at or after `after`; None when not found."""
    want = tokens(at)
    if not want or not words:
        return None
    said = [(t, norm(w)) for t, w in words]
    for start in (after, 0.0):            # prefer a match after the previous anchor, else anywhere
        for i, (t, _) in enumerate(said):
            if t + 1e-6 < start:
                continue
            if i + len(want) <= len(said) and all(_same(said[i + k][1], want[k]) for k in range(len(want))):
                return t
    if len(want) > 1:                     # a phrase not said verbatim: its longest word that was said
        for w in sorted(set(want), key=len, reverse=True):
            if len(w) >= 3:
                t = anchor_time(w, words, after)
                if t is not None:
                    return t
    return None


def plan(marks: list[dict], words, beat: float, elapsed: float = 0.0, lead: float = LEAD_S):
    """[(delay_s, mark)] for one SAY line's marks. elapsed = seconds since the line started playing."""
    if not marks:
        return []
    times, prev = [], 0.0
    for m in marks:
        t = anchor_time(m.get("at"), words or [], prev) if m.get("at") else None
        t = prev if t is None else t
        times.append(t)
        prev = t
    out = []
    for i, m in enumerate(marks):
        t = times[i]
        later = [x for x in times if x > t + 1e-6]
        end = min(later) if later else beat
        group = [marks[j] for j in range(len(marks)) if abs(times[j] - t) < 1e-6]
        n_paced = sum(1 for g in group if g.get("type") in PACE_TYPES) or 1
        mm = {k: v for k, v in m.items() if k != "at"}
        if beat > 0:
            mm["sync"] = True
            span = end - max(t, elapsed)
            if m.get("type") in PACE_TYPES and span > 0.2:
                mm["pace_s"] = round(span * FILL / n_paced, 2)
        out.append((max(0.0, t - lead - elapsed) if beat > 0 else 0.0, mm))
    return out
