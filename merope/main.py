"""Merope: hold a key, talk, and a vision model answers out loud while drawing on your screen.

    python -m merope.main             window (Qt Quick, merope/ui) + push-to-talk
    python -m merope.main --selftest  one typed turn without the microphone, then exit (no window opens)

Features live in plugin modules (merope/<name>.py with setup(app)); see PLUGINS.md for the app API.
"""
import argparse
import importlib
import json
import os
import re
import sys
import threading
import time
import traceback

from .capture import make_dpi_aware

make_dpi_aware()  # must run before any window or screenshot

from . import capture  # noqa: E402
from .companions import ensure as ensure_companions  # noqa: E402
from . import snap, pending, wordsync  # noqa: E402
from .retention import Retention  # noqa: E402
from .config import ROOT, load_config  # noqa: E402
from .fxclient import FxClient  # noqa: E402
from .ui import UiHost, create_shell, make_qt_app  # noqa: E402
from .protocol import LineParser, next_steps_on, system_for, to_norm, trim_history  # noqa: E402
from .providers import make_provider  # noqa: E402
from .snap import snap_mark  # noqa: E402
from .tools import MAX_ROUNDS, ToolRegistry  # noqa: E402
from .taptalk import TAP_HOLD_S  # noqa: E402

PLUGINS = ["memory", "page_reader", "system_tools", "dictation", "drive", "browser_cdp", "jobs", "proactive",
           "companions", "highlighter", "extras", "heyclicky_watch", "skills", "soul", "wake",
            "updater", "telegram", "connectors", "notetaker", "meetings", "askuser", "capabilities", "knowhow", "progress", "teach",
            "bargein", "taptalk", "filler", "guided", "selfknow", "mood", "journal", "web_shell", "boxes"]


# marks snapped to the UI control under them (HeyClicky: only `target`/`hover`; ring/box/highlight are drawn as given)
SNAP_TYPES = frozenset({"target", "hover"})


def box_mark(m: dict, aspect: float) -> dict:
    """Box conventions (HeyClicky's): ring/box/highlight/frame take x,y = TOP-LEFT + w,h. A ring given that way
    becomes the overlay's centre + radius (r on the grid's x scale; aspect = screen width / height). "text" on a
    ring/box is its label (the model sometimes writes it). Old-style rings (x, y, r) pass through."""
    t = m.get("type")
    if t not in ("ring", "box", "highlight", "frame"):
        return m
    m = dict(m)
    if t in ("ring", "box", "frame") and "label" not in m and isinstance(m.get("text"), str):
        m["label"] = m.pop("text")
    # A ring given as a box stays a box: the overlay draws one round scribbled oval sized to it (fx.oval_pts), so a
    # word gets a small oval and a line a long one (it used to become a circle sized by the longer side).
    return m


def notch_cards(cfg) -> bool:
    """The dock of recent question/answer cards under the notch (also proactive ideas, HeyClicky update notes).
    The user asked for it gone (2026-11-29); config ui.notch_cards: true brings it back."""
    return bool(((cfg or {}).get("ui") or {}).get("notch_cards", False))



