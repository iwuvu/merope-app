"""Talk to Merope from Telegram (plugin): ask about the screen, give tasks, approve her steps, from anywhere.

How it connects: Merope's own Telegram bot (made in @BotFather), long-polled from this computer (getUpdates).
No server, no open port: it only makes outgoing HTTPS calls, so it works behind any home Wi-Fi.

  Pairing     Settings > Telegram > "Open the chat" opens t.me/<bot>?start=<code>; tapping Start sends
              /start <code>, and that Telegram account becomes the owner. Nobody else is ever answered.
  Messages    text or a voice note -> a quiet turn (not spoken on the PC); her lines come back as one message.
              /screen (a screenshot) · /jobs · /stop · /update · /help. Anything else is just talk ("clean my
              Downloads folder" makes her start a task like it would by voice).
  Approvals   while you use her from Telegram, her permission cards also arrive as Allow/Always/Deny buttons;
              the first answer (phone or PC) wins.
  Live asks   a sister's question while she works (merope/live_approval.py), when telegram.approvals is on and
              you are away from the PC (no input for AWAY_S) or used Telegram lately: "Celaeno wants to run: <exact>.
              Reply 1 to allow, 2 to deny. Expires in 10 minutes." Only "1"/"2" from the owner's own chat count
              (reply to the message when several wait); the first answer, PC or phone, wins.
  Jobs        a job that finishes, fails or needs you is reported to the chat.
  Two PCs     each Merope has her own bot (Telegram lets one program read a bot). Put both bots in one group:
              "win: ..." / "mac: ..." (her name tag), @mentioning her or replying to her talks to one;
              "both: ..." / "all: ..." to every Merope; a message without a name goes to the last one you named.
  Bots        several saved bots (config telegram.bots, tokens in secrets "telegram:<id>"), one active: connect a
              new one, switch, disconnect (stops reading it), forget (deletes its token). Her memory is Merope's,
              not the bot's: a new bot is the same Merope, and the last Telegram exchanges come along
              (data/telegram/history.jsonl).

Config "telegram": {"enabled", "active": bot id, "bots": [{id, username, name}], "owner": user id, "tag": "win",
                    "notify": true, "offsets": {bot id: n}, "status": text shown in Settings}
"""
import json
import os
import random
import re
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .config import ROOT

API = "https://api.telegram.org"
HIST = ROOT / "data" / "telegram" / "history.jsonl"
HIST_KEEP = 400            # lines kept on disk
HIST_CONTEXT = 8           # recent exchanges given to her after a bot switch / restart
RECENT_S = 30 * 60         # approvals go to the phone while the owner used Telegram in the last 30 min
AWAY_S = 2 * 60            # no mouse/keyboard for this long: the owner is away (live asks go to the phone)
LIVE_MAX = 3000            # a live ask longer than this can't be shown whole on the phone: PC only
MSG_MAX = 3900             # Telegram's limit is 4096 characters
COMMANDS = [
    ("screen", "See my screen"),
    ("jobs", "What I'm working on"),
    ("stop", "Stop what I'm doing"),
    ("update", "Check for a new version of me"),
    ("help", "What I can do from here"),
]
HELP = ("Talk to me like you would at the computer:\n"
        "• \"what's on my screen?\"\n• \"clean up my Downloads folder\"\n• \"remind me at 6 to call Mum\"\n\n"
        "/screen a screenshot · /jobs my tasks · /stop stop · /update new version\n"
        "Voice notes work too. When I need your OK, you get buttons here.")
ALL_WORDS = ("both", "all", "everyone", "كلكم", "الكل")


def log(msg):
    print(f"[telegram] {msg}", flush=True)


def default_tag() -> str:
    return "mac" if sys.platform == "darwin" else "win"


def pc_label(tag: str) -> str:
    return {"mac": "Mac", "win": "Windows"}.get(tag, tag or "PC")


def pc_icon(tag: str) -> str:
    return {"mac": "🍎", "win": "🪟"}.get(tag, "💻")


