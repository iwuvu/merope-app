"""Ask the user and wait, instead of calling a task off ("Do you mean الوارث?").

ask(app, question, options, cancelled) shows a question card (option buttons + a text box; merope/ui/bridge.py
ConsentQueue.request_ask), says the question aloud, and blocks the calling worker thread until the user answers by
clicking an option, typing, or speaking (push-to-talk while a question is open answers it: main.py routes the words
here instead of starting a new turn). No timeout; Esc / a cancelled turn returns None.

The model gets it as the ask_user tool; recipes (merope/macros) call it when a name or a step is unclear.
"""
import re
import threading
import time
import traceback

from .tools import Tool

_lock = threading.Lock()


class Asks:
    def __init__(self, app):
        self.app = app
        self.cur = None          # {"id", "done", "box", "question", "options"} while a question is open

    def pending(self) -> bool:
        return self.cur is not None

    def ask(self, question: str, options=(), cancelled=None, speak: bool = True, detail: str = ""):
        """The user's answer (an option's text or their own words), or None when cancelled. detail: longer text
        shown in the card's scrolling box (team.py's plan card)."""
        question = " ".join(str(question or "").split())
        options = [str(o) for o in (options or ()) if str(o).strip()][:6]
        cancelled = cancelled or (lambda: False)
        q = self.app.__dict__.get("consents") if hasattr(self.app, "__dict__") else None
        q = q if q is not None and hasattr(q, "request_ask") else None
        if q is not None:
            try:
                rid, done, box = q.request_ask(question, options, detail) if detail else q.request_ask(question,
                                                                                                    options)
            except TypeError:   # an older ConsentQueue without the detail box
                rid, done, box = q.request_ask(question + ("\n\n" + detail if detail else ""), options)
        else:
            rid, done, box = f"a{time.monotonic_ns()}", threading.Event(), {}
        with _lock:
            self.cur = {"id": rid, "done": done, "box": box, "question": question, "options": options, "q": q}
        print(f"[ask] {question} {options or ''}" + (f"\n{detail}" if detail else ""), flush=True)
        try:
            if speak and hasattr(self.app, "speak"):
                self.app.speak(question)
            if hasattr(self.app, "earcon"):
                self.app.earcon("agent-needs-you")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        try:
            while not done.wait(0.1):
                if cancelled():
                    self._close("")
                    return None
            ans = str(box.get("r") or "").strip()
            print(f"[ask] answer: {ans!r}", flush=True)
            return ans or None
        finally:
            with _lock:
                if self.cur is not None and self.cur["id"] == rid:
                    self.cur = None

    def answer(self, text: str) -> bool:
        """Voice or typed words for the open question. False when nothing is asked."""
        with _lock:
            cur = self.cur
        if cur is None:
            return False
        text = resolve(text, cur["options"])
        self._close(text, cur)
        return True

    def _close(self, text, cur=None):
        cur = cur or self.cur
        if cur is None:
            return
        cur["box"]["r"] = text
        if cur.get("q") is not None:
            try:
                cur["q"].close_ask(cur["id"], text)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
        cur["done"].set()


_YES = ("yes", "yeah", "yep", "yup", "sure", "correct", "right", "that one", "ok", "okay", "go ahead", "نعم", "ايوه",
        "اي", "صح")
_ORD = {"first": 0, "one": 0, "1": 0, "second": 1, "two": 1, "2": 1, "third": 2, "three": 2, "3": 2, "fourth": 3,
        "four": 3, "4": 3}


def resolve(text: str, options) -> str:
    """Spoken 'yes' / 'the second one' / a near option name -> that option's text; otherwise the words as said."""
    t = " ".join(str(text or "").lower().strip(" .!?").split())
    if not options or not t:
        return str(text or "").strip()
    for o in options:
        ol = o.lower()
        if t == ol or len(ol) >= 3 and re.search(r"(?<!\w)" + re.escape(ol) + r"(?!\w)", t):
            return o
    for w, i in _ORD.items():
        if (f"the {w}" in t or t == w or t.startswith(w + " ")) and i < len(options):
            return options[i]
    if len(options) <= 2 and any(t == y or t.startswith(y + " ") or t.startswith(y + ",") for y in _YES):
        return options[0]
    try:
        from . import names
        m = names.best(text, options)
        if m and m[0][0] >= 1:
            return m[0][1]
    except Exception:  # noqa: BLE001
        pass
    return str(text or "").strip()


def get(app) -> Asks:
    a = getattr(app, "asks", None)
    if a is None:
        a = Asks(app)
        app.asks = a
    return a


def ask(app, question, options=(), cancelled=None, speak=True, detail=""):
    if detail:
        return get(app).ask(question, options, cancelled, speak, detail)
    return get(app).ask(question, options, cancelled, speak)


def _tool(args, ctx):
    app = (ctx or {}).get("app")
    q = str((args or {}).get("question") or "").strip()
    if not q or app is None:
        return "ask_user needs a question."
    cancelled = (ctx or {}).get("cancelled")
    ans = ask(app, q, (args or {}).get("options") or (), cancelled)
    if ans is None:
        return "The user cancelled (no answer). Stop and wait for them."
    from .takeover import SHOW_ME
    if " ".join(ans.lower().replace("’", "'").split()) in (SHOW_ME.lower(), "show me", "let me show you"):
        return watch_user(app, cancelled)
    return f"The user answered: {ans}"


def watch_user(app, cancelled=None, goal: str = "ask-user-show-me") -> str:
    """The user answered "I'll show you": watch (never block) their mouse and keys until they're quiet ~4 s, save
    the demo (data/demos) and tell the model what they did."""
    from . import takeover as T
    fx = getattr(app, "fx", None)
    lead = None
    try:
        try:
            from . import plat
            p = plat.get()
        except Exception:  # noqa: BLE001
            p = None
        lead = T.Lead.watching(p, goal)
        T.halo(fx, True, None, T.LEAD_LABEL)
        shown = lead.wait_for_user(cancelled)
    except Exception:  # noqa: BLE001 - no hook: they tell us when they're done
        traceback.print_exc()
        shown = ask(app, "Go ahead, I'm watching. Tell me when you're done.", ["Done"], cancelled) is not None
    finally:
        T.halo(fx, False)
        if lead is not None:
            lead.close()
    if not shown:
        return "The user picked \"I'll show you\" but did nothing yet. Ask again (ask_user) before going on."
    line = lead.lessons[-1] if lead is not None and lead.lessons else "the user did the step themselves"
    return (f"The user showed you the way ({line}). Look at the screen as it is now and carry on from there; "
            "don't redo what they did.")


def setup(app):
    get(app)
    app.tools.register(Tool(
        "ask_user", "ask the user a question and WAIT for the answer (they click, type or speak it). Use it instead "
        "of giving up or cancelling when a name, choice or step is unclear (e.g. 'Do you mean الوارث?'); "
        "options: 2-6 short choices when you have candidates; when a task is stuck, add \"I'll show you\" (picked: "
        "Merope watches the user do the step, then you carry on from the new screen)",
        '{"question": str, "options"?: [str]}', "safe", _tool))
