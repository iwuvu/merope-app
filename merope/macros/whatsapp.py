"""whatsapp: send_file, send_text and open_chat in WhatsApp Desktop, through its accessibility tree.

Tier 1 first: when WhatsApp is linked as a device (merope/wa_bridge.py; config whatsapp.bridge "auto", the default),
the chat is found among the linked account's chats (names.best + the aliases you confirmed; likely/maybe names are
asked once and remembered) and the text or file goes through the API after the same consent as below, with the
evidence "sent via linked WhatsApp (API)". open_chat uses it to know who, then shows the chat on screen. Not linked,
switched off, or the API fails: everything below runs unchanged.

Then, only with config apppage.enabled (off by default), send_text tries WhatsApp's own page (merope/apppage.py: the
WebView2 debug port, after a first-time "close and reopen WhatsApp once?"): search box -> chat row -> header check
-> type into the message box (read back) -> Enter -> the text shows once more in the conversation's DOM. Same one-use
permit. Anything going wrong before the message box is touched falls through to the screen route below.

Proof at every step (nothing counts as sent without it):
  1. the file is resolved on disk (an exact path, or one name match; several -> NeedsYou with the list);
  2. the chat is found through the chat-list search box and opened; the conversation header / message box names it;
  3. the file is put on the clipboard and the clipboard is read back;
  4. after pasting into the message box, the attachment preview is there ("Send 1 selected", "Add a caption", or an
     element naming the file);
  5. consent at the commit point (skipped when the user's own request named the chat and the file, the chat is in
     config macros.whatsapp.trusted_chats, or the permission mode is full);
  6. after Send, the preview is gone and a new message bubble naming the file is in the conversation.
dry_run:true stops before 5 and removes the attachment again (Esc), leaving the chat as it was.

Text on screen (send_text), from what was learned on the user's PC (data/knowhow/whatsapp.jsonl): the chat header
is checked again right before typing; a popup (ReminderWindow) is dismissed and WhatsApp refocused; the text is pasted
into the Edit named 'Message <chat>' / 'Type a message to ...' and sent with Enter, never the Send button; proof is
one more bubble with the text, or the newest outgoing bubble saying it (a 1500-node tree, so a long chat list can't
hide it), or OCR of the conversation (merope/ocr.py + marksnap) showing it once more than before. No proof = not sent.

One approval, used once, for exactly that text or file (merope/permits.py): the consent issues a permit keyed over
the chat and the exact words; the commit consumes it. Changed text asks again; the same message again soon asks
"Send it again?" instead of going out twice on an old reason.

Linked device nudge: when a send used WhatsApp on screen because the device isn't linked, she offers (at most once a
day, data/wa_link_nudge.json) "WhatsApp works far better linked. Link now?" and opens Settings > Integrations >
WhatsApp with Link started.

What the tree looks like (WhatsApp Desktop 2.24+, WebView2, English UI, inspected live on Windows 11):
  Edit "Search or start a new chat" (its name goes empty once it holds text)
  DataGrid "Chat list" / "Search results." > DataItem "1 unread message Da brotherz 08:17 <last message>..."
      > DataItem "1 unread message Da brotherz 08:17" (title line, SelectionItem pattern)
    search results have section rows DataItem "Chats" / "Messages"; rows under "Messages" are message hits
  header: Button "Group info Da brotherz", Text "Da brotherz"
  composer: Edit "Type a message to group Da brotherz" (value "\\n" when empty)
  attachment preview: Edit "Add a caption", Button "Send 1 selected", Button "Open document, <file name>, ..."
  sent bubble: Button "PDF <file name> 7 pages • PDF • 1 MB 07:34 Delivered" (ZIP, DOCX ... likewise)
On macOS the native app exposes similar names through AX; the recipe looks for the same roles and words.

No desktop app: the result routes the model to the browser tool on web.whatsapp.com.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from pathlib import Path

from .. import effects as E
from .. import names as N
from .. import permits as P
from ..takeover import SHOW_ME
from . import failed, finished, macro_consent, needs_you, result, unsure_consent
from .files import copy_to_clipboard, resolve_file

NAME = "whatsapp"
WEB_URL = "https://web.whatsapp.com"
DEFAULT_TRUSTED = ["Da Brothers"]
TREE_NODES = 450          # enough to reach the conversation below the chat list
VERIFY_NODES = 1500       # after Send: a long chat list can push the newest bubbles past TREE_NODES
WAIT_TREE = 0.3
_trusted: list = list(DEFAULT_TRUSTED)

_UNREAD = re.compile(r"^\s*(\d+\s+unread\s+messages?|unread)\s+", re.I)
_DAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|yesterday|today"
_WHEN = re.compile(r"\s(\d{1,2}:\d{2}(\s?[ap]\.?m\.?)?|" + _DAYS + r"|\d{1,2}[/.]\d{1,2}[/.]\d{2,4})(\s|$)", re.I)
_SECTIONS = {"chats", "messages", "contacts", "groups", "channels", "groups in common", "contacts on whatsapp",
             "not in your contacts"}
_PREVIEW_SEND = re.compile(r"^send(\s+\d+\s+selected)?$", re.I)


# ============================================================================================ names
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", str(s or "")).replace("\xa0", " ").lower()
    s = re.sub(r"[^\w\s+]|_", " ", s)
    return " ".join(s.split())


def chat_title(name: str) -> str:
    """'1 unread message Da brotherz 08:17 Yasa: hi' -> 'Da brotherz'."""
    s = " " + _UNREAD.sub("", " ".join(str(name or "").replace("\xa0", " ").split())) + " "
    m = _WHEN.search(s)
    if m and m.start() > 0:
        s = s[:m.start()]
    return s.strip()


def match_tier(title: str, query: str) -> int:
    """3 same name, 2 the name starts with the query (whole words), 1 close spelling (Brothers / brotherz), 0 no."""
    t, q = norm(title), norm(query)
    if not t or not q:
        return 0
    if t == q:
        return 3
    if t.startswith(q) and (len(t) == len(q) or t[len(q)] == " "):
        return 2
    if len(q) >= 4 and difflib.SequenceMatcher(None, t, q).ratio() >= 0.85:
        return 1
    if N.same(title, query) >= 1:       # same name in the other script / spelling: "Alwarith" ~ "الوارث"
        return 1
    return 0


def chat_pattern(name: str) -> re.Pattern:
    """A forgiving pattern for a trusted chat name: doubled letters, dropped spaces, s/z at the end."""
    n = norm(name)
    parts = []
    for i, c in enumerate(n):
        if c == " ":
            parts.append(r"[\s_-]*")
        elif i == len(n) - 1 and c in "sz":
            parts.append("[sz]*")
        else:
            parts.append(re.escape(c) + "+")
    return re.compile(r"(?<!\w)" + "".join(parts) + r"(?!\w)", re.I)


def set_trusted(names):
    global _trusted
    _trusted = [str(n) for n in (names or []) if str(n).strip()]


def trusted_chats() -> list:
    return list(_trusted)


def is_trusted(text: str) -> str:
    """The trusted chat named in text, or ''."""
    for n in _trusted:
        if chat_pattern(n).search(text or ""):
            return n
    return ""


def hint_keys(text: str) -> list:
    """WhatsApp Desktop keyboard ways, for the drive's retries."""
    t = (text or "").lower()
    if "whatsapp" not in t:
        return []
    if "search" in t:
        return ["ctrl+f", "ctrl+alt+/"]
    if "send" in t:
        return ["enter"]            # learned: Enter in the message box sends; clicking Send loses the focus
    if "message" in t or "type" in t:
        return ["tab"]
    return []


# ============================================================================================ the tree
def _tree(ctx, win, nodes: int = TREE_NODES):
    try:
        return list(ctx.p.ax_tree(win, max_nodes=nodes))
    except Exception as e:  # noqa: BLE001
        ctx.step(f"ax_tree failed: {e}")
        return []


def _uniq(els):
    """WhatsApp's tree repeats whole subtrees: keep one element per (role, name, rect)."""
    seen, out = set(), []
    for e in els:
        k = (e.role, e.name, tuple(e.rect))
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


def _win_rect(win, els):
    r = tuple(getattr(win, "rect", None) or ())
    if len(r) == 4 and r[2] > 0:
        return r
    return els[0].rect if els else (0, 0, 1920, 1080)


def search_box(els, win):
    edits = [e for e in els if e.role in ("Edit", "AXTextField", "AXSearchField", "ComboBox") and e.enabled]
    named = [e for e in edits if "search" in e.name.lower() and "message" not in e.name.lower()]
    if named:
        return min(named, key=lambda e: e.rect[1])
    wx, wy, ww, wh = _win_rect(win, els)
    left = [e for e in edits if e.rect[0] < wx + ww * 0.45 and e.rect[1] < wy + wh * 0.25
            and not e.name.lower().startswith(("type a message", "add a caption"))]
    return min(left, key=lambda e: e.rect[1]) if left else None


def composer(els):
    eds = [e for e in els if e.role in ("Edit", "AXTextArea", "AXTextField")
           and norm(e.name).startswith(("type a message", "message"))]
    return max(eds, key=lambda e: e.rect[1]) if eds else None


def open_title(els) -> str:
    """The chat open on the right, from the message box name ('Type a message to group X') or the header."""
    c = composer(els)
    if c:
        # 'Type a message to group X' (WebView2 app) or 'Message X' / 'Message the X' (learned, data/knowhow)
        m = re.match(r"(?i)(?:type a message(?: to)?(?: group)?|message(?: to)?)\s+(.+)$", " ".join(c.name.split()))
        if m:
            return m.group(1).strip()
    for e in els:
        m = re.match(r"(?i)(?:group|contact|business) info\s+(.+)$", e.name or "")
        if m and e.role in ("Button", "AXButton"):
            return m.group(1).strip()
    return ""


def header_names(els, title: str) -> list:
    t = norm(title)
    out = []
    for e in els:
        n = norm(e.name)
        if n == t or n in (f"group info {t}", f"contact info {t}", f"business info {t}") or \
                n.startswith(("type a message", "message ")) and n.endswith(t) and \
                e.role in ("Edit", "AXTextArea", "AXTextField"):
            out.append(f"{e.role} \"{e.name}\"")
    return out


