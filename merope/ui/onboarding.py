"""The welcome tour: a small night-sky panel (qml/Onboarding.qml) that teaches Merope by doing.

Each step waits for the real thing to happen (a push-to-talk turn, a highlight, a typed turn, dictated text) and
is skipped when its plugin is missing or the app runs without a microphone. Back and Skip always work; Skip asks
first. Finishing or skipping sets config `onboarding_done`.

Ideas: the finale offers 4 things to try (TOUR_IDEAS); the skip question offers 7 (SKIP_IDEAS). A click ends the tour
and starts a typed turn (app.ask). Skipping also schedules one gentle reminder later that day to take the tour
(merope.extras.schedule_tour_reminder; it waits for a quiet moment).

    backend = OnboardingBackend(app)        QML context property `Tour` (the shell creates it)
    backend.open()                          start from the first step (first run, Help, Settings > General)

Events it listens to (from merope.main / plugins):
    app.on("ptt", down)                     push-to-talk held / released
    app.on("chat", kind, text)              "user" | "say" | "note" | "end" | "stats" | "error"
    app.on("state", state, detail)          idle / listening / transcribing / thinking / speaking / error
    app.on_fx_event({"event": "highlight"|"highlight_pending", ...})
    mic level                               a small local Recorder probe while the mic step is on screen
"""
import sys
import threading
import time
import traceback

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

MIC_PASS_LEVEL = 0.02     # RMS
MIC_PASS_S = 0.5          # level above MIC_PASS_LEVEL for this long
MIC_GAP_S = 0.18          # a short dip between syllables doesn't reset the count
MIC_HINT_S = 9.0          # no voice for this long -> point at Settings > Microphone
MIC_ADVANCE_MS = 1100     # the mic step moves on by itself once it hears you

SPEAKER_LINE = "Hi, I'm Merope. This is how I sound."

# Star colours offered in the tour (and reusable by Settings > Cursor). Starlight is the brand default.
SWATCHES = [
    {"name": "Starlight", "hex": "#9DB8FF"},
    {"name": "Nebula", "hex": "#B49CFF"},
    {"name": "Comet", "hex": "#52D6FF"},
    {"name": "Aurora", "hex": "#6FE3C8"},
    {"name": "Rose", "hex": "#FF9EC4"},
    {"name": "Ember", "hex": "#FF9A6B"},
]

# Things to try, each a typed turn (app.ask). Four at the end of the tour, seven when it was skipped.
TOUR_IDEAS = [
    "What's on my screen right now?",
    "Remember that I like short answers",
    "Find three podcasts about space and save a list",
    "Write a friendly out-of-office reply",
]
SKIP_IDEAS = [
    "What can you do for me?",
    "What's on my screen right now?",
    "Summarize the page I'm reading",
    "Remember that I like short answers",
    "Find three podcasts about space and save a list",
    "Write a friendly out-of-office reply",
    "Open Notepad and write a shopping list",
]

TURN_STEPS = ("say_hi", "show_me", "type")
MODEL_STEPS = ("say_hi", "show_me", "drive", "type")     # need a signed-in model
GATE_POLL_MS = 1500
EVENT_STEPS = ("permissions", "account", "color", "mic", "speaker", "say_hi", "show_me", "type", "dictation")


MAC_KEY_NAMES = {"ctrl": "Control", "control": "Control", "alt": "Option", "option": "Option", "opt": "Option",
                 "alt gr": "Option", "windows": "Command", "win": "Command", "cmd": "Command", "command": "Command",
                 "fn": "Fn", "globe": "Fn"}


def pretty_key(combo: str, mac: bool | None = None) -> str:
    """"right ctrl" -> "Right Ctrl", "ctrl+shift+a" -> "Ctrl+Shift+A", "f8" -> "F8" (same rules as KeyCaps).
    On a Mac (mac=None: this computer) modifiers get Mac names: "right option" -> "Right Option", "cmd" -> "Command",
    never "Alt" / "Win" / "Ctrl"."""
    names = {"ctrl": "Ctrl", "control": "Ctrl", "alt": "Alt", "shift": "Shift", "windows": "Win", "win": "Win",
             "esc": "Esc", "escape": "Esc", "enter": "Enter", "return": "Enter", "space": "Space", "tab": "Tab"}
    if mac if mac is not None else sys.platform == "darwin":
        names.update(MAC_KEY_NAMES)

    def one(k):
        s = k.strip().lower()
        if s in names:
            return names[s]
        for side in ("left ", "right "):
            if s.startswith(side):
                return side.strip().capitalize() + " " + one(s[len(side):])
        if s[:1] == "f" and s[1:].isdigit():
            return s.upper()
        return s.upper() if len(s) == 1 else s[:1].upper() + s[1:]
    return "+".join(one(k) for k in str(combo or "").split("+") if k.strip())


