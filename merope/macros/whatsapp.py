"""whatsapp: send_file, send_text and open_chat in WhatsApp Desktop, through its accessibility tree.

Tier 1 first: when WhatsApp is linked as a device (merope/wa_bridge.py; config whatsapp.bridge "auto", the default),
the chat is found among the linked account's chats (names.best + the aliases you confirmed; likely/maybe names are
asked once and remembered) and the text or file goes through the API after the same consent as below, with the
evidence "sent via linked WhatsApp (API)". open_chat uses it to know who, then shows the chat on screen. Not linked,
switched off, or the API fails: everything below runs unchanged.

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

from .. import names as N
from . import failed, finished, macro_consent, needs_you, result
from .files import copy_to_clipboard, resolve_file

NAME = "whatsapp"
WEB_URL = "https://web.whatsapp.com"
DEFAULT_TRUSTED = ["Da Brothers"]
TREE_NODES = 450          # enough to reach the conversation below the chat list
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
    if "message" in t or "type" in t:
        return ["tab"]
    return []


# ============================================================================================ the tree
def _tree(ctx, win):
    try:
        return list(ctx.p.ax_tree(win, max_nodes=TREE_NODES))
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
        m = re.match(r"(?i)type a message(?: to)?(?: group)?\s+(.+)$", " ".join(c.name.split()))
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
                n.startswith("type a message") and n.endswith(t):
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
    """The user's answer (merope/askuser.py), or None when nobody can be asked (tests, jobs) or they cancelled."""
    app = ctx.app
    if app is None or getattr(app, "asks", None) is None:
        return None
    from .. import askuser
    ctx.step(f"asked: {question}")
    return askuser.ask(app, question, options, ctx.cancelled)


