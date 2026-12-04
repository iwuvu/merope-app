"""Search across every Settings page (the box at the top of the Settings list; Ctrl+F / Cmd+F focuses it).

The index is built from data, never by reading QML: each page registers entries with
app.add_settings_search(page_id, entries); SchemaPage pages are indexed from their schema; every page gets an
entry for its own title and subtitle; Shortcuts gets one entry per hotkey (plugins' too). An entry is a dict:

    {"title": "Push to talk",                 # what the result shows (required)
     "subtitle": "Hold it, talk, let go",     # second line, also searched
     "section": "Keys",                       # the group heading it sits under
     "keywords": ["ptt", "hold"],             # extra words people might type
     "anchor": "Push to talk"}                # title of the row / group to scroll to ("" = top of the page)

Matching (search()): case- and accent-insensitive; every word of the query must match a word of the entry, as a
whole word, a word prefix, a piece of a longer word, or a near miss (one typo, two for long words). Results are
ranked by how well and where they match (title before keywords before section/page before subtitle).

QML name `SettingsSearch`: search(text) -> [{page, pageTitle, icon, title, subtitle, section, anchor, score}].
"""
import re
import unicodedata

from PySide6.QtCore import Property, QObject, Signal, Slot

MAX_RESULTS = 40

# Merope's own QML pages (schema pages index themselves). Anchors are the visible row / group titles.
CORE_ENTRIES = {
    "models": [
        {"title": "Answers come from", "section": "Provider", "keywords": ["provider", "ai", "claude", "openai",
                                                                             "ollama", "openrouter", "llm"]},
        {"title": "Account", "section": "Provider", "keywords": ["sign in", "login", "claude"]},
        {"title": "Base URL", "subtitle": "The server's OpenAI-compatible /v1 address", "section": "Provider",
         "keywords": ["server", "endpoint", "custom"]},
        {"title": "Model", "section": "Provider", "keywords": ["haiku", "sonnet", "opus", "llm"]},
        {"title": "Effort", "subtitle": "Low keeps spoken answers quick", "section": "Provider",
         "keywords": ["thinking", "reasoning"]},
        {"title": "API key", "section": "Provider", "keywords": ["token", "secret", "key"]},
        {"title": "Screenshots", "subtitle": "Full sends a screenshot with every question", "section": "Seeing your screen",
         "keywords": ["screen", "vision", "lean"]},
        {"title": "Screenshot width", "section": "Seeing your screen", "keywords": ["resolution", "size"]},
        {"title": "Grid screenshot width", "section": "Seeing your screen", "keywords": ["resolution", "grid"]},
        {"title": "Image quality", "subtitle": "JPEG quality of each screenshot", "section": "Seeing your screen",
         "keywords": ["jpeg", "compression"]},
        {"title": "Recognition model", "subtitle": "Whisper runs on this computer", "section": "Speech recognition",
         "keywords": ["whisper", "stt", "transcription", "speech to text"]},
        {"title": "Runs on", "subtitle": "Auto uses the graphics card when it can", "section": "Speech recognition",
         "keywords": ["gpu", "cpu", "cuda", "device"]},
    ],
    "voice": [
        {"title": "Choose a voice", "subtitle": "How Merope sounds", "keywords": ["kokoro", "tts", "sound"],
         "anchor": ""},
        {"title": "Speed", "subtitle": "How fast Merope talks", "section": "Speaking", "keywords": ["rate", "tts"]},
        {"title": "Voice volume", "section": "Speaking", "keywords": ["loud", "quiet"]},
        {"title": "Captions while Merope talks", "subtitle": "Show what it says at the bottom of your screen",
         "section": "Speaking", "keywords": ["subtitles", "text"]},
        {"title": "Voice engine", "section": "Speaking", "keywords": ["kokoro", "tts", "windows voices"]},
        {"title": "Drawing sounds", "subtitle": "A soft pencil sound while Merope draws", "section": "Sounds",
         "keywords": ["pencil", "audio"]},
        {"title": "Chimes", "subtitle": "Short bells when a job starts, finishes or needs you", "section": "Sounds",
         "keywords": ["bell", "earcons", "notification"]},
        {"title": "Sound volume", "subtitle": "Drawing sounds and chimes", "section": "Sounds"},
        {"title": "Speaker", "subtitle": "Where Merope's voice plays", "section": "Output",
         "keywords": ["output", "headphones", "audio device"]},
        {"title": "Sounds use the same speaker", "section": "Output", "keywords": ["output"]},
        {"title": "Play a test sound", "subtitle": "A chime, then a line in the chosen voice", "section": "Output",
         "keywords": ["test"]},
    ],
    "microphone": [
        {"title": "Microphone", "subtitle": "Used for talking and dictation", "section": "Input",
         "keywords": ["mic", "input", "device", "headset"], "anchor": "Input"},
        {"title": "Test the microphone", "subtitle": "Nothing you say here is saved", "section": "Test",
         "keywords": ["mic test", "level"], "anchor": "Test"},
    ],
    "dictation": [
        {"title": "Dictation key", "subtitle": "Hold to dictate. Double-tap for hands-free", "section": "How it works",
         "keywords": ["shortcut", "hotkey", "type"]},
        {"title": "Clean up what I say", "subtitle": "Fixes punctuation and capitals and drops filler words",
         "section": "How it works", "keywords": ["punctuation", "filler"]},
        {"title": "Language", "subtitle": "Detect works for most people", "section": "How it works",
         "keywords": ["english", "detect", "stt"]},
        {"title": "Your words", "subtitle": "Names, product words and jargon Merope should spell your way",
         "keywords": ["vocabulary", "dictionary", "spelling"]},
    ],
    "shortcuts": [
        {"title": "Hold before listening", "subtitle": "How long the key must be held on its own",
         "section": "Push to talk", "keywords": ["delay", "ptt"]},
    ],
    "cursor": [
        {"title": "Colour", "subtitle": "The star and everything it draws use this colour",
         "keywords": ["color", "starlight", "theme"]},
        {"title": "Clear drawings after", "subtitle": "Marks fade this long after Merope stops talking",
         "section": "Drawings", "keywords": ["fade", "timeout"]},
        {"title": "Snap to real controls", "section": "Drawings", "keywords": ["pointing", "ring"]},
        {"title": "Handwritten notes", "subtitle": "Write labels and sticky notes in Ink Free", "section": "Drawings",
         "keywords": ["font", "handwriting"]},
        {"title": "Hide the floating cursor", "subtitle": "The star only appears when Merope points at something",
         "section": "The floating star", "keywords": ["star", "pointer"]},
        {"title": "Show updates beside the cursor", "section": "The floating star", "keywords": ["notes", "jobs"]},
        {"title": "Shake to detach", "section": "The floating star", "keywords": ["mouse", "shake"]},
        {"title": "Screen highlight", "subtitle": "While you hold the talk key, the pointer paints a highlight",
         "section": "The floating star", "keywords": ["highlighter", "paint"]},
    ],
    "privacy": [
        {"title": "How freely Merope acts", "section": "Permissions", "keywords": ["auto", "ask", "permission mode"]},
        {"title": "Quick check for unclear commands", "section": "Permissions", "keywords": ["classifier"]},
        {"title": "Background jobs get full access too", "section": "Permissions",
         "keywords": ["bypass", "bypassPermissions", "jobs"]},
        {"title": "Always ask me first for", "subtitle": "Payments, passwords and security settings always ask",
         "keywords": ["confirm", "delete", "payments"]},
        {"title": "What Merope did on her own", "subtitle": "The last 100 things she did without asking",
         "keywords": ["audit", "log", "history"]},
        {"title": "Backups", "section": "What Merope did on her own", "keywords": ["restore", "undo"]},
        {"title": "Page reader", "subtitle": "Send the text of the window in front with your question",
         "section": "What Merope reads", "keywords": ["page text"]},
        {"title": "Screenshots", "subtitle": "When Merope looks at your screen", "section": "What Merope reads",
         "keywords": ["screen", "capture"]},
        {"title": "Always allowed", "subtitle": "Things you told Merope to stop asking about",
         "keywords": ["revoke", "allow list", "trusted"]},
        {"title": "Chat history", "section": "What Merope keeps", "keywords": ["conversations", "clear", "delete"]},
        {"title": "Memories", "section": "What Merope keeps", "keywords": ["remember", "forget"]},
        {"title": "Data folder", "section": "What Merope keeps", "keywords": ["files", "storage"]},
        {"title": "API keys", "subtitle": "Stored encrypted on this computer", "section": "What Merope keeps",
         "keywords": ["secrets", "encryption", "token"]},
    ],
    "about": [
        {"title": "Right now", "subtitle": "Model, voice, speech recognition and Claude Code",
         "keywords": ["status", "info"]},
        {"title": "Versions", "subtitle": "Python and Qt versions", "keywords": ["version", "python", "qt", "pyside"]},
        {"title": "Log", "section": "Troubleshooting", "keywords": ["logs", "debug", "merope.log"]},
        {"title": "Something not working", "subtitle": "Help checks the microphone, the model and the overlay",
         "section": "Troubleshooting", "keywords": ["help", "doctor", "fix"]},
        {"title": "Merope's folder", "section": "Troubleshooting", "keywords": ["install", "location"]},
    ],
    "agents": [
        {"title": "Claude Code CLI", "section": "Claude Code", "keywords": ["claude code", "cli", "install"]},
        {"title": "Model", "subtitle": "Haiku is quickest, Opus is the most capable", "section": "How jobs run",
         "keywords": ["haiku", "sonnet", "opus"]},
        {"title": "Jobs at the same time", "subtitle": "The rest wait in the queue", "section": "How jobs run",
         "keywords": ["parallel", "concurrency", "queue"]},
        {"title": "Time limit per run", "section": "How jobs run", "keywords": ["timeout", "minutes"]},
        {"title": "Stop a job that stalls", "section": "How jobs run", "keywords": ["stall", "timeout"]},
        {"title": "Allow commands", "section": "How jobs run", "keywords": ["shell", "powershell", "terminal"]},
        {"title": "Your agents", "subtitle": "Each job goes to the agent that fits it best",
         "keywords": ["rename", "names"]},
        {"title": "Speak when a job starts or finishes", "section": "Updates", "keywords": ["announce", "voice"]},
        {"title": "Suggest agent tasks", "section": "Updates", "keywords": ["ideas", "morning"]},
        {"title": "Agent folder", "section": "Files", "keywords": ["output", "folder"]},
    ],
    "routines": [
        {"title": "Your routines", "subtitle": "Jobs that repeat on a schedule",
         "keywords": ["schedule", "cron", "repeat", "daily"]},
    ],
    "integrations": [
        {"title": "Custom connectors", "subtitle": "Add any MCP server by its URL or as a command",
         "keywords": ["mcp", "server", "connector", "apps"], "anchor": "Don't see your app?"},
    ],
    "calling": [
        {"title": "How you talk to Merope", "section": "Microphone", "keywords": ["open mic", "always listening"]},
        {"title": "Wake Merope with a word", "section": "Wake word", "keywords": ["hey", "hotword", "wake word"]},
        {"title": "The word", "section": "Wake word", "keywords": ["wake word", "secret"]},
        {"title": "Clear voice on Bluetooth earbuds", "section": "Wake word", "keywords": ["airpods", "headset"]},
        {"title": "Answer when I call their name", "section": "Listen for names", "keywords": ["names", "atlas"]},
        {"title": "Names", "section": "Listen for names", "keywords": ["atlas", "sisters", "taygete"]},
        {"title": "Keep listening after a reply", "section": "Conversation", "keywords": ["follow up"]},
        {"title": "How sure before answering", "section": "Conversation", "keywords": ["sensitivity", "threshold"]},
        {"title": "Soft chime when they hear their name", "section": "Conversation", "keywords": ["sound", "bell"]},
        {"title": "During calls", "section": "Pause listening", "keywords": ["meeting", "zoom", "teams"]},
        {"title": "In full-screen apps and games", "section": "Pause listening", "keywords": ["fullscreen", "game"]},
        {"title": "In quiet mode", "section": "Pause listening", "keywords": ["quiet", "mute"]},
        {"title": "Test: say a name", "section": "Test", "keywords": ["test"], "anchor": "Test"},
        {"title": "Forget what they learned", "section": "Test", "keywords": ["reset", "corrections"]},
    ],
    "companions": [
        {"title": "Answering now", "section": "Who you talk to", "keywords": ["atlas", "both", "switch"]},
        {"title": "Banter", "section": "Personality", "keywords": ["chatter", "jokes"]},
        {"title": "Match my mood", "section": "Personality", "keywords": ["serious", "tone"]},
        {"title": "Your mood right now", "section": "Personality", "keywords": ["mood"]},
        {"title": "Let them start a conversation", "section": "Speaking up on their own",
         "keywords": ["check in", "proactive"]},
        {"title": "How often", "section": "Speaking up on their own", "keywords": ["frequency"]},
        {"title": "Quiet time", "section": "Speaking up on their own", "keywords": ["quiet", "mute", "do not disturb"],
         "anchor": "Speaking up on their own"},
    ],
    "heyclicky": [
        {"title": "Watch for HeyClicky updates", "section": "Watching", "keywords": ["changelog"]},
        {"title": "Tell me out loud", "section": "Watching", "keywords": ["speak", "announce"]},
        {"title": "Compare the code", "section": "Watching", "keywords": ["rea", "diff"]},
        {"title": "Check time", "section": "Watching", "keywords": ["daily", "schedule"]},
        {"title": "Reports", "keywords": ["versions", "changes"]},
    ],
}