def _hotkey(app, name):
    try:
        return app.hotkey(name)
    except (KeyError, AttributeError, TypeError):
        return None


def aha_marks(cursor: tuple[float, float] | None, mac: bool) -> list[dict]:
    """The first-hi surprise, drawn at once (no model call): "hi!" in ink by the cursor, then a ring and a label
    on the clock (Windows: the right end of the taskbar; macOS: the right end of the menu bar). 0-1000 coords."""
    cx, cy = cursor if cursor else (500, 450)
    wx, wy = min(max(cx + 40, 40), 880), min(max(cy - 50, 70), 900)
    clock = [915, 2, 80, 30] if mac else [925, 962, 72, 36]
    return [
        {"type": "write", "x": wx, "y": wy, "text": "hi!", "size": 46},
        {"type": "ring", "x": clock[0], "y": clock[1], "w": clock[2], "h": clock[3]},
        {"type": "label", "for": clock, "text": "I can point at anything, like your clock"},
    ]


def show_aha(app):
    """Draw aha_marks on the main display (the screen with the taskbar / menu bar)."""
    import sys
    try:
        import mss
        with (mss.MSS() if hasattr(mss, "MSS") else mss.mss()) as sct:
            mon = sct.monitors[1]
        try:
            from .. import plat
            x, y = plat.get().cursor_pos()
            cur = ((x - mon["left"]) * 1000 / mon["width"], (y - mon["top"]) * 1000 / mon["height"])
            cur = cur if 0 <= cur[0] <= 1000 and 0 <= cur[1] <= 1000 else None
        except Exception:  # noqa: BLE001
            cur = None
        app.fx.set_monitor(mon["left"], mon["top"], mon["width"], mon["height"])
        for m in aha_marks(cur, sys.platform == "darwin"):
            app.fx.draw(m)
            time.sleep(0.5)
    except Exception:  # noqa: BLE001 - a surprise that fails stays a surprise nobody sees
        traceback.print_exc()


def build_steps(app) -> list[dict]:
    """The steps for this app: copy uses the live hotkey names; steps whose plugin is missing are left out."""
    mic = bool(getattr(app, "need_mic", True))
    plugins = getattr(app, "plugins", {}) or {}
    ptt_combo = _hotkey(app, "push_to_talk") or "right ctrl"
    stop_combo = _hotkey(app, "stop") or "esc"
    dict_combo = _hotkey(app, "dictation")
    ptt, stop = pretty_key(ptt_combo), pretty_key(stop_combo)

    def step(sid, title, body, keys="", next_label="Continue"):
        return {"id": sid, "title": title, "body": body, "keys": keys, "nextLabel": next_label,
                "waits": sid in EVENT_STEPS}

    steps = [
        step("welcome", "Meet Merope",
             "Merope is a small star that lives on your screen, in the notch at the top. Ask it anything by voice "
             "or by typing. It sees your screen, points at things and helps you get them done.",
             next_label="Get started"),
        step("account", "Connect your AI",
             "Merope thinks with the AI plan you already pay for. Pick the one you use and sign in; she "
             "installs what's needed and opens your browser.", next_label="Continue"),
        step("color", "Pick a colour",
             "This is the colour of your star and of everything it draws for you. Pick one to see it light up "
             "in the notch. You can change it later in Settings."),
    ]
    # Permissions are asked when a feature first needs them (merope/jit_perms.py), one reason each. The old
    # up-front "Let Merope in" wall only comes back with config tour.permissions_first (or a restart that resumes it).
    cfg = getattr(app, "cfg", None) or {}
    if (cfg.get("tour") or {}).get("permissions_first") or cfg.get("onboarding_resume") == "permissions":
        steps.insert(1, step("permissions", "Let Merope in",
                             "Merope needs a few permissions before she can help. Grant each one; it takes a minute "
                             "and you only do it once on this device.", next_label="Continue"))
    if mic:
        steps.append(step("mic", "Check your microphone",
                          "Say a few words in your normal voice. The bars move when Merope can hear you."))
    steps.append(step("speaker", "Check your speakers",
                      "Merope talks back. Play a short test line to check your speakers."))
    if mic:
        steps.append(step("say_hi", "Say hi",
                          f"Hold {ptt}, say hi, then let go. Merope listens while you hold the key and answers "
                          f"out loud. Watch the screen.", keys=ptt_combo))
        if "highlighter" in plugins:
            steps.append(step("show_me", "Show it something",
                              f"Hold {ptt} and keep holding. Move the cursor over something on screen while you "
                              f"ask about it, then let go. Merope sees what you traced.", keys=ptt_combo))
    if "drive" in plugins:
        steps.append(step("drive", "Let it drive",
                          "Ask Merope to do something for you, like opening Notepad and writing a list. It asks "
                          "first, then clicks and types step by step while you watch.", keys=stop_combo))
    steps.append(step("type", "Type to it",
                      "Prefer typing? Write a question here and press Enter. Typed and spoken chats are both "
                      "kept on the Chat page."))
    if mic and dict_combo and "dictation" in plugins:
        dk = pretty_key(dict_combo)
        steps.append(step("dictation", "Dictate anywhere",
                          f"Click into the field, hold {dk} and talk, then let go. Your words land wherever the "
                          f"cursor is, in any app. Double-tap {dk} to keep listening hands-free.",
                          keys=dict_combo))
    if "telegram" in plugins:
        steps.append(step("phone", "Talk from your phone too",
                          "Merope can answer on Telegram: ask what's on your screen, give her tasks and approve "
                          "her steps from anywhere. It takes about 2 minutes, or set it up later in Settings.",
                          next_label="Maybe later"))
    steps.append(step("finale", "You're all set",
                      f"Hold {ptt} to talk, press {stop} to stop. Or start with one of these:", next_label="Done"))
    for i, s in enumerate(steps):
        s["index"] = i
    return steps


