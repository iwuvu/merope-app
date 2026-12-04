"""Kokoro voices for Settings > Voice: display name, accent, and a few trait words per voice.

Voice ids look like "af_heart": first letter = language/accent (a American, b British, ...), second = f/m.
Trait words are Merope's own short descriptions (by ear), not Kokoro's grades.
"""

ACCENTS = {"a": "American", "b": "British", "e": "Spanish", "f": "French", "h": "Hindi", "i": "Italian",
           "j": "Japanese", "p": "Portuguese", "z": "Mandarin"}

# English voices of Kokoro v1.0 (the full list when the model isn't loaded, e.g. in previews)
KNOWN = [
    "af_heart", "af_bella", "af_nicole", "af_aoede", "af_kore", "af_sarah", "af_nova", "af_sky", "af_alloy",
    "af_jessica", "af_river", "am_michael", "am_fenrir", "am_puck", "am_echo", "am_eric", "am_liam", "am_onyx",
    "am_adam", "am_santa", "bf_emma", "bf_isabella", "bf_alice", "bf_lily", "bm_george", "bm_fable", "bm_lewis",
    "bm_daniel",
]

TRAITS = {
    "af_heart": "Warm, bright, friendly", "af_bella": "Lively, expressive", "af_nicole": "Soft, close, calm",
    "af_aoede": "Smooth, even", "af_kore": "Clear, composed", "af_sarah": "Plain, steady",
    "af_nova": "Crisp, modern", "af_sky": "Light, airy", "af_alloy": "Neutral, measured",
    "af_jessica": "Casual, quick", "af_river": "Relaxed, low",
    "am_michael": "Warm, grounded", "am_fenrir": "Deep, firm", "am_puck": "Playful, quick",
    "am_echo": "Clear, even", "am_eric": "Direct, confident", "am_liam": "Easygoing, young",
    "am_onyx": "Deep, slow", "am_adam": "Gravelly, plain", "am_santa": "Jolly, round",
    "bf_emma": "Gentle, poised", "bf_isabella": "Bright, articulate", "bf_alice": "Brisk, neat",
    "bf_lily": "Soft, young", "bm_george": "Rich, classic", "bm_fable": "Storyteller, warm",
    "bm_lewis": "Low, careful", "bm_daniel": "Calm, formal",
}
RECOMMENDED = ["af_heart", "af_bella", "af_nicole", "am_michael", "am_fenrir", "am_puck", "bf_emma", "bf_isabella",
               "bm_george", "bm_fable", "bf_alice", "bm_lewis"]


def describe(vid: str) -> dict:
    """{id, name, accent, gender, traits, recommended}"""
    pre, _, name = vid.partition("_")
    accent = ACCENTS.get(pre[:1], "")
    gender = {"f": "Female", "m": "Male"}.get(pre[1:2], "")
    return {"id": vid, "name": (name or vid).replace("_", " ").title(), "accent": accent, "gender": gender,
            "traits": TRAITS.get(vid, ""), "recommended": vid in RECOMMENDED}


def voice_list(available: list[str] | None = None, english_only: bool = True) -> list[dict]:
    """Voices to show: the speaker's (when loaded) or the known English ones, recommended first."""
    ids = list(available) if available else list(KNOWN)
    if english_only:
        ids = [v for v in ids if v[:1] in ("a", "b")]
    order = {}
    for i, v in enumerate(RECOMMENDED + KNOWN):
        order.setdefault(v, i)
    ids.sort(key=lambda v: (order.get(v, 999), v))
    return [describe(v) for v in ids]
