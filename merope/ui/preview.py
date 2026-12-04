"""Render Merope's pages with a stub app and fake data, and save screenshots (QQuickWindow.grabWindow).

    python -m merope.ui.preview --page chat --shot out.png [--size 1100x720]
    python -m merope.ui.preview --page settings/general --shot out.png
    python -m merope.ui.preview --page consent --shot consent.png
    python -m merope.ui.preview --page quickask --shot ask.png              # the Ask Merope bar
    python -m merope.ui.preview --all data/ui-shots/foundation          # every page, settings sub-page, consent
    python -m merope.ui.preview --list
    python -m merope.ui.preview --page onboarding/mic --shot mic.png         # one welcome-tour step (fake events)
    python -m merope.ui.preview --onboarding data/ui-shots/D                 # every tour step + a few live states
    python -m merope.ui.preview --droplet data/ui-shots/D                    # launch-motion frames (open, close, star)
    python -m merope.ui.preview --page island/jobs --shot isl.png            # the island on one tab (builder I)
    python -m merope.ui.preview --island data/ui-shots/I                     # every island tab + open/close frames

Windows are never shown: hidden windows are grabbed offscreen with the real Windows fonts. --offscreen uses the
offscreen platform instead (what the tests use). No config is ever written; no overlay, model or audio starts.
"""
import argparse
import copy
import json
import os
import sys
import threading
from pathlib import Path

from ..config import ROOT
from . import UiHost, make_qt_app

DEFAULT_CFG = {
    "hotkey": "right ctrl", "clear_key": "esc", "provider": "Local (Ollama)",
    "providers": {"Local (Ollama)": {"model": "qwen3-vl:8b-instruct", "base_url": "http://localhost:11434/v1"}},
    "tts": {"engine": "auto", "kokoro_voice": "af_heart", "rate": 185},
    "overlay": {"color": "#9DB8FF", "clear_after_s": 12, "pen_sounds": True},
    "capture": {"max_width": 1280, "jpeg_quality": 80}, "vision": {"mode": "full"},
    "page_reader": {"mode": "auto"}, "proactive": {"morning": True, "ics_url": "", "checkin_minutes": 0},
    "hotkeys": {"push_to_talk": "right ctrl", "stop": "esc"}, "ui": {}, "onboarding_done": True,
}


class FakeFx:
    def __init__(self):
        self.sent = []

    def send(self, **cmd):
        self.sent.append(cmd)

    def config(self, **kw):
        self.sent.append({"op": "config", **kw})

    def state(self, s, label=""):
        self.sent.append({"op": "state", "state": s, "label": label})

    def __getattr__(self, name):  # draw, clear, say, card, earcon, job, ...
        return lambda *a, **k: self.sent.append({"op": name, "args": a, **k})


class FakeTools:
    def __init__(self):
        self.tools = {}

    def register(self, tool):
        self.tools[tool.name] = tool

    def prompt_section(self):
        return ""


class StubApp(UiHost):
    """Enough of merope.main.App for the UI: config, hotkeys, fake overlay, no model/audio."""

    def __init__(self, cfg=None):
        if cfg is None:
            cfg = copy.deepcopy(DEFAULT_CFG)
            try:
                real = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
                cfg.update({k: v for k, v in real.items() if k not in ("providers",)})
            except (OSError, ValueError):
                pass
            cfg.setdefault("ui", {})
        self.cfg = cfg
        self.need_mic = False
        self.paused = False
        self.recorder = self.stt = None
        self.fx = FakeFx()
        self.tools = FakeTools()
        self.plugins = {}
        self.saves = 0
        self.asked, self.logs, self.applied, self.bound = [], [], 0, 0
        self._hotkeys = {"push_to_talk": ("right ctrl", None, None), "stop": ("esc", None, None),
                         "dictation": ("f8", None, None)}
        self._hotkey_titles = {"dictation": "Dictation"}
        self.init_ui()

    # the subset of App used by bridges and plugins' UI code
    def hotkey(self, name):
        return self.cfg.get("hotkeys", {}).get(name) or self._hotkeys[name][0]

    def save_config(self):
        self.saves += 1  # never writes config.json

    def apply_settings(self):
        self.applied += 1
        o = self.cfg["overlay"]
        self.fx.config(color=o["color"], clear_after_s=float(o["clear_after_s"]), pen_sounds=bool(o.get("pen_sounds", True)))

    def bind_keys(self):
        self.bound += 1

    def ask(self, text):
        self.asked.append(text)

    def cancel(self):
        pass

    def speak(self, text, marks=()):
        self.log("merope", text)

    def log(self, who, text):
        self.logs.append((who, text))

    def set_paused(self, paused):
        self.paused = paused

    def earcon(self, name):
        pass

    def add_context(self, fn):
        pass

    def add_prompt_extra(self, fn, dynamic=False):
        pass

    def on_fx_event(self, fn):
        self._fx_handlers = getattr(self, "_fx_handlers", [])
        self._fx_handlers.append(fn)

    def fx_event(self, ev):
        """Tests/preview: deliver an overlay event to the on_fx_event handlers."""
        for fn in list(getattr(self, "_fx_handlers", [])):
            fn(ev)

    def consent(self, title, detail, allow_label="Allow", can_always=True):
        return self.consents.request(title, detail, allow_label, can_always)