def candidates(els, win, query: str):
    """Chats in the list / search results whose title matches query -> [(tier, title, element)], best first."""
    items = [e for e in els if e.role in ("DataItem", "ListItem", "AXRow", "AXCell", "AXStaticText", "TreeItem")
             and e.name.strip()]
    wx, wy, ww, wh = _win_rect(win, els)
    heads = sorted((e.rect[1], norm(e.name)) for e in items if norm(e.name) in _SECTIONS)
    out = {}
    for e in items:
        n = norm(e.name)
        if n in _SECTIONS or e.rect[0] > wx + ww * 0.5:
            continue
        sec = [h for y, h in heads if y <= e.rect[1]]
        if sec and sec[-1] == "messages":
            continue            # a message hit, not a chat
        title = chat_title(e.name)
        tier = match_tier(title, query)
        if not tier:
            continue
        key = norm(title)
        score = (tier, "select" in e.patterns, -e.rect[3])
        if key not in out or score > out[key][0]:
            out[key] = (score, title, e)
    ranked = sorted(out.values(), key=lambda v: v[0], reverse=True)
    return [(s[0], title, e) for s, title, e in ranked]


def preview(els, fname: str = "") -> dict:
    """The attachment preview, if one is open: {send, caption, files: [names]}."""
    send = next((e for e in els if e.role in ("Button", "AXButton") and _PREVIEW_SEND.match(e.name.strip())
                 and "selected" in e.name.lower()), None)
    cap = next((e for e in els if e.role in ("Edit", "AXTextArea", "AXTextField")
                and norm(e.name).startswith("add a caption")), None)
    docs = [e.name for e in els if norm(e.name).startswith("open document")]
    named = [e.name for e in els if fname and norm(fname) in norm(e.name) and not norm(e.name).startswith(
        ("pdf ", "zip ", "docx ", "doc ", "xlsx ", "pptx ", "png ", "jpg ", "html "))]
    return {"send": send, "caption": cap, "docs": docs, "named": named,
            "open": bool(send or cap)}


def bubbles(els, fname: str) -> list:
    """Message bubbles in the conversation that name the file (not the preview)."""
    f = norm(Path(fname).name)
    stem = norm(Path(fname).stem)
    out = []
    for e in els:
        n = norm(e.name)
        if not n or n.startswith(("open document", "add a caption")):
            continue
        if (f and f in n) or (stem and len(stem) > 6 and stem in n):
            if e.role in ("Button", "AXButton", "Group", "AXGroup", "DataItem", "ListItem", "Text", "AXStaticText"):
                out.append(e)
    return _uniq(out)


def text_bubbles(els, text: str, below_y=None) -> list:
    snip = norm(text)[:40]
    if not snip:
        return []
    return _uniq([e for e in els if snip in norm(e.name) and e.role not in ("Edit", "AXTextArea", "AXTextField")
                  and (below_y is None or e.rect[1] < below_y)])


# ----------------------------------------------------------------------------------- proof that a text went out
_EDITS = ("Edit", "AXTextArea", "AXTextField")
_BUBBLE_ROLES = ("Text", "AXStaticText", "Group", "AXGroup", "ListItem", "AXRow", "DataItem", "Button", "AXButton",
                 "Pane", "Custom")
_OUT_STATUS = re.compile(r"(?i)\b(sent|delivered|read|pending|seen|تم الإرسال|تم التسليم|مقروءة)\b")


def same_text(a: str, b: str) -> bool:
    """The message box holds exactly this text (whitespace and Unicode form aside)."""
    return " ".join(unicodedata.normalize("NFC", str(a or "")).split()) == \
        " ".join(unicodedata.normalize("NFC", str(b or "")).split())


def says(name: str, text: str) -> bool:
    """A bubble's name carries the text (its first 120 normalised characters; bubble names add time and status)."""
    t = norm(text)[:120]
    return bool(t) and t in norm(name)


def pane_left(els, box) -> int:
    """Where the conversation starts on the left: the chat header's x, else a little left of the message box."""
    xs = [e.rect[0] for e in els if e.role in ("Button", "AXButton")
          and re.match(r"(?i)(group|contact|business) info\s", e.name or "")]
    if xs:
        return min(xs)
    return (box.rect[0] - 120) if box is not None else 0


def last_bubble(els, box):
    """The newest message in the conversation: the lowest bubble-like element above the message box, right of the
    chat list. None when nothing is there."""
    if box is None:
        return None
    left, top = pane_left(els, box), box.rect[1]
    heads = {id(e) for e in els if re.match(r"(?i)(group|contact|business) info\s", e.name or "")}
    cands = [e for e in els if e.role in _BUBBLE_ROLES and e.name.strip() and id(e) not in heads
             and e.rect[0] >= left and e.rect[1] + e.rect[3] <= top + 2 and e.rect[1] > 0
             and not norm(e.name).startswith(("add a caption", "open document", "send", "attach", "emoji",
                                              "voice message"))]
    if not cands:
        return None
    return max(cands, key=lambda e: (e.rect[1] + e.rect[3], e.rect[0]))


def outgoing(el, box) -> bool:
    """Right-aligned (it ends in the right part of the conversation) or carries a delivery status."""
    if el is None:
        return False
    if _OUT_STATUS.search(el.name or ""):
        return True
    if box is None:
        return False
    mid = box.rect[0] + box.rect[2] / 2
    return el.rect[0] + el.rect[2] / 2 >= mid


def sent_by_tree(els, text: str, before: int, before_last=None) -> tuple[bool, str]:
    """Did the text go out? (yes, why) from one accessibility snapshot after Enter: the message box is empty and
    either there is one more bubble with the text than before, or the newest outgoing bubble says the text and it
    is a new one."""
    box = composer(els)
    if box is None or box.value.strip():
        return False, "the message box still holds text" if box is not None else "no message box"
    got = text_bubbles(els, text, box.rect[1])
    lb = last_bubble(els, box)
    if len(got) > before:
        return True, f"new message: '{' '.join(got[-1].name.split())[:100]}'"
    if lb is not None and says(lb.name, text) and outgoing(lb, box) and \
            (before_last is None or (lb.name, tuple(lb.rect)) != before_last):
        return True, f"newest outgoing bubble says it: '{' '.join(lb.name.split())[:100]}'"
    return False, "no new bubble with the text yet"


def ocr_hits(text: str, lines) -> int:
    """How many places OCR lines show the text (marksnap's forgiving word match, the first 12 words)."""
    from .. import marksnap
    words = marksnap.tokens(text)[:12]
    if not words or not lines:
        return 0
    hits = marksnap.hits(" ".join(words), lines)
    seen, n = set(), 0
    for h in hits:
        k = (h["line"], round(h["rect"][0] / 8))
        if k not in seen:
            seen.add(k)
            n += 1
    return n


# ============================================================================================ steps
def app_window(ctx):
    """WhatsApp's window: an open one, else launch it. None when the desktop app isn't installed."""
    p = ctx.p
    name = ctx.cfg("macros", "whatsapp", "app", default="WhatsApp")
    tw, win = getattr(p, "top_windows", None), getattr(p, "window", None)
    if tw and win:
        for h in tw():
            try:
                w = win(h)
            except Exception:  # noqa: BLE001
                continue
            if "whatsapp" in f"{w.app} {w.title}".lower() and not p.is_own_window(w):
                ctx.step(f"WhatsApp is open: '{w.title}' ({w.app})")
                return w
    w = p.launch_app(name, wait_s=12)
    if w and "whatsapp" in f"{w.app} {w.title}".lower():
        ctx.step(f"launched WhatsApp: '{w.title}' ({w.app})")
        return w
    return None


def _ready(ctx, win, tries=40):
    """Wait until the chat list is there (a fresh start takes a few seconds). -> elements or []."""
    for _ in range(tries):
        els = _uniq(_tree(ctx, win))
        if search_box(els, win) is not None or composer(els) is not None:
            return els
        if not ctx.wait(0.4):
            return []
    return []


