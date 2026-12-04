"""Chat: structured turn events -> sessions on disk -> QML models.

Events arrive on the app bus as `app.chat(kind, **fields)` (= `app.emit("chat", kind=kind, ...)`) from any thread:

    user      turn?, text, source "voice" | "typed"     a question; with a turn it opens an assistant reply
    activity  turn, text, icon?                         "Looked at your screen", "Read the page", "Used ..."
    say       turn?, text                               a spoken line, appended to the turn's reply
                                                        (no turn: app.speak lines, merged while they flow)
    marks     turn, count, marks?, image?               "Drew N marks"; marks (normalized 0-1000 list) and image
                                                        (base64 JPEG of the turn's screenshot) keep the drawing in
                                                        the chat: a ~480 px thumbnail in data/chats/img/
    lesson    turn, lesson, clips?                      the turn's beats (SAY lines + word timings + marks + screen)
                                                        and voice clips, kept for Replay (merope/lessons.py):
                                                        data/chats/lessons/<name>.json (+ WAVs); drawing.lesson
    next      turn, items                               suggested follow-ups (NEXT lines): pills under the reply
    aside     turn, who, text                           the other companion's short line (merope/companions.py): its
                                                        own small bubble under the reply
    (user and say also take who: the companion key that answers / speaks; replies remember it)
    error     turn?, text                               the turn failed (shown in the reply)
    end       turn, cancelled?, first_word?, total?, stt?, tokens_in?, tokens_out?, stats?
    note      text                                      a quiet system line ("Listening paused.")
    stats     text                                      legacy (panel.set_stats): stats for the last reply

ChatStore keeps one session at a time and writes it to data/chats/<id>.json atomically after every change.
A new session starts on "New chat" or when a question arrives after 30 minutes without activity; both reset
app.history so the model's context matches what the chat shows. Opening an old session loads its history.
The store runs on the emitting thread (so the history reset happens before the turn reads it); the QML
models are refreshed on the GUI thread through app.ui, coalesced.
"""
import json
import os
import threading
import time
import traceback
import uuid
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Property, QObject, Signal, Slot

from .models import DictListModel

IDLE_NEW_SESSION_S = 30 * 60
SPEAK_MERGE_S = 20          # app.speak lines this close together share one bubble
MAX_SESSIONS = 200          # newest files read into the sidebar list
RECENT_DAYS = 7
SEARCH_LIMIT = 60           # chat search results
_WORD_RE = None
TITLE_CHARS = 60


TOOL_LABELS = {  # activity line for a tool the model used ("Used <tool>" when unknown)
    "save_memory": ("Saved a memory", "memory"), "forget_memory": ("Forgot something", "memory"),
    "list_memories": ("Looked through what I remember", "memory"), "file_read": ("Read a file", "open"),
    "file_write": ("Wrote a file", "edit"), "file_list": ("Looked in a folder", "folder"),
    "shell_exec": ("Ran a command", "keyboard"), "open_url": ("Opened a link", "globe"),
    "open_path": ("Opened something", "open"), "copy_to_clipboard": ("Copied to the clipboard", "copy"),
    "insert_text": ("Typed for you", "keyboard"), "start_job": ("Started a background job", "jobs"),
    "job_status": ("Checked on a job", "jobs"), "stop_job": ("Stopped a job", "jobs"),
    "answer_job": ("Answered a job", "jobs"), "open_job_output": ("Opened a job's results", "jobs"),
    "create_routine": ("Set up a routine", "routine"), "switch_model": ("Switched model", "model"),
    "current_model": ("Checked the model", "model"), "edit_typed": ("Changed what I typed", "edit"),
    "drive": ("Used your mouse and keyboard", "bolt"), "browser": ("Used the browser", "globe"),
}
THUMB_W = 480
MAX_DRAWN = 40
_MARK_KEYS = ("x", "y", "r", "w", "h", "x1", "y1", "x2", "y2")


def tool_label(name: str) -> tuple[str, str]:
    name = str(name or "")
    if name in TOOL_LABELS:
        return TOOL_LABELS[name]
    from ..step_words import feature_tool_label
    line = feature_tool_label(name)   # Merope's own feature tools: plain words, never "Used propose team"
    if line:
        return line, "bolt"
    if name.startswith("mcp__"):   # an app's tool: name the app, not the tool (merope/step_words.py)
        from ..step_words import app_name
        return f"Used {app_name(name.split('__')[1] if name.count('__') >= 2 else name[5:])}", "bolt"
    return f"Used {name.replace('_', ' ')}", "bolt"


def _now() -> float:
    return time.time()