# ------------------------------------------------------------------------------------------------ matching
def normalize(text) -> str:
    """Lower case, accents dropped, everything but letters and digits turned into spaces."""
    s = unicodedata.normalize("NFKD", str(text or "")).casefold()
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", s).strip()


def words(text) -> list[str]:
    return normalize(text).split()


def _edit_distance(a: str, b: str, limit: int) -> int:
    """Damerau-Levenshtein (adjacent swaps count once), giving up past limit."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev2, prev = None, list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[-1]


def word_score(token: str, word: str) -> float:
    """How well one query word matches one entry word: 1 exact, .9 prefix, .6 inside, .5 near miss, else 0."""
    if token == word:
        return 1.0
    if word.startswith(token):
        return 0.9
    if len(token) >= 3 and token in word:
        return 0.6
    if len(token) >= 4:
        limit = 2 if len(token) >= 8 else 1
        # a typo in the whole word ("microphne") or in the part typed so far ("microhp" ~ "microph...")
        if _edit_distance(token, word, limit) <= limit or _edit_distance(token, word[:len(token)], limit) <= limit:
            return 0.5
    return 0.0


FIELD_WEIGHTS = (("title", 1.0), ("keywords", 0.85), ("section", 0.6), ("pageTitle", 0.6), ("subtitle", 0.45))


def score_entry(query_words: list[str], query_text: str, entry: dict) -> float:
    """0 when some query word matches nothing in the entry; otherwise higher is better."""
    if not query_words:
        return 0.0
    fields = entry["_words"]
    total = 0.0
    for tok in query_words:
        best = 0.0
        for name, weight in FIELD_WEIGHTS:
            for w in fields.get(name, ()):
                s = word_score(tok, w) * weight
                if s > best:
                    best = s
        if best == 0.0:
            return 0.0
        total += best
    score = total / len(query_words)
    title = entry["_title"]
    if title.startswith(query_text):
        score += 0.5            # "push to" -> "Push to talk"
    elif query_text in title:
        score += 0.3
    elif query_text in entry["_keywords"]:
        score += 0.2
    if entry.get("kind") == "page":
        score += 0.05           # the page itself first among equals
    return score


def prepare(entry: dict) -> dict:
    """Copy of entry with its search fields precomputed."""
    e = dict(entry)
    e["title"] = str(e.get("title") or "")
    e["subtitle"] = str(e.get("subtitle") or "")
    e["section"] = str(e.get("section") or "")
    kws = e.get("keywords") or []
    e["keywords"] = [str(k) for k in ([kws] if isinstance(kws, str) else kws)]
    if e.get("anchor") is None:
        e["anchor"] = e["title"]
    e["_title"] = normalize(e["title"])
    e["_keywords"] = " | ".join(normalize(k) for k in e["keywords"])
    e["_words"] = {"title": words(e["title"]), "subtitle": words(e["subtitle"]), "section": words(e["section"]),
                   "pageTitle": words(e.get("pageTitle", "") + " " + str(e.get("group") or "")),
                   "keywords": [w for k in e["keywords"] for w in words(k)]}
    return e


def search(entries: list[dict], query: str, limit: int = MAX_RESULTS) -> list[dict]:
    """Prepared entries (prepare()) matching query, best first; entries keep their order among equal scores."""
    q = normalize(query)
    toks = q.split()
    if not toks:
        return []
    scored = []
    for i, e in enumerate(entries):
        s = score_entry(toks, q, e)
        if s > 0:
            scored.append((-s, i, e))
    scored.sort(key=lambda t: (t[0], t[1]))
    out, seen = [], set()
    for neg, _, e in scored:
        key = (e.get("page"), e.get("anchor"), e["title"])
        if key in seen:
            continue
        seen.add(key)
        r = {k: v for k, v in e.items() if not k.startswith("_")}
        r["score"] = round(-neg, 4)
        out.append(r)
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------------------------------------ index
def schema_entries(schema) -> list[dict]:
    """Entries for a SchemaPage schema: one per titled group and one per row with a title."""
    s = list(schema or [])
    groups = s if s and isinstance(s[0], dict) and "rows" in s[0] else [{"title": "", "rows": s}]
    out = []
    for g in groups:
        gtitle = str(g.get("title") or "")
        if gtitle:
            out.append({"title": gtitle, "subtitle": str(g.get("footer") or ""), "anchor": gtitle})
        for r in g.get("rows") or []:
            if not isinstance(r, dict):
                continue
            title = r.get("title") or ""
            if not title:
                continue
            kws = [str(x) for x in (r.get("keywords") or [])]
            if r.get("label"):
                kws.append(str(r["label"]))
            if r.get("key"):
                kws.append(str(r["key"]).replace(".", " "))
            out.append({"title": str(title), "subtitle": str(r.get("subtitle") or ""), "section": gtitle,
                        "keywords": kws, "anchor": str(title)})
    return out


class SearchIndex:
    """Entries per settings page. pages: [{id, title, subtitle, icon, schema, group?}] in sidebar order; group is
    the title of the Settings section the page sits in ("Voice & listening"), searched with the page title."""

    def __init__(self):
        self._registered: dict[str, list[dict]] = {}
        self._providers: dict[str, object] = {}

    def register(self, pid: str, entries, replace: bool = False):
        cur = [] if replace else self._registered.get(pid, [])
        self._registered[pid] = cur + [dict(e) for e in (entries or []) if isinstance(e, dict) and e.get("title")]

    def provider(self, pid: str, fn):
        """fn() -> entries, called on every rebuild (for lists that change, like the hotkeys)."""
        self._providers[pid] = fn

    def build(self, pages: list[dict]) -> list[dict]:
        out = []
        for p in pages:
            pid, ptitle = p.get("id", ""), p.get("title", "")
            base = {"page": pid, "pageTitle": ptitle, "icon": p.get("icon", ""), "group": p.get("group", "")}
            out.append(prepare({**base, "kind": "page", "title": ptitle, "subtitle": p.get("subtitle", ""),
                                "anchor": "", "pageTitle": ""}))
            raw = list(self._registered.get(pid, []))
            if p.get("schema"):
                raw += schema_entries(p["schema"])
            fn = self._providers.get(pid)
            if fn is not None:
                try:
                    raw += list(fn() or [])
                except Exception:  # noqa: BLE001
                    pass
            for e in raw:
                out.append(prepare({**base, "kind": "setting", **e, "page": pid, "pageTitle": ptitle}))
        return out


class SettingsSearch(QObject):
    """QML name `SettingsSearch`. Rebuilds the index lazily whenever the page registry changes."""
    changed = Signal()

    def __init__(self, registry, app=None, parent=None):
        super().__init__(parent)
        self.app = app
        self.registry = registry
        self.index = SearchIndex()
        self._entries = None
        for pid, entries in CORE_ENTRIES.items():
            self.index.register(pid, entries)
        self.index.provider("shortcuts", self._shortcut_entries)
        try:
            registry.changed.connect(self.invalidate)
        except AttributeError:
            pass

    def register(self, pid, entries, replace=False):
        self.index.register(pid, entries, replace)
        self.invalidate()

    def invalidate(self, *_):
        self._entries = None
        self.changed.emit()

    def entries(self) -> list[dict]:
        if self._entries is None:
            pages = self.registry._get_settings()
            try:
                from .bridge import settings_sections
                group = {pid: s["title"] for s in settings_sections(pages) for pid in s["pages"]}
            except Exception:  # noqa: BLE001
                group = {}
            for p in pages:
                p["group"] = group.get(p["id"], "")
            self._entries = self.index.build(pages)
        return self._entries

    def _shortcut_entries(self):
        from .keys_backend import ORDER, SUBTITLES, title_of
        names = list(ORDER)
        cfg = getattr(self.app, "cfg", None) or {}
        hk = cfg.get("hotkeys") if isinstance(cfg, dict) else None
        for n in list(getattr(self.app, "_hotkey_titles", {}) or {}) + list(hk or {}):
            if n not in names:
                names.append(n)
        out = []
        for n in names:
            title = title_of(self.app, n)
            out.append({"title": title, "subtitle": SUBTITLES.get(n, ""), "section": "Keys",
                        "keywords": ["shortcut", "hotkey", "key", n.replace("_", " ")], "anchor": title})
        return out

    @Slot(str, result="QVariantList")
    def search(self, text):
        return search(self.entries(), text)

    def _count(self):
        return len(self.entries())

    count = Property(int, _count, notify=changed)