class App(UiHost):
    def __init__(self, cfg: dict, need_mic: bool = True):
        self.cfg = cfg
        self.need_mic = need_mic
        o = cfg["overlay"]
        self.qt = make_qt_app()   # QGuiApplication: the GUI thread is this (main) thread
        self.chat_dir = ROOT / "data" / "chats"  # chat sessions (merope/ui/chat.py)
        self.init_ui()            # app.ui, bus, bridges, page registry, app.panel shim (merope/ui/__init__.py)
        self.install_quit_hooks(self.qt)   # Dock/menu Quit and logout really quit (see UiHost.install_quit_hooks)
        self._fx_handlers = []
        self.fx = FxClient(o["color"], o["clear_after_s"], o.get("pen_sounds", True), on_event=self._on_fx_event)
        snap.skip_pids.add(self.fx.proc.pid)
        self.retention = Retention(self.fx)   # walkthrough clear, beat and crowding caps (merope/retention.py)
        self.tools = ToolRegistry(self)
        self._context = []      # fn(text, shot) -> str | None
        self._context_labels = {}  # id(fn) -> activity line shown in Chat when fn adds context ("Read the page")
        self._chat_end = None   # ends the open chat turn (cancel() calls it)
        self._shot_hooks = []   # fn(PIL image, monitor dict) -> image
        self._turn_hooks = []   # fn(user text, reply text, shot) after each answered turn (merope/notetaker.py)
        self._hotkeys = {}      # name -> (default key, on_press, on_release)
        self._prompt_extras = []  # fn() -> str added to the system prompt
        self._dynamic_extras = []   # prompt extras that change every turn (go in the message)
        from .tts import Speaker
        t = cfg["tts"]
        self.speaker = Speaker(t["engine"], t["kokoro_voice"], t["rate"],
                               edge_voice=t.get("edge_voice") or "en-US-AvaMultilingualNeural",
                               eleven_voice=t.get("eleven_voice") or "", eleven_model=t.get("eleven_model") or "")
        print(f"[tts] {self.speaker.desc}", flush=True)
        self.provider = None
        self.reload_provider()
        self.recorder = self.stt = None
        self.stt_error = ""
        if need_mic:
            # a model download or a slow load must never freeze the window: build it on its own thread.
            # Until it's ready push-to-talk does nothing (on_press says so); typing works at once.
            self.set_state("thinking", "loading speech model")
            threading.Thread(target=self._load_stt, args=(dict(cfg["stt"]),), daemon=True, name="stt-load").start()
        self.history: list[dict] = []
        self.turn_id = 0
        self.busy = threading.Lock()
        self.last_activity = time.time()
        self.paused = False  # tray "Pause listening": push-to-talk ignored until resumed
        self._tap = None              # tap to talk: the TapSession while a tapped recording runs (merope/taptalk.py)
        self._tap_lock = threading.Lock()
        self._swallow_release = False  # the key-up of a press that ended a tapped recording
        self._rec_t0 = 0.0
        self._rec_listeners = []      # fn(block) for every recorded block (tap end-pointing, backchannels)
        self.add_hotkey("push_to_talk", cfg.get("hotkey", "right ctrl"), self.on_press, self.on_release)
        self.add_hotkey("stop", cfg.get("clear_key", "esc"), self.cancel)
        self._load_plugins()

    def _load_stt(self, s: dict):
        """stt-load thread: Transcriber + Recorder, then idle (or a 'speech unavailable' note) on the UI thread."""
        try:
            from .audio import Recorder
            from .stt import Transcriber
            stt = Transcriber(s["model"], s["device"], s["language"])
            from . import stt_cloud
            stt = stt_cloud.wrap(stt, self)   # a cloud engine first when a key is set (config stt.engine)
            rec = Recorder(on_level=self.fx.level)
        except Exception as e:  # noqa: BLE001 - no model, no mic library: the rest of Merope still works
            traceback.print_exc()
            self.stt_error = f"{type(e).__name__}: {e}"
            print(f"[stt] unavailable: {self.stt_error}", flush=True)
            self.ui(self.set_state, "idle", "Speech unavailable")
            self.emit("stt_ready", ok=False)
            return
        self.stt, self.recorder = stt, rec
        print(f"[stt] {stt.desc}", flush=True)
        self.ui(self.set_state, "idle")
        self.emit("stt_ready", ok=True)

    # ================================================================ plugin API (see PLUGINS.md)
    def add_context(self, fn, label=None, before=False):
        """fn(text, shot) -> str | None: extra text sent with each turn (page text, memory, highlights).
        label: the activity line Chat shows when fn adds something ("Read the page").
        before=True: the text goes in front of the user's words (recalled memory, merope/memory_recall.py)."""
        self._context.append(fn)
        if before:
            self.__dict__.setdefault("_context_before", set()).add(id(fn))
        if label:
            self._context_labels[id(fn)] = label

    def add_turn_hook(self, fn):
        """fn(text, reply_text, shot) after each answered turn; keep it quick (start a thread for real work)."""
        self._turn_hooks.append(fn)

    def add_shot_hook(self, fn):
        """fn(img, monitor) -> img: edit the full-resolution screenshot before it is encoded."""
        self._shot_hooks.append(fn)

    def add_prompt_extra(self, fn, dynamic=False):
        """fn() -> str: added to the system prompt (keep it short: every turn pays for it).
        dynamic=True: it changes from turn to turn (running jobs, reminders, what was just typed), so it goes in
        the turn's message instead. The system prompt must stay byte-identical between turns: the Claude Code CLI
        keeps a warm process per system prompt (a changed prompt = a ~1 s cold start) and the provider's prompt
        cache matches on it (HeyClicky's "Cache HIT", findings/2-voice-brain-pipeline.md)."""
        if dynamic:
            self.__dict__.setdefault("_dynamic_extras", []).append(fn)
        else:
            self._prompt_extras.append(fn)

    def add_hotkey(self, name, default_key, on_press, on_release=None):
        """A hold/press key. Users can override it in config.json -> hotkeys.<name>."""
        self._hotkeys[name] = (default_key, on_press, on_release)

    def hotkey(self, name) -> str:
        k = self.cfg.get("hotkeys", {}).get(name) or self._hotkeys[name][0]
        if sys.platform == "darwin" and " ".join(str(k).lower().split()) == "right ctrl":
            # Mac keyboards have no right Control: the hotkey layer listens for mac_ptt_key (hotkeys.mac_key), so
            # every label (tour, island, Settings) names that key instead
            k = self.cfg.get("mac_ptt_key") or "right option"
        return k

    def on_fx_event(self, fn):
        """fn(event dict) for events from the overlay process (clicks, highlights, tray menu)."""
        self._fx_handlers.append(fn)

    def add_mark_hook(self, fn):
        """fn(mark dict) for each mark a turn draws (merope/guided.py arms on a walkthrough ring that waits)."""
        self.__dict__.setdefault("_mark_hooks", []).append(fn)

    def consent(self, title, detail, allow_label="Allow", can_always=True, can_later=None, later_key=None) -> str:
        """Ask the user (blocking; never call on the UI thread). Returns "allow", "always", "deny" or "notnow".

        "Not now (30 min)" is offered when can_later is True, or (None) when the card is asked from inside a tool
        listed in tools.NOT_NOW_TOOLS. It denies and blocks later_key (default: that tool) for 30 minutes: while
        blocked, a card with the same key is answered "notnow" at once. app.tools.blocked_until(key) tells callers
        until when (e.g. later_key=f"job:{id}:computer" for a job's computer-use requests)."""
        reg = getattr(self, "tools", None)
        scope = reg.later_scope() if reg is not None and hasattr(reg, "later_scope") else None
        key = later_key or scope
        if can_later is None:
            can_later = key is not None
        if can_later and key and reg is not None:
            until = reg.blocked_until(key)
            if until:
                reg.note_not_now(key, until)
                return "notnow"
        self.earcon("agent-needs-you")
        try:
            verdict = self.consents.request(title, detail, allow_label, can_always, can_later=bool(can_later))
        except TypeError:  # an older ConsentQueue
            verdict = self.consents.request(title, detail, allow_label, can_always)
        if verdict == "notnow":
            if reg is not None and hasattr(reg, "note_not_now"):
                reg.note_not_now(key)
        return verdict

    def earcon(self, name):
        self.fx.send(op="earcon", name=name)

    def speak(self, text, marks=(), who=None):
        """Say a line without asking the model (proactive greetings, job updates). who: a companion key
        ("atlas"): spoken in that companion's voice and shown under their name (merope/companions.py)."""
        if self.recorder and self.recorder._stream:   # never talk over the user
            self.log("merope", text)
            return
        p = ensure_companions(self).persona(who) if who else None

        def start():
            self._fx_say(p, text)
            self.set_state("speaking", text)
            for m in marks:
                self.fx.draw(m)
        self._say_as(p, text, start)
        self.speaker.after_all(lambda: self.set_state("idle"))
        if who:
            self.chat("say", text=text, who=p["key"])
            ensure_companions(self).note_unprompted(p["key"], text)
        else:
            self.log("merope", text)

    def _voice_cues(self, text, key):
        """Voice cues ([sighs], [softly] ...) and the speaker's mood (merope/soul) -> (clean text, speed factor)."""
        soul = getattr(self, "soul", None)
        if soul is None:
            return text, 1.0
        try:
            from .soul import emotion
            from .soul.expressive import parse_tags
            clean, mul = parse_tags(text)
            st = soul.states.get(key)
            if st is not None:
                mul = emotion.voice_speed(st, mul)
            return clean, mul
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return text, 1.0

    def _say_as(self, persona, text, on_start=None, mul=1.0, overlap_ms=0):
        """Queue a line in a companion's voice (persona None or Merope: the Speaker's default voice).
        mul: a speed factor from voice cues and mood (merope/soul). With the soul loaded every member speaks in
        her character voice (merope/soul/voicefx.py). overlap_ms < 0: start before the previous line ends."""
        mood = self.__dict__.get("mood")   # her own small mood paces her own voice only (merope/mood.py)
        if mood is not None and ((persona or {}).get("key") or "merope") == "merope":
            try:
                mul *= mood.pace()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        soul = getattr(self, "soul", None)
        if soul is not None:
            try:
                spec = soul.voice_spec((persona or {}).get("key") or "merope")
                if spec:
                    self.speaker.say(text, on_start=on_start, voice=spec,
                                     speed=float(spec.get("speed") or 1.0) * mul, overlap_ms=overlap_ms)
                    return
            except TypeError:
                pass
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        if persona and persona.get("voice"):
            try:
                sp = float(persona.get("speed") or 1.0) * mul
                self.speaker.say(text, on_start=on_start, voice=persona["voice"], speed=sp)
                return
            except TypeError:  # a speaker without per-line voices
                pass
        if mul != 1.0:
            try:
                self.speaker.say(text, on_start=on_start, speed=float(getattr(self.speaker, "speed", 1.0)) * mul)
                return
            except TypeError:
                pass
        self.speaker.say(text, on_start=on_start)

    def _fx_say(self, persona, text):
        """The overlay's caption + notch for a spoken line; another companion's carries its name and colour."""
        if persona and persona.get("key") != "merope":
            self.fx.send(op="say", text=text, who=persona["name"], color=persona["color"])
        else:
            self.fx.say(text)

    def _asking(self) -> bool:
        a = self.__dict__.get("asks")
        return bool(a is not None and a.pending())

    def _answer_ask(self, text, source) -> bool:
        """A question is open (ask_user, merope/askuser.py): these words answer it instead of starting a turn."""
        if not self._asking():
            return False
        self.chat("user", text=text, source=source)
        self.set_state("thinking")
        return self.asks.answer(text)

    def ask(self, text, typed=False, quiet=False, source=None):
        """Start a normal turn as if the user had said text. typed=True: typed in the window (spoken only when
        config chat.read_aloud is on, the default). quiet=True: never spoken (e.g. from the phone, merope/telegram.py).
        source: the chat event's source label ("typed", "voice", "telegram")."""
        if self._answer_ask(text, source or ("typed" if typed else "app")):
            return
        threading.Thread(target=self.turn, args=(text,), kwargs={"typed": typed, "quiet": quiet, "source": source},
                         daemon=True).start()

    def _skill_review_turn(self, text, used_tools, lines):
        """Hermes' learning loop for voice turns: a busy turn (many tool calls) or a correction from the user
        gets a background skill review (merope/skills.py)."""
        try:
            from . import skills
            from .addressee import correction
            corrected = bool(re.search(r"\b(?:no,? (?:not|don'?t)|that'?s (?:wrong|not what)|i (?:said|meant)|"
                                       r"stop doing|too (?:long|verbose|wordy)|don'?t ever|always (?:do|use))\b",
                                       text or "", re.I))
            names = [t.split(" ", 1)[0] for t in used_tools]
            busy = len([n for n in names if n not in ("skill", "job_status", "start_job", "do_task")])
            if busy < skills.VOICE_TOOL_CALLS and not corrected:
                return
            prev = [m["content"] for m in self.history[-6:-2] if m.get("role") == "user"]
            work = "Merope's replies: " + " ".join(lines)[-1500:] + "\nTools used:\n" + "\n".join(used_tools)
            skills.review(lambda s, t: self.complete(s, t, max_chars=8000), "voice turn", text, work,
                          user_notes=prev + ([text] if corrected else []), by="Merope")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def complete(self, system, text, images=(), max_chars=20000, cancelled=None) -> str:
        """One-shot model call (no tools, no speech) for plugins: dictation clean-up, computer-use steps.
        cancelled: optional callable; when it returns True the call stops early (e.g. Esc during a drive)."""
        if not self.provider:
            raise RuntimeError("no model configured")
        out = []
        for piece in self.provider.stream(system, [], text, list(images), cancelled or (lambda: False)):
            out.append(piece)
            if sum(map(len, out)) > max_chars:
                break
        return "".join(out)

    def log(self, who, text):
        """A line for the Chat page: who is "you", "merope" or "sys" (a "chat" event user / say / note).
        Turns use app.chat(kind, turn=..., ...) directly (merope/ui/chat.py)."""
        if not str(text or "").strip():
            return
        kind = {"you": "user", "merope": "say", "sys": "note"}.get(who, "note")
        self.chat(kind, text=text)

    def _login_expired(self, err) -> bool:
        """A Claude Code turn failed because the login expired or is missing: say so once in plain words and open
        the sign-in window (first time per run), instead of repeating the raw error every turn."""
        try:
            from .login import is_expired_error
            from .providers import settings_for
            if settings_for(self.cfg, self.cfg.get("provider", ""))["kind"] != "claude_cli" or                     not is_expired_error(str(err)):
                return False
        except Exception:  # noqa: BLE001
            return False
        if not getattr(self, "claude_expired", False):
            self.claude_expired = True
            try:
                self.open_login("claude_cli")
            except Exception:  # noqa: BLE001
                pass
        return True

    def is_idle(self):
        return not self.busy.locked() and not (self.recorder and self.recorder._stream)

    # ================================================================ plumbing (app.ui, app.on/emit: merope/ui)
    def _load_plugins(self):
        self.plugins = {}
        for name in PLUGINS:
            if name in self.cfg.get("disabled_plugins", []):
                continue
            try:
                mod = importlib.import_module(f"merope.{name}")
            except ModuleNotFoundError as e:
                if e.name == f"merope.{name}":
                    continue  # not built yet
                traceback.print_exc()
                continue
            try:
                mod.setup(self)
                self.plugins[name] = mod
                print(f"[plugin] {name}", flush=True)
            except Exception:  # noqa: BLE001
                print(f"[plugin] {name} failed:", flush=True)
                traceback.print_exc()

    def set_state(self, state: str, detail: str = ""):
        """The notch, the companion cursor and the window's status line show the same state."""
        self.fx.state(state, detail)
        self.ui(self.bridge.set_state, state, detail)
        self.emit("state", state=state, detail=detail)

    def _on_fx_event(self, ev: dict):
        if ev.get("event") in ("notch_click", "card_click", "tray_open"):
            self.open_page(ev.get("page") or "chat")
        elif ev.get("event") == "tray_item":   # a recent chat or job from the tray menu: the window, on it
            args = ev.get("args") if isinstance(ev.get("args"), dict) else {}
            self.open_page(ev.get("page") or "chat", **args)
        elif ev.get("event") == "tray_ask":    # tray "Ask Merope…": the floating ask bar (merope/ui/quickask.py)
            self.ui(lambda: getattr(self, "quick_ask", None) is not None and self.quick_ask.open())
        elif ev.get("event") == "tray_quit":
            self.ui(self.quit)
        elif ev.get("event") == "tray_pause":
            self.set_paused(bool(ev.get("paused", not self.paused)))
        elif ev.get("event") == "figure_pick":
            self._figure_pick(ev)
        elif ev.get("event") == "paper_save":
            self._paper_save(ev)
        for fn in list(self._fx_handlers):
            try:
                fn(ev)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _figure_pick(self, ev: dict):
        """The user clicked a labelled part of a 3D figure on the overlay: a short turn about that part. The figure
        stays (a turn started this way does not clear the drawing); a pick while a turn runs waits for it."""
        part = " ".join(str(ev.get("part") or "").split())[:60]
        if not part or self.paused:
            return
        fig = " ".join(str(ev.get("figure") or "").split())[:60]
        fid = " ".join(str(ev.get("id") or "").split())[:40]
        on = f" on the {fig} figure" if fig else " on the figure"
        point = f' The figure stays; to light that part, MARK {{"type":"figure","id":"{fid}","highlight":"{part}"}}.'             if fid else " The figure stays."
        self.last_activity = time.time()
        self.ask(f"(the user clicked: {part}{on}) Briefly explain the {part}: what it is and what it does here."
                 + point, typed=False)

    def _paper_save(self, ev: dict):
        """A paper card's Save as note: the paper as Markdown in data/notes/papers/ (merope/notetaker.py)."""
        from . import notetaker
        title = " ".join(str(ev.get("title") or "Paper").split())[:70]
        text = str(ev.get("markdown") or ev.get("text") or "")[:20000]
        try:
            path = notetaker.save_paper(title, text)
        except OSError as e:
            self.log("sys", f"Couldn't save the paper: {e}")
            return None
        self.log("sys", f"Saved \"{title}\" to your notes.")
        return path

    def set_paused(self, paused: bool):
        self.paused = paused
        if paused and self.recorder and self.recorder._stream:
            self.recorder.stop()
        self.fx.send(op="paused", paused=paused)
        self.ui(self.bridge.pausedChanged.emit)
        self.set_state("idle", "paused" if paused else "")
        self.log("sys", "Listening paused." if paused else "Listening resumed.")

    def save_config(self):
        with open(ROOT / "config.json", "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)

    def reload_provider(self):
        name = self.cfg.get("provider", "Local (Ollama)")
        try:
            old = self.provider
            self.provider = make_provider(self.cfg, name)
            if old:
                old.close()
            print(f"[llm] {name} · {self.provider.s.get('model')}", flush=True)
        except Exception as e:  # noqa: BLE001
            self.provider = None
            print(f"[llm] {name}: {e}", flush=True)
            self.set_state("error", str(e)[:30])

    def apply_settings(self):
        """Send every overlay setting to the fx process (Settings > Voice / Cursor / General change them live)."""
        o = self.cfg["overlay"]
        ui = self.cfg.get("ui", {})
        a = self.cfg.get("audio", {})
        import os
        self.fx.config(
            color=o["color"], clear_after_s=float(o["clear_after_s"]), pen_sounds=bool(o.get("pen_sounds", True)),
            earcons=bool(o.get("earcons", True)), volume=float(o.get("volume", 1.0)),
            captions=bool(o.get("captions", True)), cursor_updates=bool(o.get("cursor_updates", True)),
            hide_cursor=bool(o.get("hide_cursor", False)), shake_detach=bool(o.get("shake_detach", True)),
            highlight=bool(o.get("highlight", True)), hand_font=bool(o.get("hand_font", False)),
            ink_style=str(o.get("ink_style") or "clean"),
            scroll_follow=bool(o.get("scroll_follow", True)), multi_color=bool(o.get("multi_color", True)),
            cursor_when_acting=bool(o.get("cursor_when_acting", True)), star_home=bool(o.get("star_home", True)),
            reduce_motion=bool(ui.get("reduce_motion", False)),
            capturable=bool(ui.get("capturable", True)) or os.environ.get("MEROPE_UI_CAPTURABLE") == "1",
            device=(a.get("output_device") or "") if o.get("sounds_follow_output") else "")

    # modifier keys usable alone as push-to-talk -> the event names the keyboard library reports for them
    _MODIFIER_NAMES = {
        "ctrl": {"ctrl", "left ctrl", "right ctrl"}, "control": {"ctrl", "left ctrl", "right ctrl"},
        "left ctrl": {"ctrl", "left ctrl"}, "right ctrl": {"right ctrl"},
        "alt": {"alt", "left alt", "right alt", "alt gr"}, "left alt": {"alt", "left alt"},
        "right alt": {"right alt", "alt gr"},
        "shift": {"shift", "left shift", "right shift"}, "left shift": {"shift", "left shift"},
        "right shift": {"right shift"},
        "windows": {"left windows", "right windows"}, "left windows": {"left windows"},
        "right windows": {"right windows"},
    }

    def _bind_modifier_ptt(self, key, on_press, on_release, on_tap=None):
        """Hold a modifier (e.g. Ctrl) alone to talk. Ctrl is also used for shortcuts, so talking only starts
        when the key has been held for ptt_hold_delay_s with no other key pressed and no mouse button held;
        Ctrl+C and Ctrl+click are left alone. A quick tap of the key alone calls on_tap (tap to talk). The rules
        live in hotkeys.HoldPTT (shared with the Mac backend); this feeds it the keyboard library's events."""
        import ctypes

        import keyboard

        from .hotkeys import HoldPTT
        names = self._MODIFIER_NAMES[key]
        hold = float(self.cfg.get("ptt_hold_delay_s", 0.2))

        def mouse_busy():
            u = ctypes.windll.user32
            return any(u.GetAsyncKeyState(vk) & 0x8000 for vk in (0x01, 0x02, 0x04))

        vks = {"ctrl": (0xA2, 0xA3), "control": (0xA2, 0xA3), "left ctrl": (0xA2,), "right ctrl": (0xA3,),
               "alt": (0xA4, 0xA5), "left alt": (0xA4,), "right alt": (0xA5,),
               "shift": (0xA0, 0xA1), "left shift": (0xA0,), "right shift": (0xA1,),
               "windows": (0x5B, 0x5C), "left windows": (0x5B,), "right windows": (0x5C,)}[key]

        def key_held():
            u = ctypes.windll.user32
            return any(u.GetAsyncKeyState(vk) & 0x8000 for vk in vks)

        ptt = HoldPTT(on_press, on_release, hold, key_held=key_held, mouse_busy=mouse_busy, on_tap=on_tap)

        def hook(e):
            name = (e.name or "").lower()
            if name in names:
                (ptt.down if e.event_type == "down" else ptt.up)()
            elif e.event_type == "down":
                ptt.other_key()   # Ctrl+<key>: a shortcut, not push-to-talk

        keyboard.hook(hook)

    def bind_keys(self):
        if sys.platform == "darwin":
            return self._bind_keys_mac()
        self._send_ptt_label()
        import keyboard
        keyboard.unhook_all()
        for name, (_default, on_press, on_release) in self._hotkeys.items():
            key = self.hotkey(name)
            if not key:
                continue
            if name == "push_to_talk" and key.lower() in self._MODIFIER_NAMES:
                self._bind_modifier_ptt(key.lower(), on_press, on_release, on_tap=self._tap_fn())
                continue
            if "+" in key.strip("+"):   # a combo ("ctrl+alt+space", Ask Merope): fires once per press
                try:
                    keyboard.add_hotkey(key, lambda f=on_press: f(), suppress=False, trigger_on_release=False)
                except ValueError as e:
                    print(f"[hotkey] {name}={key!r}: {e}", flush=True)
                continue
            try:
                keyboard.on_press_key(key, lambda e, f=on_press: f(), suppress=False)
                if on_release:
                    keyboard.on_release_key(key, lambda e, f=on_release: f(), suppress=False)
            except ValueError as e:
                print(f"[hotkey] {name}={key!r}: {e}", flush=True)

    def _bind_keys_mac(self):
        """macOS: the same bindings on a Quartz event tap (merope/hotkeys.py). "right ctrl" means config
        mac_ptt_key (default right option). Needs Input Monitoring + Accessibility."""
        from .hotkeys import MacHotkeys
        old = getattr(self, "_mac_hotkeys", None)
        if old is not None:
            old.stop()
        hk = MacHotkeys(hold_delay=float(self.cfg.get("ptt_hold_delay_s", 0.2)))
        for name, (_default, on_press, on_release) in self._hotkeys.items():
            key = self.hotkey(name)
            if not key:
                continue
            try:
                hk.bind(name, key, on_press, on_release, ptt=(name == "push_to_talk"), cfg=self.cfg,
                        on_tap=self._tap_fn() if name == "push_to_talk" else None)
            except ValueError as e:
                print(f"[hotkey] {name}={key!r}: {e}", flush=True)
        hk.start()
        self._mac_hotkeys = hk
        self._send_ptt_label()

    def ptt_label(self) -> str:
        """The push-to-talk key as the user sees it ("Right Option" on a Mac, "Right Ctrl" on Windows)."""
        from .ui.onboarding import pretty_key
        try:
            return pretty_key(self.hotkey("push_to_talk"))
        except Exception:  # noqa: BLE001
            return ""

    def _send_ptt_label(self):
        try:
            self.fx.config(ptt_label=self.ptt_label())
        except Exception:  # noqa: BLE001
            pass

    # ================================================================ push-to-talk
    def prewarm(self):
        """Get the model ready while the user is still talking (HeyClicky: BrainSession.NoteKeyDown -> prewarm)."""
        now = time.time()
        if now - getattr(self, "_prewarmed", 0.0) < 10:
            return
        self._prewarmed = now
        p = self.provider
        if p is not None and hasattr(p, "prewarm"):
            threading.Thread(target=p.prewarm, daemon=True, name="prewarm").start()

    def _open_mic(self) -> bool:
        try:
            from .wake import open_mic
            w = getattr(self, "wake", None)
            return bool(open_mic(self.cfg) and w is not None and w.running)
        except Exception:  # noqa: BLE001
            return False

    def _tap_on(self) -> bool:
        from .taptalk import tcfg
        return bool(tcfg(self.cfg)["tap_to_talk"])

    def _tap_fn(self):
        """What a quick tap of the push-to-talk key does (None: taps are left alone, as before tap to talk)."""
        return self.toggle_talk if self._tap_on() else None

    def toggle_talk(self) -> bool:
        """Tap to talk (the key tapped, the chat's mic button): start a recording that ends on the next tap, after
        1.6 s of quiet following speech, or after 60 s (merope/taptalk.py). True when it started or sent one."""
        self.last_activity = time.time()
        if getattr(self, "_tap", None) is not None:
            self._finish_tap("tap")
            return True
        if self.paused or self._open_mic() or (self.recorder and self.recorder._stream):
            return False   # a held recording is running, or the mic is always open anyway
        self.on_press()
        if self.recorder and self.recorder._stream:
            self._enter_tap()
            return True
        return False

    def _enter_tap(self):
        from .taptalk import TapSession

        def done(reason):
            self._finish_tap(reason)
        with self._tap_lock:
            if getattr(self, "_tap", None) is not None:
                return
            self._tap = TapSession(self.cfg, done)
        print("[tap] recording; tap again to send", flush=True)
        self.set_state("listening", "Tap again to send")
        self.emit("tap_talk", on=True)

    def _finish_tap(self, reason="tap", send=True):
        with self._tap_lock:
            tap, self._tap = self._tap, None
        if tap is None:
            return
        tap.close()
        self.emit("tap_talk", on=False)
        if not (self.recorder and self.recorder._stream):
            return
        if send:
            self._send_recording()
        else:
            try:
                self.recorder.stop()
            except Exception:  # noqa: BLE001
                self.recorder._stream = None
            pending.clear()
            self.fx.send(op="ptt", down=False)
            self.emit("ptt", down=False)

    def _on_rec_chunk(self, block):
        pending.append_audio(block)
        tap = getattr(self, "_tap", None)
        if tap is not None:
            tap.feed(block)
        for fn in list(getattr(self, "_rec_listeners", ())):
            try:
                fn(block)
            except Exception:  # noqa: BLE001
                pass

    def on_press(self):
        self.last_activity = time.time()
        if self.paused:
            return
        if getattr(self, "_tap", None) is not None:   # a tapped recording is running: pressing the key again sends it
            self._swallow_release = True
            self._finish_tap("key")
            return
        self.prewarm()
        if self._open_mic():   # always-open mic: the key mutes while held (merope/wake.py)
            self._muted = True
            self.emit("ptt", down=True)
            self.set_state("idle", "Muted")
            return
        if self.stt is None or self.recorder is None:   # the speech model is still loading (or failed)
            if getattr(self, "need_mic", True):
                self.fx.send(op="say", text="Speech isn't available: type to me instead." if self.stt_error
                             else "Still loading my ears. One moment, or type to me.")
            return
        if self.recorder and self.recorder._stream:
            try:   # a recording left open by a missed key-up would block every later press
                self.recorder.stop()
            except Exception:  # noqa: BLE001
                self.recorder._stream = None
        if self.recorder and not self.recorder._stream:
            try:   # the microphone is switched off in the OS: say why and link the right settings page, once
                from . import jit_perms
                if not jit_perms.need("microphone", self):
                    self.set_state("error", "Microphone is off")
                    return
            except Exception:  # noqa: BLE001
                pass
            if self._asking():
                self.speaker.interrupt()   # a task waits on her question: the words answer it, don't cancel it
            else:
                self.cancel()
            try:
                self.recorder.start()
            except Exception as e:  # noqa: BLE001 - no microphone: say so instead of failing silently
                print(f"[mic] {e}", flush=True)
                self.set_state("error", "No microphone")
                self.fx.send(op="say", text="I can't hear you: no microphone is connected.")
                return
            pending.begin()
            self._rec_t0 = time.perf_counter()
            self.recorder.on_chunk = self._on_rec_chunk
            self.set_state("listening")
            self.fx.send(op="ptt", down=True)  # the highlighter listens for this
            self.emit("ptt", down=True)

    def on_release(self):
        if getattr(self, "_muted", False):
            self._muted = False
            self.emit("ptt", down=False)
            self.set_state("idle")
            return
        if getattr(self, "_swallow_release", False):
            self._swallow_release = False
            return
        if not (self.recorder and self.recorder._stream) or getattr(self, "_tap", None) is not None:
            return
        if time.perf_counter() - getattr(self, "_rec_t0", 0.0) < TAP_HOLD_S and self._tap_on():
            self._enter_tap()   # let go at once (a key that isn't a modifier, F8...): a tap, keep recording
            return
        self._send_recording()

    def _send_recording(self):
        """Stop the recording and run it as a voice turn (key let go, a second tap, or quiet after a tap)."""
        if not (self.recorder and self.recorder._stream):
            return
        released = time.perf_counter()
        audio = self.recorder.stop()
        pending.end_listening()
        self.fx.send(op="ptt", down=False)
        self.emit("ptt", down=False)
        self._first_sound()
        threading.Thread(target=self._from_audio, args=(audio, released), daemon=True).start()

    def _first_sound(self):
        """The user just stopped talking: a short cached "mm" / "okay" in her voice if the answer is slow
        (merope/filler.py)."""
        f = getattr(self, "filler", None)
        if f is not None:
            try:
                f.arm()
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def show_next_pills(self, items, shot=None):
        """Voice turns: the follow-up suggestions as a row of clickable pills under the notch (overlay buttons,
        they time out on their own; Esc clears them)."""
        if shot is not None and shot.width:
            self.fx.set_monitor(shot.left, shot.top, shot.width, shot.height)
        for m in next_pill_marks(items, getattr(shot, "width", 0) or 1920):
            self.fx.draw(m)

    def _draw_kept(self, m):
        """Draw a mark through the retention rules (merope/retention.py: walkthrough clear, beat and crowding caps)."""
        r = getattr(self, "retention", None)
        (r.draw if r is not None else self.fx.draw)(m)
        for fn in self.__dict__.get("_mark_hooks", ()):
            try:
                fn(m)
            except Exception:  # noqa: BLE001
                traceback.print_exc()

    def _keep_lesson(self, turn, lines, line_sync, drawn, who, shot, spoken=True):
        """Keep the turn's beats (and the voice clips it was spoken with) in the chat, for Replay (merope/lessons.py)."""
        try:
            from . import lessons
            screen = {"left": shot.left, "top": shot.top, "w": shot.width, "h": shot.height}
            lesson = lessons.build(lines, dict(line_sync), list(drawn), turn, who, screen)
            clips = {}
            if spoken:
                for i, line in enumerate(lines):
                    c = lessons.line_clip(self.speaker, line)
                    if c is not None:
                        clips[i] = c
            self.chat("lesson", turn=turn, lesson=lesson, clips=clips)
        except Exception:  # noqa: BLE001 - a drawing that can't be kept must never break the turn
            traceback.print_exc()

    def replay_lesson(self, lesson: dict, folder=None):
        """Play a kept drawing again (the chat's Replay button): its lines in the same voice, its marks on their
        words (merope/lessons.py)."""
        from . import lessons
        return lessons.replay(self, lesson, folder)

    def cancel(self):
        if getattr(self, "_tap", None) is not None:   # Esc during a tapped recording: drop it
            self._finish_tap("cancel", send=False)
        f = getattr(self, "filler", None)
        if f is not None:
            f.disarm()
        self.turn_id += 1
        pending.clear()   # superseded or stopped by the user: nothing is waiting for an answer
        self.speaker.interrupt()
        self.fx.clear()
        if getattr(self, "retention", None) is not None:
            self.retention.reset()
        self.set_state("idle")
        end = self._chat_end
        if end is not None:
            end(cancelled=True)  # a no-op when the turn already ended

    def voice_turn(self, text, started=None, stt_s=0.0):
        """A spoken turn that didn't come from holding the key (calling a name, merope/wake.py): what releasing
        push-to-talk does, with the words already transcribed (same screenshot, highlight and "voice" source)."""
        if self.paused or not str(text or "").strip():
            return
        self.last_activity = time.time()
        if self._answer_ask(text, "voice"):
            return
        self.cancel()   # like pressing push-to-talk: stop speech, clear the drawing
        self._first_sound()
        threading.Thread(target=self._from_audio, args=(None, started or time.perf_counter()),
                         kwargs={"text": text, "stt_s": stt_s}, daemon=True).start()

    SILENT_PEAK = 0.002     # a recording quieter than this everywhere is a dead mic, not a quiet voice

    def _silent_mic_hint(self, audio):
        """A held key that recorded pure silence (2+ s): the mic isn't delivering sound, typically Bluetooth earbuds
        whose mic link moved to a phone. Say so (at most every 2 minutes) instead of failing silently."""
        try:
            import numpy as np
            a = np.asarray(audio if audio is not None else [], dtype=np.float32)
            if a.size >= 16000 * 0.5 and float(np.max(np.abs(a))) == 0.0:
                # exact zeros: the stream is open on a device list from before the earbuds/mic connected
                from . import audio as A
                if A.refresh_devices():
                    return
            if a.size < 16000 * 2 or float(np.max(np.abs(a))) >= self.SILENT_PEAK:
                return
            if time.time() - getattr(self, "_silent_told", 0.0) < 120:
                return
            self._silent_told = time.time()
            name = ""
            try:
                from . import audio as A
                name = A.default_input_name()
            except Exception:  # noqa: BLE001
                pass
            bt = "Bluetooth earbuds" if name and "headset" in name.lower() else "microphone"
            print(f"[mic] silent recording (peak {float(np.max(np.abs(a))):.5f}) from {name!r}", flush=True)
            self.speak(f"I can't hear anything: your {bt} send silence. Put the earbuds in the case for a few "
                       "seconds and take them out, or type to me in the chat.")
        except Exception:  # noqa: BLE001
            traceback.print_exc()

    def _from_audio(self, audio, released, text=None, stt_s=None):
        if text is None:
            self.set_state("transcribing")
            text = self.stt.transcribe(audio)
        stt_s = time.perf_counter() - released if stt_s is None else stt_s
        print(f"\n[you] {text!r}  (stt {stt_s:.2f}s)", flush=True)
        if not text:
            self.set_state("idle")
            self._silent_mic_hint(audio)
            return
        if self._answer_ask(text, "voice"):
            return
        self.turn(text, started=released, stt_s=stt_s)

    # ================================================================ one turn (several rounds when tools run)
    def turn(self, text: str, started: float | None = None, stt_s: float = 0.0, typed: bool = False,
             quiet: bool = False, source: str | None = None):
        """One question. Chat events (merope/ui/chat.py): user, activity, say, marks, error, end. The end event
        always arrives (try/finally), also when the turn is cancelled or fails."""
        source = source or ("typed" if typed else ("voice" if stt_s else "app"))
        if not self.provider:
            self.chat("user", text=text, source=source)
            self.chat("note", text="No model is set up yet. Choose one in Settings, Models.", tone="danger")
            self.set_state("error", "no model")
            return
        self.last_activity = time.time()
        pending.set_text(text)   # kept on disk until the answer is done, so a restart or crash cannot lose it
        with self.busy:
            started = started or time.perf_counter()
            self.turn_id += 1
            my_id = self.turn_id
            cancelled = lambda: self.turn_id != my_id  # noqa: E731
            speak = not quiet and (not typed or bool(self.cfg.get("chat", {}).get("read_aloud", True)))
            ended = threading.Event()

            def end(**kw):
                if not ended.is_set():
                    ended.set()
                    if self._chat_end is end:
                        self._chat_end = None
                    self.chat("end", turn=my_id, **kw)

            self._chat_end = end  # an older turn still speaking ends with its last line (or in the store)
            scheduled = False
            try:
                comp = ensure_companions(self)
                plan = comp.begin_turn(text)   # "Atlas, ..." / "shut up for an hour" / mood cues
                self.chat("user", turn=my_id, text=text, source=source, who=plan["lead"])
                scheduled = self._turn_body(text, my_id, started, stt_s, speak, cancelled, end, typed_turn=typed,
                                            plan=plan)
            finally:
                if not scheduled:
                    pending.clear()
                    end(cancelled=cancelled())

    def _turn_body(self, text, my_id, started, stt_s, speak, cancelled, end, typed_turn=False, plan=None) -> bool:
        """The turn itself. Returns True when the end event was handed to the speaker (after the last line)."""
        from .ui.chat import tool_label
        comp = ensure_companions(self)
        plan = plan or {"lead": comp.lead(), "notes": []}
        lead = comp.persona(plan["lead"])

        def activity(line, icon=""):
            self.chat("activity", turn=my_id, text=line, icon=icon)

        self.set_state("thinking")
        t_turn0 = time.perf_counter()
        timing = {"first_audio": None, "marks": 0}
        c, v = self.cfg["capture"], self.cfg.get("vision", {})
        coords = self.provider.s.get("coords", "pixels")
        mode = v.get("mode", "full")
        if coords == "pixels" and mode == "lean":
            mode = "full"
        if mode != "full" and not capture.needs_screen(text):
            mode = "text"
        width = int(v.get("width_pixels", 1024) if coords == "pixels" else v.get("width_grid", c["max_width"]))
        with self.capture_guard():  # Merope's own windows never reach the model
            shot = capture.grab(mode, width, int(c["jpeg_quality"]), hooks=self._shot_hooks)
        if shot.images:
            activity("Looked at your screen", "eye")
        elif getattr(shot, "blocked", ""):   # macOS: no Screen Recording: she says so, never describes a wallpaper
            activity("Can't see your screen: Screen Recording is off", "eye")
        self.fx.set_monitor(shot.left, shot.top, shot.width, shot.height)
        extras, pre = [], []
        before_ids = getattr(self, "_context_before", set())
        for fn in self._context:
            try:
                e = fn(text, shot)
                if e:
                    (pre if id(fn) in before_ids else extras).append(e)
                    label = self._context_labels.get(id(fn))
                    if label:
                        activity(label)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        if getattr(shot, "blocked", ""):
            extras.append(capture.BLOCKED_NOTE)
        t_context = time.perf_counter()
        try:
            persona_block, persona_now = comp.prompt_parts(plan["notes"])
        except AttributeError:
            persona_block, persona_now = comp.prompt_block(plan["notes"]), ""
        prompt_extra = "\n\n".join(x for x in [persona_block, self.tools.prompt_section()] +
                                    [_extra(f) for f in self._prompt_extras] if x)
        next_on = next_steps_on(self.cfg)   # off by default: no NEXT_HINT, no pills
        system = system_for(coords, prompt_extra, next_steps=next_on, first_line=comp.first_line(lead["key"]))
        now_lines = [x for x in [persona_now] + [_extra(f) for f in getattr(self, "_dynamic_extras", [])] if x]
        if now_lines:   # what changes every turn rides with the message, so the system prompt stays the same
            extras = extras + ["[Right now, for you only]\n" + "\n".join(now_lines)]
        user_text = "\n\n".join(pre + [text]) + ("\n\n" + "\n\n".join(extras) if extras else "")
        timing["capture_s"] = t_context - t_turn0
        timing["context_s"] = time.perf_counter() - t_context
        print(f"[vision] {mode}: {len(shot.images)} image(s); context {sum(map(len, pre + extras))} chars", flush=True)
        if cancelled():
            return False

        lock = threading.Lock()
        lines: list[str] = []
        pending: dict[int, list] = {}
        spoken: set[int] = set()
        line_sync: dict[int, tuple] = {}   # line -> (perf time it started, its word timings, its seconds)
        drawn: list[dict] = []       # every mark of the turn (0-1000 grid), kept with the reply in Chat
        seen = {}                    # the screen's words this turn (OCR, read once when a mark first names text)
        nexts: list[str] = []        # NEXT suggestions (all rounds, max 3)
        asides: list[tuple[str, str]] = []   # (companion key, line): the other companion's ASIDE lines
        lead_label = "" if lead["key"] == "merope" else lead["name"]

        def started_line(i):
            with lock:
                spoken.add(i)
                marks = pending.pop(i, [])
            if timing["first_audio"] is None:
                timing["first_audio"] = time.perf_counter() - started
            if speak:
                self.set_state("speaking", lead_label)
            self._fx_say(lead, lines[i])
            # each mark is drawn when the word it names ("at") is spoken, its pen time fitted to the words it goes
            # with (merope/wordsync.py); without "at" a line's marks start with it, paced to the whole line
            beat = float(getattr(self.speaker, "line_seconds", 0) or 0) if speak else 0.0
            words = list(getattr(self.speaker, "line_words", None) or []) if speak else []
            with lock:
                line_sync[i] = (time.perf_counter(), words, beat)
            planned = wordsync.plan(marks, words, beat)
            if planned and beat > 0:
                print(f"[sync] line {i}: {len(words)} word timings, {beat:.1f}s; " + ", ".join(
                    f"{m.get('type')}@{d + wordsync.LEAD_S:.2f}s" + (f"/{m['pace_s']}s" if "pace_s" in m else "")
                    for d, m in planned), flush=True)
            release(planned)

        def release(planned):
            """Draw each (delay, mark) now or when its word comes; a cancelled turn draws nothing more."""
            for delay, m in planned:
                if delay <= 0.02:
                    self._draw_kept(m)
                    continue
                tm = threading.Timer(delay, lambda m=m: None if cancelled() else self._draw_kept(m))
                tm.daemon = True
                tm.start()

        def started_aside(p, val):
            if timing["first_audio"] is None:
                timing["first_audio"] = time.perf_counter() - started
            if speak:
                self.set_state("speaking", p["name"])
            self._fx_say(p, val)

        def on_aside(who, val):
            key = comp.accept_aside(who)
            if key is None:
                print(f"[companions] aside dropped ({who}): {val}", flush=True)
                return
            p = comp.persona(key)
            val, amul = self._voice_cues(val, key)
            asides.append((key, val))
            self.chat("aside", turn=my_id, who=key, text=val)
            if speak:
                self._say_as(p, val, lambda: started_aside(p, val), amul)
            else:
                started_aside(p, val)

        line_cards: dict[int, set] = {}   # line index -> ids of the cards its marks were drawn on/as
        card_line: dict[str, int] = {}     # card id -> the line it opens with

        def topic_line(val, i):
            """The line a mark goes with. Normally the last SAY; but a NEW topic's card that arrives while that line
            is still about another card waits for the next SAY (the one that says "Now aminoglycosides"), and the
            pieces drawn on it wait with it - so a topic never appears before Merope starts talking about it."""
            t = val.get("type")
            cid = str(val.get("id") or "card") if t == "card" else str(val.get("in") or "")
            if t == "card":
                others = line_cards.get(i, set()) - {cid}
                j = i + 1 if others and cid not in card_line else i
                card_line.setdefault(cid, j)
            elif cid and cid in card_line:
                j = max(i, card_line[cid])
            else:
                j = i
            if cid:
                line_cards.setdefault(j, set()).add(cid)
            return j

        def on_say(val):
            key, rest = comp.split_tagged(val)   # "SAY: Atlas: ..." from a model that mixed the formats
            if key and key != lead["key"]:
                on_aside(key, rest)
                return
            val = rest if key else val
            val, mul = self._voice_cues(val, lead["key"])
            if not val:
                return
            print(f"[say] {val}", flush=True)
            if not lines:
                timing["first_say"] = time.perf_counter() - started
            lines.append(val)
            self.chat("say", turn=my_id, text=val)
            if speak:
                self._say_as(lead, val, lambda i=len(lines) - 1: started_line(i), mul)
            else:  # read aloud is off for typed turns: show the line and its marks at once
                started_line(len(lines) - 1)

        cross: list[tuple[str, str]] = []    # (name, line): crosstalk from the rest of the family (history)

        def on_say_as(val):
            soul = getattr(self, "soul", None)
            who, text, ov = val.get("who", ""), val.get("text", ""), int(val.get("overlap_ms") or 0)
            key = soul.key_for(who) if soul is not None else comp.key_for(who)
            if key is None or key == lead["key"]:
                on_say(text)
                return
            if soul is None:
                on_aside(who, text)
                return
            if soul.cfg.get("silent_family") and key != soul.turn_directed:   # 'Family chime-ins' ON: not unless asked (the soul may not define it)
                print(f"[soul] chime-in dropped ({who}): {text}", flush=True)
                return
            if len(cross) >= soul.cross_cap():          # the soul's per-turn cap on extra voices
                print(f"[soul] crosstalk dropped ({who}): {text}", flush=True)
                return
            text, mul = self._voice_cues(text, key)
            if not text:
                return
            p = soul.persona(key)
            cross.append((p["name"], text))
            print(f"[say {p['name']}] {text}", flush=True)
            self.chat("aside", turn=my_id, who=key, name=p["name"], text=text)
            soul.note_crosstalk(key, text, lead["key"])
            if speak:
                self._say_as(p, text, lambda: started_aside(p, text), mul, overlap_ms=ov)
            else:
                started_aside(p, text)

        def on_mark(val):
            if coords == "pixels" and shot.img_w:
                val = to_norm(val, shot.img_w, shot.img_h)
            if val.get("type") == "figure" and any(isinstance(q, dict) and q.get("model") for q in val.get("parts") or []):
                from . import assets3d   # real CC0 models: fetched once here, so the overlay never waits
                parts = []
                for q in val.get("parts") or []:
                    if isinstance(q, dict) and q.get("model") and not q.get("model_path"):
                        m, path = assets3d.resolve(str(q["model"]))
                        q = {**q, **({"model_path": str(path)} if path else {})}
                        print(f"[3d] model {q['model']!r} -> {m['name'] if m else 'none'}", flush=True)
                    parts.append(q)
                val = {**val, "parts": parts}
            if val.get("type") == "photo":   # a real photo (merope/photos.py): found and cached before drawing
                from . import photos
                taken = [(c["x"], c["y"], c["w"], c["h"]) for c in drawn
                         if c.get("type") in ("card", "photo") and all(k in c for k in "xywh")]
                got = photos.resolve_mark(val, shot, avoid=taken)
                print(f"[photo] {val.get('query')!r} -> {got['file'] if got else 'no free photo'}", flush=True)
                if got is None:
                    return
                val = got
            if val.get("type") == "card":   # no x/y: the calmest spot on screen (merope/calm.py)
                from .calm import place_card
                val = place_card(val, shot, avoid=[(c["x"], c["y"], c["w"], c["h"]) for c in drawn
                                                   if c.get("type") == "card" and all(k in c for k in "xywh")])
            val = box_mark(val, shot.width / max(1, shot.height) if shot.width else 16 / 9)
            if v.get("snap_to_text", True) and str(val.get("find") or "").strip():
                # it names visible words: fit it onto them (OCR, poinky's MarkSnapper; merope/marksnap.py)
                try:
                    from . import marksnap
                    if "img" not in seen:
                        with self.capture_guard():
                            seen["img"] = capture.grab_region(shot.left, shot.top, shot.width, shot.height)
                    t_ocr = time.perf_counter()
                    val, seen["lines"] = marksnap.snap_grid(val, seen["img"], seen.get("lines"))
                    print(f"[snap] find={val.get('find')!r} -> {val.get('snapped') or 'not found'} "
                          f"({(time.perf_counter() - t_ocr) * 1000:.0f} ms)", flush=True)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            if v.get("snap_to_controls", True) and val.get("snapped") != "text":
                if val.get("type") in SNAP_TYPES:   # HeyClicky snaps only click targets; boxes are drawn as given
                    val = snap_mark(val, (shot.left, shot.top, shot.width, shot.height))
                elif val.get("type") in ("ring", "box") and str(val.get("find") or "").strip():
                    # it names the thing: fit the oval onto the control of that name (refused when the name differs)
                    val = snap_mark(val, (shot.left, shot.top, shot.width, shot.height), target=str(val["find"]))
                if val.get("type") == "highlight":   # wash the words themselves, line by line (merope/texthug.py)
                    from .texthug import hug_mark
                    val = hug_mark(val, (shot.left, shot.top, shot.width, shot.height))
            print(f"[mark] {val}", flush=True)
            timing["marks"] += 1
            drawn.append(val)
            i = topic_line(val, max(len(lines) - 1, 0))
            val["beat"] = f"{my_id}.{i}"   # each SAY line is a beat (merope/retention.py caps and fades by it)
            with lock:
                now = i in spoken
                if not now:
                    pending.setdefault(i, []).append(val)
                t0, words, beat = line_sync.get(i, (0.0, [], 0.0))
            if now:   # its line is already being spoken: time it against what's left of the line
                release(wordsync.plan([val], words, beat, elapsed=time.perf_counter() - t0 if t0 else 0.0))

        convo = trim_history(self.history)
        round_text, round_images = user_text, shot.images
        total = 0.0
        used_tools = []   # names of the tools this turn ran (merope/skills.py reviews busy turns)
        for rnd in range(MAX_ROUNDS):
            parser, raw, calls = LineParser(), [], []

            def dispatch(events):
                for kind, val in events:
                    if kind == "say":
                        on_say(val)
                    elif kind == "mark":
                        on_mark(val)
                    elif kind == "tool":
                        calls.append(val)
                    elif kind == "next" and next_on and len(nexts) < 3 and val not in nexts:
                        nexts.append(val)
                    elif kind == "aside":
                        on_aside(val.get("who"), val.get("text", ""))
                    elif kind == "mood":
                        comp.mood.update("model", val, 0.7)
                    elif kind == "say_as":    # merope/soul crosstalk: "SAY Taygete [-250ms]: ..."
                        on_say_as(val)
                    elif kind == "inner":     # merope/soul: hidden appraisal (feelings + honest opinion)
                        self.emit("inner", who=lead["key"], text=val, turn=my_id)

            try:
                if rnd == 0:
                    timing["request"] = time.perf_counter() - started
                for piece in self.provider.stream(system, convo, round_text, round_images, cancelled):
                    if cancelled():
                        return False
                    if rnd == 0 and "first_token" not in timing and piece.strip():
                        timing["first_token"] = time.perf_counter() - started
                    raw.append(piece)
                    dispatch(parser.feed(piece))
                dispatch(parser.flush())
            except Exception as e:  # noqa: BLE001
                print(f"[llm] error: {e}", flush=True)
                if self._login_expired(e):
                    self.chat("error", turn=my_id, text="Your Claude sign-in has ended. Sign in to Claude again "
                                                        "to keep going.")
                else:
                    self.chat("error", turn=my_id, text=f"The model ran into a problem: {e}")
                self.set_state("error", str(e)[:28])
                end(error=str(e))
                return False
            total = time.perf_counter() - started
            if not calls or cancelled():
                break
            # run the tools, then send the results back for another round
            results = []
            for call in calls:
                line, icon = tool_label(call.get("name"))
                activity(line, icon)
                print(f"[tool] {call}", flush=True)
                res = self.tools.run(call, {"app": self, "shot": shot, "text": text, "cancelled": cancelled})
                results.append(f"{call.get('name')} -> {res}")
                used_tools.append(f"{call.get('name')} {json.dumps(call.get('args') or {})[:200]} -> {str(res)[:300]}")
                if cancelled():
                    return False
            convo = convo + [{"role": "user", "content": round_text},
                             {"role": "assistant", "content": "".join(raw)}]
            round_text = ("Tool results:\n" + "\n\n".join(results) +
                          "\nContinue: tell the user the outcome with SAY lines (more tools only if needed).")
            round_images = []
            self.set_state("thinking")

        if cancelled():
            return False
        if not lines and not asides:
            sorry = "Sorry, I didn't get an answer from the model."
            self.chat("error", turn=my_id, text=sorry)
            if speak:
                self.speaker.say(sorry)
        reply_text = comp.history_text(lead["key"], lines, asides)
        if cross:
            reply_text = (reply_text + " " + " ".join(f"{n}: {t}" for n, t in cross)).strip()
        self.history += [{"role": "user", "content": text}, {"role": "assistant", "content": reply_text}]
        for fn in getattr(self, "_turn_hooks", ()):
            try:
                fn(text, reply_text, shot)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        self._skill_review_turn(text, used_tools, lines)
        with lock:
            left = [m for ms in pending.values() for m in ms]
            pending.clear()
        for m in left:
            self._draw_kept({k: v for k, v in m.items() if k != "at"})
        if timing["marks"]:
            self.chat("marks", turn=my_id, count=timing["marks"], marks=drawn,
                      image=shot.images[0][0] if shot.images else None)
        if nexts and lines:
            self.chat("next", turn=my_id, items=list(nexts))

        def done():
            if timing["marks"] and lines and not cancelled():
                self._keep_lesson(my_id, lines, line_sync, drawn, lead["key"], shot, speak)
            u = getattr(self.provider, "usage", {}) or {}
            fa = timing["first_audio"] if speak else None
            stats = (f"Last turn: first word {fa:.1f}s" if fa else "Last turn:") + \
                    f" · model done {total:.1f}s" + (f" · speech-to-text {stt_s:.1f}s" if stt_s else "") + \
                    (f" · tokens {u.get('in')} in / {u.get('out')} out" if u.get("in") else "")
            print(f"[turn] {stats}", flush=True)
            print(timing_line(timing, stt_s, getattr(self.provider, "last_warm", None)), flush=True)
            end(cancelled=cancelled(), first_word=fa, total=total, stt=stt_s or None,
                tokens_in=u.get("in"), tokens_out=u.get("out"))
            if lines and notch_cards(self.cfg):   # the question/answer dock under the notch: off by default
                self.fx.card(text, " ".join(lines))
            if nexts and lines and not typed_turn and not cancelled():
                self.show_next_pills(nexts, shot)
            if not cancelled():
                pending.clear()
                self.set_state("idle")

        self.speaker.after_all(done)
        return True


NEXT_PILL_Y = 70       # 0-1000 grid: just under the notch
NEXT_PILL_GAP_PX = 10


def _extra(fn) -> str:
    try:
        return fn() or ""
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return ""


def timing_line(timing: dict, stt_s: float, warm) -> str:
    """HeyClicky-style per-turn breakdown (its "turn timings" log): seconds from key release."""
    f = lambda k: f"{timing[k]:.2f}" if isinstance(timing.get(k), (int, float)) else "-"
    return (f"[timing] stt {stt_s or 0:.2f} · screenshot {f('capture_s')} · context {f('context_s')} · "
            f"request at {f('request')} ({'warm' if warm else 'COLD start' if warm is not None else '?'}) · "
            f"first token {f('first_token')} · first line {f('first_say')} · first audio {f('first_audio')}")


def next_pill_marks(items, monitor_w: int) -> list[dict]:
    """Overlay button marks for follow-up suggestions: a centred row under the notch; clicking one asks it
    (proactive.handle_button). Pill widths are estimated from the text (Segoe UI ~7 px per char + padding)."""
    widths = [min(len(t), 60) * 7 + 34 for t in items]
    total = sum(widths) + NEXT_PILL_GAP_PX * (len(widths) - 1)
    scale = 1000 / max(monitor_w, 1)
    x = 500 - total * scale / 2
    out = []
    for t, w in zip(items, widths):
        out.append({"type": "button", "x": round(x + w * scale / 2, 1), "y": NEXT_PILL_Y, "text": t,
                    "action": "ask", "value": t})
        x += (w + NEXT_PILL_GAP_PX) * scale
    return out


OPEN_REQUEST = ROOT / "data" / "open.request"   # Merope.exe / Merope.app touch it when Merope is already running


def _watch_open_requests(app):
    """Opening Merope again (the pinned exe, the Mac app) while she runs shows her window on the chat."""
    try:
        from PySide6.QtCore import QTimer
    except Exception:  # noqa: BLE001
        return

    def check():
        try:
            if OPEN_REQUEST.exists():
                OPEN_REQUEST.unlink()
                app.open_page("chat")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    try:
        OPEN_REQUEST.unlink()
    except OSError:
        pass
    app._open_timer = QTimer()
    app._open_timer.setInterval(400)
    app._open_timer.timeout.connect(check)
    app._open_timer.start()


def main():
    try:
        from .accounts import extend_path
        extend_path()
    except Exception:  # noqa: BLE001
        pass
    try:   # a hard crash (access violation in a native library) leaves every thread's Python stack here
        import faulthandler
        from .config import ROOT
        (ROOT / "data").mkdir(exist_ok=True)
        main._crash_log = open(ROOT / "data" / "crash.log", "a", encoding="utf-8")   # kept open for the process
        main._crash_log.write(f"\n=== start {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        main._crash_log.flush()
        faulthandler.enable(file=main._crash_log, all_threads=True)
    except Exception:  # noqa: BLE001
        pass
    try:   # who started this process (a relaunch nobody asked for shows up here, in data/merope.log)
        import psutil
        me = psutil.Process()
        par = me.parent()
        print(f"[start] pid {me.pid}, parent {par.pid if par else '?'} "
              f"{' '.join(par.cmdline())[:120] if par else ''}".rstrip(), flush=True)
    except Exception:  # noqa: BLE001
        pass
    try:   # the code this process runs: the Mac launcher restarts her when BUILD on disk is newer
        from .config import ROOT
        (ROOT / "data").mkdir(exist_ok=True)
        b = ROOT / "BUILD"
        (ROOT / "data" / "running-build").write_text(b.read_text(encoding="utf-8") if b.exists() else "",
                                                     encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", nargs="?", const="What am I looking at? Point out the most important thing.",
                    help="run one typed turn without the microphone, then exit")
    args = ap.parse_args()
    if args.selftest is None:
        try:   # check after update (merope/update_guard.py): a new build that failed twice goes back by itself
            from . import update_guard
            if update_guard.startup() == "rollback":
                from . import restart
                restart.restart_now()   # into the old code; the next start tells the user why
                sys.exit(0)
        except SystemExit:
            raise
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        from . import restart
        restart.claim_instance()     # one Merope at a time: takes over from any older one
    app = App(load_config(), need_mic=args.selftest is None)
    # The window is built after the plugins registered their pages. --selftest builds it too (consent cards need
    # it) but never shows the main window.
    try:
        create_shell(app, geometry_path=ROOT / "data" / "ui.json")
    except Exception:  # noqa: BLE001 - the voice part keeps working without a window
        traceback.print_exc()
    _watch_open_requests(app)
    _install_sigint(app)
    state = {"down": False}

    def shutdown():
        if state["down"]:
            return
        state["down"] = True
        try:
            app.fx.begin_shutdown()   # an overlay leaving while she quits is not a crash: never restart it
        except Exception:  # noqa: BLE001
            pass
        if app.config_bridge.pending():
            app.config_bridge.flush()
        if app.shell is not None:
            app.shell.close()
        app.consents.deny_all()
        for mod in getattr(app, "plugins", {}).values():
            if hasattr(mod, "shutdown"):
                try:
                    mod.shutdown(app)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
        app.fx.close()          # quits the overlay process and waits for it, killing it if it hangs
        if app.provider:
            app.provider.close()
        if args.selftest is None:   # never linger as a stale pythonw with no windows: leave for sure
            threading.Timer(5.0, lambda: os._exit(0)).start()

    app.qt.aboutToQuit.connect(shutdown)
    if args.selftest is not None:
        def go():
            try:
                app.turn(args.selftest)
                finished = threading.Event()
                app.speaker.after_all(finished.set)
                finished.wait(180)
                time.sleep(1.5)
                jm = getattr(app, "jobs", None)     # a task or job started by the turn: let it finish (5 min max)
                t_end = time.time() + 300
                while jm is not None and (getattr(jm, "running", None) or getattr(jm, "pending", None))                         and time.time() < t_end:
                    time.sleep(1.0)
                if jm is not None:
                    done = threading.Event()
                    app.speaker.after_all(done.set)
                    done.wait(60)
                    time.sleep(1.5)
            finally:
                app.ui(app.quit)
        threading.Thread(target=go, daemon=True).start()
    else:
        ptt = app.hotkey('push_to_talk')
        from . import jit_perms   # permissions are asked when a feature first needs them (merope/jit_perms.py)
        jit_perms.install(app)
        if sys.platform == "darwin":   # only Input Monitoring now (the talk key); the rest when first needed
            try:
                from .hotkeys import display_name
                print(f"[mac] permissions: {jit_perms.startup_check(app)}", flush=True)
                ptt = display_name(ptt, app.cfg)
            except Exception as e:  # noqa: BLE001
                print(f"[mac] permissions check failed: {e}", flush=True)
        app.bind_keys()
        threading.Timer(6.0, lambda: pending.recover(app)).start()   # an unfinished request from before a restart
        print(f"\nReady. Hold [{ptt}] and talk; [{app.hotkey('stop')}] stops. "
              f"Click the notch at the top of the screen to open Merope.", flush=True)
    try:
        app.qt.exec()
    except KeyboardInterrupt:
        pass
    finally:
        shutdown()


def _install_sigint(app):
    """Ctrl+C in the console quits cleanly (Qt's loop would otherwise never hand Python the signal)."""
    import signal
    from PySide6.QtCore import QTimer
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    app._sigint_timer = QTimer()
    app._sigint_timer.timeout.connect(lambda: None)
    app._sigint_timer.start(250)


if __name__ == "__main__":
    main()