# ================================================================================================ Bot API
class Bot:
    """A thin Bot API client (urllib, JSON in, JSON out). http(url, data: bytes|None, headers) -> bytes is
    replaceable for tests."""

    def __init__(self, token: str, http=None):
        self.token = token
        self.http = http or _http

    def call(self, method: str, timeout=30, **params):
        body = json.dumps({k: v for k, v in params.items() if v is not None}).encode()
        raw = self.http(f"{API}/bot{self.token}/{method}", body, {"Content-Type": "application/json"}, timeout)
        r = json.loads(raw or b"{}")
        if not r.get("ok"):
            raise RuntimeError(f"{method}: {r.get('description', 'failed')}")
        return r.get("result")

    def upload(self, method: str, field: str, name: str, blob: bytes, **params):
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in params.items():
            if v is None:
                continue
            v = json.dumps(v) if isinstance(v, (dict, list)) else str(v)
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
        ctype = "image/jpeg" if name.endswith(".jpg") else "application/octet-stream"
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
                     f"Content-Type: {ctype}\r\n\r\n".encode() + blob + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        raw = self.http(f"{API}/bot{self.token}/{method}", b"".join(parts),
                        {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 120)
        r = json.loads(raw or b"{}")
        if not r.get("ok"):
            raise RuntimeError(f"{method}: {r.get('description', 'failed')}")
        return r.get("result")

    def download(self, file_id: str) -> bytes:
        path = self.call("getFile", file_id=file_id)["file_path"]
        return self.http(f"{API}/file/bot{self.token}/{path}", None, {}, 120)


def _http(url, data, headers, timeout):
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "merope", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:   # the Bot API answers errors as JSON with ok=false
        return e.read()


# ================================================================================================ pure helpers
def address(text: str, me: list[str], reply_to_me: bool, private: bool, last_named: str | None,
            my_tag: str) -> tuple[bool, str, str | None]:
    """Is this message for this Merope? -> (for_me, text without the name, the name the user used or None).
    me: lower-case names she answers to (her tag, @username, bot name words)."""
    t = (text or "").strip()
    m = re.match(r"^@?([\w؀-ۿ.-]+)\s*[:,،]\s*(.*)$", t, re.S)
    if m:
        who = m.group(1).lower().lstrip("@")
        if who in ALL_WORDS:
            return True, m.group(2).strip(), "all"
        if who in me:
            return True, m.group(2).strip(), my_tag
        if not private:
            return False, t, who   # another Merope's name
    for name in me:
        if name.startswith("@") and name in t.lower():
            return True, re.sub(re.escape(name), "", t, flags=re.I).strip(), my_tag
    if private or reply_to_me:
        return True, t, None
    if last_named in (None, "all"):
        return True, t, None
    return last_named == my_tag, t, None


def say_lines_to_text(lines: list[tuple[str, str]]) -> str:
    """[(who, text)] -> one message. Lines from Merope are plain; a sister's or Atlas's get their name."""
    out = []
    for who, text in lines:
        text = (text or "").strip()
        if not text:
            continue
        out.append(text if who in ("", None, "merope", "Merope") else f"{str(who).capitalize()}: {text}")
    return "\n".join(out)


def split_message(text: str, limit: int = MSG_MAX) -> list[str]:
    parts, text = [], text or ""
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        cut = cut if cut > limit // 2 else limit
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return parts + [text] if text else parts or [""]


def new_code() -> str:
    return f"{random.SystemRandom().randint(0, 999999):06d}"


def consent_buttons(rid: str, can_always: bool) -> dict:
    row = [{"text": "✅ Allow", "callback_data": f"c:{rid}:allow"}]
    if can_always:
        row.append({"text": "Always", "callback_data": f"c:{rid}:always"})
    row.append({"text": "✋ Deny", "callback_data": f"c:{rid}:deny"})
    return {"inline_keyboard": [row]}


def parse_callback(data: str):
    """'c:<rid>:allow' -> ("consent", rid, "allow"); anything else -> None."""
    p = (data or "").split(":")
    if len(p) == 3 and p[0] == "c" and p[2] in ("allow", "always", "deny"):
        return "consent", p[1], p[2]
    return None


# ================================================================================================ the link
class Link:
    def __init__(self, app, http=None):
        self.app = app
        self.http = http
        self.bot: Bot | None = None
        self.me: dict = {}
        self.code = new_code()
        self._thread = None
        self._stop = threading.Event()
        self._gen = 0
        self.last_seen = 0.0            # when the owner last wrote
        self.last_named: dict = {}      # chat id -> tag the user last named in a group ("win", "mac", "all")
        self._turns: dict = {}          # merope turn id -> {"chat", "reply", "lines", "drew"}
        self._expect: list = []         # telegram turns asked but not started yet
        self._lock = threading.RLock()
        self._consents: dict = {}       # rid -> (chat id, message id)
        self._live: dict = {}           # message id -> live_approval.Pending sent to the owner's chat
        self.idle = _idle_seconds       # seconds since the last input on this computer (tests replace it)
        self._job_states: dict = {}
        self.chat_ids: set = set()      # chats the owner used (direct + groups): where notices go

    # ---------------------------------------------------------------------------------- config
    @property
    def cfg(self) -> dict:
        c = self.app.cfg.setdefault("telegram", {})
        c.setdefault("enabled", False)
        c.setdefault("bots", [])
        c.setdefault("notify", True)
        c.setdefault("tag", default_tag())
        c.setdefault("offsets", {})
        return c

    def save(self, status: str | None = None):
        if status is not None:
            self.cfg["status"] = status
        try:
            self.app.save_config()
        except Exception:  # noqa: BLE001
            pass
        cb = getattr(self.app, "config_bridge", None)
        if cb is not None:
            try:
                self.app.ui(cb.notify, "telegram.status")
            except Exception:  # noqa: BLE001
                pass

    def status_text(self) -> str:
        c = self.cfg
        if not self.bot or not c.get("enabled"):
            saved = len(c.get("bots", []))
            return ("Not connected. Make a bot in 2 minutes: press \"Create a bot\"." if not saved else
                    f"Disconnected ({saved} saved bot{'s' if saved > 1 else ''}). Press \"Reconnect\".")
        name = "@" + self.me.get("username", "?")
        if not c.get("owner"):
            return f"Connected to {name}. Last step: press \"Open the chat\" and tap Start in Telegram."
        return f"Connected to {name} as {pc_label(c['tag'])}. Message her any time."

    def _secret(self, bot_id) -> str:
        from . import secrets
        return secrets.get_key(f"telegram:{bot_id}") or ""

    # ---------------------------------------------------------------------------------- bots
    def connect_token(self, token: str) -> str:
        """Check a token (getMe), save it as a bot profile, make it active, start reading it."""
        token = (token or "").strip()
        if not re.match(r"^\d+:[\w-]{30,}$", token):
            raise ValueError("That doesn't look like a bot token (it looks like 123456:ABC-...). Copy the whole "
                             "line BotFather sent after \"Use this token\".")
        me = Bot(token, self.http).call("getMe")
        from . import secrets
        secrets.set_key(f"telegram:{me['id']}", token)
        bots = [b for b in self.cfg["bots"] if b.get("id") != me["id"]]
        bots.append({"id": me["id"], "username": me.get("username", ""), "name": me.get("first_name", "")})
        self.cfg["bots"] = bots
        return self.activate(me["id"], customize=True)

    def activate(self, bot_id, customize=False) -> str:
        tok = self._secret(bot_id)
        if not tok:
            raise ValueError("I don't have that bot's token any more: connect it again with its token.")
        self.stop()
        self.bot = Bot(tok, self.http)
        self.me = self.bot.call("getMe")
        self.cfg.update(enabled=True, active=bot_id)
        if customize:
            try:
                self.customize()
            except Exception as e:  # noqa: BLE001
                log(f"customize: {e}")
        self.start()
        self.save(self.status_text())
        return f"Connected to @{self.me.get('username')}"

    def customize(self, name: str | None = None):
        """Name, descriptions and the command menu (what the Bot API allows; the photo is a BotFather step)."""
        if not self.bot:
            return
        tag = self.cfg["tag"]
        self.bot.call("setMyName", name=(name or f"Merope · {pc_label(tag)}")[:64])
        self.bot.call("setMyDescription", description=(
            f"I'm Merope, the voice companion on your {pc_label(tag)}. From here you can ask what's on your "
            "screen, give me tasks, and approve my steps. Only my owner gets answers."))
        self.bot.call("setMyShortDescription",
                      short_description=f"Merope on your {pc_label(tag)}: ask, see the screen, run tasks.")
        self.bot.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in COMMANDS])

    def switch(self, which: str = "") -> str:
        """which: a bot's @username or name, or "" for the next saved bot."""
        bots = self.cfg["bots"]
        if not bots:
            return "No saved bots yet."
        w = str(which or "").lower().lstrip("@")
        if w:
            pick = next((b for b in bots if w in (b.get("username", "").lower(), b.get("name", "").lower())), None)
            if not pick:
                return f"No saved bot called {which}."
        else:
            ids = [b["id"] for b in bots]
            cur = self.cfg.get("active")
            pick = bots[(ids.index(cur) + 1) % len(bots)] if cur in ids else bots[0]
        msg = self.activate(pick["id"])
        self.notify("Hi, it's the same Merope, just on a new bot. I still remember everything.", only_owner=True)
        return msg

    def disconnect(self) -> str:
        self.stop()
        if self.bot:
            for m in ("deleteWebhook",):
                try:
                    self.bot.call(m)
                except Exception:  # noqa: BLE001
                    pass
        self.bot = None
        self.cfg["enabled"] = False
        self.save(self.status_text())
        return "Disconnected. Your phone can't reach me until you reconnect."

    def forget(self, bot_id=None) -> str:
        bot_id = bot_id or self.cfg.get("active")
        if bot_id == self.cfg.get("active"):
            self.disconnect()
            self.cfg["active"] = None
        from . import secrets
        secrets.set_key(f"telegram:{bot_id}", "")
        self.cfg["bots"] = [b for b in self.cfg["bots"] if b.get("id") != bot_id]
        self.cfg["offsets"].pop(str(bot_id), None)
        self.save(self.status_text())
        return "Forgot that bot (it still exists in Telegram; delete it in @BotFather with /deletebot if you like)."

    def unpair(self):
        self.cfg["owner"] = None
        self.code = new_code()
        self.save(self.status_text())

    def links(self) -> dict:
        u = self.me.get("username", "")
        return {"chat": f"https://t.me/{u}?start={self.code}" if u else "",
                "group": f"https://t.me/{u}?startgroup={self.code}" if u else "",
                "botfather": "https://t.me/BotFather"}

    # ---------------------------------------------------------------------------------- polling
    def start(self):
        if not self.bot or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._gen += 1
        self._thread = threading.Thread(target=self._loop, args=(self._gen,), daemon=True, name="telegram")
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._gen += 1

    def _loop(self, gen):
        bot, back = self.bot, 2
        key = str(self.cfg.get("active"))
        log(f"reading @{self.me.get('username')}")
        while not self._stop.is_set() and gen == self._gen:
            try:
                ups = bot.call("getUpdates", timeout=55, offset=self.cfg["offsets"].get(key),
                               allowed_updates=["message", "callback_query"])
                back = 2
            except Exception as e:  # noqa: BLE001 - offline, or another program reads this bot
                if "Conflict" in str(e):
                    self.save("Another program is reading this bot. Each computer needs its own bot.")
                self._stop.wait(back)
                back = min(back * 2, 60)
                continue
            for u in ups or []:
                self.cfg["offsets"][key] = u["update_id"] + 1
                if gen != self._gen:
                    return
                try:
                    self.handle(u)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            if ups:
                try:
                    self.app.save_config()
                except Exception:  # noqa: BLE001
                    pass

    # ---------------------------------------------------------------------------------- updates
    def is_owner(self, user_id) -> bool:
        return bool(user_id) and user_id == self.cfg.get("owner")

    def handle(self, u: dict):
        if "callback_query" in u:
            return self._callback(u["callback_query"])
        m = u.get("message") or {}
        chat, frm = m.get("chat", {}), m.get("from", {})
        text = m.get("text") or m.get("caption") or ""
        private = chat.get("type") == "private"
        # pairing: /start <code> (the deep link sends it), in a chat or when added to a group
        pm = re.match(r"^/start(?:@\w+)?\s+(\d{6})\s*$", text)
        if pm and not self.cfg.get("owner") and pm.group(1) == self.code:
            self.cfg["owner"] = frm.get("id")
            self.chat_ids.add(chat.get("id"))
            self.save(self.status_text())
            self.send(chat["id"], f"Paired ✨ I'm Merope on your {pc_label(self.cfg['tag'])}.\n\n{HELP}")
            self.app.log("sys", "Telegram is paired: you can talk to Merope from your phone.")
            return
        if not self.is_owner(frm.get("id")):
            if private and text.startswith("/start"):
                self.send(chat["id"], "I'm a private assistant. Open Merope's Settings > Telegram on your "
                                      "computer and press \"Open the chat\" to pair.")
            return
        self.last_seen = time.time()
        self.chat_ids.add(chat.get("id"))
        if text.strip() in ("1", "2") and self._live and private and chat.get("id") == self.cfg.get("owner"):
            return self.live_reply(chat["id"], text.strip(), (m.get("reply_to_message") or {}).get("message_id"))
        reply_to_me = (m.get("reply_to_message") or {}).get("from", {}).get("id") == self.me.get("id")
        tag = self.cfg["tag"]
        names = [tag.lower(), pc_label(tag).lower(), "@" + self.me.get("username", "").lower()]
        if m.get("voice") or m.get("audio"):
            text = self._transcribe(m.get("voice") or m.get("audio"), chat["id"])
            if not text:
                return
        mine, body, named = address(text, names, reply_to_me, private, self.last_named.get(chat.get("id")), tag)
        if named and not private:
            self.last_named[chat.get("id")] = named
        if not mine or not body:
            return
        self.command(chat["id"], m.get("message_id"), body, group=not private)

    def command(self, chat_id, msg_id, text: str, group=False):
        cmd = text.split()[0].split("@")[0].lower() if text.startswith("/") else ""
        if cmd in ("/start", "/help"):
            return self.send(chat_id, HELP)
        if cmd == "/screen":
            return self.send_screen(chat_id)
        if cmd == "/jobs":
            return self.send(chat_id, self._tool("job_status", {}) or "No jobs.")
        if cmd == "/stop":
            try:
                self.app.cancel()
                for j in self._jobs():
                    if j.get("state") == "Working":
                        self._tool("stop_job", {"id": j["id"]})
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            return self.send(chat_id, "Stopped.")
        if cmd == "/update":
            from . import updater
            return self.send(chat_id, updater.check(self.app.cfg, apply=False))
        if cmd == "/task":
            text = "Do this on my computer: " + text[len("/task"):].strip()
        self.ask(chat_id, msg_id, text, group)

    # ---------------------------------------------------------------------------------- turns
    def ask(self, chat_id, msg_id, text, group=False):
        self.typing(chat_id)
        with self._lock:
            self._expect.append({"chat": chat_id, "reply": msg_id, "lines": [], "drew": False, "group": group,
                                 "text": text})
        self.remember("you", text)
        ask = getattr(self.app, "ask", None)
        try:
            ask(text, typed=True, quiet=True, source="telegram")
        except TypeError:   # an older main.py without quiet/source
            ask(text, typed=True)

    def on_chat(self, kind="", turn=None, text="", source="", who=None, **kw):
        with self._lock:
            if kind == "user" and source == "telegram" and self._expect:
                self._turns[turn] = self._expect.pop(0)
                return
            t = self._turns.get(turn)
            if t is None:
                return
            if kind == "say":
                t["lines"].append((who or "merope", text))
            elif kind == "marks":
                t["drew"] = True
            elif kind == "error":
                t["lines"].append(("merope", f"(something went wrong: {text})"))
            elif kind == "end":
                self._turns.pop(turn, None)
                threading.Thread(target=self._reply, args=(t,), daemon=True).start()

    def _reply(self, t):
        body = say_lines_to_text(t["lines"]) or "(no answer)"
        if t["drew"]:
            body += "\n\n✏️ I drew on your screen. /screen to see it."
        self.remember("merope", body)
        if t.get("group"):
            body = f"{pc_icon(self.cfg['tag'])} {body}"
        self.send(t["chat"], body, reply_to=t.get("reply"))

    def typing(self, chat_id):
        try:
            self.bot.call("sendChatAction", chat_id=chat_id, action="typing")
        except Exception:  # noqa: BLE001
            pass

    def send(self, chat_id, text, reply_to=None, markup=None):
        if not self.bot:
            return None
        res = None
        for i, part in enumerate(split_message(text)):
            try:
                res = self.bot.call("sendMessage", chat_id=chat_id, text=part, reply_markup=markup,
                                    reply_parameters={"message_id": reply_to, "allow_sending_without_reply": True}
                                    if reply_to and i == 0 else None)
            except Exception as e:  # noqa: BLE001
                log(f"send: {e}")
        return res

    def notify(self, text, markup=None, only_owner=False):
        """A notice to the owner's direct chat (or the chats they used)."""
        owner = self.cfg.get("owner")
        targets = {owner} if (only_owner or not self.chat_ids) and owner else set(self.chat_ids)
        out = []
        for c in targets:
            out.append((c, self.send(c, text, markup=markup)))
        return out

    def send_screen(self, chat_id):
        try:
            import io

            import mss
            from PIL import Image
            with mss.MSS() if hasattr(mss, "MSS") else mss.mss() as sct:
                mon = sct.monitors[1]
                raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
            img.thumbnail((1920, 1920))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=82)
            self.bot.upload("sendPhoto", "photo", "screen.jpg", buf.getvalue(), chat_id=chat_id,
                            caption=f"{pc_icon(self.cfg['tag'])} {pc_label(self.cfg['tag'])}, just now")
        except Exception as e:  # noqa: BLE001
            self.send(chat_id, f"I couldn't take a screenshot: {e}")

    def _transcribe(self, voice: dict, chat_id) -> str:
        stt = getattr(self.app, "stt", None)
        if stt is None or getattr(stt, "model", None) is None:
            self.send(chat_id, "I can't listen to voice notes on this computer yet. Type it instead?")
            return ""
        self.typing(chat_id)
        try:
            blob = self.bot.download(voice["file_id"])
            with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as f:
                f.write(blob)
                path = f.name
            try:
                segs, _ = stt.model.transcribe(path, language=getattr(stt, "language", None), vad_filter=True,
                                               beam_size=1)
                text = " ".join(s.text.strip() for s in segs).strip()
            finally:
                os.unlink(path)
        except Exception as e:  # noqa: BLE001
            self.send(chat_id, f"I couldn't hear that voice note ({e}). Type it instead?")
            return ""
        if text:
            self.send(chat_id, f"🎙 \"{text}\"")
        return text

    # ---------------------------------------------------------------------------------- approvals
    def recent(self) -> bool:
        return bool(self.bot) and bool(self.cfg.get("owner")) and time.time() - self.last_seen < RECENT_S

    def away(self) -> bool:
        try:
            return float(self.idle()) >= AWAY_S
        except Exception:  # noqa: BLE001
            return False

    def wants_live(self) -> bool:
        """Send a sister's live question to the phone: telegram.approvals on and the owner away (or on Telegram)."""
        return bool(self.bot) and bool(self.cfg.get("owner")) and bool(self.cfg.get("approvals")) and \
            (self.away() or self.recent())

    def offer(self, p):
        """live_approval.Broker: a sister asks while she works. The exact text, or nothing when it doesn't fit."""
        if not self.wants_live():
            return
        what = f"run: {p.text}" if p.tool in ("Bash", "PowerShell") else f"use {p.tool}: {p.text}"
        if len(what) > LIVE_MAX:
            self.send(self.cfg["owner"], f"{p.name} has a question ({p.tool}) too long to show here. Answer it on "
                                         "the PC (no answer in 10 minutes = no).")
            return
        res = self.send(self.cfg["owner"], f"{p.name} wants to {what}\n\nReply 1 to allow, 2 to deny. "
                                           "Expires in 10 minutes.")
        if res and res.get("message_id") is not None:
            with self._lock:
                self._live[res["message_id"]] = p

    def closed(self, p):
        """The question was answered (anywhere) or expired: say so under the phone message."""
        with self._lock:
            mids = [mid for mid, q in self._live.items() if q is p]
            for mid in mids:
                self._live.pop(mid, None)
        if not mids or p.via == "phone":
            return
        note = {"allow": "Allowed on the PC ✅", "always": "Always allowed on the PC ✅", "deny": "Denied on the PC ✋",
                "expired": "Expired: not allowed", "cancelled": "Cancelled (the job stopped)"}.get(p.verdict,
                                                                                                "Answered")
        for mid in mids:
            try:
                self.bot.call("editMessageText", chat_id=self.cfg.get("owner"), message_id=mid,
                              text=f"🔐 {p.name}: {p.tool}\n→ {note}")
            except Exception:  # noqa: BLE001
                pass

    def live_reply(self, chat_id, digit: str, reply_to=None):
        """"1" / "2" from the owner's chat: answer the live question it replies to, or the only one waiting."""
        with self._lock:
            if reply_to in self._live:
                p = self._live[reply_to]
            elif len(set(map(id, self._live.values()))) == 1:
                p = next(iter(self._live.values()))
            else:
                p = None
        if p is None:
            return self.send(chat_id, "Several are waiting: reply 1 or 2 to the message you mean.")
        verdict = "allow" if digit == "1" else "deny"
        try:
            from . import live_approval
            ok = live_approval.get(self.app).answer(p.id, verdict, "phone")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            ok = False
        if not ok:
            return self.send(chat_id, "That one was already answered (or expired).")
        return self.send(chat_id, "Allowed ✅" if verdict == "allow" else "Denied ✋")

    def on_consent(self, item: dict):
        """A permission card appeared on the PC: also ask on the phone (while the owner is using Telegram)."""
        if item.get("live") or not self.recent():   # live asks go through offer() with the exact text
            return
        text = f"🔐 {item.get('title', 'May I?')}\n{item.get('detail', '')}".strip()
        sent = self.notify(text, markup=consent_buttons(item["id"], item.get("canAlways", True)), only_owner=True)
        for chat, res in sent:
            if res:
                self._consents[item["id"]] = (chat, res.get("message_id"))

    def _callback(self, q: dict):
        if not self.is_owner((q.get("from") or {}).get("id")):
            return
        p = parse_callback(q.get("data", ""))
        note = "Done"
        if p:
            _, rid, verdict = p
            cq = getattr(self.app, "consents", None)
            if cq is not None:
                self.app.ui(cq.answer, rid, verdict)
            note = {"allow": "Allowed ✅", "always": "Always allowed ✅", "deny": "Denied ✋"}[verdict]
            msg = q.get("message") or {}
            try:
                self.bot.call("editMessageText", chat_id=msg.get("chat", {}).get("id"),
                              message_id=msg.get("message_id"), text=f"{msg.get('text', '')}\n\n→ {note}")
            except Exception:  # noqa: BLE001
                pass
        try:
            self.bot.call("answerCallbackQuery", callback_query_id=q.get("id"), text=note)
        except Exception:  # noqa: BLE001
            pass

    # ---------------------------------------------------------------------------------- jobs
    def _jobs(self) -> list:
        mgr = getattr(self.app, "jobs", None)
        try:
            return mgr.store.list() if mgr else []
        except Exception:  # noqa: BLE001
            return []

    def _tool(self, name, args):
        t = getattr(self.app, "tools", None)
        tool = t.tools.get(name) if t else None
        if not tool:
            return ""
        try:
            return str(tool.fn(args, {}))
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"

    def on_jobs_changed(self):
        if not (self.bot and self.cfg.get("owner") and self.cfg.get("notify", True)):
            return
        for j in self._jobs():
            st, old = j.get("state"), self._job_states.get(j.get("id"))
            self._job_states[j.get("id")] = st
            if old is None or old == st:
                continue
            title = j.get("title") or "A task"
            if j.get("alarm") and st in ("Failed", "Error"):
                continue           # its loud notice (merope/loud.py) already went to the phone, with the fix
            if st == "Done":
                self.notify(f"✅ Done: {title}\n{(j.get('detail') or '')[:600]}".strip())
            elif st == "Check":
                self.notify(f"🔎 {title} needs a look: {(j.get('check_reason') or j.get('detail') or '')[:500]}")
            elif st == "NeedsYou":
                self.notify(f"🙋 {title} needs you:\n{(j.get('detail') or '')[:600]}\nReply here with your answer.")
            elif st in ("Failed", "Error"):
                self.notify(f"⚠️ {title} didn't work: {(j.get('detail') or '')[:400]}")

    # ---------------------------------------------------------------------------------- memory
    def remember(self, who, text):
        try:
            HIST.parent.mkdir(parents=True, exist_ok=True)
            with open(HIST, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), "who": who, "text": str(text)[:2000]}, ensure_ascii=False)
                        + "\n")
            lines = HIST.read_text(encoding="utf-8").splitlines()
            if len(lines) > HIST_KEEP * 1.5:
                HIST.write_text("\n".join(lines[-HIST_KEEP:]) + "\n", encoding="utf-8")
        except OSError:
            pass

    def recent_context(self) -> str:
        """The last few Telegram exchanges, for a turn that comes from Telegram (her memory of the chat)."""
        try:
            lines = HIST.read_text(encoding="utf-8").splitlines()[-HIST_CONTEXT * 2:]
        except OSError:
            return ""
        rows = []
        for ln in lines:
            try:
                d = json.loads(ln)
                rows.append(f"{'User' if d['who'] == 'you' else 'You'}: {d['text'][:300]}")
            except (ValueError, KeyError):
                pass
        return "\n".join(rows)


