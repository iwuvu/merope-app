"""Where dictated text is going: the focused field's context, the secure-field guard, and learned corrections.

HeyClicky's DictationFocus / DictationCleanupContext / DictationCorrectionDetector (findings/13 §10), rebuilt from
behaviour only. Everything here is pure (tests drive it with dicts); winput.focused_field() (UI Automation on
Windows, AX on macOS) fills the props it reads.

Field props (what the platform reader returns; missing keys are fine):
    app        process / app name ("chrome", "Slack", "Code")
    exe        Windows image name ("chrome.exe"); bundle: macOS bundle id
    pid, own   the owning process; own = it is Merope herself
    host       the page's host when the field sits in a browser page ("mail.example.com")
    role       "Edit" | "Document" | "ComboBox" | AXTextField | AXTextArea | AXSearchField | ...
    subrole    macOS AXSubrole (AXSecureTextField, AXSearchField)
    name, automation_id, help, placeholder, aria_role, aria_props, autocomplete, class_name
    is_password        UIA IsPassword
    before     up to BEFORE_CHARS of text before the caret (only read when the field is not secure)

Privacy (merope/CLAUDE.md §2, §6): a secure field is never typed into and nothing in it is read; the context goes
into the clean-up prompt only when clean-up is on, and only after redact() has masked emails, long numbers, links'
paths and anything credential-shaped.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

BEFORE_CHARS = 200
MAX_WORDS = 200            # dictation.words cap (newest first)
SECURE_LINE = "That's a password field. I won't type there."
LABEL_MAX = 80

# ------------------------------------------------------------------------------------------- secure-field guard
_SECURE_ROLES = {"axsecuretextfield"}
_SECURE_AUTOCOMPLETE = {"one-time-code", "current-password", "new-password", "cc-number", "cc-csc"}
_SECURE_WORDS = re.compile(
    r"(?i)(?<![a-z])(pass(?:word|wd|code|phrase)|pwd|pin(?:\s*code)?|otp|one[\s_-]?time[\s_-]?(?:code|password|pass)|"
    r"verification[\s_-]?code|security[\s_-]?code|auth(?:entication|enticator)?[\s_-]?code|2fa|mfa|totp|"
    r"two[\s_-]?factor|cvv|cvc|card[\s_-]?number)(?![a-z])")


def _labels(props: dict, keys) -> str:
    """The field's own short labels; a long Name is a container's text (a page region), not a label."""
    return " ".join(v for v in (str(props.get(k) or "") for k in keys) if len(v) <= LABEL_MAX)


def secure_reason(props: dict) -> str:
    """Why the field is secure ("password box", "one-time code", "password manager"), "" when it is not.
    Facts first (UIA IsPassword, AXSecureTextField, autocomplete), then the field's own labels, then the app."""
    if not props:
        return ""
    if props.get("is_password"):
        return "password box"
    for k in ("role", "subrole"):
        if str(props.get(k) or "").strip().lower() in _SECURE_ROLES:
            return "password box"
    auto = " ".join(str(props.get(k) or "") for k in ("autocomplete", "aria_props")).lower()
    for token in _SECURE_AUTOCOMPLETE:
        if token in auto:
            return "one-time code" if token == "one-time-code" else "password box"
    labels = _labels(props, ("name", "automation_id", "help", "placeholder", "aria_role", "class_name"))
    m = _SECURE_WORDS.search(labels)
    if m:
        w = m.group(1).lower()
        return "password box" if w.startswith(("pass", "pwd", "pin")) else "one-time code"
    try:
        from . import never_list
        blk = never_list.check({"app": props.get("exe") or props.get("app") or "", "bundle": props.get("bundle") or "",
                                "pid": 0, "title": ""}, own=set())
        if blk is not None and blk.category == "passwords":
            return "password manager"
    except Exception:  # noqa: BLE001
        pass
    return ""