_NO = re.compile(r"(?i)^\s*(no|nope|neither|none|not? (that|this|him|her)|لا)\b")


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
    Unsure (a name in the other script, several matches, nothing found): asks the user and goes on with the answer
    (merope/askuser.py) instead of stopping; a confirmed name is remembered (data/whatsapp_aliases.json)."""
    known = aliases().get(norm(chat))
    if known and norm(known) != norm(chat):
        ctx.step(f"'{chat}' is '{known}' (you told me before)")
        chat = known
        _asked = max(_asked, 1)
    p = ctx.p
    els = _ready(ctx, win)
    if not els:
        return None, [], failed("WhatsApp opened but its chat list never showed up (still loading or signed out?)",
                                ending="CouldNotSee")
    now = open_title(els)
    if now and match_tier(now, chat) == 3:
        ctx.step(f"'{now}' is already open")
        return now, [f"'{now}' was already open: " + "; ".join(header_names(els, now)[:2])], None
    box = search_box(els, win)
    if box is None:
        return None, [], failed("couldn't find WhatsApp's chat search box", ending="CouldNotSee")
    cands = []
    for q in _queries(chat):
        if not _fill_search(ctx, win, box, q):
            return None, [], failed(f"couldn't type '{q}' into the search box", ending="CouldNotSee")
        ctx.step(f"searched chats for '{q}'")
        grid = None
        for i in range(10):
            if not ctx.wait(WAIT_TREE):
                return None, [], failed("stopped", ending="UserTookOver")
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
        if _asked < 2:
            ans = _ask(ctx, f"I can't find a WhatsApp chat called {chat}. What is it saved as?", [])
            if ans and not _NO.match(ans):
                t, ev, err = open_chat(ctx, win, ans, _asked + 1)
                if t:
                    remember_alias(chat, t)
                return t, ev, err
        return None, [], failed(f"no WhatsApp chat called '{chat}' (searched {', '.join(_queries(chat))})")
    top = cands[0][0]
    best = [c for c in cands if c[0] == top]
    if len(best) > 1:
        titles = [t for _, t, _ in best[:6]]
        ans = _ask(ctx, f"More than one chat matches {chat}. Which one?", titles) if _asked < 2 else None
        pick = next((c for c in best if ans and norm(c[1]) == norm(ans)), None)
        if pick is None:
            _clear_search(ctx, win)
            names = "\n".join(f"{i + 1}. {t}" for i, (_, t, _) in enumerate(best[:8]))
            return None, [], needs_you(f"More than one WhatsApp chat matches '{chat}'. Which one?\n{names}",
                                       detail="several chats match; I won't guess")
        best = [pick]
        remember_alias(chat, pick[1])
        _asked = 2
    tier, title, el = best[0]
    if tier == 1 and _asked == 0 and norm(title) != norm(chat):
        # only close (another script / spelling): make sure before opening it
        ans = _ask(ctx, f"Do you mean {title}?", [title, "No"])
        if ans is not None:
            if _NO.match(ans) or (norm(ans) != norm(title) and N.same(ans, title) < 1):
                _clear_search(ctx, win)
                if ans and not _NO.match(ans):
                    return open_chat(ctx, win, ans, 2)
                return None, [], needs_you(f"Which WhatsApp chat did you mean by '{chat}'?",
                                           detail=f"you said it isn't '{title}'")
            remember_alias(chat, title)
            ctx.confirmed_chat = title
    how = p.ax_invoke(el)
    ctx.step(f"opened '{title}' ({how or 'no pattern'})")
    for _ in range(14):
        if not ctx.wait(WAIT_TREE):
            break
        els = _uniq(_tree(ctx, win))
        seen = header_names(els, title)
        now = open_title(els)
        if seen and (not now or same_chat(now, title)):
            _clear_search(ctx, win)
            ev = [f"picked chat '{title}' for '{chat}'" + ("" if tier == 3 else " (closest name)"),
                  "conversation shows " + "; ".join(seen[:2])]
            return title, ev, None
    _clear_search(ctx, win)
    return None, [], failed(f"clicked '{title}' but the conversation header never showed it", ending="CouldNotSee")


def same_chat(a: str, b: str) -> bool:
    """'the user' (message box) and 'the user (You)' (list title) are the same chat; 'Sam' and 'Samir' are not."""
    return max(match_tier(a, b), match_tier(b, a)) >= 2


def _send_permission(ctx, title: str, what: str, request_names_it: bool) -> str:
    """Why no card is needed before Send ('' = ask): a trusted chat (checked on the real chat title), or the
    user's own request named the chat and the thing to send."""
    carried = getattr(ctx, "wa_approved", None)       # the linked-WhatsApp route was approved, then failed to send
    if carried and same_chat(carried[0], title):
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
        ans = _ask(ctx, f"More than one chat matches {chat}. Which one?", titles) if _asked < 2 else None
        pick = next((r for r in best if ans and norm(r[1]) == norm(ans)), None)
        if pick is None:
            if ans is None and _asked < 2:
                names = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(titles))
                return needs_you(f"More than one WhatsApp chat matches '{chat}'. Which one?\n{names}",
                                 detail="several chats match; I won't guess")
            if ans and not _NO.match(ans):
                return api_chat(ctx, b, ans, 2)
            return needs_you(f"Which WhatsApp chat did you mean by '{chat}'?", detail="none of those")
        remember_alias(chat, pick[1])
        ctx.confirmed_chat = pick[1]
        best, _asked = [pick], 2
    score, title, jid = best[0]
    if score < 2 and _asked < 2 and norm(title) != norm(chat):
        ans = _ask(ctx, f"Do you mean {title}?", [title, "No"])
        if ans is None:
            return _FALLBACK            # nobody to ask: the screen path keeps its own rules
        if _NO.match(ans) or (norm(ans) != norm(title) and N.same(ans, title) < 1):
            if ans and not _NO.match(ans):
                return api_chat(ctx, b, ans, 2)
            return needs_you(f"Which WhatsApp chat did you mean by '{chat}'?", detail=f"you said it isn't '{title}'")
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
        pre_ok = _send_permission(ctx, title, fname, _request_names(ctx, title, fname))
        allowed, how = macro_consent(ctx, "send", f"Send {fname} to {title}?",
                                     f"WhatsApp chat: {title} (from your linked WhatsApp)\nFile: {path}\n\n"
                                     "Merope sends it through your linked WhatsApp only if you allow it.",
                                     allow_label="Send", preapproved=pre_ok)
    else:
        if ctx.dry_run:
            return finished(ev + ["dry run: stopped before Send (linked WhatsApp, API)"],
                            f"dry run: text ready for '{title}' (nothing sent)")
        pre_ok = _send_permission(ctx, title, "", _request_names(ctx, title, ""))
        if pre_ok.endswith("trust for files"):
            pre_ok = ""
        if not pre_ok and _request_names(ctx, title, "") and norm(text)[:30] in norm(ctx.user_text):
            pre_ok = "your request is the approval"
        allowed, how = macro_consent(ctx, "send", f"Send this to {title}?", f"WhatsApp chat: {title}\n\n{text[:800]}",
                                     allow_label="Send", preapproved=pre_ok)
    if not allowed:
        return failed(f"not sent: {how}", evidence=ev, ending="SafetyStop")
    ev.append(f"send approved: {how}")
    try:
        r = b.send_file(jid, path, str(args.get("caption") or "")) if kind == "file" else b.send_text(jid, text)
    except Exception as e:  # noqa: BLE001
        ctx.step(f"linked WhatsApp couldn't send ({e}); trying WhatsApp on screen")
        ctx.wa_approved = (title, how)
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
    r = _api_send(ctx, args, "file")
    if r is not None:
        return r
    return _with_note(ctx, _screen_send_file(ctx, args))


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
    if pre["open"]:
        what = ", ".join(dict.fromkeys(pre["docs"]))[:200] or "an attachment"
        # a leftover unsent attachment (2026-11-29: an MPB .html left by a failed SendKeys run) would go out with
        # ours on Enter; the user asked Merope to clear it herself: discard it by default, say what was dropped
        auto = ctx.cfg("macros", "whatsapp", "discard_stale_attachments", default=True)
        if not (args.get("discard_draft") or auto):
            return needs_you(f"'{title}' already has an unsent attachment preview open ({what}). I won't add to it "
                             "or send it. Should I discard it first (discard_draft:true), or will you?",
                             evidence=ev, detail="an unsent attachment is already waiting in this chat")
        if not _esc_preview(ctx, win, fname):
            return failed("couldn't close the attachment preview that was already open", evidence=ev,
                          ending="CouldNotSee")
        ev.append(f"discarded a leftover unsent attachment in '{title}' first ({what}); it was not sent")
        els = _uniq(_tree(ctx, win))
    before = len(bubbles(els, fname))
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
    shown = None
    for _ in range(25):
        if not ctx.wait(WAIT_TREE):
            return failed("stopped", ending="UserTookOver", evidence=ev)
        els = _uniq(_tree(ctx, win))
        pre = preview(els, fname)
        if pre["open"] and (pre["named"] or pre["docs"] or pre["send"]):
            shown = pre
            break
    if not shown:
        return failed("pasted, but no attachment preview appeared (the paste didn't attach the file)", evidence=ev,
                      ending="CouldNotSee")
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
    pre_ok = _send_permission(ctx, title, fname, _request_names(ctx, title, fname))
    allowed, how = macro_consent(ctx, "send", f"Send {fname} to {title}?",
                                 f"WhatsApp chat: {title} (checked in the chat header)\nFile: {path}\n\n"
                                 "The attachment preview is open; Merope presses Send only if you allow it.",
                                 allow_label="Send", preapproved=pre_ok)
    if not allowed:
        gone = _esc_preview(ctx, win, fname)
        return failed(f"not sent: {how}" + ("; I removed the preview" if gone else ""), evidence=ev,
                      ending="SafetyStop")
    ev.append(f"send approved: {how}")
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
                  "went", evidence=ev, ending="CouldNotSee")