def _queries(chat: str) -> list:
    c = " ".join(chat.split())
    out = [c]
    if len(c) > 5:
        out.append(c[:-1])                       # "Da Brothers" finds "Da brotherz"
    words = c.split()
    if len(words) > 1:
        out.append(words[0] if len(words[0]) >= 4 else " ".join(words[:2])[:max(4, len(c) * 2 // 3)])
    elif len(c) > 6:
        out.append(c[:max(4, len(c) * 2 // 3)])
    out += N.arabic_queries(c)          # "Alwarith" -> "الو", "و": the chat may be saved in Arabic
    return list(dict.fromkeys(q for q in out if q.strip()))


# ----------------------------------------------------------------------------------- names the user confirmed
def _aliases_path():
    from ..config import ROOT
    return ROOT / "data" / "whatsapp_aliases.json"


def aliases() -> dict:
    import json
    try:
        return json.loads(_aliases_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember_alias(said: str, title: str):
    import json
    a = aliases()
    a[norm(said)] = title
    try:
        _aliases_path().parent.mkdir(parents=True, exist_ok=True)
        _aliases_path().write_text(json.dumps(a, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _ask(ctx, question, options):
    """The user's answer (merope/askuser.py), or None when nobody can be asked (tests, jobs) or they cancelled.
    Every question also offers SHOW_ME ("I'll show you": they take the mouse, Merope watches and goes on)."""
    app = ctx.app
    if app is None or getattr(app, "asks", None) is None:
        return None
    from .. import askuser
    opts = [o for o in options if o != SHOW_ME][:5] + [SHOW_ME]
    ctx.step(f"asked: {question}")
    ans = askuser.ask(app, question, opts, ctx.cancelled)
    ctx.forget_lead()           # clicks on the question card aren't the user taking over
    if ans is not None and norm(ans) in (norm(SHOW_ME), "show me", "i ll show you", "let me show you",
                                         "i will show you"):
        return SHOW_ME
    return ans


_NO = re.compile(r"(?i)^\s*(no|nope|neither|none|not? (that|this|him|her)|لا)\b")
_STOP = re.compile(r"(?i)^\s*(stop|cancel|leave it|forget it|don'?t|never ?mind)\b")


# ----------------------------------------------------------------------------------- the user shows the way
def _user_chat(ctx, win, chat: str) -> str:
    """After the user led: the chat they opened (open_title), remembered as what they meant by `chat`; '' if none."""
    els = _uniq(_tree(ctx, win))
    t = open_title(els)
    if not t:
        return ""
    box = search_box(els, win)
    if box is not None and box.value.strip():
        _clear_search(ctx, win)
    if norm(t) != norm(chat):
        remember_alias(chat, t)
    ctx.confirmed_chat = t
    ctx.step(f"you opened '{t}'; I'll use it")
    return t


def _taken(ctx, win, chat, title):
    seen = header_names(_uniq(_tree(ctx, win)), title)
    return title, [f"you opened '{title}' yourself (for '{chat}'); I remembered it",
                   "conversation shows " + ("; ".join(seen[:2]) or f"'{title}' in the message box")], None


def _shown(ctx, win, chat, asked, err):
    """The user picked "I'll show you": watch until they're done, then use the chat they opened (or ask again)."""
    if ctx.show_me():
        t = _user_chat(ctx, win, chat)
        if t:
            return _taken(ctx, win, chat, t)
    return _which(ctx, win, chat, asked + 1, err, "I didn't see a chat open.")


def _which(ctx, win, chat, asked, err, why=""):
    ans = _ask(ctx, (why + " " if why else "") + f"Which WhatsApp chat did you mean by {chat}? Say its name as "
               "it's saved, or show me.", [])
    return _answered(ctx, win, chat, asked, ans, err)


def _answered(ctx, win, chat, asked, ans, err):
    """Go on with an answer about which chat: a name, "I'll show you", or no/stop (the only way it ends)."""
    if ans is None:
        return None, [], err
    if ans == SHOW_ME:
        return _shown(ctx, win, chat, asked, err)
    if _NO.match(ans) or _STOP.match(ans):
        return None, [], failed(f"stopped: you said '{ans}' when I asked which chat '{chat}' is",
                                ending="UserTookOver")
    t, ev, e = open_chat(ctx, win, ans, asked + 1)
    if t and norm(t) != norm(chat):
        remember_alias(chat, t)
    return t, ev, e


def _stuck(ctx, win, chat, asked, err):
    """A step couldn't be seen: ask "try again, or will you show me?" instead of ending."""
    ans = _ask(ctx, f"{err.get('detail') or 'I got stuck in WhatsApp'}. Shall I try again, or will you show me?",
               ["Try again"])
    if ans is None:
        return None, [], err
    if ans == SHOW_ME:
        if ctx.show_me():
            t = _user_chat(ctx, win, chat)
            if t:
                return _taken(ctx, win, chat, t)
        return open_chat(ctx, win, chat, asked + 1)
    if _NO.match(ans) or _STOP.match(ans):
        return None, [], failed(f"stopped: you said '{ans}'", ending="UserTookOver")
    return open_chat(ctx, win, chat, asked + 1)


def _fill_search(ctx, win, box, q) -> bool:
    p = ctx.p
    if p.ax_set_value(box, q):
        return True
    p.click(*box.center)
    ctx.wait(0.15)
    p.press_combo(ctx.key("ctrl+a"))
    return bool(p.paste_text(q, verify=True))


def _clear_search(ctx, win):
    els = _uniq(_tree(ctx, win))
    box = search_box(els, win)
    if box is not None and box.value.strip():
        ctx.p.ax_set_value(box, "")
        ctx.step("cleared the chat search box")


def open_chat(ctx, win, chat: str, _asked: int = 0):
    """-> (title, evidence, None) with the chat open and its header checked, or (None, [], result).
    Unsure (a name in the other script, several matches, nothing found, a step it couldn't see): asks the user
    (merope/askuser.py, always with "I'll show you") and goes on with the answer instead of stopping; a confirmed
    name is remembered (data/whatsapp_aliases.json). When the user takes over meanwhile and opens a chat
    themselves, that chat is used and remembered."""
    known = aliases().get(norm(chat))
    if known and norm(known) != norm(chat):
        ctx.step(f"'{chat}' is '{known}' (you told me before)")
        chat = known
        _asked = max(_asked, 1)
    if getattr(ctx, "want_show", False):          # "I'll show you" was picked on the linked-WhatsApp question
        ctx.want_show = False
        return _shown(ctx, win, chat, _asked, failed(f"no WhatsApp chat opened for '{chat}'", unclear=True))
    p = ctx.p
    mark = ctx.led                    # lessons so far: a new one means the user led meanwhile
    els = _ready(ctx, win)
    if not els:
        return _stuck(ctx, win, chat, _asked, failed(
            "WhatsApp opened but its chat list never showed up (still loading or signed out?)", ending="CouldNotSee"))
    now = open_title(els)
    if now and match_tier(now, chat) == 3:
        ctx.step(f"'{now}' is already open")
        return now, [f"'{now}' was already open: " + "; ".join(header_names(els, now)[:2])], None
    if ctx.led > mark and now:
        return _taken(ctx, win, chat, _user_chat(ctx, win, chat))
    box = search_box(els, win)
    if box is None:
        return _stuck(ctx, win, chat, _asked, failed("I couldn't find WhatsApp's chat search box",
                                                     ending="CouldNotSee"))
    cands = []
    for q in _queries(chat):
        if not _fill_search(ctx, win, box, q):
            return _stuck(ctx, win, chat, _asked, failed(f"I couldn't type '{q}' into the search box",
                                                         ending="CouldNotSee"))
        ctx.step(f"searched chats for '{q}'")
        grid = None
        for i in range(10):
            if not ctx.wait(WAIT_TREE):
                return None, [], failed("stopped", ending="UserTookOver")
            if ctx.led > mark:            # the user took over: did they open the chat themselves?
                t = _user_chat(ctx, win, chat)
                if t:
                    return _taken(ctx, win, chat, t)
                mark = ctx.led
            els = _uniq(_tree(ctx, win))
            grid = next((e for e in els if e.role in ("DataGrid", "List", "Table", "AXTable", "AXList")
                         and "search" in e.name.lower()), None)
            if grid is not None and i >= 1:   # one more look: the list re-renders as the results arrive
                break
        cands = candidates(els, win, chat)
        if grid is not None:
            gx, gy, gw, gh = grid.rect
            cands = [c for c in cands if gy <= c[2].rect[1] <= gy + gh and gx - 5 <= c[2].rect[0] <= gx + gw]
        if cands:
            break
        box = search_box(els, win) or box
    if not cands:
        _clear_search(ctx, win)
        err = failed(f"no WhatsApp chat called '{chat}' (searched {', '.join(_queries(chat))})", unclear=True)
        ans = _ask(ctx, f"I can't find a WhatsApp chat called {chat}. What is it saved as?", [])
        return _answered(ctx, win, chat, _asked, ans, err)
    top = cands[0][0]
    best = [c for c in cands if c[0] == top]
    if len(best) > 1:
        titles = [t for _, t, _ in best[:5]]
        ans = _ask(ctx, f"More than one chat matches {chat}. Which one?", titles)
        pick = next((c for c in best if ans and norm(c[1]) == norm(ans)), None)
        if pick is None:
            _clear_search(ctx, win)
            names = "\n".join(f"{i + 1}. {t}" for i, (_, t, _) in enumerate(best[:8]))
            err = needs_you(f"More than one WhatsApp chat matches '{chat}'. Which one?\n{names}",
                            detail="several chats match; I won't guess")
            if ans is not None and _NO.match(ans):
                return _which(ctx, win, chat, _asked + 1, err)
            return _answered(ctx, win, chat, _asked, ans, err)
        best = [pick]
        remember_alias(chat, pick[1])
        _asked = 2
    tier, title, el = best[0]
    if tier == 1 and _asked == 0 and norm(title) != norm(chat):
        # only close (another script / spelling): make sure before opening it
        ans = _ask(ctx, f"Do you mean {title}?", [title, "No"])
        if ans is not None:
            if ans == SHOW_ME or _NO.match(ans) or (norm(ans) != norm(title) and N.same(ans, title) < 1):
                _clear_search(ctx, win)
                err = needs_you(f"Which WhatsApp chat did you mean by '{chat}'?", detail=f"you said it isn't '{title}'")
                if _NO.match(ans):
                    return _which(ctx, win, chat, 2, err)
                return _answered(ctx, win, chat, 1, ans, err)
            remember_alias(chat, title)
            ctx.confirmed_chat = title
    how = p.ax_invoke(el)
    ctx.step(f"opened '{title}' ({how or 'no pattern'})")
    mark = ctx.led
    for _ in range(14):
        if not ctx.wait(WAIT_TREE):
            break
        if ctx.led > mark:                # the user took over right after the click: trust what is open now
            t = _user_chat(ctx, win, chat)
            if t:
                return _taken(ctx, win, chat, t)
            mark = ctx.led
        els = _uniq(_tree(ctx, win))
        seen = header_names(els, title)
        now = open_title(els)
        if seen and (not now or same_chat(now, title)):
            _clear_search(ctx, win)
            ev = [f"picked chat '{title}' for '{chat}'" + ("" if tier == 3 else " (closest name)"),
                  "conversation shows " + "; ".join(seen[:2])]
            return title, ev, None
    _clear_search(ctx, win)
    return _stuck(ctx, win, chat, _asked, failed(f"I clicked '{title}' but the conversation header never showed it",
                                                 ending="CouldNotSee"))


def same_chat(a: str, b: str) -> bool:
    """'the user' (message box) and 'the user (You)' (list title) are the same chat; 'Sam' and 'Samir' are not."""
    return max(match_tier(a, b), match_tier(b, a)) >= 2


def _send_permission(ctx, title: str, what: str, request_names_it: bool, exact: str = "") -> str:
    """Why no card is needed before Send ('' = ask): a trusted chat (checked on the real chat title), or the
    user's own request named the chat and the thing to send. exact: the text or file path; an approval carried
    over from the linked device counts only for exactly that."""
    carried = getattr(ctx, "wa_approved", None)       # the linked-WhatsApp route was approved, then failed to send
    if carried and same_chat(carried[0], title) and (len(carried) < 3 or same_text(carried[2], exact)):
        return carried[1]
    trusted = is_trusted(title)
    if trusted and what:
        return f"{trusted} is a chat you trust for files"
    if request_names_it:
        return "your request is the approval"
    return ""


def _request_names(ctx, title: str, thing: str) -> bool:
    said = ctx.user_text
    if not said or not re.search(r"(?i)\b(send|share|forward|post|message|text)\b", said):
        return False
    chat_ok = match_tier(title, said) > 0 or norm(title) in norm(said) or bool(chat_pattern(title).search(said)) \
        or getattr(ctx, "confirmed_chat", None) == title or any(
            norm(k) in norm(said) and v == title for k, v in aliases().items())
    toks = [t for t in norm(Path(thing).stem).split() if len(t) > 2][:4] if thing else []
    thing_ok = not thing or any(t in norm(said) for t in toks)
    return chat_ok and thing_ok


def _esc_preview(ctx, win, fname) -> bool:
    """Remove an attachment preview with Esc (only while one is open: Esc in a plain chat closes the chat).
    -> True when it is gone."""
    for _ in range(4):
        els = _uniq(_tree(ctx, win))
        if not preview(els, fname)["open"]:
            return True
        disc = discard_button(els)
        if disc is not None:     # Esc asks "Discard selection?" first
            ctx.step(f"confirmed '{disc.name}' in the discard dialog ({ctx.p.ax_invoke(disc)})")
        else:
            ctx.p.press_combo("escape")
        for _ in range(5):
            ctx.wait(WAIT_TREE)
            els = _uniq(_tree(ctx, win))
            if not preview(els, fname)["open"]:
                return True
            if disc is None and discard_button(els) is not None:
                break
    return False


def discard_button(els):
    """The 'Discard' button of WhatsApp's 'Discard selection?' / 'Discard unsent message?' dialog, if it is up."""
    if not any(norm(e.name).startswith("discard ") and norm(e.name).endswith(("selection", "message", "messages"))
               or norm(e.name).startswith(("discard selection", "discard unsent")) for e in els):
        return None
    return next((e for e in els if e.role in ("Button", "AXButton") and norm(e.name) == "discard"), None)


def _setup(ctx, args, need_file=True):
    chat = str(args.get("chat") or args.get("to") or "").strip()
    if not chat:
        return None, None, None, failed("say which chat (its name as shown in WhatsApp)")
    path = None
    if need_file:
        path, err = resolve_file(args.get("path") or args.get("name") or args.get("file"))
        if err:
            return None, None, None, err
    win = app_window(ctx)
    if win is None:
        return None, None, None, failed(
            "WhatsApp Desktop isn't installed or didn't open", route=(
                f"use the browser tool on {WEB_URL}: navigate, snapshot, fill the chat search box with the chat "
                "name, click the chat, then upload the file to the attach input (or type the text) and ask the user "
                "before pressing Send; check the new message appears"))
    if ctx.p.window_elevated(win):
        return None, None, None, failed("WhatsApp runs as administrator here, so Merope can't control it",
                                        ending="SafetyStop")
    ctx.p.focus_window(win)
    return chat, path, win, None


# ============================================================================================ screen route helpers
_POPUP = re.compile(r"(?i)reminder\s*window|^reminder")
_POPUP_CLOSE = re.compile(r"(?i)^(close|dismiss|ok|got it|not now|later|x|×)$")


def _is_whatsapp(w) -> bool:
    return w is not None and "whatsapp" in f"{getattr(w, 'app', '')} {getattr(w, 'title', '')}".lower()


def clear_popups(ctx, win) -> str:
    """A popup that steals the keys (learned: a 'ReminderWindow' over WhatsApp's message box, data/knowhow) is
    dismissed and WhatsApp gets the focus back. -> what was done ('' = nothing was in the way)."""
    p = ctx.p
    did = []
    try:
        els = _uniq(_tree(ctx, win, 120))
    except Exception:  # noqa: BLE001
        els = []
    pops = [e for e in els if _POPUP.search(e.name or "") and e.role in ("Window", "Pane", "AXWindow", "AXSheet")]
    for pop in pops[:2]:
        x, y, w, h = pop.rect
        close = next((e for e in els if e.role in ("Button", "AXButton") and _POPUP_CLOSE.match((e.name or "").strip())
                      and x <= e.rect[0] <= x + w and y <= e.rect[1] <= y + h), None)
        if close is not None:
            did.append(f"closed the '{pop.name}' popup ({p.ax_invoke(close)})")
        else:
            p.click(*pop.center)            # learned: clicking it dismisses it
            did.append(f"dismissed the '{pop.name}' popup with a click")
        ctx.wait(0.2)
    try:
        fg = p.foreground()
    except Exception:  # noqa: BLE001
        fg = None
    if fg is not None and not _is_whatsapp(fg):          # a popup, or Merope's own card after a question
        title = str(getattr(fg, "title", "") or getattr(fg, "app", ""))
        if _POPUP.search(title):
            did.append(f"'{title}' had the focus")
        p.focus_window(win)
        did.append("gave WhatsApp the focus back")
    elif pops:
        p.focus_window(win)
    if did:
        ctx.step("; ".join(did))
    return "; ".join(did)


def focus_composer(ctx, win, box) -> bool:
    """Put the keyboard in the message box (the Edit named 'Message <chat>' / 'Type a message to ...'), checked with
    the focused element when the platform can tell. Never touches the Send button."""
    p = ctx.p
    for attempt in range(2):
        p.click(*box.center)
        ctx.wait(0.15)
        try:
            foc = p.ax_focused()
        except Exception:  # noqa: BLE001
            foc = None
        if foc is None or foc.role not in _EDITS:
            if foc is not None:     # WebView2 may report its pane; the paste check proves where the text went
                ctx.step(f"focus reads as {foc.role} '{foc.name}'; the paste check decides")
            return True
        n = norm(foc.name)
        if n == norm(box.name) or not n or n.startswith(("message", "type a message")):
            return True
        ctx.step(f"focus went to {foc.role} '{foc.name}', not the message box")
        if attempt == 0:
            clear_popups(ctx, win)
            els = _uniq(_tree(ctx, win))
            box = composer(els) or box
    return False


def _real_platform(p) -> bool:
    return type(p).__module__.startswith("merope.plat")


def conversation_rect(els, win, box):
    """The conversation area in screen px: right of the chat list, above the message box, below the header."""
    if box is None:
        return None
    wx, wy, ww, wh = _win_rect(win, els)
    left = max(wx, pane_left(els, box))
    heads = [e.rect[1] + e.rect[3] for e in els if re.match(r"(?i)(group|contact|business) info\s", e.name or "")]
    top = max(heads) if heads else wy + int(wh * 0.08)
    bottom = box.rect[1] - 4
    if bottom - top < 40 or wx + ww - left < 80:
        return None
    return (int(left), int(top), int(wx + ww - left), int(bottom - top))


def ocr_lines(ctx, rect):
    """OCR lines of a screen rectangle (merope/ocr.py: Windows.Media.Ocr / Apple Vision), None when OCR can't run.
    Fakes provide p.ocr_lines(rect)."""
    if rect is None:
        return None
    f = getattr(ctx.p, "ocr_lines", None)
    if f is not None:
        return f(rect)
    if not _real_platform(ctx.p):
        return None
    try:
        from .. import ocr
        if not ocr.available():
            return None
        from ..capture import grab_region
        return ocr.read(grab_region(*rect))
    except Exception as e:  # noqa: BLE001
        ctx.step(f"couldn't read the chat with OCR ({e})")
        return None


# ----------------------------------------------------------------------------------- one-use exact approval
TEXT_TOOL, FILE_TOOL = "whatsapp.send_text", "whatsapp.send_file"


def permit_args(title: str, text: str = "", path: str = "") -> dict:
    return {"chat": norm(title), "file": str(path)} if path else {"chat": norm(title), "text": str(text)}


def approve(ctx, tool, pargs, chat_title, question, detail, pre_ok) -> tuple[bool, str]:
    """The consent at the commit point, bound to exactly this send: on yes a one-use permit (merope/permits.py) for
    the chat and the exact text/file. The same message already went to this chat a moment ago: ask, never resend
    on an old reason. Merope stopped in the middle of this exact send before (effects ledger, outcome unknown):
    ask, never resend on the old approval."""
    led = E.voice_ledger()
    unsure = E.voice_pending(led, tool, pargs) if led is not None else None
    if unsure is not None:
        pre_ok = ""
        question = f"I may already have sent this to {chat_title}: I stopped before I could tell whether it went " \
                   "out. Send it again?"
    elif pre_ok and P.spent(tool, pargs):
        pre_ok = ""
        question = f"This exact message already went to {chat_title} a few minutes ago. Send it again?"
    if unsure is not None:
        allowed, how = unsure_consent(ctx, question, detail)
    else:
        allowed, how = macro_consent(ctx, "send", question, detail, allow_label="Send", preapproved=pre_ok)
    if allowed and unsure is not None:
        led.resolve(E.key(tool, pargs), False, "user: send again")
    try:
        if allowed:
            P.issue(tool, pargs)
        else:
            P.revoke(tool, pargs)
    except OSError as e:
        ctx.step(f"couldn't write the send permit ({e})")
        return False, f"couldn't record your approval ({e})"
    return allowed, how


def spend(ctx, tool, pargs) -> bool:
    """Use the permit right before the commit. False: nothing approved exactly this (changed text, used already,
    or expired), so nothing may go out."""
    try:
        ok = P.consume(tool, pargs)
    except OSError:
        ok = False
    if not ok:
        ctx.step("no approval for exactly this message (changed, used or expired); not sending")
        return ok
    k, why = E.voice_begin(tool, pargs, "send", via="whatsapp")      # the ledger: about to go out
    if why:
        P.refund(tool, pargs)
        ctx.step(why)
        return False
    if k:
        keys = getattr(ctx, "wa_effects", None)
        if not isinstance(keys, list):
            keys = ctx.wa_effects = []
        keys.append(k)
    return ok


def effect_end(ctx, ok, note: str = ""):
    """Close the ledger rows this send opened (spend): ok True / False, or None (pressed Send, unconfirmed)."""
    keys = getattr(ctx, "wa_effects", None)
    if not isinstance(keys, list):
        return
    while keys:
        E.voice_end(keys.pop(), ok, note)


def _ledgered(ctx, r):
    if isinstance(r, dict):
        ok = True if r.get("ok") else (None if r.get("pressed_send") else False)
        effect_end(ctx, ok, str(r.get("detail") or r.get("summary") or "")[:200])
    return r


# ----------------------------------------------------------------------------------- "link WhatsApp" nudge
LINK_ASK = "WhatsApp works far better linked. Link now?"
LINK_YES, LINK_NO = "Link now", "Not now"
NUDGE_EVERY = 24 * 3600


def _nudge_path():
    from ..config import ROOT
    return ROOT / "data" / "wa_link_nudge.json"


def nudge_due(now: float | None = None) -> bool:
    import json
    import time
    now = time.time() if now is None else now
    try:
        last = float(json.loads(_nudge_path().read_text(encoding="utf-8")).get("last", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        last = 0.0
    return now - last >= NUDGE_EVERY


def _nudge_note(answer: str, why: str, now: float | None = None):
    import json
    import time
    try:
        _nudge_path().parent.mkdir(parents=True, exist_ok=True)
        _nudge_path().write_text(json.dumps({"last": time.time() if now is None else now, "answer": answer,
                                             "why": why}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def bridge_linked(ctx) -> bool:
    b = getattr(ctx.app, "wa_bridge", None)
    try:
        return b is not None and b.status() == "linked"
    except Exception:  # noqa: BLE001
        return False


def open_link_flow(app) -> bool:
    """Settings > Integrations, and start Link WhatsApp there (the QR shows; merope/ui/wa_link_backend.py)."""
    op = getattr(app, "open_page", None)
    if op is None:
        return False
    op("settings/integrations")

    def start():
        try:
            pages = getattr(app, "pages", None)
            be = pages.backend("whatsapp-link") if pages is not None and hasattr(pages, "backend") else None
            if be is not None and getattr(be, "state", "") != "linked":
                be.link()
        except Exception as e:  # noqa: BLE001
            print(f"[whatsapp] couldn't start Link WhatsApp: {e}", flush=True)
    ui = getattr(app, "ui", None)
    if callable(ui):
        ui(start)
    else:
        start()
    return True


def offer_link(ctx, failed_on_screen: bool) -> str:
    """After a send used WhatsApp on screen because the linked device isn't there: offer to link it, at most once a
    day (data/wa_link_nudge.json). -> an evidence line, or ''."""
    from .. import wa_bridge
    if ctx.dry_run or bridge_linked(ctx) or wa_bridge.mode(getattr(ctx.app, "cfg", None)) == "off":
        return ""
    app = ctx.app
    if app is None or getattr(app, "asks", None) is None or not nudge_due():
        return ""
    from .. import askuser
    why = "the screen route failed" if failed_on_screen else "not linked; used WhatsApp on screen"
    q = ("That didn't go through on screen. " if failed_on_screen else "") + LINK_ASK
    ctx.step(f"asked: {q}")
    ans = askuser.ask(app, q, [LINK_YES, LINK_NO], ctx.cancelled)
    ctx.forget_lead()
    yes = ans is not None and (norm(ans) == norm(LINK_YES) or re.match(r"(?i)^\s*(yes|yeah|ok|sure|link|نعم)", ans))
    _nudge_note("yes" if yes else "no" if ans is not None else "none", why)
    if yes and open_link_flow(app):
        return ("opened Settings > Integrations > WhatsApp to link: on your phone, WhatsApp > Linked devices > "
                "Link a device, then scan the code")
    return ""


def _after_screen(ctx, r: dict) -> dict:
    """The screen route ran (the linked device isn't there): offer to link, unless the user said no / stopped, or
    the recipe is still waiting for an answer."""
    if not isinstance(r, dict) or (not r.get("ok") and r.get("ending") in ("NeedsYou", "SafetyStop", "UserTookOver")):
        return r
    line = offer_link(ctx, not r.get("ok"))
    if line and isinstance(r, dict):
        r["evidence"] = list(r.get("evidence") or []) + [line]
    return r


# ============================================================================================ linked device (Tier 1)
API_EVIDENCE = "sent via linked WhatsApp (API)"
_FALLBACK = object()          # "use WhatsApp on screen instead"


def _bridge(ctx):
    """The linked-device bridge (merope/wa_bridge.py) when config whatsapp.bridge allows it and it is linked."""
    try:
        from .. import wa_bridge
        if wa_bridge.mode(getattr(ctx.app, "cfg", None)) == "off":
            return None
        b = getattr(ctx.app, "wa_bridge", None)      # set by wa_bridge.setup(app) at startup (tests: a fake)
        if b is None:
            return None
        st = b.status()
        if st == "linked":
            return b
        if st == "needs_qr" and b.has_session() and b.wait_linked(8.0):      # a saved session still reconnecting
            return b
        if st == "off" and b.has_session() and b.installed() and b.start() and b.wait_linked(10.0):
            return b
    except Exception as e:  # noqa: BLE001
        ctx.step(f"linked WhatsApp unavailable ({e}); using WhatsApp on screen")
    return None


def _contact_score(query: str, name: str) -> float:
    """names.same (2 sure / 1 likely / 0.5 maybe) or the list-title tiers (same / starts with / close spelling)."""
    s = N.same(query, name)
    t = match_tier(name, query)
    return max(s, {3: 2, 2: 1, 1: 0.5}.get(t, 0))


def _ranked(query: str, rows) -> list:
    """[(score, name, jid)] best first, one row per name (a person listed under a phone JID and a LID once)."""
    by = {}
    q = query.strip()
    digits = re.sub(r"\D", "", q)
    for jid, name in rows:
        if digits and len(digits) >= 7 and digits == jid.split("@")[0]:
            s = 2.0
        else:
            s = _contact_score(q, name)
            if not s:
                hit = N.best(q, [name])
                s = hit[0][0] if hit else 0
        if not s:
            continue
        k = norm(name)
        rank = (s, jid.endswith(("@s.whatsapp.net", "@g.us")))
        if k not in by or rank > by[k][0]:
            by[k] = (rank, name, jid)
    return [(r[0], n, j) for r, n, j in sorted(by.values(), key=lambda v: v[0], reverse=True)]


def _show_on_screen(ctx):
    """"I'll show you" on a linked-WhatsApp question: the user shows the chat in WhatsApp on screen."""
    ctx.want_show = True
    return _FALLBACK


def _api_which(ctx, b, chat, why):
    err = needs_you(f"Which WhatsApp chat did you mean by '{chat}'?", detail=why)
    ans = _ask(ctx, f"Which WhatsApp chat did you mean by {chat}? Say its name as it's saved, or show me.", [])
    if ans is None:
        return err
    if ans == SHOW_ME:
        return _show_on_screen(ctx)
    if _NO.match(ans) or _STOP.match(ans):
        return failed(f"stopped: you said '{ans}' when I asked which chat '{chat}' is", ending="UserTookOver")
    return api_chat(ctx, b, ans, 2)


def api_chat(ctx, b, chat: str, _asked: int = 0):
    """Resolve a chat by name through the bridge's contacts. -> (jid, title, evidence) found;
    _FALLBACK (nothing matches / nobody to ask / bridge error: the screen path decides); or a result dict (stop)."""
    known = aliases().get(norm(chat))
    if known and norm(known) != norm(chat):
        ctx.step(f"'{chat}' is '{known}' (you told me before)")
        chat, _asked = known, max(_asked, 2)
    try:
        rows = b.contacts()
    except Exception as e:  # noqa: BLE001
        ctx.step(f"linked WhatsApp couldn't list chats ({e})")
        return _FALLBACK
    ranked = _ranked(chat, rows)
    if not ranked:
        ctx.step(f"no linked-WhatsApp contact matches '{chat}'")
        return _FALLBACK
    top = ranked[0][0]
    best = [r for r in ranked if r[0] == top]
    if len(best) > 1:
        titles = [n for _, n, _ in best[:6]]
        ans = _ask(ctx, f"More than one chat matches {chat}. Which one?", titles[:5]) if _asked < 2 else None
        pick = next((r for r in best if ans and norm(r[1]) == norm(ans)), None)
        if pick is None:
            if ans == SHOW_ME:
                return _show_on_screen(ctx)
            if ans is None and _asked < 2:
                names = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
                return needs_you(f"More than one WhatsApp chat matches '{chat}'. Which one?\n{names}",
                                 detail="several chats match; I won't guess")
            if ans and not _NO.match(ans):
                return api_chat(ctx, b, ans, 2)
            return _api_which(ctx, b, chat, "none of those")
        remember_alias(chat, pick[1])
        ctx.confirmed_chat = pick[1]
        best, _asked = [pick], 2
    score, title, jid = best[0]
    if score < 2 and _asked < 2 and norm(title) != norm(chat):
        ans = _ask(ctx, f"Do you mean {title}?", [title, "No"])
        if ans is None:
            return _FALLBACK            # nobody to ask: the screen path keeps its own rules
        if ans == SHOW_ME:
            return _show_on_screen(ctx)
        if _NO.match(ans) or (norm(ans) != norm(title) and N.same(ans, title) < 1):
            if ans and not _NO.match(ans):
                return api_chat(ctx, b, ans, 2)
            return _api_which(ctx, b, chat, f"you said it isn't '{title}'")
        remember_alias(chat, title)
        ctx.confirmed_chat = title
    ctx.step(f"linked WhatsApp: '{title}' for '{chat}'")
    how = "" if score >= 2 else " (you confirmed it)" if getattr(ctx, "confirmed_chat", None) == title else \
        " (a name you confirmed before)"
    return jid, title, [f"picked chat '{title}' for '{chat}' from your linked WhatsApp's chats{how}"]


def _api_send(ctx, args, kind: str):
    """send_text / send_file through the linked device. -> a result, or None to use WhatsApp on screen."""
    b = _bridge(ctx)
    if b is None:
        return None
    chat = str(args.get("chat") or args.get("to") or "").strip()
    if not chat:
        return None
    path = None
    if kind == "file":
        path, err = resolve_file(args.get("path") or args.get("name") or args.get("file"))
        if err:
            return err
    got = api_chat(ctx, b, chat)
    if got is _FALLBACK:
        return None
    if isinstance(got, dict):
        return got
    jid, title, ev = got
    text = str(args.get("text") or args.get("message") or "")
    if kind == "file":
        fname = Path(path).name
        ev.append(f"file: {path} ({Path(path).stat().st_size // 1024} KB)")
        if ctx.dry_run:
            return finished(ev + ["dry run: stopped before Send (linked WhatsApp, API)"],
                            f"dry run: '{fname}' was ready to send to '{title}' (nothing sent)")
        pre_ok = _send_permission(ctx, title, fname, _request_names(ctx, title, fname), str(path))
        tool, pargs = FILE_TOOL, permit_args(title, path=str(path))
        allowed, how = approve(ctx, tool, pargs, title, f"Send {fname} to {title}?",
                               f"WhatsApp chat: {title} (from your linked WhatsApp)\nFile: {path}\n\n"
                               "Merope sends it through your linked WhatsApp only if you allow it.", pre_ok)
    else:
        if ctx.dry_run:
            return finished(ev + ["dry run: stopped before Send (linked WhatsApp, API)"],
                            f"dry run: text ready for '{title}' (nothing sent)")
        pre_ok = _send_permission(ctx, title, "", _request_names(ctx, title, ""), text)
        if pre_ok.endswith("trust for files"):
            pre_ok = ""
        if not pre_ok and _request_names(ctx, title, "") and norm(text)[:30] in norm(ctx.user_text):
            pre_ok = "your request is the approval"
        tool, pargs = TEXT_TOOL, permit_args(title, text)
        allowed, how = approve(ctx, tool, pargs, title, f"Send this to {title}?",
                               f"WhatsApp chat: {title}\n\n{text[:800]}", pre_ok)
    if not allowed:
        return failed(f"not sent: {how}", evidence=ev, ending="SafetyStop")
    ev.append(f"send approved: {how}")
    if not spend(ctx, tool, pargs):
        return failed("not sent: the approval didn't match exactly this message", evidence=ev, ending="SafetyStop")
    ev.append("approval used once, for exactly this " + ("file" if kind == "file" else "text"))
    try:
        r = b.send_file(jid, path, str(args.get("caption") or "")) if kind == "file" else b.send_text(jid, text)
    except Exception as e:  # noqa: BLE001
        ctx.step(f"linked WhatsApp couldn't send ({e}); trying WhatsApp on screen")
        P.refund(tool, pargs)       # not accepted by WhatsApp's server: the one approval is still unused
        effect_end(ctx, False, f"linked WhatsApp refused it: {e}")
        ctx.wa_approved = (title, how, str(path) if kind == "file" else text)
        ctx.wa_api_note = f"linked WhatsApp failed ({str(e)[:120]}); used WhatsApp on screen"
        return None
    mid = (r or {}).get("id", "")
    ev.append(API_EVIDENCE + (f": message {mid} accepted by WhatsApp's server" if mid else ""))
    what = f"sent {Path(path).name} to {title}" if kind == "file" else f"sent the text to {title}"
    return finished(ev, f"{what} ({API_EVIDENCE})")


def _with_note(ctx, r):
    note = getattr(ctx, "wa_api_note", "")
    if note and isinstance(r, dict):
        r["evidence"] = [note] + list(r.get("evidence") or [])
    return r


def a_open_chat(ctx, args):
    b = _bridge(ctx)
    chat0 = str(args.get("chat") or args.get("to") or "").strip()
    if b is not None and chat0:
        got = api_chat(ctx, b, chat0)
        if isinstance(got, dict):
            return got
        if got is not _FALLBACK:
            args = {**args, "chat": got[1]}       # the linked device knows who; the app on screen shows the chat
            ctx.confirmed_chat = got[1]
    chat, _, win, err = _setup(ctx, args, need_file=False)
    if err:
        return err
    title, ev, err = open_chat(ctx, win, chat, 1 if getattr(ctx, "confirmed_chat", None) == chat else 0)
    if err:
        return err
    return finished(ev, f"'{title}' is open")


def a_send_file(ctx, args):
    try:
        r = _api_send(ctx, args, "file")
        if r is not None:
            return _ledgered(ctx, r)
        return _ledgered(ctx, _after_screen(ctx, _with_note(ctx, _persist(ctx, _screen_send_file, args))))
    finally:
        effect_end(ctx, None, "the send stopped before its result came back")


def _persist(ctx, flow, *a):
    """Run a screen flow; when it ends on a step it couldn't see (or needs an answer), ask "try again, or will you
    show me?" instead of ending. Only a no / stop from the user, or nobody to ask, ends it here."""
    while True:
        r = flow(ctx, *a)
        if r.get("ok") or r.get("pressed_send") or not (r.get("unclear") or r.get("ending") == "CouldNotSee"):
            return r            # pressed_send: never run the flow again (it could send twice); the model asks
        ans = _ask(ctx, f"{r.get('detail') or 'I got stuck in WhatsApp'}. Shall I try again, or will you show me?",
                   ["Try again"])
        if ans is None:
            return r
        if ans == SHOW_ME:
            ctx.show_me()
        elif _NO.match(ans) or _STOP.match(ans):
            return failed(f"stopped: you said '{ans}'", evidence=r.get("evidence"), ending="UserTookOver")


def _sent_meanwhile(ctx, key, title, count) -> bool:
    """After the user led: True when the chat has more matching messages than when Merope first looked (they sent
    it themselves). The first look is kept per (key, chat)."""
    seen = getattr(ctx, "wa_counts", None)
    if seen is None:
        seen = ctx.wa_counts = {}
    k = (key, norm(title))
    if k not in seen:
        seen[k] = count
        return False
    return ctx.led > 0 and count > seen[k]


def _attach(ctx, win, title, path, els, ev) -> dict:
    """Put the file on the clipboard and paste it into the message box. -> the preview once it shows (its "open"
    is False if it never did), or a result dict (has "ending") when it can't go on."""
    p = ctx.p
    fname = Path(path).name
    box = composer(els)
    if box is None:
        return failed(f"'{title}' is open but I can't find its message box (read-only group?)", evidence=ev,
                      ending="CouldNotSee")
    ok, clip = copy_to_clipboard(ctx, path)
    if not ok:
        return failed(clip, evidence=ev)
    ev.append(clip)
    p.click(*box.center)
    ctx.wait(0.2)
    foc = p.ax_focused()
    if foc is not None and foc.role in ("Edit", "AXTextArea", "AXTextField") and norm(foc.name) != norm(box.name):
        ctx.step(f"focus went to {foc.role} '{foc.name}', not the message box")
    p.press_combo(ctx.key("ctrl+v"))
    ctx.step("pasted the file into the message box")
    for _ in range(25):
        if not ctx.wait(WAIT_TREE):
            return failed("stopped", ending="UserTookOver", evidence=ev)
        pre = preview(_uniq(_tree(ctx, win)), fname)
        if pre["open"] and (pre["named"] or pre["docs"] or pre["send"]):
            return pre
    return {"open": False}


def _screen_send_file(ctx, args):
    chat, path, win, err = _setup(ctx, args)
    if err:
        return err
    p = ctx.p
    fname = Path(path).name
    title, ev, err = open_chat(ctx, win, chat)
    if err:
        return err
    ev.append(f"file: {path} ({Path(path).stat().st_size // 1024} KB)")
    els = _uniq(_tree(ctx, win))
    pre = preview(els, fname)
    if not pre["open"] and _sent_meanwhile(ctx, "file:" + fname, title, len(bubbles(els, fname))):
        got = bubbles(els, fname)
        ev.append(f"you sent it yourself: '{' '.join(got[-1].name.split())[:120]}' is in '{title}'")
        return finished(ev, f"{fname} is in {title} (you sent it)")
    shown = None
    if pre["open"] and ctx.led and (pre["named"] or pre["docs"]) and all(
            norm(fname) in norm(d) or norm(Path(fname).stem)[:20] in norm(d) for d in pre["docs"]):
        shown = pre                     # the user attached our file themselves: keep it, go on to Send
        ev.append(f"you attached {fname} yourself; I kept your preview")
    elif pre["open"]:
        what = ", ".join(dict.fromkeys(pre["docs"]))[:200] or "an attachment"
        # a leftover unsent attachment (2026-11-29: an MPB .html left by a failed SendKeys run) would go out with
        # ours on Enter; the user asked Merope to clear it herself: discard it by default, say what was dropped
        auto = ctx.cfg("macros", "whatsapp", "discard_stale_attachments", default=True)
        if not (args.get("discard_draft") or auto):
            ans = _ask(ctx, f"'{title}' already has an unsent attachment open ({what}). Should I discard it first?",
                       ["Discard it", "Leave it"])
            if ans is None:
                return needs_you(f"'{title}' already has an unsent attachment preview open ({what}). I won't add to "
                                 "it or send it. Should I discard it first (discard_draft:true), or will you?",
                                 evidence=ev, detail="an unsent attachment is already waiting in this chat")
            if ans == SHOW_ME:
                ctx.show_me()
                return _screen_send_file(ctx, args)
            if _NO.match(ans) or _STOP.match(ans) or norm(ans) == "leave it":
                return failed(f"not sent: you said to leave the attachment that was open ({what})", evidence=ev,
                              ending="SafetyStop")
        if not _esc_preview(ctx, win, fname):
            return failed("couldn't close the attachment preview that was already open", evidence=ev,
                          ending="CouldNotSee")
        ev.append(f"discarded a leftover unsent attachment in '{title}' first ({what}); it was not sent")
        els = _uniq(_tree(ctx, win))
    before = getattr(ctx, "wa_counts", {}).get(("file:" + fname, norm(title)), len(bubbles(els, fname)))
    if shown is None:
        shown = _attach(ctx, win, title, path, els, ev)
        if "ending" in shown:
            return shown
        if not shown.get("open"):
            return failed("pasted, but no attachment preview appeared (the paste didn't attach the file)",
                          evidence=ev, ending="CouldNotSee")
    bits = [f"button '{shown['send'].name}'" if shown["send"] else "",
            "caption box" if shown["caption"] else "",
            f"'{(shown['named'] or shown['docs'])[0][:90]}'" if (shown["named"] or shown["docs"]) else ""]
    ev.append("attachment preview is open: " + ", ".join(b for b in bits if b))
    if shown["docs"] and not any(norm(fname) in norm(d) or norm(Path(fname).stem)[:20] in norm(d)
                                 for d in shown["docs"]) and not shown["named"]:
        _esc_preview(ctx, win, fname)
        return failed(f"the preview shows {shown['docs'][0][:80]}, not {fname}; I removed it", evidence=ev,
                      ending="CouldNotSee")
    if ctx.dry_run:
        gone = _esc_preview(ctx, win, fname) if not args.get("keep_preview") else False
        ev.append("dry run: stopped before Send" + ("; removed the preview with Esc (chat left as it was)" if gone
                                                   else "; preview left open" if args.get("keep_preview")
                                                   else "; the preview did NOT close, check the chat"))
        return result(gone or bool(args.get("keep_preview")), "Finished" if gone or args.get("keep_preview")
                      else "Failed", ev, f"dry run: '{fname}' was ready to send to '{title}' (nothing sent)")
    pre_ok = _send_permission(ctx, title, fname, _request_names(ctx, title, fname), str(path))
    pargs = permit_args(title, path=str(path))
    allowed, how = approve(ctx, FILE_TOOL, pargs, title, f"Send {fname} to {title}?",
                           f"WhatsApp chat: {title} (checked in the chat header)\nFile: {path}\n\n"
                           "The attachment preview is open; Merope presses Send only if you allow it.", pre_ok)
    if not allowed:
        gone = _esc_preview(ctx, win, fname)
        return failed(f"not sent: {how}" + ("; I removed the preview" if gone else ""), evidence=ev,
                      ending="SafetyStop")
    ev.append(f"send approved: {how}")
    popped = clear_popups(ctx, win)
    if popped:
        ev.append(popped)
    if not spend(ctx, FILE_TOOL, pargs):
        gone = _esc_preview(ctx, win, fname)
        return failed("not sent: no approval for exactly this file (used already or expired)"
                      + ("; I removed the preview" if gone else ""), evidence=ev, ending="SafetyStop")
    ev.append("approval used once, for exactly this file")
    btn = preview(_uniq(_tree(ctx, win)), fname)["send"]
    if btn is not None:
        m = p.ax_invoke(btn)
        ctx.step(f"pressed '{btn.name}' ({m})")
    else:
        p.press_combo("enter")
        ctx.step("pressed Enter in the preview")
    for _ in range(40):
        if not ctx.wait(0.5):
            break
        els = _uniq(_tree(ctx, win))
        if preview(els, fname)["open"]:
            continue
        got = bubbles(els, fname)
        if len(got) > before:
            ev.append(f"new message in '{title}': {got[-1].role} '{' '.join(got[-1].name.split())[:120]}'")
            return finished(ev, f"sent {fname} to {title}")
    return failed("I pressed Send but couldn't see the new message in the chat; check WhatsApp before saying it "
                  "went", evidence=ev, ending="CouldNotSee", pressed_send=True)


def a_send_text(ctx, args):
    text = str(args.get("text") or args.get("message") or "")
    if not text.strip():
        return failed("give the text to send")
    try:
        r = _api_send(ctx, args, "text")
        if r is None:
            r = _page_send_text(ctx, args, text)
        if r is None:
            r = _after_screen(ctx, _with_note(ctx, _persist(ctx, _screen_send_text, args, text)))
        return _ledgered(ctx, r)
    finally:
        effect_end(ctx, None, "the send stopped before its result came back")


# ============================================================================== the app's own page (merope/apppage.py)
PAGE_EVIDENCE = "seen in WhatsApp's own page (DOM)"
_PAGE_ROWS = ("row", "listitem", "gridcell", "option", "button", "link", "generic", "treeitem")


def _page_ask(ctx):
    return lambda q, opts: _ask(ctx, q, opts)


def _page_composer(refs: dict) -> tuple[str, str]:
    """(ref, chat title from its name) of the message box: 'Type a message to group X' / 'Type a message'."""
    for ref, info in refs.items():
        if info.get("role") not in ("textbox", "searchbox", "generic", "paragraph"):
            continue
        n = " ".join(str(info.get("name") or "").split())
        if norm(n).startswith(("type a message", "message ")) and "search" not in n.lower():
            m = re.match(r"(?i)(?:type a message(?: to)?(?: group)?|message(?: to)?)\s+(.+)$", n)
            return ref, (m.group(1).strip() if m else "")
    return "", ""


def _page_header(refs: dict, title: str) -> str:
    """Evidence that the open conversation is title: the message box or the header button names it."""
    _, named = _page_composer(refs)
    if named and same_chat(named, title):
        return f"the message box names '{named}'"
    for info in refs.values():
        m = re.match(r"(?i)(?:group|contact|business|profile) (?:info|details)\s+(.+)$", str(info.get("name") or ""))
        if m and same_chat(m.group(1), title):
            return f"the header names '{m.group(1).strip()}'"
    return ""


def _page_open_chat(ctx, page, chat: str):
    """Search box -> the matching chat row -> open -> header check. -> (title, evidence) or (None, why)."""
    refs = page.refs()
    box = next((r for r, i in refs.items() if i.get("role") in ("textbox", "searchbox", "combobox")
                and "search" in str(i.get("name") or "").lower()), "")
    if not box:
        return None, "no search box on WhatsApp's page"
    for q in _queries(chat)[:3]:
        page.type(box, q)
        if not ctx.wait(0.8):
            return None, "stopped"
        refs = page.refs()
        rows = {}
        for ref, info in refs.items():
            if info.get("role") not in _PAGE_ROWS or ref == box:
                continue
            title = chat_title(info.get("name") or "")
            tier = match_tier(title, chat)
            if tier and norm(title) not in _SECTIONS:
                rows.setdefault(norm(title), (tier, title, ref))
        if not rows:
            continue
        best = max(t for t, _, _ in rows.values())
        top = [v for v in rows.values() if v[0] == best]
        if len(top) != 1 or best < 2:
            return None, f"{len(top)} chats look like '{chat}'"
        _, title, ref = top[0]
        page.click(ref)
        for _ in range(10):
            if not ctx.wait(0.4):
                return None, "stopped"
            why = _page_header(page.refs(), title)
            if why:
                return title, [f"opened '{title}' on WhatsApp's page ({why})"]
        return None, f"'{title}' didn't open (the header never named it)"
    return None, f"no chat like '{chat}' on WhatsApp's page"


def _page_send_text(ctx, args, text):
    """WhatsApp's own page (opt-in, apppage.enabled): find the chat with the search box, open it, check the header,
    type into the message box (read back), Enter, and prove it by the text showing once more in the conversation's
    DOM. Approval: one-use permit for exactly that chat and text. -> a result, or None for WhatsApp on screen
    (off, declined, unavailable, or anything before the message box was touched)."""
    from .. import apppage as AP
    mgr = AP.manager(ctx.app)
    if mgr is None or not mgr.enabled() or ctx.dry_run:
        return None
    chat = str(args.get("chat") or args.get("to") or "").strip()
    if not chat:
        return None
    ask = _page_ask(ctx)
    try:
        page = mgr.open("whatsapp", ask)
    except Exception as e:  # noqa: BLE001 - AppPageError / CDPError: use the screen
        ctx.step(f"WhatsApp's own page isn't available ({getattr(e, 'message', None) or e}); using the screen")
        return None
    ctx.step("working in WhatsApp's own page")
    pressed = False
    try:
        title, ev = _page_open_chat(ctx, page, chat)
        if title is None:
            ctx.step(f"app page: {ev}; using the screen")
            return None
        pre_ok = _send_permission(ctx, title, "", _request_names(ctx, title, ""), text)
        if pre_ok.endswith("trust for files"):
            pre_ok = ""
        if not pre_ok and _request_names(ctx, title, "") and norm(text)[:30] in norm(ctx.user_text):
            pre_ok = "your request is the approval"
        pargs = permit_args(title, text)
        allowed, how = approve(ctx, TEXT_TOOL, pargs, title, f"Send this to {title}?",
                               f"WhatsApp chat: {title}\n\n{text[:800]}", pre_ok)
        if not allowed:
            return failed(f"not sent: {how}", evidence=ev, ending="SafetyStop")
        ev.append(f"send approved: {how}")
        refs = page.refs()
        box, _ = _page_composer(refs)
        if not box or not _page_header(refs, title):
            P.revoke(TEXT_TOOL, pargs)
            return failed(f"the message box for '{title}' went away before typing; nothing sent", evidence=ev,
                          ending="CouldNotSee")
        before = page.count_text(text)
        page.type(box, text)                                    # browser_cdp.fill reads the box back
        have = page.field_text(box)
        if not same_text(have, text):
            page.type(box, "")
            P.revoke(TEXT_TOOL, pargs)
            return failed("the message box didn't hold exactly the approved text; cleared it, nothing sent",
                          evidence=ev, ending="SafetyStop")
        if not spend(ctx, TEXT_TOOL, permit_args(title, have)):
            page.type(box, "")
            return failed("not sent: no approval for exactly this text", evidence=ev, ending="SafetyStop")
        ev.append("approval used once, for exactly this text")
        page.press("Enter")
        pressed = True
        for _ in range(15):
            if page.count_text(text) > before:
                ev.append(f"{PAGE_EVIDENCE}: the text shows {page.count_text(text) - before} more time(s) in "
                          f"'{title}'")
                return finished(ev, f"sent the text to {title} ({PAGE_EVIDENCE})")
            if not ctx.wait(0.4):
                break
        return failed(f"pressed Enter in '{title}' but the text never showed in the chat; check before sending "
                      "again", evidence=ev, ending="CouldNotSee", pressed_send=True)
    except Exception as e:  # noqa: BLE001
        if pressed:
            return failed(f"after Enter WhatsApp's page stopped answering ({e}); check the chat before sending again",
                          ending="CouldNotSee", pressed_send=True)
        ctx.step(f"app page failed before sending ({e}); using the screen")
        return None
    finally:
        try:
            note = mgr.finish(page, ask)
            if note:
                ctx.step(note)
        except Exception as e:  # noqa: BLE001
            ctx.step(f"couldn't restore WhatsApp normally ({e})")


def _screen_send_text(ctx, args, text):
    chat, _, win, err = _setup(ctx, args, need_file=False)
    if err:
        return err
    p = ctx.p
    title, ev, err = open_chat(ctx, win, chat)
    if err:
        return err
    els = _uniq(_tree(ctx, win))
    box = composer(els)
    if box is not None and not box.value.strip() and \
            _sent_meanwhile(ctx, "text", title, len(text_bubbles(els, text, box.rect[1]))):
        got = text_bubbles(els, text, box.rect[1])
        ev.append(f"you sent it yourself: '{' '.join(got[-1].name.split())[:100]}' is in '{title}'")
        return finished(ev, f"the text is in {title} (you sent it)")
    if preview(els)["open"]:
        ask = f"'{title}' has an unsent attachment preview open; sending text now would send it too. Clear it first?"
        ans = _ask(ctx, ask, ["Clear it", "Leave it"])
        if ans is None:
            return needs_you(ask, evidence=ev)
        if ans == SHOW_ME:
            ctx.show_me()
            return _screen_send_text(ctx, args, text)
        if _NO.match(ans) or _STOP.match(ans) or norm(ans) == "leave it":
            return failed("not sent: you said to leave the attachment that was open", evidence=ev,
                          ending="SafetyStop")
        if not _esc_preview(ctx, win, ""):
            return failed("couldn't close the attachment preview that was open", evidence=ev, ending="CouldNotSee")
        ev.append(f"cleared the unsent attachment in '{title}' first (you said so); it was not sent")
        els = _uniq(_tree(ctx, win))
        box = composer(els)
    if box is None:
        return failed(f"can't find the message box in '{title}'", evidence=ev, ending="CouldNotSee")
    mine = bool(box.value.strip()) and norm(text)[:60] in norm(box.value)     # our text, from before a take-over
    if box.value.strip() and not mine:
        ask = f"'{title}' already has unsent text in the message box: '{box.value.strip()[:80]}'. Replace it?"
        ans = _ask(ctx, ask, ["Replace it", "Leave it"])
        if ans is None:
            return needs_you(ask, evidence=ev)
        if ans == SHOW_ME:
            ctx.show_me()
            return _screen_send_text(ctx, args, text)
        if _NO.match(ans) or _STOP.match(ans) or norm(ans) == "leave it":
            return failed("not sent: you said to leave the text that was in the message box", evidence=ev,
                          ending="SafetyStop")
        p.click(*box.center)
        p.press_combo(ctx.key("ctrl+a"))
        p.press_combo("delete")
        ev.append("cleared the old text in the message box (you said to replace it)")
    if not _header_ok(ctx, win, title):
        return failed(f"the chat header doesn't show '{title}' any more; I didn't type anything", evidence=ev,
                      ending="CouldNotSee")
    ev.append(f"chat header checked before typing: '{title}'")
    full = _uniq(_tree(ctx, win, VERIFY_NODES))        # the newest bubbles can sit past TREE_NODES
    fbox = composer(full) or box
    before = getattr(ctx, "wa_counts", {}).get(("text", norm(title)), len(text_bubbles(full, text, fbox.rect[1])))
    lb = last_bubble(full, fbox)
    before_last = (lb.name, tuple(lb.rect)) if lb is not None else None
    if mine:
        ev.append("the text was already in the message box")
    else:
        popped = clear_popups(ctx, win)
        if popped:
            ev.append(popped)
        if not focus_composer(ctx, win, box):
            return failed("I couldn't put the cursor in the message box (something else has the focus)", evidence=ev,
                          ending="CouldNotSee")
        if not p.paste_text(text, verify=True):
            return failed("the text didn't land in the message box", evidence=ev, ending="CouldNotSee")
    els = _uniq(_tree(ctx, win))
    box2 = composer(els)
    if box2 is None or norm(text)[:60] not in norm(box2.value):
        return failed("pasted, but the message box doesn't show the text", evidence=ev, ending="CouldNotSee")
    ev.append(f"message box holds the text ({len(text)} chars)")
    if ctx.dry_run:
        p.press_combo(ctx.key("ctrl+a"))
        p.press_combo("delete")
        ctx.wait(WAIT_TREE)
        left = composer(_uniq(_tree(ctx, win)))
        empty = left is not None and not left.value.strip()
        ev.append("dry run: stopped before Send; " + ("cleared the message box" if empty else
                                                     "the message box still has text, check it"))
        return result(empty, "Finished" if empty else "Failed", ev, f"dry run: text ready for '{title}' (nothing sent)")
    pre_ok = _send_permission(ctx, title, "", _request_names(ctx, title, ""), text)
    if pre_ok.endswith("trust for files"):
        pre_ok = ""     # the trusted chat is for files; text still follows the normal rule
    if not pre_ok and _request_names(ctx, title, "") and norm(text)[:30] in norm(ctx.user_text):
        pre_ok = "your request is the approval"
    allowed, how = approve(ctx, TEXT_TOOL, permit_args(title, text), title, f"Send this to {title}?",
                           f"WhatsApp chat: {title}\n\n{text[:800]}", pre_ok)
    if not allowed:
        p.press_combo(ctx.key("ctrl+a"))
        p.press_combo("delete")
        return failed(f"not sent: {how}; I cleared the message box", evidence=ev, ending="SafetyStop")
    ev.append(f"send approved: {how}")
    r, text = _commit_text(ctx, win, title, text, ev)
    if r is not None:
        return r
    ocr_before = _ocr_count(ctx, win, text)
    p.press_combo("enter")                     # Enter in the message box; never the Send button (learned)
    ctx.step("pressed Enter in the message box")
    return _confirm_text(ctx, win, title, text, ev, before, before_last, ocr_before)


def _header_ok(ctx, win, title) -> bool:
    """Right before typing: the conversation header / message box still name the chat (learned: verify the chat
    header before typing; mixed Arabic/English names)."""
    els = _uniq(_tree(ctx, win))
    now = open_title(els)
    return bool(header_names(els, title)) and (not now or same_chat(now, title) or norm(title) in norm(now))


def _commit_text(ctx, win, title, text, ev):
    """The last look before Enter: no popup in the way, the message box holds exactly the approved text, and the
    one-use permit for exactly that text is there. Changed text asks again.
    -> (a result to stop with, None) or (None, the exact text that goes out)."""
    popped = clear_popups(ctx, win)
    if popped:
        ev.append(popped)
    box = composer(_uniq(_tree(ctx, win)))
    if box is None:
        return failed(f"the message box in '{title}' went away before Send; nothing sent", evidence=ev,
                      ending="CouldNotSee"), None
    have = box.value.strip()
    if not have:
        return failed(f"the message box in '{title}' is empty again before Send; nothing sent", evidence=ev,
                      ending="CouldNotSee"), None
    if not same_text(have, text):
        ev.append(f"the message box changed after you approved it: '{have[:80]}'")
        allowed, how = approve(ctx, TEXT_TOOL, permit_args(title, have), title, f"The message changed. Send this "
                               f"to {title}?", f"WhatsApp chat: {title}\n\n{have[:800]}", "")
        if not allowed:
            return failed(f"not sent: the text changed and {how}", evidence=ev, ending="SafetyStop"), None
        ev.append(f"the changed text was approved: {how}")
    if not spend(ctx, TEXT_TOOL, permit_args(title, have)):
        return failed("not sent: no approval for exactly this text (it changed, was used already, or expired)",
                      evidence=ev, ending="SafetyStop"), None
    ev.append("approval used once, for exactly this text")
    if not focus_composer(ctx, win, box):
        P.refund(TEXT_TOOL, permit_args(title, have))
        return failed("the message box lost the keyboard focus before Send; nothing sent", evidence=ev,
                      ending="CouldNotSee"), None
    return None, have


def _ocr_count(ctx, win, text):
    els = _uniq(_tree(ctx, win, VERIFY_NODES))
    lines = ocr_lines(ctx, conversation_rect(els, win, composer(els)))
    return None if lines is None else ocr_hits(text, lines)


def _confirm_text(ctx, win, title, text, ev, before, before_last, ocr_before):
    """After Enter: the newest outgoing bubble says the text (accessibility tree), or OCR of the conversation shows
    it once more than before. A popup that took the Enter is cleared and Enter pressed once more, only while the
    message box still holds the text (then nothing went out yet). Honest: no proof = not reported as sent."""
    p = ctx.p
    retried = False
    for i in range(30):
        if not ctx.wait(0.4):
            break
        els = _uniq(_tree(ctx, win, VERIFY_NODES))
        ok, why = sent_by_tree(els, text, before, before_last)
        if ok:
            ev.append(f"in '{title}': {why}")
            return finished(ev, f"sent the text to {title}")
        box = composer(els)
        if box is not None and same_text(box.value, text) and i in (4, 12) and not retried:
            # the text is still in the box, so nothing went out: after a popup took the Enter (or, at ~5 s, the
            # Enter went nowhere) press it once more; WhatsApp empties the box the moment it sends
            popped = clear_popups(ctx, win) or ("the text was still in the message box" if i == 12 else "")
            if popped:
                ev.append(popped)
                if focus_composer(ctx, win, box):
                    retried = True
                    p.press_combo("enter")
                    ctx.step("pressed Enter again after clearing the popup (the text hadn't gone)")
        if box is not None and not box.value.strip() and i in (6, 16, 29) and ocr_before is not None:
            n = _ocr_count(ctx, win, text)
            if n is not None and n > ocr_before:
                ev.append(f"in '{title}': the text shows in the chat once more than before (OCR)")
                return finished(ev, f"sent the text to {title}")
    els = _uniq(_tree(ctx, win, VERIFY_NODES))
    box = composer(els)
    if box is not None and same_text(box.value, text):
        P.refund(TEXT_TOOL, permit_args(title, text))      # nothing went out: the one approval still stands
        return failed("pressed Enter but the text is still in the message box, so it wasn't sent", evidence=ev,
                      ending="CouldNotSee")
    return failed("pressed Enter and the message box emptied, but I couldn't see the new message in the chat; "
                  "check WhatsApp before saying it went", evidence=ev, ending="CouldNotSee", pressed_send=True)


ACTIONS = {"send_file": a_send_file, "send_text": a_send_text, "open_chat": a_open_chat}


def guard(action, args, ctx, g):
    """The registry lets the call run; the send itself asks at the commit point (a_send_*), with the chat checked."""
    from .. import guard as G
    return G.allow("send" if action.startswith("send") else "programs", "", f"whatsapp.{action} {args.get('chat')}")


def setup(app):
    from .. import guard as G
    names = ((app.cfg.get("macros") or {}).get("whatsapp") or {}).get("trusted_chats")
    set_trusted(DEFAULT_TRUSTED if names is None else names)
    G.set_trusted_chats(trusted_chats())
    from .. import wa_bridge
    wa_bridge.setup(app)        # the linked device (Tier 1): reconnects in the background if it was linked