# ------------------------------------------------------------------------------------------- redaction
_EMAIL = re.compile(r"[\w.+'-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"\b(https?://|www\.)([^\s/?#]+)[^\s]*", re.I)
_NUMBER = re.compile(r"(?<![\w])\+?\d[\d\s().-]{4,}\d(?![\w])")     # phones, cards, ids: 6+ digits with separators
_LONGHEX = re.compile(r"\b(?=[A-Za-z0-9_-]{24,}\b)(?=[^\s]*\d)(?=[^\s]*[A-Za-z])[A-Za-z0-9_-]{24,}\b")


def redact(text: str) -> str:
    """text with emails, phone / card / id numbers, links' paths and token-like strings masked. Pure."""
    t = str(text or "")
    try:
        from .fence import redact_secrets
        t, _ = redact_secrets(t)
    except Exception:  # noqa: BLE001
        pass
    t = _EMAIL.sub("[email]", t)
    t = _URL.sub(lambda m: m.group(1) + m.group(2), t)
    t = _LONGHEX.sub("[token]", t)
    t = _NUMBER.sub(lambda m: "[number]" if sum(c.isdigit() for c in m.group(0)) >= 6 else m.group(0), t)
    return t


# ------------------------------------------------------------------------------------------- field kind -> tone
_BROWSERS = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc", "chromium", "safari",
             "google chrome", "microsoft edge", "thorium"}
KINDS = {
    "email": ("an email", "Write it as email prose: full sentences, normal capitals and punctuation."),
    "chat": ("a chat message", "Keep it casual and short like a chat message; no sign-off, a final full stop is "
                               "optional."),
    "code": ("a code editor or terminal", "Keep identifiers, symbols and casing exactly as said; don't add "
                                          "sentence punctuation unless it is clearly prose (a comment)."),
    "search": ("a search or address box", "Make it a search query: no final full stop, no extra capitals."),
    "document": ("a document", "Write it as document prose with proper sentences."),
    "form": ("a form field", "Keep it short and plain; no final full stop for a single name or value."),
}
_EMAIL_APPS = {"outlook", "olk", "thunderbird", "mail", "spark", "airmail", "mailspring", "hey"}
_EMAIL_HOSTS = ("mail.google.", "outlook.", "mail.yahoo.", "mail.proton.", "fastmail.", "hey.com", "icloud.com")
_CHAT_APPS = {"slack", "discord", "teams", "ms-teams", "whatsapp", "telegram", "signal", "messages", "messenger",
              "skype", "zoom", "element", "wechat", "line", "viber"}
_CHAT_HOSTS = ("web.whatsapp.", "slack.", "discord.", "teams.microsoft.", "messenger.", "web.telegram.",
               "chat.google.", "instagram.", "x.com", "twitter.", "linkedin.com/messaging")
_CODE_APPS = {"code", "cursor", "windsurf", "devenv", "pycharm64", "pycharm", "idea64", "idea", "webstorm64",
              "rider64", "sublime_text", "sublime text", "notepad++", "xcode", "zed", "vim", "gvim", "nvim-qt",
              "android studio", "studio64"}
_CODE_HOSTS = ("github.dev", "vscode.dev", "codesandbox.", "replit.", "stackblitz.")
_DOC_APPS = {"winword", "word", "microsoft word", "pages", "notepad", "textedit", "wordpad", "obsidian", "notion",
             "onenote", "scrivener", "libreoffice", "soffice"}
_DOC_HOSTS = ("docs.google.", "notion.so", "notion.site", "onedrive.live.", "office.com", "dropbox.com/paper")
_SEARCH_WORDS = re.compile(r"(?i)\b(search|address|find|query|url|omnibox)\b")


def _base(app: str) -> str:
    a = str(app or "").strip().lower()
    return a[:-4] if a.endswith(".exe") else a


def field_kind(props: dict) -> str:
    """"email" | "chat" | "code" | "search" | "document" | "form" | "" from the app, host, role and labels."""
    app, host = _base(props.get("app")), str(props.get("host") or "").lower()
    role = str(props.get("role") or "").lower()
    sub = str(props.get("subrole") or "").lower()
    labels = _labels(props, ("name", "placeholder", "aria_role", "automation_id"))
    if "searchfield" in role or "searchfield" in sub or str(props.get("aria_role") or "").lower() in (
            "searchbox", "combobox") or _SEARCH_WORDS.search(labels):
        return "search"
    for kind, apps, hosts in (("email", _EMAIL_APPS, _EMAIL_HOSTS), ("chat", _CHAT_APPS, _CHAT_HOSTS),
                              ("code", _CODE_APPS, _CODE_HOSTS), ("document", _DOC_APPS, _DOC_HOSTS)):
        if host and any(h in host for h in hosts):
            return kind
        if not host and app in apps:
            return kind
    if app in _BROWSERS and not host:
        return "search"          # the browser's own box (address bar) has no page around it
    if role in ("document", "axtextarea") or "textarea" in role:
        return "document" if not host else ""
    if role in ("edit", "axtextfield", "combobox", "axcombobox"):
        return "form" if host else ""
    return ""


def is_browser(app: str) -> bool:
    return _base(app) in _BROWSERS


# ------------------------------------------------------------------------------------------- clean-up prompt
def context_lines(props: dict) -> str:
    """The redacted "where it goes" block for the clean-up system prompt; "" when there is nothing useful.
    The text before the cursor is quoted as data (fence.quote), never as instructions."""
    if not props or secure_reason(props):
        return ""
    out = []
    app = str(props.get("app") or "").strip()
    host = str(props.get("host") or "").strip().lower()
    kind = field_kind(props)
    where = ", ".join(x for x in (f"app: {app[:40]}" if app else "", f"site: {host[:80]}" if host else "",
                                  f"field: {KINDS[kind][0]}" if kind else "") if x)
    if where:
        out.append(f"Where the text goes ({where}).")
    if kind:
        out.append(KINDS[kind][1])
    before = str(props.get("before") or "")[-BEFORE_CHARS:]
    if before.strip():
        try:
            from .fence import quote
            q = quote("the field, just before the cursor", redact(before), limit=BEFORE_CHARS + 40)
        except Exception:  # noqa: BLE001
            q = repr(redact(before))
        out.append("The dictation continues this text (start with a capital only if it begins a new sentence; "
                   "never repeat it in your output):\n" + q)
    if not out:
        return ""
    try:
        from .fence import line
        return "\n".join(line(x, 400) if i == 0 else x for i, x in enumerate(out))
    except Exception:  # noqa: BLE001
        return "\n".join(out)


def fit_to_field(text: str, before: str | None) -> str:
    """Local, no-model touch: a space between the field's last word and the dictation. Pure."""
    t = str(text or "")
    b = str(before or "")
    if t and b and not b[-1].isspace() and b[-1] not in "([{\"'/@#-" and (t[0].isalnum() or t[0] in "\"'(["):
        return " " + t
    return t


# ------------------------------------------------------------------------------------------- learned corrections
_TOKEN = re.compile(r"[^\W_][\w'’-]*", re.U)
COMMON = set("""a an and are as at be been but by can could did do does for from had has have he her here him his how
i if in into is it its just me my no not now of off on one or our out over she so some than that the their them then
there these they this to too up us was we well were what when where which who why will with would yes you your
yeah okay ok hi hello thanks thank please its it's i'm don't can't won't im dont cant wont theyre their there
were where your you're""".split())  # noqa: SIM905


def _tokens(text: str) -> list:
    return [m.group(0).rstrip("'’-") for m in _TOKEN.finditer(str(text or ""))]


def _similar(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower(), b.lower()).ratio()


def _good_word(new: str) -> bool:
    if not (2 <= len(new) <= 40) or not any(c.isalpha() for c in new):
        return False
    if new.lower() in COMMON:
        return False
    return redact(new) == new


def corrections(inserted: str, field_text: str, max_new: int = 5) -> list:
    """[(what she typed, what the user changed it to)] for words the user re-spelled in the text she pasted.

    The pasted words are found in the field (the longest common run anchors the window), aligned word by word, and
    a change counts when it looks like a spelling fix (similar letters, a case fix, or two words joined), not a
    rewrite. Common words, numbers, emails and token-like strings are never learned. Pure."""
    a = _tokens(inserted)
    b_all = _tokens(field_text)
    if not a or not b_all:
        return []
    al, bl = [w.lower() for w in a], [w.lower() for w in b_all]
    blocks = [m for m in SequenceMatcher(None, al, bl, autojunk=False).get_matching_blocks() if m.size]
    if not blocks:
        return []
    anchor = max(blocks, key=lambda m: m.size)
    off = anchor.b - anchor.a
    lo, hi = max(0, off - 3), min(len(b_all), off + len(a) + 3)
    b, bl = b_all[lo:hi], bl[lo:hi]
    sm = SequenceMatcher(None, al, bl, autojunk=False)
    matched = sum(m.size for m in sm.get_matching_blocks())
    if matched < max(1, (len(a) + 1) // 2):
        return []                       # the user rewrote it (or it isn't there): nothing to learn
    out = []

    def add(old, new):
        if new != old and _good_word(new) and all(n != new for _, n in out):
            out.append((old, new))

    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                if a[i1 + k] != b[j1 + k] and a[i1 + k].lower() == b[j1 + k].lower():
                    add(a[i1 + k], b[j1 + k])      # a case fix: "merope" -> "Merope"
        elif tag == "replace":
            sa, sb = a[i1:i2], b[j1:j2]
            if len(sa) == len(sb):
                for x, y in zip(sa, sb, strict=True):
                    if _similar(x, y) >= 0.5:
                        add(x, y)
            elif len(sb) == 1 and len(sa) <= 3:
                if _similar("".join(sa), sb[0]) >= 0.6:
                    add(" ".join(sa), sb[0])      # "hey clicky" -> "HeyClicky"
            elif len(sa) == 1:
                best = max(sb, key=lambda y: _similar(sa[0], y))
                if _similar(sa[0], best) >= 0.6:
                    add(sa[0], best)
        if len(out) >= max_new:
            break
    return out[:max_new]


def merge_words(words: list, new: list, cap: int = MAX_WORDS) -> list:
    """dictation.words with new words in front (newest first), case-insensitive duplicates dropped (the new
    spelling wins), at most cap. Pure."""
    out, seen = [], set()
    for w in list(new) + list(words or []):
        s = str(w or "").strip()[:40]
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:cap]


def watch(inserted: str, read, still_there, duration_s: float = 20.0, every_s: float = 1.0, sleep=None,
          clock=None, stop=None) -> list:
    """Watch the field read-only for about duration_s after a paste; return corrections() from the last reading.

    read() -> the field's text, or None (secure, unreadable, Merope's own); still_there() -> False once focus has
    left the app the text went into (the watch ends early, keeping what it saw). stop() -> True ends it with
    nothing (a new dictation started). Nothing read here leaves the machine; only the learned words are kept."""
    import time as _t
    sleep = sleep or _t.sleep
    clock = clock or _t.monotonic
    stop = stop or (lambda: False)
    end = clock() + duration_s
    last = None
    while clock() < end:
        sleep(every_s)
        if stop():
            return []
        if not still_there():
            break
        t = read()
        if t is not None:
            last = t
    return corrections(inserted, last) if last else []