class LevelProbe:
    """A private microphone stream for the mic check (never the push-to-talk recorder). on_level(rms) ~20x/s."""

    def __init__(self, app, on_level):
        self.app, self.on_level, self.rec = app, on_level, None

    def start(self):
        if self.rec is not None:
            return
        try:
            from ..audio import Recorder
            device = (self.app.cfg.get("audio") or {}).get("input_device") or None
            try:
                rec = Recorder(on_level=self.on_level, device=device)  # builder B's device-aware Recorder
            except TypeError:
                rec = Recorder(on_level=self.on_level)
            rec.start()
            self.rec = rec
        except Exception:  # noqa: BLE001 - no mic, device busy: the step shows its hint instead
            traceback.print_exc()
            self.rec = None

    def stop(self):
        rec, self.rec = self.rec, None
        if rec is not None:
            try:
                rec.stop()
            except Exception:  # noqa: BLE001
                pass


class OnboardingBackend(QObject):
    """QML name `Tour` (Onboarding.qml). One `changed` signal for every property (the panel is small)."""
    changed = Signal()
    levelChanged = Signal()
    showRequested = Signal()
    closeRequested = Signal()
    stepEntered = Signal(str)       # step id (QML plays the stage's entrance)

    def __init__(self, app, probe_factory=None, parent=None):
        super().__init__(parent)
        self.app = app
        self._probe_factory = probe_factory or (lambda on_level: LevelProbe(app, on_level))
        self._probe = None
        self._steps: list[dict] = build_steps(app)
        self._index = 0
        self._passed: set[str] = set()
        self._phase = ""
        self._note = ""
        self._reply = ""
        self._level = 0.0
        self._loud_since = None
        self._quiet_since = None
        self._mic_started = 0.0
        self._turn = {}
        self._dict_len = 0
        self.active = False
        self.finished_count = 0
        self._advance = QTimer(self, singleShot=True)
        self._advance.timeout.connect(self._auto_next)
        self._mic_hint = QTimer(self, singleShot=True, interval=int(MIC_HINT_S * 1000))
        self._mic_hint.timeout.connect(self._mic_quiet)
        self._perms: list[dict] = []
        self._accounts: dict = {}
        self._choice = "claude_cli"
        self._account_kind = None
        self._asked_restart = False
        self._polling = False
        self._demo_stop = threading.Event()
        self._demo_on = False
        self.gate_check = self._real_gate_check      # tests swap this (no CLI calls)
        self._gate = QTimer(self, interval=GATE_POLL_MS)
        self._gate.timeout.connect(self._poll_gate)
        app.on("ptt", lambda down=False, **_: self.handle_ptt(bool(down)), ui=True)
        app.on("chat", lambda kind="", text="", **_: self.handle_chat(str(kind), str(text or "")), ui=True)
        app.on("state", lambda state="", detail="", **_: self.handle_state(str(state)), ui=True)
        try:
            app.on_fx_event(lambda ev: app.ui(self.handle_fx, ev))
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------------------------------ properties
    def _get_steps(self):
        return [dict(s) for s in self._steps]

    def _get_step(self):
        return dict(self._steps[self._index]) if self._steps else {}

    def _get_index(self):
        return self._index

    def _get_count(self):
        return len(self._steps)

    def _get_step_id(self):
        return self._steps[self._index]["id"] if self._steps else ""

    def _get_passed(self):
        return self.step_id in self._passed or not self._get_step().get("waits", False)

    def _get_phase(self):
        return self._phase

    def _get_status(self):
        return self._status()[0]

    def _get_tone(self):
        return self._status()[1]

    def _get_reply(self):
        return self._reply

    def _get_level(self):
        return self._level

    def _get_swatches(self):
        return [dict(s) for s in SWATCHES]

    steps = Property("QVariantList", _get_steps, notify=changed)
    step = Property("QVariantMap", _get_step, notify=changed)
    index = Property(int, _get_index, notify=changed)
    count = Property(int, _get_count, notify=changed)
    stepId = Property(str, _get_step_id, notify=changed)
    passed = Property(bool, _get_passed, notify=changed)
    phase = Property(str, _get_phase, notify=changed)
    status = Property(str, _get_status, notify=changed)
    statusTone = Property(str, _get_tone, notify=changed)
    reply = Property(str, _get_reply, notify=changed)
    level = Property(float, _get_level, notify=levelChanged)
    swatches = Property("QVariantList", _get_swatches, constant=True)

    def _get_perms(self):
        return [dict(r) for r in self._perms]

    def _get_account(self):
        from .. import accounts
        rows = []
        for kind in ("claude_cli", "codex_cli"):
            st = dict(self._accounts.get(kind) or {"installed": False, "signedIn": False, "detail": "Checking…", "checking": True})
            st.update({"kind": kind, "label": accounts.LABEL[kind],
                       "sub": "Claude Pro or Max" if kind == "claude_cli" else "ChatGPT Plus or Pro"})
            rows.append(st)
        return {"choice": self._choice, "rows": rows, "signedIn": bool(self._account_kind)}

    def _get_can_demo(self):
        from ..firstrun import DEMO_STEPS
        return self.step_id in DEMO_STEPS and getattr(self.app, "fx", None) is not None

    def _get_demo_on(self):
        return self._demo_on

    def _get_needs_restart(self):
        return any(r["restart"] and not r["granted"] for r in self._perms) and self._asked_restart

    perms = Property("QVariantList", _get_perms, notify=changed)
    account = Property("QVariantMap", _get_account, notify=changed)
    canDemo = Property(bool, _get_can_demo, notify=changed)
    demoOn = Property(bool, _get_demo_on, notify=changed)
    needsRestart = Property(bool, _get_needs_restart, notify=changed)

    def _get_finale_ideas(self):
        return list(TOUR_IDEAS)

    def _get_skip_ideas(self):
        return list(SKIP_IDEAS)

    finaleIdeas = Property("QVariantList", _get_finale_ideas, constant=True)
    skipIdeas = Property("QVariantList", _get_skip_ideas, constant=True)

    @property
    def step_id(self) -> str:
        return self._get_step_id()

    def step_ids(self) -> list[str]:
        return [s["id"] for s in self._steps]

    # ------------------------------------------------------------------------------------------ status copy
    def _status(self) -> tuple[str, str]:
        sid, ph = self.step_id, self._phase
        ptt = pretty_key(_hotkey(self.app, "push_to_talk") or "right ctrl")
        if self._note:
            return self._note, "warning"
        if sid == "phone":
            return "Ready when you are.", "active"
        if sid == "permissions":
            if not self._perms:
                return "Checking…", "active"
            if sid in self._passed:
                return "All set. Merope has what she needs.", "success"
            if self._get_needs_restart():
                return "Granted in Settings? Restart Merope so macOS applies it; the tour comes back here.", "active"
            left = [r["name"] for r in self._perms if not r["granted"]]
            return "Still needed: " + ", ".join(left), "waiting"
        if sid == "account":
            if self._account_kind:
                from .. import accounts
                return f"Signed in with {accounts.LABEL[self._account_kind]}. Merope is ready to think.", "success"
            return ("Waiting for the sign-in to finish in your browser…", "active") if ph == "signing" else \
                   ("Pick one and sign in.", "waiting")
        if sid in MODEL_STEPS and not self._account_kind and self._accounts:
            return "Sign in first (Connect your AI) so Merope can answer, or skip this step.", "warning"
        if sid == "color":
            return {"flying": ("Your star is on its way to the notch.", "active"),
                    "landed": ("Look up. Your star is in the notch now.", "success")}.get(ph, ("", ""))
        if sid == "mic":
            if sid in self._passed:
                return "Merope can hear you.", "success"
            if ph == "quiet":
                return "Nothing yet. Check the microphone in Settings, or try speaking a little closer.", "warning"
            if ph == "nomic":
                return "Merope couldn't open a microphone. Pick one in Settings › Microphone.", "warning"
            return "Listening for your voice", "active"
        if sid == "speaker":
            return {"playing": ("Playing the test line", "active"),
                    "played": ("Did you hear it?", "active"),
                    "heard": ("Good. Merope's voice works.", "success"),
                    "unheard": ("Voice settings are open. Pick an output or a voice there, then come back.",
                                "warning")}.get(ph, ("", ""))
        if sid in ("say_hi", "show_me"):
            if sid in self._passed and ph in ("", "done"):
                return ("That's it. You can ask anything this way." if sid == "say_hi"
                        else "Merope answered about what you traced."), "success"
            return {"": (f"Hold {ptt} to start", "waiting"),
                    "listening": ("Listening. Let go when you're done." if sid == "say_hi"
                                  else "Listening. Move the cursor over something.", "active"),
                    "tracing": ("Tracing. Let go when you've asked.", "active"),
                    "thinking": ("Thinking", "active"),
                    "answering": ("Merope is answering", "active"),
                    "missed": (f"I didn't catch anything. Hold {ptt} a moment longer while you talk.", "warning"),
                    "untraced": (f"Merope answered, but nothing was traced. Keep holding {ptt} while the cursor "
                                 f"moves over something.", "warning"),
                    "error": ("Merope couldn't reach its model. Check Settings › Models, or skip this step.",
                              "warning"),
                    "done": ("That's it.", "success")}.get(ph, ("", ""))
        if sid == "type":
            if sid in self._passed:
                return "Typed chats work the same way as spoken ones.", "success"
            return {"thinking": ("Thinking", "active"), "answering": ("Merope is answering", "active"),
                    "error": ("Merope couldn't reach its model. Check Settings › Models, or skip this step.",
                              "warning")}.get(ph, ("", ""))
        if sid == "dictation":
            if sid in self._passed:
                return "Your words landed in the field.", "success"
            dk = pretty_key(_hotkey(self.app, "dictation") or "f8")
            return {"": (f"Click into the field, then hold {dk}", "waiting"),
                    "typed": (f"That was typing. Hold {dk} and talk instead.", "waiting")}.get(ph, ("", ""))
        return "", ""

    # ------------------------------------------------------------------------------------------ navigation
    def open(self, start: str | None = None):
        """(Re)start the tour from the first step (or step id `start`) and show the window."""
        self._steps = build_steps(self.app)
        self._passed.clear()
        self.active = True
        ids = self.step_ids()
        self._go(ids.index(start) if start in ids else 0)
        self.showRequested.emit()

    def _go(self, index: int):
        index = max(0, min(index, len(self._steps) - 1))
        self._leave()
        self._index = index
        self._phase, self._note, self._reply = "", "", ""
        self._turn, self._dict_len = {}, 0
        self._enter()
        self.changed.emit()
        self.stepEntered.emit(self.step_id)

    def _enter(self):
        if not self.active:
            return
        if self.step_id in ("permissions", "account") or (self.step_id in MODEL_STEPS and not self._account_kind):
            self._gate.start()
            self._poll_gate()
        if self.step_id == "mic" and "mic" not in self._passed:
            self._loud_since = self._quiet_since = None
            self._mic_started = time.monotonic()
            self._probe = self._probe_factory(lambda v: self.app.ui(self.handle_level, float(v)))
            self._probe.start()
            if getattr(self._probe, "rec", True) is None:
                self._phase = "nomic"
            self._mic_hint.start()

    def _leave(self):
        self._gate.stop()
        self._demo_stop.set()
        self._advance.stop()
        self._mic_hint.stop()
        if self._probe is not None:
            probe, self._probe = self._probe, None
            probe.stop()
        if self._level:
            self._level = 0.0
            self.levelChanged.emit()

    @Slot()
    def next(self):  # noqa: A003
        if self._index >= len(self._steps) - 1:
            self.finish()
        else:
            self._go(self._index + 1)

    @Slot()
    def back(self):
        if self._index > 0:
            self._go(self._index - 1)

    @Slot()
    def later(self):
        """"Do this later": move on without passing the step."""
        self.next()

    @Slot(int)
    def jump(self, index: int):
        if 0 <= index < len(self._steps):
            self._go(index)

    def _pass(self, sid=None, advance_ms=None):
        sid = sid or self.step_id
        if sid in self._passed:
            return
        self._passed.add(sid)
        self._note = ""
        self.changed.emit()
        if advance_ms is not None:
            self._advance.start(advance_ms)

    def _auto_next(self):
        if self.active and self.step_id in self._passed:
            self.next()

    # ------------------------------------------------------------------------------------------ first-run gates
    def _poll_gate(self):
        if self._polling:
            return
        self._polling = True
        sid = self.step_id
        threading.Thread(target=self._check_gate, args=(sid,), daemon=True, name="tour-gate").start()

    @staticmethod
    def _real_gate_check(sid):
        from .. import accounts, firstrun
        if sid == "permissions":
            return firstrun.permission_rows(firstrun.current_grants()), None
        return None, {k: accounts.status(k) for k in ("claude_cli", "codex_cli")}

    def _check_gate(self, sid):
        try:
            rows, sts = self.gate_check(sid)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            rows = sts = None
        self.app.ui(self._gate_result, sid, rows, sts)

    def _gate_result(self, sid, rows, sts):
        self._polling = False
        from .. import firstrun
        if rows is not None:
            self._perms = rows
            if sid == self.step_id == "permissions" and firstrun.all_granted(rows):
                self._pass("permissions", advance_ms=900)
        if sts is not None:
            self._accounts = sts
            kind = sts.get(self._choice, {}).get("signedIn") and self._choice or firstrun.signed_in_kind(sts)
            if kind and kind != self._account_kind:
                self._account_kind = kind
                self._choice = kind
                try:
                    print("[onboarding] " + firstrun.use_account(self.app, kind), flush=True)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
            if self._account_kind:
                if sid == self.step_id == "account":
                    self._phase = ""
                    self._pass("account", advance_ms=1200)
                elif self.step_id in MODEL_STEPS:
                    self._gate.stop()
        self.changed.emit()

    @Slot(str)
    def grantPermission(self, pid: str):  # noqa: N802
        from .. import firstrun
        firstrun.request(pid)
        if pid in firstrun.NEEDS_RESTART:
            self._asked_restart = True
        QTimer.singleShot(1200, self._poll_gate)

    @Slot(str)
    def openPane(self, pid: str):  # noqa: N802
        from .. import firstrun
        firstrun.open_pane(pid)
        if pid in firstrun.NEEDS_RESTART:
            self._asked_restart = True
        self.changed.emit()

    @Slot()
    def restartNow(self):  # noqa: N802
        """Screen Recording / Input Monitoring apply at the next launch: restart and come back to this step."""
        self.app.cfg["onboarding_resume"] = "permissions"
        self.app.save_config()
        from .. import restart
        threading.Thread(target=restart.restart_now, daemon=True, name="tour-restart").start()

    @Slot(str)
    def chooseProvider(self, kind: str):  # noqa: N802
        if kind in ("claude_cli", "codex_cli"):
            self._choice = kind
            self.changed.emit()

    @Slot()
    def signIn(self):  # noqa: N802
        from .. import accounts
        if self._choice == "claude_cli" and hasattr(self.app, "open_login"):
            self._note = ""
            self._phase = "signing"
            self.app.open_login("claude_cli")     # the shared sign-in window: paste field, Terminal fallback
            self._gate.start()
            self.changed.emit()
            return
        try:
            self._note = ""
            msg = accounts.sign_in(self._choice)
            self._phase = "signing"
            print(f"[onboarding] {msg}", flush=True)
        except Exception as e:  # noqa: BLE001
            self._note = str(e)
        self._gate.start()
        self.changed.emit()

    @Slot()
    def showMe(self):  # noqa: N802
        """Plays this step's demo on the real screen: the cursor moves, click ripples, drawings."""
        if self._demo_on:
            self._demo_stop.set()
            return
        from .. import firstrun
        sid = self.step_id
        self._demo_stop = threading.Event()
        self._demo_on = True
        self.changed.emit()

        def run():
            try:
                firstrun.run_demo(self.app, sid, self._demo_stop)
            finally:
                self.app.ui(self._demo_done)
        threading.Thread(target=run, daemon=True, name="tour-demo").start()

    def _demo_done(self):
        self._demo_on = False
        self.changed.emit()

    @Slot()
    def finish(self):
        self._done("finished")

    @Slot()
    def skip(self):
        self._done("skipped")

    def _done(self, how: str):
        self._leave()
        was_active, self.active = self.active, False
        cb = getattr(self.app, "config_bridge", None)
        if cb is not None:
            cb.set("onboarding_done", True)
        else:
            self.app.cfg["onboarding_done"] = True
            self.app.save_config()
        if was_active:
            self.finished_count += 1
            print(f"[onboarding] {how}", flush=True)
            self._reminder(how)
        self.closeRequested.emit()
        self.changed.emit()

    def _reminder(self, how: str):
        """Skipped: one gentle reminder later today. Finished: drop any pending one."""
        try:
            from .. import extras
            if how == "skipped":
                extras.schedule_tour_reminder(self.app)
            else:
                extras.cancel_tour_reminder(self.app)
        except Exception:  # noqa: BLE001 - a reminder is a nicety
            traceback.print_exc()

    @Slot(str)
    def tryIdea(self, text: str):  # noqa: N802
        """An idea was clicked (finale or the skip question): end the tour, then ask it as a typed turn."""
        text = str(text or "").strip()
        if not text:
            return
        if self.active:
            self._done("finished" if self.step_id == "finale" else "skipped")
        self.tried = getattr(self, "tried", []) + [text]
        try:
            self.app.ask(text, typed=True)
        except TypeError:
            self.app.ask(text)

    # ------------------------------------------------------------------------------------------ step actions
    @Slot(str)
    def pickColor(self, hexcolor: str):  # noqa: N802
        hexcolor = str(hexcolor or "").strip()
        if not hexcolor.startswith("#") or len(hexcolor) not in (7, 9):
            return
        cb = getattr(self.app, "config_bridge", None)
        if cb is not None:
            cb.set("overlay.color", hexcolor.upper())
        self._phase = "flying"
        self._pass("color")
        self.changed.emit()

    @Slot(float, float)
    def flyFrom(self, x: float, y: float):  # noqa: N802
        """QML: the hatched star's centre in global (logical) coordinates; a star flies from there to the notch."""
        color = (self.app.cfg.get("overlay") or {}).get("color", "#9DB8FF")
        shell = getattr(self.app, "shell", None)
        launch = getattr(shell, "launch", None)
        if launch is not None:
            launch.fly_star(x, y, color, on_landed=self._landed)
        else:
            self._landed()

    def _landed(self):
        try:
            self.app.earcon("reveal")
            fx = getattr(self.app, "fx", None)
            if fx is not None:
                fx.send(op="hop")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        if self.step_id == "color":
            self._phase = "landed"
            self.changed.emit()

    @Slot()
    def playTest(self):  # noqa: N802
        self._phase = "playing"
        self.changed.emit()
        threading.Thread(target=self._speak_test, daemon=True).start()

    def _speak_test(self):
        try:
            self.app.speak(SPEAKER_LINE)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        sp = getattr(self.app, "speaker", None)
        if sp is not None and hasattr(sp, "after_all"):
            sp.after_all(lambda: self.app.ui(self._played))
        else:
            self.app.ui(self._played)

    def _played(self):
        if self.step_id == "speaker" and self._phase == "playing":
            self._phase = "played"
            self.changed.emit()

    @Slot(bool)
    def heard(self, yes: bool):
        if self.step_id != "speaker":
            return
        self._phase = "heard" if yes else "unheard"
        self._pass("speaker")
        if yes:
            self.next()
        else:
            self.app.open_page("settings/voice")
            self.changed.emit()

    @Slot(str)
    def sendTyped(self, text: str):  # noqa: N802
        text = (text or "").strip()
        if not text or self.step_id != "type" or self._phase in ("thinking", "answering"):
            return
        self._turn = {"sent": True, "user": False}
        self._phase, self._reply = "thinking", ""
        self.changed.emit()
        self.app.ask(text)

    @Slot(str)
    def dictationChanged(self, text: str):  # noqa: N802
        """QML: the dictation field's text. Dictation pastes whole phrases; single typed characters don't count."""
        if self.step_id != "dictation":
            return
        n, grew = len(text or ""), len(text or "") - self._dict_len
        self._dict_len = n
        if "dictation" in self._passed:
            return
        if grew >= 2 and (text or "").strip():
            self._pass("dictation")
        elif grew == 1 and self._phase != "typed":
            self._phase = "typed"
            self.changed.emit()

    @Slot(str)
    def openSettings(self, sub: str):  # noqa: N802
        self.app.open_page("settings/" + sub if sub else "settings")

    @Slot()
    def openHelp(self):  # noqa: N802
        self.finish()
        self.app.open_page("help")

    # ------------------------------------------------------------------------------------------ events
    def handle_level(self, v: float, now: float | None = None):
        if not self.active or self.step_id != "mic":
            return
        now = time.monotonic() if now is None else now
        self._level = max(0.0, float(v))
        self.levelChanged.emit()
        if "mic" in self._passed:
            return
        if self._level > MIC_PASS_LEVEL:
            self._quiet_since = None
            if self._loud_since is None:
                self._loud_since = now
            if self._phase in ("quiet", "nomic"):
                self._phase = ""
                self.changed.emit()
            if now - self._loud_since >= MIC_PASS_S:
                self._mic_hint.stop()
                self._pass("mic", advance_ms=MIC_ADVANCE_MS)
        else:
            if self._quiet_since is None:
                self._quiet_since = now
            if now - self._quiet_since > MIC_GAP_S:
                self._loud_since = None

    def _mic_quiet(self):
        if self.step_id == "mic" and "mic" not in self._passed:
            self._phase = "quiet"
            self.changed.emit()

    def handle_ptt(self, down: bool):
        sid = self.step_id
        if not self.active or sid not in ("say_hi", "show_me"):
            return
        if down:
            self._turn = {"down": True, "up": False, "user": False, "highlight": False}
            self._phase, self._note = "listening", ""
        elif self._turn.get("down") and not self._turn.get("up"):
            self._turn["up"] = True
            if self._phase in ("listening", "tracing"):
                self._phase = "thinking"
        self.changed.emit()

    def handle_fx(self, ev: dict):
        if not self.active or self.step_id != "show_me" or not isinstance(ev, dict):
            return
        kind = ev.get("event")
        if kind == "highlight_pending" and self._turn.get("down") and not self._turn.get("up"):
            self._phase = "tracing"
            self.changed.emit()
        elif kind == "highlight" and self._turn.get("down"):
            self._turn["highlight"] = True
            if self._phase in ("listening", "tracing"):
                self._phase = "thinking" if self._turn.get("up") else "tracing"
            self.changed.emit()

    def handle_chat(self, kind: str, text: str):
        sid = self.step_id
        if not self.active or sid not in TURN_STEPS or not self._turn:
            return
        if sid in ("say_hi", "show_me") and not self._turn.get("up"):
            return  # a turn that wasn't started by this step's push-to-talk
        if kind == "user":
            self._turn["user"] = True
            self._phase = "thinking"
            if sid == "say_hi" and not getattr(self, "_aha_done", False):
                self._aha_done = True
                threading.Thread(target=show_aha, args=(self.app,), daemon=True, name="aha").start()
        elif kind == "say":
            if text:
                self._phase = "answering"
                if sid == "type":
                    self._reply = (self._reply + " " + text).strip()
        elif kind == "error":
            self._phase = "error"
        elif kind in ("end", "stats"):
            if not self._turn.get("user") or self._turn.get("ended"):
                return
            self._turn["ended"] = True
            if self._phase == "error":
                pass
            elif sid == "show_me" and not self._turn.get("highlight"):
                self._phase = "untraced"
            else:
                self._phase = "done"
                self._pass(sid)
        else:
            return
        self.changed.emit()

    def handle_state(self, state: str):
        sid = self.step_id
        if not self.active or sid not in TURN_STEPS or not self._turn or sid in self._passed:
            return
        if state == "error":
            self._phase = "error"
            self.changed.emit()
        elif state == "idle" and self._turn.get("up") and not self._turn.get("user") and sid != "type":
            self._phase = "missed"   # the speech-to-text heard nothing
            self._turn = {}
            self.changed.emit()
        elif state == "speaking" and self._turn.get("user") and self._phase == "thinking":
            self._phase = "answering"
            self.changed.emit()