def register_plugin_pages(app):
    """The pages the real plugins register (their UI part only; no tools, no threads)."""
    from .. import extras, jobs, memory
    memory.register_ui(app)
    jobs.register_ui(app)
    extras.register_ui(app)
    _preview_wake(app)
    _preview_family(app)


def _preview_family(app):
    """The Family page with a soul in a temp folder: a few feelings, a family-room exchange, a diary, usage."""
    try:
        import json
        import tempfile
        import time
        from pathlib import Path
        from .. import soul as S, usage
        from ..soul import episodes as EP
        base = Path(tempfile.mkdtemp(prefix="merope-family-"))
        s = S.Soul(app, base, mind=lambda sys_, t: "")
        app.soul = s
        now = time.time()
        s.states["atlas"].apply({"pride": 0.3, "worry": 0.2}, now)
        s.states["taygete"].apply({"playfulness": 0.3, "arousal": 0.2}, now)
        s.states["electra"].apply({"exasperation": 0.35}, now)
        s.states["celaeno"].meta["open_thought"] = "212 questions this week. Up nine percent."
        for who, line in (("Taygete", "He got neglect wrong twice. I'm hunting it tomorrow."),
                          ("Electra", "Then I'll make him say the rationale out loud."),
                          ("Atlas", "Thirty-four of forty today. Not bad.")):
            s._room_add(who, line, now - 600)
        (base / "maia").mkdir(parents=True, exist_ok=True)
        diary = ("\n## 2026-11-29\n\nHe finished peds today and didn't tell anyone. I noticed. "
                 "I'll keep the poem for when the exams are over.\n")
        (base / "maia" / "diary.md").write_text(diary, encoding="utf-8")
        s.hb = {"day": __import__("datetime").date.today().isoformat(),
                "spoken": [{"key": "atlas", "t": now - 3000, "answered": True}], "room": [now - 600], "last": {}}
        usage._state = {"windows": {"five_hour": {"utilization": 0.62, "resetsAt": now + 5400},
                                    "seven_day": {"utilization": 0.41, "resetsAt": now + 3 * 86400}}, "at": now, "told": {}}
        S.register_ui(app)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()


def _preview_wake(app):
    """Settings > Calling with a listener that never opens the mic and one sample verdict (builder X)."""
    try:
        from .. import addressee, wake
        lst = wake.Listener(app, addressee.WakeStore(None), threaded=False)
        app.wake = lst
        text = "Merope, what's this button?"
        hits = lst.matcher().find(text)
        v = lst.judge.judge(text, hits, {"db": -24.0, "rel_db": 0.5, "seconds": 1.6}, ask_model=False)
        lst.last = dict(v.as_dict(), heard=text)
        wake.register_ui(app)
        from .. import telegram
        telegram.register_ui(app, telegram.Link(app))
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()


def make_app(cfg=None, gallery=True):
    app = StubApp(cfg)
    from .jobs_fakes import install as install_job_fakes  # builder C: fake JobManager + MemoryStore sample data
    install_job_fakes(app)
    register_plugin_pages(app)
    if gallery:
        from .bridge import QML_DIR
        app.add_page("gallery", "Components", "bolt", str(QML_DIR / "preview" / "Gallery.qml"), order=99)
    return app


def page_ids(app) -> list[str]:
    return app.pages.ids("main") + [f"settings/{s}" for s in app.pages.ids("settings")] + ["consent", "quickask"]