def format_stats(first_word=None, total=None, stt=None, tokens_in=None, tokens_out=None) -> str:
    parts = []
    if first_word:
        parts.append(f"first word {first_word:.1f} s")
    if total:
        parts.append(f"answered in {total:.1f} s")
    if stt:
        parts.append(f"heard in {stt:.1f} s")
    if tokens_in:
        parts.append(f"{tokens_in} in / {tokens_out or 0} out")
    return " · ".join(parts)


def _title_for(text: str) -> str:
    t = " ".join(str(text or "").split())
    if t.startswith("(dictated) "):
        t = t[len("(dictated) "):]
    return t if len(t) <= TITLE_CHARS else t[:TITLE_CHARS - 1].rstrip() + "…"


def normalize_marks(marks) -> list[dict]:
    """The marks a turn drew, trimmed to what the chat card needs (0-1000 grid of the screenshot)."""
    out = []
    for m in marks or []:
        if not isinstance(m, dict) or not m.get("type"):
            continue
        d = {"type": str(m["type"])}
        for k in _MARK_KEYS:
            if k in m:
                try:
                    d[k] = round(float(m[k]), 1)
                except (TypeError, ValueError):
                    pass
        fr = m.get("frame")
        if isinstance(fr, (list, tuple)) and len(fr) == 4:
            try:
                d["frame"] = [round(float(v), 1) for v in fr]
            except (TypeError, ValueError):
                pass
        t = m.get("text") or m.get("title") or m.get("label") or m.get("caption")
        if d["type"] == "paper":   # a paper card is named by its title, not its whole text
            t = m.get("title") or (str(m.get("text") or "").strip().splitlines() or [""])[0]
        if t:
            d["text"] = str(t)[:60]
        if d["type"] == "photo" and m.get("file"):   # the picture itself (data/photos/<file>)
            d["file"] = str(m["file"])
        out.append(d)
        if len(out) >= MAX_DRAWN:
            break
    return out


def photo_attachments(marks) -> list[dict]:
    """Real photos a turn showed (merope/photos.py), kept under the reply with their credit."""
    out = []
    for m in marks or []:
        if isinstance(m, dict) and m.get("type") == "photo" and m.get("file") and \
                all(a.get("file") != m["file"] for a in out):
            out.append({k: str(m.get(k) or "") for k in ("file", "caption", "credit", "source", "licence", "author")})
    return out[:6]


def save_thumbnail(b64: str, path: Path, width: int = THUMB_W) -> tuple[int, int] | None:
    """Decode a base64 JPEG screenshot, shrink it to width and save it; (w, h) or None when it isn't an image."""
    import base64
    import io
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(base64.b64decode(b64, validate=False))).convert("RGB")
        if img.width > width:
            img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        img.save(tmp, format="JPEG", quality=78)
        os.replace(tmp, path)
        return img.width, img.height
    except Exception as e:  # noqa: BLE001
        print(f"[chat] thumbnail not saved: {e}", flush=True)
        return None


def _who_name(m: dict) -> str:
    return str(m.get("name") or str(m.get("who") or "merope").title())


def history_from(messages: list[dict]) -> list[dict]:
    """The model history ({role, content} pairs) a list of chat messages stands for. Replies by a companion other
    than Merope are tagged ("Atlas: ..."), asides are appended to the reply before them ("Atlas (aside): ...")."""
    out, pending = [], None
    for m in messages:
        if m.get("role") == "user":
            pending = m.get("text", "")
        elif m.get("role") == "assistant" and m.get("aside"):
            if m.get("text") and out and out[-1]["role"] == "assistant":
                h = out[-1]
                if not h.get("_tagged"):   # a Merope reply gets its name once someone else joins in
                    h["content"] = f"{_who_name(h['_m'])}: {h['content']}"
                    h["_tagged"] = True
                h["content"] += f" {_who_name(m)} (aside): {m['text']}"
        elif m.get("role") == "assistant" and pending is not None and m.get("text"):
            who = m.get("who") or "merope"
            text = m["text"] if who == "merope" else f"{_who_name(m)}: {m['text']}"
            out += [{"role": "user", "content": pending},
                    {"role": "assistant", "content": text, "_m": m, "_tagged": who != "merope"}]
            pending = None
    for h in out:
        h.pop("_m", None)
        h.pop("_tagged", None)
    return out


def _words(text: str) -> list[str]:
    import re
    global _WORD_RE
    _WORD_RE = _WORD_RE or re.compile(r"[\w']+")
    return [w.lower() for w in _WORD_RE.findall(str(text or ""))]


def _matches(tokens: list[str], text: str) -> bool:
    words = _words(text)
    return all(any(w.startswith(t) for w in words) for t in tokens)