def a_send_text(ctx, args):
    text = str(args.get("text") or args.get("message") or "")
    if not text.strip():
        return failed("give the text to send")
    r = _api_send(ctx, args, "text")
    if r is not None:
        return r
    return _with_note(ctx, _screen_send_text(ctx, args, text))


def _screen_send_text(ctx, args, text):
    chat, _, win, err = _setup(ctx, args, need_file=False)
    if err:
        return err
    p = ctx.p
    title, ev, err = open_chat(ctx, win, chat)
    if err:
        return err
    els = _uniq(_tree(ctx, win))
    if preview(els)["open"]:
        return needs_you(f"'{title}' has an unsent attachment preview open; sending text now would send it too. "
                         "Clear it first?", evidence=ev)
    box = composer(els)
    if box is None:
        return failed(f"can't find the message box in '{title}'", evidence=ev, ending="CouldNotSee")
    if box.value.strip():
        return needs_you(f"'{title}' already has unsent text in the message box: '{box.value.strip()[:80]}'. "
                         "Replace it?", evidence=ev)
    before = len(text_bubbles(els, text, box.rect[1]))
    p.click(*box.center)
    ctx.wait(0.15)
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
    pre_ok = _send_permission(ctx, title, "", _request_names(ctx, title, ""))
    if pre_ok.endswith("trust for files"):
        pre_ok = ""     # the trusted chat is for files; text still follows the normal rule
    if not pre_ok and _request_names(ctx, title, "") and norm(text)[:30] in norm(ctx.user_text):
        pre_ok = "your request is the approval"
    allowed, how = macro_consent(ctx, "send", f"Send this to {title}?", f"WhatsApp chat: {title}\n\n{text[:800]}",
                                 allow_label="Send", preapproved=pre_ok)
    if not allowed:
        p.press_combo(ctx.key("ctrl+a"))
        p.press_combo("delete")
        return failed(f"not sent: {how}; I cleared the message box", evidence=ev, ending="SafetyStop")
    ev.append(f"send approved: {how}")
    p.press_combo("enter")
    for _ in range(30):
        if not ctx.wait(0.4):
            break
        els = _uniq(_tree(ctx, win))
        box3 = composer(els)
        got = text_bubbles(els, text, box3.rect[1] if box3 else None)
        if box3 is not None and not box3.value.strip() and len(got) > before:
            ev.append(f"new message in '{title}': '{' '.join(got[-1].name.split())[:100]}'")
            return finished(ev, f"sent the text to {title}")
    return failed("pressed Enter but couldn't see the new message; check WhatsApp", evidence=ev,
                  ending="CouldNotSee")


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