def _idle_seconds() -> float:
    try:
        if sys.platform == "darwin":
            from . import winutil_mac as w
        else:
            from . import winutil as w
        return float(w.idle_seconds())
    except Exception:  # noqa: BLE001
        return 0.0


_link: Link | None = None


# ================================================================================================ plugin
def prompt_line(link: Link):
    def extra():
        if not link._turns and not link._expect:
            return ""
        ctx = link.recent_context()
        return ("This message comes from the user's phone (Telegram), not from in front of the computer: your SAY "
                "lines are sent back as text and are not spoken; marks you draw stay on the PC screen. Keep it "
                "short. Recent Telegram chat:\n" + ctx) if ctx else ""
    return extra


def tool_fn(link: Link):
    def telegram_bot(args, ctx):
        op = str(args.get("op") or "status").lower()
        try:
            if op == "status":
                bots = ", ".join("@" + b.get("username", "?") for b in link.cfg["bots"]) or "none"
                return f"{link.status_text()} Saved bots: {bots}."
            if op == "switch":
                return link.switch(args.get("bot", ""))
            if op == "disconnect":
                return link.disconnect()
            if op == "reconnect":
                return link.activate(link.cfg.get("active")) if link.cfg.get("active") else "No bot to reconnect."
            if op == "forget":
                return link.forget()
            if op == "send":
                link.notify(str(args.get("text", ""))[:3000], only_owner=True)
                return "sent"
        except Exception as e:  # noqa: BLE001
            return f"error: {e}"
        return "error: op is status, switch, disconnect, reconnect, forget or send"
    return telegram_bot