def _snippet(text: str, token: str, before: int = 30, width: int = 110) -> str:
    """One line of text around the first match of token ("…the github key you made…")."""
    flat = " ".join(str(text).split())
    i = flat.lower().find(token.lower())
    i = max(0, i)
    start = max(0, i - before)
    if start:
        sp = flat.find(" ", start)
        start = sp + 1 if 0 <= sp < i else start
    out = flat[start:start + width]
    return ("…" if start else "") + out + ("…" if start + width < len(flat) else "")


class ChatStore:
    """Sessions + the current conversation. Thread-safe; folder=None keeps everything in memory."""

    def __init__(self, app, folder: Path | None = None, clock=_now):
        self.app = app
        self.folder = Path(folder) if folder else None
        self.clock = clock
        self.lock = threading.RLock()
        self.listeners: list = []         # fn() after every change (emitting thread)
        self.session: dict = self._blank()
        self.index: dict[str, dict] = {}  # id -> {id, title, created, updated, count}
        self._turns: dict = {}            # turn id -> assistant message id (current session)
        self._lessons: dict = {}          # name -> lesson, when there is no folder (tests, the preview)
        self.active_turn = None
        self._seq = 0
        self._load_index()

    # ------------------------------------------------------------------ sessions
    def _blank(self) -> dict:
        t = self.clock()
        sid = datetime.fromtimestamp(t).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        return {"id": sid, "title": "", "created": t, "updated": t, "messages": []}

    def _load_index(self):
        if not self.folder or not self.folder.exists():
            return
        try:
            files = sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_SESSIONS]
        except OSError:
            return
        for p in files:
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                if d.get("messages"):
                    self.index[d["id"]] = self._summary(d)
            except (OSError, ValueError, KeyError):
                continue

    @staticmethod
    def _summary(s: dict) -> dict:
        return {"id": s["id"], "title": s.get("title") or "Conversation", "created": s.get("created", 0),
                "updated": s.get("updated", 0), "count": len(s.get("messages", []))}

    def sessions(self) -> list[dict]:
        with self.lock:
            out = dict(self.index)
            if self.session["messages"]:
                out[self.session["id"]] = self._summary(self.session)
            return sorted(out.values(), key=lambda s: s["updated"], reverse=True)

    def search(self, query: str, limit: int = SEARCH_LIMIT) -> list[dict]:
        """Messages (and conversation titles) matching every word of query as a word prefix, case-insensitive.
        Newest conversations first; inside one, in order. [{sid, title, updated, msgId, role, name, snippet}]."""
        tokens = _words(query)
        if not tokens:
            return []
        with self.lock:
            cur = dict(self.session, messages=list(self.session["messages"]))
            order = [x["id"] for x in self.sessions()]
        cache = self.__dict__.setdefault("_search_cache", {})
        hits = []
        for sid in order:
            data = cur if sid == cur["id"] else self._cached(sid, cache)
            if not data:
                continue
            title = data.get("title") or "Conversation"
            base = {"sid": sid, "title": title, "updated": data.get("updated", 0)}
            if _matches(tokens, title):
                hits.append(dict(base, msgId="", role="", name="", snippet=""))
            for m in data.get("messages", []):
                text = str(m.get("text") or "")
                if m.get("role") not in ("user", "assistant") or not text or not _matches(tokens, text):
                    continue
                who = "You" if m["role"] == "user" else (m.get("name") or "Merope")
                hits.append(dict(base, msgId=m.get("id", ""), role=m["role"], name=who,
                                 snippet=_snippet(text, tokens[0])))
                if len(hits) >= limit:
                    return hits
        return hits

    def _cached(self, sid: str, cache: dict):
        """A saved conversation for search, re-read only when its file changed."""
        if not self.folder:
            return None
        p = self.folder / f"{sid}.json"
        try:
            mt = p.stat().st_mtime
        except OSError:
            return None
        hit = cache.get(sid)
        if hit and hit[0] == mt:
            return hit[1]
        data = self._read(sid)
        if data is not None:
            data = {"title": data.get("title"), "updated": data.get("updated", 0),
                    "messages": [{k: m.get(k) for k in ("id", "role", "text", "name")}
                                 for m in data.get("messages", [])]}
            cache[sid] = (mt, data)
        return data

    def messages(self) -> list[dict]:
        with self.lock:
            return [dict(m, activities=list(m.get("activities", []))) for m in self.session["messages"]]

    def new_session(self):
        """Start an empty conversation ("New chat"); the model forgets the old one."""
        with self.lock:
            self._close_open()
            self.session = self._blank()
            self._turns.clear()
            self.active_turn = None
            self._reset_history([])
        self._changed()

    def open_session(self, sid: str) -> bool:
        """Continue an old conversation: it becomes current and its history goes back to the model."""
        with self.lock:
            if sid == self.session["id"]:
                return True
            data = self._read(sid)
            if data is None:
                return False
            self._close_open()
            for m in data.get("messages", []):
                m["streaming"] = False
            self.session = data
            self._turns.clear()
            self.active_turn = None
            self._reset_history(history_from(data["messages"]))
        self._changed()
        return True

    def delete_session(self, sid: str):
        with self.lock:
            self.index.pop(sid, None)
            if self.folder:
                try:
                    (self.folder / f"{sid}.json").unlink(missing_ok=True)
                    for img in (self.folder / "img").glob(f"{sid}-*.jpg"):
                        img.unlink(missing_ok=True)
                    from .. import lessons
                    lessons.delete(self.folder, sid)
                except OSError:
                    traceback.print_exc()
            if sid == self.session["id"]:
                self.session = self._blank()
                self._turns.clear()
                self.active_turn = None
                self._reset_history([])
        self._changed()

    def clear_all(self):
        """Delete every saved conversation (Settings > Privacy)."""
        with self.lock:
            for sid in list(self.index):
                self.delete_session(sid)
            self.delete_session(self.session["id"])

    def _read(self, sid: str) -> dict | None:
        if not self.folder:
            return None
        try:
            return json.loads((self.folder / f"{sid}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _reset_history(self, hist):
        try:
            self.app.history = list(hist)
        except Exception:  # noqa: BLE001
            pass

    def _save(self):
        s = self.session
        if not self.folder or not s["messages"]:
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path = self.folder / f"{s['id']}.json"
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, path)
            self.index[s["id"]] = self._summary(s)
        except OSError:
            traceback.print_exc()

    # ------------------------------------------------------------------ events
    def handle(self, kind: str = "", **kw):
        """Bus subscriber for "chat" events (any thread)."""
        try:
            with self.lock:
                fn = getattr(self, f"_on_{kind}", None)
                if fn is None:
                    return
                if fn(**kw) is False:
                    return
                self.session["updated"] = self.clock()
                self._save()
        except Exception:  # noqa: BLE001 - the chat must never break a turn
            traceback.print_exc()
            return
        self._changed()

    def _id(self, prefix):
        self._seq += 1
        return f"{prefix}{self._seq}-{uuid.uuid4().hex[:4]}"

    def _msg(self, role, **fields) -> dict:
        m = {"id": self._id(role[0]), "role": role, "text": "", "time": self.clock(), **fields}
        self.session["messages"].append(m)
        return m

    def _reply(self, turn, create=True) -> dict | None:
        mid = self._turns.get(turn)
        if mid is not None:
            for m in reversed(self.session["messages"]):
                if m["id"] == mid:
                    return m
        if not create or turn is None:
            return None
        m = self._msg("assistant", turn=turn, activities=[], streaming=True, marks=0, stats="", error="",
                      cancelled=False)
        self._turns[turn] = m["id"]
        return m

    def _close_open(self):
        for m in self.session["messages"]:
            if m.get("streaming"):
                m["streaming"] = False

    def _companion(self, who) -> tuple[str, str]:
        """(key, display name) for a companion key (Merope when unknown)."""
        key = who if who in ("merope", "atlas") else "merope"
        try:
            from ..companions import ensure
            return key, ensure(self.app).persona(key)["name"]
        except Exception:  # noqa: BLE001
            return key, key.title()

    def _on_user(self, text="", turn=None, source="voice", who=None, **_):
        s = self.session
        if s["messages"] and self.clock() - s["updated"] > IDLE_NEW_SESSION_S:
            self._close_open()
            self.session = s = self._blank()
            self._turns.clear()
            self._reset_history([])
        if turn is not None and self.active_turn is not None and self.active_turn != turn:
            prev = self._reply(self.active_turn, create=False)
            if prev is not None:
                prev["streaming"] = False
        self._msg("user", text=str(text), source=source or "voice")
        if not s["title"]:
            s["title"] = _title_for(text)
        if turn is not None:
            self.active_turn = turn
            r = self._reply(turn)
            if who:
                r["who"], r["name"] = self._companion(who)

    def _on_aside(self, text="", turn=None, who=None, name=None, **_):
        text = str(text).strip()
        if not text:
            return False
        key, nm = self._companion(who or "atlas")
        if name:                     # a sister speaking in crosstalk (merope/soul): her own name
            key, nm = str(who or key), str(name)
        name = nm
        self._msg("assistant", turn=None, of_turn=turn, aside=True, who=key, name=name, activities=[],
                  streaming=False, marks=0, stats="", error="", cancelled=False)["text"] = text

    def _on_activity(self, text="", turn=None, icon="", **_):
        m = self._reply(turn)
        if m is None:
            return False
        if any(a.get("text") == text for a in m["activities"]):
            return False
        m["activities"].append({"text": str(text), "icon": icon or ""})

    def _on_say(self, text="", turn=None, who=None, **_):
        text = str(text).strip()
        if not text:
            return False
        if turn is not None:
            m = self._reply(turn)
            if who and not m.get("who"):
                m["who"], m["name"] = self._companion(who)
        else:
            key, name = self._companion(who) if who else ("merope", "")
            last = self.session["messages"][-1] if self.session["messages"] else None
            if (last is not None and last["role"] == "assistant" and last.get("turn") is None
                    and not last.get("aside") and (last.get("who") or "merope") == key
                    and self.clock() - last["time"] < SPEAK_MERGE_S):
                m = last
            else:
                m = self._msg("assistant", turn=None, activities=[], streaming=False, marks=0, stats="",
                              error="", cancelled=False)
                if who:
                    m["who"], m["name"] = key, name
            if not self.session["title"]:
                self.session["title"] = _title_for(text)
        m["text"] = (m["text"] + " " + text).strip() if m["text"] else text
        m["time"] = self.clock()

    def _on_marks(self, count=0, turn=None, marks=None, image=None, **_):
        m = self._reply(turn, create=False)
        if m is None or not count:
            return False
        m["marks"] = int(count)
        drawn = normalize_marks(marks)
        if not drawn:
            return
        drawing = {"marks": drawn, "image": "", "w": 16, "h": 9}
        photos = photo_attachments(marks)
        if photos:
            drawing["photos"] = photos
        if image and self.folder:
            name = f"{self.session['id']}-t{turn}-{uuid.uuid4().hex[:4]}.jpg"
            size = save_thumbnail(image, self.folder / "img" / name)
            if size:
                drawing.update(image=f"img/{name}", w=size[0], h=size[1])
        m["drawing"] = drawing

    def _on_lesson(self, turn=None, lesson=None, clips=None, **_):
        """Keep the turn's beats for Replay: lessons/<name>.json (+ voice WAVs), named in drawing.lesson."""
        m = self._reply(turn, create=False)
        if m is None or not isinstance(lesson, dict) or not lesson.get("beats"):
            return False
        from .. import lessons
        name = lessons.name_for(self.session["id"], turn, uuid.uuid4().hex[:4])
        drawing = m.get("drawing") if isinstance(m.get("drawing"), dict) else None
        if drawing is None:
            drawing = m["drawing"] = {"marks": [], "image": "", "w": 16, "h": 9}
        if not self.folder:
            self._lessons[name] = lesson    # in memory (no folder): replayable this run only
        else:
            try:
                lessons.save_audio(self.folder, name, lesson, clips or {})
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                return False
        drawing["lesson"] = name

    def lesson(self, msg_id: str) -> tuple[dict | None, Path | None]:
        """(the kept lesson of a reply, the chats folder) for Replay; (None, None) when it has none."""
        with self.lock:
            m = next((x for x in self.session["messages"] if x.get("id") == msg_id), None)
            name = ((m or {}).get("drawing") or {}).get("lesson") if m else None
            if not name:
                return None, None
            if name in self._lessons:
                return self._lessons[name], None
        from .. import lessons
        return (lessons.load(self.folder, name), self.folder) if self.folder else (None, None)

    def _on_next(self, items=None, turn=None, **_):
        m = self._reply(turn, create=False)
        items = [str(x).strip() for x in (items or []) if str(x).strip()][:3]
        if m is None or not items:
            return False
        m["next"] = items

    def _on_error(self, text="", turn=None, **_):
        m = self._reply(turn, create=False) if turn is not None else None
        if m is None:
            self._msg("note", text=str(text), tone="danger")
            return
        m["error"] = str(text)
        m["streaming"] = False

    def _on_end(self, turn=None, cancelled=False, stats="", first_word=None, total=None, stt=None,
                tokens_in=None, tokens_out=None, **_):
        m = self._reply(turn, create=False)
        if self.active_turn == turn:
            self.active_turn = None
        if m is None:
            return None if turn is not None else False
        m["streaming"] = False
        m["cancelled"] = bool(cancelled)
        m["stats"] = stats or format_stats(first_word, total, stt, tokens_in, tokens_out)

    def _on_note(self, text="", tone="", **_):
        text = str(text).strip()
        if not text:
            return False
        self._msg("note", text=text, tone=tone or "")

    def _on_stats(self, text="", **_):
        for m in reversed(self.session["messages"]):
            if m["role"] == "assistant":
                m["stats"] = str(text).replace("Last turn: ", "")
                return
        return False

    def _changed(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                traceback.print_exc()


def _when(t: float, now: float) -> str:
    d = datetime.fromtimestamp(t)
    n = datetime.fromtimestamp(now)
    days = (n.date() - d.date()).days
    if days <= 0:
        return d.strftime("%I:%M %p").lstrip("0")
    if days == 1:
        return "Yesterday"
    if days < 7:
        return d.strftime("%A")
    return d.strftime("%b %d").replace(" 0", " ")


def _day_label(t: float) -> str:
    """WhatsApp's day chips: Today, Yesterday, a weekday this week, else the date."""
    d = time.localtime(t)
    now = time.time()
    days = int((time.mktime(time.strptime(time.strftime("%Y-%m-%d", time.localtime(now)), "%Y-%m-%d"))
                - time.mktime(time.strptime(time.strftime("%Y-%m-%d", d), "%Y-%m-%d"))) // 86400)
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    if days < 7:
        return time.strftime("%A", d)
    return time.strftime("%d %B %Y", d).lstrip("0")


# ================================================================================================ QML backend
class ChatBackend(QObject):
    """Backend of pages/Chat.qml and the sidebar session list (components/chat/SessionList.qml)."""
    currentSessionChanged = Signal()
    busyChanged = Signal()
    companionsChanged = Signal()
    talkingChanged = Signal()

    MSG_ROLES = ["id", "role", "text", "source", "turn", "activities", "streaming", "marks", "stats", "error",
                 "cancelled", "tone", "time", "next", "showNext", "drawing", "imageUrl", "who", "name", "color",
                 "aside", "clock", "first", "dayLabel"]

    def __init__(self, app, store: ChatStore, parent=None):
        super().__init__(parent)
        self.app = app
        self.store = store
        self._messages = DictListModel(roles=self.MSG_ROLES, parent=self)
        self._sessions = DictListModel(roles=["id", "title", "when", "section", "current"], parent=self)
        self._busy = False
        self._current = ""
        self._pending = False
        self._plock = threading.Lock()
        store.listeners.append(self._schedule)
        from ..companions import ensure
        self.comp = ensure(app)
        self.comp.listeners.append(self._companions_changed)
        self._quiet_timer = None
        self._talking = False
        on = getattr(app, "on", None)
        if on is not None:   # the composer's mic button shows a recording in progress (push-to-talk or a tap)
            try:
                on("ptt", self._on_ptt, ui=True)
            except Exception:  # noqa: BLE001
                pass
        self.refresh()

    def _on_ptt(self, down=False, **_):
        if bool(down) != self._talking:
            self._talking = bool(down)
            self.talkingChanged.emit()

    def _companions_changed(self):
        self.app.ui(self._emit_companions)

    def _emit_companions(self):
        self.companionsChanged.emit()
        self._schedule()   # names / colours on the bubbles
        # quiet mode ends on its own: refresh the chip then
        from PySide6.QtCore import QTimer
        if self._quiet_timer is None:
            self._quiet_timer = QTimer(self)
            self._quiet_timer.setSingleShot(True)
            self._quiet_timer.timeout.connect(self.companionsChanged.emit)
        left = self.comp.quiet_until - self.comp.clock()
        if 0 < left < 2 * 86400:
            self._quiet_timer.start(int(left * 1000) + 500)
        else:
            self._quiet_timer.stop()

    # ---- refresh (coalesced onto the GUI thread)
    def _schedule(self):
        with self._plock:
            if self._pending:
                return
            self._pending = True
        self.app.ui(self.refresh)

    def refresh(self):
        with self._plock:
            self._pending = False
        msgs = self.store.messages()
        last_reply = next((i for i in range(len(msgs) - 1, -1, -1)
                           if msgs[i].get("role") == "assistant" and not msgs[i].get("aside")), -1)
        suggest = self._next_steps_on()
        personas = {p["key"]: p for p in self.comp.personas()}
        soul = getattr(self.app, "soul", None)
        prev_sender, prev_day = None, None
        for i, m in enumerate(msgs):
            for k in self.MSG_ROLES:
                m.setdefault(k, None if k == "turn" else ([] if k in ("activities", "next") else ""))
            who = m.get("who") or "merope"
            if who not in personas and soul is not None and who in getattr(soul, "chars", {}):
                try:      # a sister (merope/soul): her own name and colour, not Merope's
                    sp = soul.persona(who)
                    p = {"key": who, "name": sp.get("name") or soul.chars[who]["name"], "color": sp.get("color") or "#9DB8FF"}
                except Exception:  # noqa: BLE001
                    p = personas["merope"]
            else:
                p = personas.get(who, personas["merope"])
            m["who"], m["name"], m["color"] = p["key"], p["name"], p["color"]
            # WhatsApp layout: the time in the bubble, the name/avatar/tail on the first of a run, day chips
            t = float(m.get("time") or 0)
            m["clock"] = time.strftime("%H:%M", time.localtime(t)) if t else ""
            day = time.strftime("%Y-%m-%d", time.localtime(t)) if t else prev_day
            m["dayLabel"] = _day_label(t) if t and day != prev_day else ""
            sender = "user" if m.get("role") == "user" else ("note" if m.get("role") == "note" else m["who"])
            m["first"] = bool(m["dayLabel"]) or sender != prev_sender
            prev_sender, prev_day = sender, day
            m["aside"] = bool(m.get("aside"))
            m["turn"] = -1 if m.get("turn") is None else int(m["turn"])
            m["streaming"] = bool(m.get("streaming"))
            m["cancelled"] = bool(m.get("cancelled"))
            m["marks"] = int(m.get("marks") or 0)
            m["next"] = list(m.get("next") or [])
            # follow-up pills: only under the newest reply, once it has finished
            m["showNext"] = bool(suggest and i == last_reply and m["next"] and not m["streaming"])
            d = m.get("drawing") or {}
            m["drawing"] = dict(d) if isinstance(d, dict) else {}
            if m["drawing"].get("photos") or any(k.get("type") == "photo" for k in m["drawing"].get("marks") or []
                                                 if isinstance(k, dict)):
                m["drawing"] = self._photo_urls(m["drawing"])
            m["imageUrl"] = self._image_url(m["drawing"].get("image"))
        self._messages.set_items(msgs)
        now = self.store.clock()
        cur = self.store.session["id"]
        items = []
        for s in self.store.sessions():
            recent = now - s["updated"] < RECENT_DAYS * 86400
            items.append({"id": s["id"], "title": s["title"], "when": _when(s["updated"], now),
                          "section": "Recents" if recent else "Earlier", "current": s["id"] == cur})
        self._sessions.set_items(items)
        busy = self.store.active_turn is not None
        if busy != self._busy:
            self._busy = busy
            self.busyChanged.emit()
        if cur != self._current:
            self._current = cur
            self.currentSessionChanged.emit()

    def _next_steps_on(self) -> bool:
        from ..protocol import next_steps_on
        return next_steps_on(getattr(self.app, "cfg", None))

    @staticmethod
    def _photo_urls(d: dict) -> dict:
        """file names -> file:// URLs for QML (copies: the stored record keeps plain names)."""
        from PySide6.QtCore import QUrl
        from ..photos import CACHE

        def url(f):
            p = CACHE / str(f or "")
            return QUrl.fromLocalFile(str(p)).toString() if f and p.is_file() else ""
        d = dict(d)
        d["photos"] = [dict(a, url=url(a.get("file"))) for a in d.get("photos") or [] if isinstance(a, dict)]
        d["photos"] = [a for a in d["photos"] if a["url"]]
        d["marks"] = [dict(k, url=url(k.get("file"))) if isinstance(k, dict) and k.get("type") == "photo" else k
                      for k in d.get("marks") or []]
        return d

    def _image_url(self, rel) -> str:
        if not rel or not self.store.folder:
            return ""
        from PySide6.QtCore import QUrl
        p = self.store.folder / rel
        return QUrl.fromLocalFile(str(p)).toString() if p.exists() else ""

    # ---- properties
    def _get_messages(self):
        return self._messages

    def _get_sessions(self):
        return self._sessions

    def _get_busy(self):
        return self._busy

    def _get_current(self):
        return self._current

    def _get_companions(self):
        return [{"key": p["key"], "name": p["name"], "color": p["color"], "role": p["role"]}
                for p in self.comp.personas()]

    def _get_active(self):
        return self.comp.active

    def _get_quiet_text(self):
        return self.comp.quiet_text()

    def _get_active_name(self):
        a = self.comp.active
        return f"Merope and {self.comp.name('atlas')}" if a == "both" else self.comp.name(a)

    def _get_active_color(self):
        return self.comp.persona(self.comp.lead())["color"]

    messages = Property(QObject, _get_messages, constant=True)
    sessions = Property(QObject, _get_sessions, constant=True)
    busy = Property(bool, _get_busy, notify=busyChanged)
    talking = Property(bool, lambda self: self._talking, notify=talkingChanged)
    currentSession = Property(str, _get_current, notify=currentSessionChanged)
    companions = Property("QVariantList", _get_companions, notify=companionsChanged)
    activeCompanion = Property(str, _get_active, notify=companionsChanged)
    def _get_members(self):
        names = [p["name"] for p in self.comp.personas()]
        soul = getattr(self.app, "soul", None)
        if soul is not None:
            for k in getattr(soul, "chars", {}):
                try:
                    n = soul.persona(k).get("name") or soul.chars[k]["name"]
                except Exception:  # noqa: BLE001
                    n = soul.chars[k]["name"]
                if n not in names:
                    names.append(n)
        return ", ".join(names + ["You"])

    members = Property(str, _get_members, notify=companionsChanged)
    activeName = Property(str, _get_active_name, notify=companionsChanged)
    activeColor = Property(str, _get_active_color, notify=companionsChanged)
    quietText = Property(str, _get_quiet_text, notify=companionsChanged)

    @Slot(str)
    def setCompanion(self, key: str):  # noqa: N802
        """The switcher in Chat: Merope, Atlas or both."""
        self.comp.set_active(str(key or ""), "chat")

    @Slot(int)
    def quietFor(self, minutes: int):  # noqa: N802
        self.comp.be_quiet(int(minutes))

    @Slot()
    def talkAgain(self):  # noqa: N802
        self.comp.talk_again()

    # ---- slots
    @Slot(str)
    def send(self, text: str):
        """A typed question (Enter in the composer, Try saying chips)."""
        text = (text or "").strip()
        if not text:
            return
        try:
            self.app.ask(text, typed=True)
        except TypeError:  # an app without typed turns (the preview stub)
            self.app.ask(text)

    @Slot(str, result=bool)
    def replay(self, msg_id: str) -> bool:
        """The Replay button on a reply's drawing: its beats again over the screen, in the same voice."""
        if self.store.active_turn is not None:
            self._toast("Wait till she's finished, then replay it")
            return False
        lesson, folder = self.store.lesson(msg_id)
        if not lesson:
            self._toast("This drawing can't be replayed")
            return False
        fn = getattr(self.app, "replay_lesson", None)
        if fn is None:
            from .. import lessons
            fn = lambda les, fo: lessons.replay(self.app, les, fo)   # noqa: E731
        threading.Thread(target=lambda: self._run_replay(fn, lesson, folder), daemon=True, name="replay").start()
        return True

    @staticmethod
    def _run_replay(fn, lesson, folder):
        try:
            fn(lesson, folder)
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _toast(self, text):
        try:
            self.app.bridge.toast(text, "info")
        except Exception:  # noqa: BLE001
            pass

    @Slot()
    def stop(self):
        threading.Thread(target=self.app.cancel, daemon=True).start()

    @Slot()
    def talk(self):
        """The composer's mic button (text box empty): tap to talk, the same as tapping the talk key."""
        fn = getattr(self.app, "toggle_talk", None)
        if fn is not None:
            threading.Thread(target=fn, daemon=True, name="tap-talk").start()

    @Slot()
    def newChat(self):
        self.store.new_session()

    @Slot(str)
    def openSession(self, sid: str):
        if not self.store.open_session(sid):
            self.app.bridge.toast("That conversation couldn't be opened", "danger")

    @Slot(str)
    def deleteSession(self, sid: str):
        self.store.delete_session(sid)

    jumpRequested = Signal(str)          # message id the Chat page scrolls to and flashes

    @Slot(str, result="QVariantList")
    def search(self, query: str):
        """Chat search (the sidebar's search box): matching messages across every conversation."""
        now = self.store.clock()
        try:
            return [dict(h, when=_when(h["updated"], now)) for h in self.store.search(query)]
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return []

    @Slot(str, str)
    def openMessage(self, sid: str, msg_id: str):  # noqa: N802
        """A search result: continue that conversation and scroll to the message."""
        if not self.store.open_session(sid):
            self.app.bridge.toast("That conversation couldn't be opened", "danger")
            return
        self.refresh()
        if msg_id:
            self.jumpRequested.emit(msg_id)

    @Slot(str, result=int)
    def messageIndex(self, msg_id: str) -> int:  # noqa: N802
        for i, m in enumerate(self.store.messages()):
            if m.get("id") == msg_id:
                return i
        return -1

    @Slot(str, result=str)
    def transcript(self, sid: str = "") -> str:
        """Plain-text copy of the current conversation."""
        lines = []
        for m in self.store.messages():
            if m["role"] == "user":
                lines.append(f"You: {m['text']}")
            elif m["role"] == "assistant" and m.get("text"):
                who = m.get("name") or "Merope"
                lines.append(f"{who} (aside): {m['text']}" if m.get("aside") else f"{who}: {m['text']}")
        return "\n\n".join(lines)


def install(app, folder: Path | None = None) -> ChatStore:
    """Create app.chats (the store, subscribed to "chat" events now) and register the chat page backend."""
    store = ChatStore(app, folder)
    app.chats = store
    app.on("chat", store.handle)
    try:  # Settings > Companions exists for every app (the preview stub too); the plugin adds tools and threads
        from ..companions import register_ui
        register_ui(app)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    return store


def backend_factory(app):
    return ChatBackend(app, app.chats)
