"""Voice cues in spoken lines (docs/soul-architecture.md §1.5, stage A for Kokoro).

The model may put [sighs] [scoffs] [softly] [annoyed] [laughs softly] [hesitates] [warm] [tired] [excited] inside a
SAY line. Kokoro can't laugh or sigh, so each cue becomes what it can do: a speed change for the line and, for
sighs and hesitations, a short pause before the words (an ellipsis Kokoro renders as a breath-length pause).
The cues are removed from captions, chat and history. A future expressive TTS can take the same tags.
"""
import re

CUES = {   # cue -> (speed multiplier, pause before)
    "sighs": (0.94, True), "sigh": (0.94, True), "hesitates": (0.95, True), "pause": (1.0, True),
    "softly": (0.94, False), "whispers": (0.92, False), "tired": (0.93, False), "warm": (0.97, False),
    "annoyed": (1.04, False), "scoffs": (1.03, False), "sarcastic": (1.0, False),
    "laughs softly": (1.02, False), "laughs": (1.04, False), "chuckles": (1.02, False),
    "excited": (1.08, False), "quickly": (1.08, False), "firmly": (0.98, False),
}
_TAG = re.compile(r"\s*\[([a-z][a-z ]{1,20})\]\s*", re.I)


def parse_tags(text: str) -> tuple[str, float]:
    """'[sighs] Fine, it's done.' -> ('... Fine, it's done.', 0.94). Unknown [tags] are removed too."""
    mul, pause = 1.0, False
    for m in _TAG.finditer(text or ""):
        cue = m.group(1).strip().lower()
        if cue in CUES:
            s, p = CUES[cue]
            mul *= s
            pause = pause or (p and m.start() == 0)
    clean = _TAG.sub(" ", text or "").strip()
    clean = re.sub(r"\s{2,}", " ", clean)
    if pause and clean:
        clean = "... " + clean
    return clean, round(max(0.85, min(1.15, mul)), 3)


def strip_tags(text: str) -> str:
    return re.sub(r"^\.\.\.\s*", "", parse_tags(text)[0])