SCHEMA = [
    {"title": "Your phone", "rows": [
        {"type": "info", "key": "telegram.status", "text": "Not connected"},
        {"type": "button", "label": "Create a bot", "variant": "primary", "action": "createBot", "icon": "open",
         "title": "1. Make Merope's bot",
         "subtitle": "Opens @BotFather: send /newbot, pick any name, then copy the token it gives you"},
        {"type": "secret", "secret": "telegram_new", "placeholder": "Paste the token here",
         "title": "2. Paste the token", "subtitle": "Then press Connect"},
        {"type": "button", "label": "Connect", "variant": "primary", "action": "connect",
         "title": "3. Connect", "subtitle": "Merope checks the token and names the bot for you"},
        {"type": "button", "label": "Open the chat", "variant": "primary", "action": "openChat",
         "title": "4. Say hi from your phone", "subtitle": "Tap Start in Telegram: that pairs it with you only"},
    ]},
    {"title": "Two computers", "advanced": True, "footer": "Each computer needs its own bot. Put both bots in one group, then write "
                                         "\"win: ...\", \"mac: ...\" or \"both: ...\".", "rows": [
        {"type": "text", "key": "telegram.tag", "default": default_tag(), "width": 120,
         "title": "This computer's name", "subtitle": "What you call her in a group: win, mac, laptop..."},
        {"type": "button", "label": "Add to a group", "action": "addToGroup",
         "title": "Talk to all your Meropes in one chat", "subtitle": "Opens Telegram to pick or make a group"},
    ]},
    {"title": "Manage", "rows": [
        {"type": "toggle", "key": "telegram.notify", "default": True,
         "title": "Tell me when a task finishes or needs me",
         "subtitle": "A short message to your phone when a helper is done or stuck"},
        {"type": "toggle", "key": "telegram.crash_reports", "default": True,
         "title": "Tell me if Merope crashed",
         "subtitle": "One line: version, error code and where. Never your files, chats or screen"},
        {"type": "toggle", "key": "telegram.approvals", "default": False,
         "title": "Approve helpers from my phone when I'm away",
         "subtitle": "A helper's question comes here too: reply 1 to allow, 2 to deny (10 minutes)"},
        {"type": "button", "label": "Switch bot", "action": "switchBot",
         "title": "Use another saved bot", "subtitle": "Same Merope, same memories, new chat"},
        {"type": "button", "label": "Rename & refresh", "action": "customize",
         "title": "Refresh the bot's name, description and menu",
         "subtitle": "Use it if the bot looks out of date in Telegram"},
        {"type": "button", "label": "Disconnect", "action": "disconnect",
         "title": "Stop listening to Telegram", "subtitle": "Reconnect any time; the bot stays yours"},
        {"type": "button", "label": "Reconnect", "action": "reconnect", "title": "Listen again",
         "subtitle": "Start reading your Telegram messages again"},
        {"type": "button", "label": "Forget this bot", "variant": "danger", "action": "forget",
         "title": "Remove its token from this computer",
         "subtitle": "You can paste it again later to come back"},
    ]},
]