def _pump(qt, ms):
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def render(app, shell, page: str, out: Path, size=(1100, 720), settle_ms=700):
    from PySide6.QtGui import QGuiApplication
    qt = QGuiApplication.instance()
    if page == "consent":
        win = shell.consent
        if not app.consents.count:
            app.consents._push({"id": "preview", "title": "Run a PowerShell command?",
                                "detail": "Get-ChildItem $env:USERPROFILE\\Downloads -Filter *.pdf |\n"
                                          "  Sort-Object LastWriteTime -Descending | Select-Object -First 5",
                                "allowLabel": "Run it", "canAlways": True})
            app.consents._push({"id": "preview2", "title": "Write a file", "detail": "notes.txt",
                                "allowLabel": "Allow", "canAlways": True})
    elif page == "quickask":   # the Ask Merope bar (ui/quickask.py), with a question typed in
        win = shell.quick_window
        from PySide6.QtCore import QObject
        f = win.findChild(QObject, "quickAskField")
        if f is not None:
            f.setProperty("text", "What's on my calendar this afternoon?")
    else:
        win = shell.main
        win.setWidth(size[0])
        win.setHeight(size[1])
        shell.app.bridge.pageRequested.emit(page, {})
    _pump(qt, settle_ms)
    img = win.grabWindow()
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return img


# ------------------------------------------------------------------------------------------ welcome tour
ONBOARDING_SHOTS = [  # (file name, step id, script of fake events)
    ("01-welcome", "welcome", []),
    ("02-color", "color", []),
    ("02b-color-picked", "color", [("color", "#6FE3C8"), ("landed",)]),
    ("03-mic", "mic", [("level", 0.004)]),
    ("03b-mic-hearing", "mic", [("level", 0.05), ("level", 0.06)]),
    ("03c-mic-passed", "mic", [("level", 0.05), ("level", 0.07, 0.6)]),
    ("04-speaker", "speaker", []),
    ("04b-speaker-played", "speaker", [("phase", "played")]),
    ("05-say-hi", "say_hi", []),
    ("05b-say-hi-listening", "say_hi", [("ptt", True)]),
    ("05c-say-hi-thinking", "say_hi", [("ptt", True), ("ptt", False), ("chat", "user", "hi")]),
    ("05d-say-hi-done", "say_hi", [("ptt", True), ("ptt", False), ("chat", "user", "hi"), ("chat", "say", "Hi."),
                                   ("chat", "end", "")]),
    ("05e-say-hi-missed", "say_hi", [("ptt", True), ("ptt", False), ("state", "idle")]),
    ("06-show-me", "show_me", []),
    ("06b-show-me-tracing", "show_me", [("ptt", True), ("fx", {"event": "highlight_pending"})]),
    ("07-drive", "drive", []),
    ("08-type", "type", []),
    ("08b-type-answer", "type", [("typed", "What can you do?"), ("chat", "user", "What can you do?"),
                                 ("chat", "say", "I can see your screen, point at things and do small jobs for "
                                                 "you. Ask me anything."), ("chat", "end", "")]),
    ("09-dictation", "dictation", []),
    ("09b-dictation-done", "dictation", [("dictated", "Remind me to water the plants")]),
    ("10-finale", "finale", []),
    ("11-skip-confirm", "say_hi", [("confirm",)]),
]


class _FakeProbe:
    rec = object()

    def __init__(self, on_level):
        pass

    def start(self):
        pass

    def stop(self):
        pass


def tour_app(app):
    """Make the stub app look like a full install for the tour (mic + every plugin step)."""
    app.need_mic = True
    app.plugins = {"highlighter": object(), "dictation": object(), "drive": object()}


