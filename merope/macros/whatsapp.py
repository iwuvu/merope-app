"""whatsapp: send_file, send_text and open_chat in WhatsApp Desktop, through its accessibility tree.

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
    return list(dict.fromkeys(q for q in out if q.strip()))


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


def open_chat(ctx, win, chat: str):
    """-> (title, evidence, None) with the chat open and its header checked, or (None, [], result)."""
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
        return None, [], failed(f"no WhatsApp chat called '{chat}' (searched {', '.join(_queries(chat))})")
    top = cands[0][0]
    best = [c for c in cands if c[0] == top]
    if len(best) > 1:
        _clear_search(ctx, win)
        names = "\n".join(f"{i + 1}. {t}" for i, (_, t, _) in enumerate(best[:8]))
        return None, [], needs_you(f"More than one WhatsApp chat matches '{chat}'. Which one?\n{names}",
                                   detail="several chats match; I won't guess")
    tier, title, el = best[0]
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
    chat_ok = match_tier(title, said) > 0 or norm(title) in norm(said) or bool(chat_pattern(title).search(said))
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


def a_open_chat(ctx, args):
    chat, _, win, err = _setup(ctx, args, need_file=False)
    if err:
        return err
    title, ev, err = open_chat(ctx, win, chat)
    if err:
        return err
    return finished(ev, f"'{title}' is open")


def a_send_file(ctx, args):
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