def _backend(link: Link):
    def factory(app):
        from PySide6.QtCore import QObject, Slot

        def run(fn, done=None):
            def go():
                try:
                    msg = fn()
                    if msg:
                        app.bridge.toast(str(msg), "info")
                except Exception as e:  # noqa: BLE001
                    app.bridge.toast(str(e)[:200], "danger")
                link.save(link.status_text())
            threading.Thread(target=go, daemon=True).start()

        class TelegramBackend(QObject):
            @Slot()
            def createBot(self):  # noqa: N802
                app.bridge.openUrl(link.links()["botfather"])

            @Slot()
            def connect(self):
                from . import secrets

                def go():
                    tok = secrets.get_key("telegram_new")
                    if not tok:
                        raise ValueError("Paste the token from @BotFather first.")
                    msg = link.connect_token(tok)
                    secrets.set_key("telegram_new", "")
                    app.bridge.openUrl(link.links()["chat"])   # straight to step 4
                    return msg + ". Now tap Start in Telegram."
                run(go)

            @Slot()
            def openChat(self):  # noqa: N802
                url = link.links()["chat"]
                app.bridge.openUrl(url) if url else app.bridge.toast("Connect a bot first.", "info")

            @Slot()
            def addToGroup(self):  # noqa: N802
                url = link.links()["group"]
                app.bridge.openUrl(url) if url else app.bridge.toast("Connect a bot first.", "info")

            @Slot()
            def switchBot(self):  # noqa: N802
                run(lambda: link.switch(""))

            @Slot()
            def customize(self):
                run(lambda: (link.customize(), "Bot refreshed.")[1])

            @Slot()
            def disconnect(self):
                run(link.disconnect)

            @Slot()
            def reconnect(self):
                run(lambda: link.activate(link.cfg.get("active")) if link.cfg.get("active") else
                    "No bot yet: create one first.")

            @Slot()
            def forget(self):
                run(link.forget)

        return TelegramBackend()
    return factory