def render_onboarding(app, shell, step: str, out: Path, script=(), settle_ms=900):
    from PySide6.QtGui import QGuiApplication
    qt = QGuiApplication.instance()
    tour = shell.tour
    tour._probe_factory = _FakeProbe
    if not getattr(shell, "_preview_quiet", False):
        shell._preview_quiet = True
        tour.showRequested.disconnect(shell._show_onboarding)   # preview never shows windows
    win = shell.onboarding
    win.setProperty("confirming", False)
    color = app.cfg.get("overlay", {}).get("color")
    tour.open(step)
    _pump(qt, 120)
    t0 = 1000.0
    for ev in script:
        kind = ev[0]
        if kind == "level":
            tour.handle_level(ev[1], t0 + (ev[2] if len(ev) > 2 else 0))
        elif kind == "ptt":
            tour.handle_ptt(ev[1])
        elif kind == "chat":
            tour.handle_chat(ev[1], ev[2])
        elif kind == "state":
            tour.handle_state(ev[1])
        elif kind == "fx":
            tour.handle_fx(ev[1])
        elif kind == "color":
            tour.pickColor(ev[1])
        elif kind == "landed":
            tour._landed()
        elif kind == "phase":
            tour._phase = ev[1]
            tour.changed.emit()
        elif kind == "typed":
            tour.sendTyped(ev[1])
        elif kind == "dictated":
            from PySide6.QtCore import QObject
            field = win.findChild(QObject, "dictationField") or win.contentItem().findChild(QObject, "dictationField")
            if field is not None:
                field.setProperty("text", ev[1])   # the field's onTextChanged tells the tour
            else:
                tour.dictationChanged(ev[1])
        elif kind == "confirm":
            win.setProperty("confirming", True)
        _pump(qt, 30)
    _pump(qt, settle_ms)
    img = win.grabWindow()
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    tour._advance.stop()
    if color and app.cfg.get("overlay", {}).get("color") != color:
        app.config_bridge.set("overlay.color", color)
    return img