def register_ui(app, link: Link):
    """Settings > Telegram (a schema page: the status line, the 4 connect steps, two computers, manage)."""
    link.cfg["status"] = link.status_text()
    app.add_settings_page("telegram", "Telegram", "Talk to Merope from your phone", schema=SCHEMA,
                          backend=_backend(link), icon="chat")


def setup(app):
    global _link
    from .tools import Tool
    link = _link = Link(app)
    app.telegram = link
    app.on("chat", link.on_chat)
    app.add_prompt_extra(prompt_line(link), dynamic=True)
    app.tools.register(Tool(
        "telegram_bot", "the user's Telegram link to you: status, switch to another saved bot, disconnect, "
        "reconnect, forget the bot, or send them a message on their phone",
        '{"op": "status|switch|disconnect|reconnect|forget|send", "bot"?: str, "text"?: str}', "safe",
        tool_fn(link)))
    try:
        register_ui(app, link)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    cq = getattr(app, "consents", None)
    if cq is not None and hasattr(cq, "_push"):
        orig = cq._push

        def push(item, _orig=orig):
            _orig(item)
            threading.Thread(target=link.on_consent, args=(dict(item),), daemon=True).start()
        cq._push = push
    try:     # a sister's live question can go to the phone (merope/live_approval.py)
        from . import live_approval
        live_approval.get(app).phones.append(link)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    mgr = getattr(app, "jobs", None)
    if mgr is not None:
        mgr.listeners.append(link.on_jobs_changed)
        for j in link._jobs():
            link._job_states[j.get("id")] = j.get("state")
    c = link.cfg
    c["status"] = link.status_text()
    if c.get("enabled") and c.get("active"):
        def go():
            try:
                link.activate(c["active"])
            except Exception as e:  # noqa: BLE001
                link.save(f"Couldn't reach Telegram yet ({str(e)[:120]}). I'll keep trying when you press Reconnect.")
            _crash_line(app, link)
        threading.Thread(target=go, daemon=True, name="telegram-start").start()
    else:
        threading.Thread(target=_crash_line, args=(app, None), daemon=True, name="crash-report").start()


def _crash_line(app, link):
    """A crash last time: one line to the owner's phone (merope/crash_report.py; telegram.crash_reports)."""
    try:
        from . import crash_report
        crash_report.report(app, link)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