# ------------------------------------------------------------------------------------------ launch motion
def render_droplet(app, shell, folder: Path, frames=(0, 45, 90, 160, 240, 330, 450, 600, 750, 950)):
    """Frames of the open flight composited over a fake desktop (with the main window's fade), the close at 60 %,
    and the colour-step star flight."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPen
    qt = QGuiApplication.instance()
    folder.mkdir(parents=True, exist_ok=True)
    desk_w, desk_h = 1280, 800
    notch = QRectF(desk_w / 2 - 30, 0, 60, 8)
    main_rect = QRectF(250, 120, 780, 520)
    win, launch = shell.droplet, shell.launch
    win.setProperty("manual", True)
    shell.main.resize(int(main_rect.width()), int(main_rect.height()))
    shell.app.bridge.pageRequested.emit("chat", {})
    _pump(qt, 500)
    main_img = shell.main.grabWindow()

    def stage(a, b, mode):
        win.setGeometry(0, 0, desk_w, desk_h)
        launch._from, launch._to, launch._mode = QRectF(a), QRectF(b), mode
        launch.changed.emit()
        _pump(qt, 50)
        launch.play.emit(mode)

    def frame(name, t, main_alpha):
        win.setProperty("t", float(t))
        _pump(qt, 40)
        drop = win.grabWindow()
        img = QImage(desk_w, desk_h, QImage.Format_ARGB32)
        p = QPainter(img)
        g = QLinearGradient(0, 0, desk_w, desk_h)
        g.setColorAt(0, QColor("#3B4A6B"))
        g.setColorAt(1, QColor("#7A8FB3"))
        p.fillRect(img.rect(), g)
        p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.DashLine))
        p.drawRect(main_rect)
        p.fillRect(notch, QColor("#090C24"))
        if main_alpha > 0:
            p.setOpacity(main_alpha)
            p.drawImage(main_rect, main_img)
            p.setOpacity(1)
        p.drawImage(0, 0, drop)
        p.setPen(QColor(255, 255, 255))
        p.drawText(16, desk_h - 16, f"{name}  t={t:.0f} ms")
        p.end()
        out = folder / f"{name}-{int(t):04d}.png"
        img.save(str(out))
        print(out)

    stage(notch, main_rect, "open")
    for t in frames:
        frame("droplet-open", t, min(1.0, max(0.0, (t - 600) / 300)))
    stage(main_rect, notch, "close")
    for t in (950, 800, 600, 400, 250, 120, 40):
        frame("droplet-close", t, min(1.0, max(0.0, (t - 600) / 300)))
    stage(QRectF(640 - 11, 420 - 11, 22, 22), notch, "star")
    for t in (0, 150, 350, 550, 750, 900, 1050):
        frame("droplet-star", t, 0.0)
    win.setProperty("manual", False)


# ------------------------------------------------------------------------------------------ island
ISLAND_TABS = ["home", "chat", "jobs", "memory", "integrations", "settings", "help"]
DESK = (1280, 800)


def fake_chat(app):
    """A short conversation so Chat and Home have something to show."""
    if getattr(app, "_fake_chat", False):
        return
    app._fake_chat = True
    app.chat("user", turn=901, text="What's the weather like for my run tomorrow?", source="voice")
    app.chat("activity", turn=901, text="Looked at your screen", icon="eye")
    app.chat("say", turn=901, text="Tomorrow morning looks clear: 9 degrees at 7 am, light wind from the west, "
                                    "rain only after 4 pm. A good window for your run is 7 to 9.")
    app.chat("next", turn=901, items=["Remind me at 6:45", "What about Sunday?", "Plan a 10 km route"])
    app.chat("end", turn=901, total=2.1, tokens_in=820, tokens_out=64)


def fake_group_chat(app):
    """The family group chat (WhatsApp style): you, Merope, and two sisters chiming in."""
    app._fake_chat = True
    app.chat("user", turn=911, text="Quick check before I sleep: MRC 3 is against gravity but not resistance?",
             source="voice")
    app.chat("activity", turn=911, text="Looked at your screen", icon="eye")
    app.chat("say", turn=911, text="Yes. Grade 3 is full range against gravity, no added resistance.")
    app.chat("say", turn=911, text="Grade 4 adds some resistance, grade 5 is normal power.")
    app.chat("aside", turn=911, who="taygete", name="Taygete",
             text="Third time this week you asked that one. I'm putting it in tomorrow's hunt.")
    app.chat("aside", turn=911, who="electra", name="Electra",
             text="And say the whole scale out loud once. 0 nothing, 1 flicker, 2 gravity eliminated.")
    app.chat("end", turn=911, total=2.4, tokens_in=900, tokens_out=80)
    app.chat("user", turn=912, text="okay okay, goodnight everyone", source="typed")
    app.chat("say", turn=912, text="Goodnight. You did forty today.")
    app.chat("aside", turn=912, who="atlas", name="Atlas", text="Sleep. That's an order.")
    app.chat("end", turn=912, total=1.6, tokens_in=700, tokens_out=30)


def _desk(painter, w, h):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QLinearGradient
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor("#5B6F96"))
    g.setColorAt(1, QColor("#A9B8D3"))
    painter.fillRect(0, 0, w, h, g)
    painter.fillRect(QRectF(90, 150, 560, 520), QColor(250, 250, 252))      # a light app window
    painter.fillRect(QRectF(90, 150, 560, 34), QColor(232, 234, 240))
    painter.fillRect(QRectF(700, 90, 480, 600), QColor(30, 32, 38))         # a dark one
    painter.fillRect(QRectF(700, 90, 480, 34), QColor(44, 46, 54))


def island_open(app, shell, tab="home"):
    """Open the island for a screenshot: manual clock, a fixed 820 x 760 envelope at 0,0, no show."""
    ctl, win = shell.island, shell.island_window
    win.setProperty("manual", True)
    win.setGeometry(0, 0, 960, 760)
    ctl._tab = tab
    if not ctl._open:
        ctl._open, ctl._by = True, "click"
        ctl.refresh_home()
        ctl._watch_backends()
        ctl.changed.emit()
        ctl.modelChanged.emit()
        ctl.play.emit("open")
    else:
        ctl.changed.emit()
    return ctl, win


def island_frame(win, out: Path, t: float, label="", desk=True):
    from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter
    win.setProperty("t", float(t))
    _pump(QGuiApplication.instance(), 60)
    img = win.grabWindow()
    if desk:
        w, h = DESK
        comp = QImage(w, h, QImage.Format_ARGB32)
        p = QPainter(comp)
        _desk(p, w, h)
        p.drawImage((w - img.width()) // 2, 0, img)
        if label:
            p.setPen(QColor(255, 255, 255))
            p.drawText(16, h - 16, label)
        p.end()
        img = comp
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(out))
    return img


def render_island(app, shell, tab: str, out: Path, settle_ms=900):
    from PySide6.QtGui import QGuiApplication
    fake_chat(app)
    ctl, win = island_open(app, shell, tab)
    win.setProperty("t", 3.0)
    _pump(QGuiApplication.instance(), settle_ms)
    win.grabWindow()   # a hidden window polishes (lays out columns) only when it renders: settle the Home height
    _pump(QGuiApplication.instance(), 120)
    win.setProperty("t", 3.0)
    return island_frame(win, out, 3.0)


def render_island_all(app, shell, folder: Path):
    from PySide6.QtGui import QGuiApplication
    qt = QGuiApplication.instance()
    folder.mkdir(parents=True, exist_ok=True)
    fake_chat(app)
    for tab in ISLAND_TABS:
        out = folder / f"island-{tab}.png"
        render_island(app, shell, tab, out)
        print(out)
    # the model menu open
    ctl, win = island_open(app, shell, "home")
    from PySide6.QtCore import QObject
    menu = win.findChild(QObject, "islandModelMenu")
    if menu is not None:
        menu.setProperty("visible", True)
        _pump(qt, 300)
        out = folder / "island-model-menu.png"
        island_frame(win, out, 3.0)
        print(out)
        menu.setProperty("visible", False)
    # open frames (from the notch) and close frames
    ctl.close_island("preview")
    ctl._hide_timer.stop()
    _pump(qt, 50)
    ctl._closing = False
    ctl._tab = "home"
    ctl._open, ctl._by = True, "click"
    ctl.changed.emit()
    ctl.play.emit("open")
    for t in (0.0, 0.03, 0.06, 0.10, 0.15, 0.22, 0.32, 0.45, 0.70):
        out = folder / f"island-open-{int(t * 1000):04d}.png"
        island_frame(win, out, t, f"open  t={t * 1000:.0f} ms")
        print(out)
    ctl.close_island("preview")
    ctl._hide_timer.stop()
    for t in (0.0, 0.06, 0.12, 0.2, 0.3, 0.5):
        out = folder / f"island-close-{int(t * 1000):04d}.png"
        island_frame(win, out, t, f"close  t={t * 1000:.0f} ms")
        print(out)
    ctl._closing = False
    win.setProperty("manual", False)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--page", default="chat")
    ap.add_argument("--shot", default="")
    ap.add_argument("--size", default="1100x720")
    ap.add_argument("--all", default="", help="folder: render every page into it")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--offscreen", action="store_true")
    ap.add_argument("--state", default="idle", help="fake app state for the sidebar footer")
    ap.add_argument("--onboarding", default="", help="folder: render every welcome-tour step into it")
    ap.add_argument("--droplet", default="", help="folder: render launch-motion frames into it")
    ap.add_argument("--island", default="", help="folder: render every island tab + open/close frames into it")
    args = ap.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen" if args.offscreen else "windows")
    qt = make_qt_app()
    app = make_app()
    from . import create_shell
    shell = create_shell(app, native=False)
    if shell.main is None:
        print("Main.qml failed to load", file=sys.stderr)
        return 2
    app.bridge.set_state(args.state, "")
    w, h = (int(x) for x in args.size.lower().split("x"))
    if args.list:
        print("\n".join(page_ids(app)))
        return 0
    if args.onboarding or args.page.startswith("onboarding") or args.droplet:
        tour_app(app)
    if args.droplet:
        render_droplet(app, shell, Path(args.droplet))
    if args.island:
        render_island_all(app, shell, Path(args.island))
    elif args.page.startswith("island"):
        tab = args.page.split("/", 1)[1] if "/" in args.page else "home"
        out = Path(args.shot or f"preview-island-{tab}.png")
        render_island(app, shell, tab, out)
        print(out)
        args.page = ""
    if args.onboarding:
        for name, step, script in ONBOARDING_SHOTS:
            out = Path(args.onboarding) / f"onboarding-{name}.png"
            render_onboarding(app, shell, step, out, script)
            print(out)
    elif args.droplet or args.island or not args.page:
        pass
    elif args.page.startswith("onboarding"):
        step = args.page.split("/", 1)[1] if "/" in args.page else "welcome"
        out = Path(args.shot or f"preview-onboarding-{step}.png")
        render_onboarding(app, shell, step, out)
        print(out)
    elif args.all:
        folder = Path(args.all)
        for pid in page_ids(app):
            out = folder / (pid.replace("/", "-") + ".png")
            render(app, shell, pid, out, (w, h))
            print(out)
    else:
        if args.page == "chat/family":     # the group chat with a sample family conversation
            fake_group_chat(app)
            args.page = "chat"
        out = Path(args.shot or f"preview-{args.page.replace('/', '-')}.png")
        render(app, shell, args.page, out, (w, h))
        print(out)
    app.consents.deny_all()
    shell.close()
    qt.processEvents()
    return 0


if __name__ == "__main__":
    threading.current_thread().name = "MainThread"
    sys.exit(main())
