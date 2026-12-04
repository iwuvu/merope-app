"""Memory learning (merope/learn.py, merope/memory.py, merope/ui/memory_backend.py) with a fake app.complete.

    .venv\\Scripts\\python -m unittest tests.test_memory_learning -v

Never calls a real model (app.complete is a fake that records its calls) and never writes to data/ (the store is
the in-memory FakeMemoryStore; files go to a temp folder).
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import learn  # noqa: E402
from merope.learn import Learner  # noqa: E402
from merope.ui.jobs_fakes import FakeMemoryStore  # noqa: E402


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class FakeApp:
    def __init__(self, reply='{"facts": []}', provider=True):
        self.cfg = {"memory": {"auto_learn": True, "learn_sensitive": False}}
        self.provider = object() if provider else None
        self.reply = reply
        self.calls = []
        self.history = []
        self.spoken = []

    def complete(self, system, text, images=(), max_chars=20000, cancelled=None):
        self.calls.append((system, text))
        return self.reply() if callable(self.reply) else self.reply

    def speak(self, text, marks=()):
        self.spoken.append(text)


def make(reply='{"facts": []}', provider=True, data_dir=None, learned_path=None):
    app = FakeApp(reply, provider)
    store = FakeMemoryStore(sample=False)
    clock = Clock()
    lr = Learner(app, store, data_dir=data_dir, clock=clock, threaded=False, learned_path=learned_path)
    return app, store, lr, clock


def turn(lr, n, text, reply="Sure.", source="voice", cancelled=False):
    lr.on_chat(kind="user", turn=n, text=text, source=source)
    if reply:
        lr.on_chat(kind="say", turn=n, text=reply)
    lr.on_chat(kind="end", turn=n, cancelled=cancelled)


def facts(*items):
    return json.dumps({"facts": [dict({"category": "work", "confidence": 0.9, "sensitive": False,
                                       "explicit": False, "updates": None}, **f) for f in items]})


# ================================================================================================ parsing / filters
class Parsing(unittest.TestCase):
    def test_variants(self):
        fenced = '```json\n{"facts": [{"text": "Works as a nurse in Leeds.", "category": "Work", "confidence": 0.9}]}\n```'
        got = learn.parse_facts(fenced)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["text"], "Works as a nurse in Leeds")
        self.assertEqual(got[0]["category"], "work")
        prose = 'Here you go: {"memories": [{"text": "Uses Figma daily", "category": "weird", "confidence": "x"}]} done'
        got = learn.parse_facts(prose)
        self.assertEqual(got[0]["category"], "other")
        self.assertEqual(got[0]["confidence"], 0.5)
        self.assertEqual(learn.parse_facts('["Has a dog called Rex", 3, {"text": "ab"}]')[0]["text"],
                         "Has a dog called Rex")
        for bad in ("", "nothing durable", "{not json}", '{"facts": "nope"}', None):
            self.assertEqual(learn.parse_facts(bad), [])
        got = learn.parse_facts('{"facts": [{"text": "Works at Acme now", "updates": "m3", "confidence": 7}]}')
        self.assertEqual(got[0]["updates"], "m3")
        self.assertEqual(got[0]["confidence"], 1.0)

    def test_sensitive_filter(self):
        fs = learn.parse_facts(facts(
            {"text": "Their email password is hunter2"},
            {"text": "Card number 4111 1111 1111 1111"},
            {"text": "Takes medication for ADHD", "category": "health", "sensitive": True},
            {"text": "Earns a salary of 80k", "category": "finance"},
            {"text": "Maybe likes jazz", "category": "interest", "confidence": 0.3},
            {"text": "Works as a nurse in Leeds"}))
        kept, dropped = learn.screen_facts(fs, ["I'm a nurse in Leeds"])
        self.assertEqual([f["text"] for f in kept], ["Works as a nurse in Leeds"])
        reasons = sorted(r for _, r in dropped)
        self.assertEqual(reasons, ["secret", "secret", "sensitive", "sensitive", "unsure"])
        # the setting lets sensitive topics through, never secrets
        kept, _ = learn.screen_facts(fs, ["..."], learn_sensitive=True)
        self.assertEqual(len(kept), 3)
        self.assertFalse(any("password" in f["text"] or "4111" in f["text"] for f in kept))
        # the user asked to remember it -> a sensitive fact marked explicit passes, a secret still doesn't
        fs2 = learn.parse_facts(facts({"text": "Is allergic to penicillin", "category": "health", "explicit": True},
                                      {"text": "Wifi password is abc123", "explicit": True}))
        kept, _ = learn.screen_facts(fs2, ["Please remember I'm allergic to penicillin"])
        self.assertEqual([f["text"] for f in kept], ["Is allergic to penicillin"])
        kept, _ = learn.screen_facts(fs2, ["I'm allergic to penicillin"])  # not asked to remember
        self.assertEqual(kept, [])
        self.assertFalse(learn.is_secret("Works on the design token pipeline at Acme"))


# ================================================================================================ the pass
class Learning(unittest.TestCase):
    def test_debounce(self):
        app, store, lr, clock = make()
        clock.advance(120)
        turn(lr, 1, "I'm a nurse")
        turn(lr, 2, "what's the weather")
        self.assertEqual(app.calls, [])                  # 2 < EVERY_TURNS and < 10 minutes
        turn(lr, 3, "open my notes")
        self.assertEqual(len(app.calls), 1)              # 3rd exchange -> one pass
        self.assertEqual(lr.pending, [])
        self.assertIn("I'm a nurse", app.calls[0][1])
        clock.advance(30)
        for n in (4, 5, 6):
            turn(lr, n, f"question {n}")
        self.assertEqual(len(app.calls), 1)              # MIN_GAP_S since the last pass
        clock.advance(40)
        turn(lr, 7, "question 7")
        self.assertEqual(len(app.calls), 2)              # 4 waiting and the gap passed
        clock.advance(100)
        turn(lr, 8, "one more")
        self.assertEqual(len(app.calls), 2)              # 1 waiting, < 10 minutes
        clock.advance(learn.EVERY_S)
        self.assertTrue(lr.maybe_learn())                # the 10-minute timer path
        self.assertEqual(len(app.calls), 3)

    def test_only_when_configured_and_on(self):
        app, store, lr, clock = make(provider=False)
        clock.advance(10_000)
        for n in range(5):
            turn(lr, n, f"q{n}")
        self.assertEqual(app.calls, [])
        app, store, lr, clock = make()
        app.cfg["memory"]["auto_learn"] = False
        clock.advance(10_000)
        for n in range(5):
            turn(lr, n, f"q{n}")
        self.assertEqual(app.calls, [])
        # app-made turns (buttons, proactive) and cancelled turns without a reply are not learned from
        app, store, lr, clock = make()
        clock.advance(10_000)
        for n in range(5):
            turn(lr, n, f"button text {n}", source="app")
        turn(lr, 9, "cancelled", reply="", cancelled=True)
        self.assertEqual(app.calls, [])
        self.assertEqual(lr.pending, [])

    def test_store_dedupe_merge_undo(self):
        app, store, lr, clock = make()
        store.add("Works as a nurse", source="told")
        app.reply = facts({"text": "Works as a nurse in Leeds"},
                          {"text": "Uses Figma for UI work", "category": "tool"},
                          {"text": "works as a nurse in leeds"},            # same fact twice in one reply
                          {"text": "Their bank PIN is 4321"})
        clock.advance(120)
        for n in (1, 2, 3):
            turn(lr, n, "I'm a nurse in Leeds and I do UI work in Figma")
        self.assertEqual(len(app.calls), 1)
        texts = {m["text"]: m for m in store.items}
        self.assertEqual(len(store.items), 2)
        self.assertEqual(texts["Works as a nurse in Leeds"]["source"], "told")   # merged, stays told
        self.assertEqual(texts["Uses Figma for UI work"]["source"], "learned")
        self.assertEqual(texts["Uses Figma for UI work"]["category"], "tool")
        self.assertFalse(any("PIN" in t for t in texts))
        feed = lr.recently_learned()
        self.assertEqual([f["text"] for f in feed], ["Uses Figma for UI work", "Works as a nurse in Leeds"])
        self.assertTrue(feed[1]["merged"])
        self.assertIn("Learned 2 things", lr.last_note)
        # undo: a merged memory gets its old wording back, a new one is forgotten
        self.assertTrue(lr.undo(feed[1]["id"]))
        self.assertEqual(store.get(feed[1]["id"])["text"], "Works as a nurse")
        self.assertTrue(lr.undo(feed[0]["id"]))
        self.assertIsNone(store.get(feed[0]["id"]))
        self.assertFalse(lr.undo("m99"))
        self.assertEqual(lr.recently_learned(), [])

    def test_updates_existing_id(self):
        app, store, lr, clock = make()
        m, _ = store.add("Works at Acme", source="learned", category="work")
        app.reply = facts({"text": "Moved from Acme to Globex as a senior designer", "updates": m["id"]})
        lr.pending = [{"at": 0, "user": "I left Acme, I'm at Globex now", "reply": ""}]
        stored = lr.run_pass()
        self.assertEqual(len(stored), 1)
        self.assertEqual(store.get(m["id"])["text"], "Moved from Acme to Globex as a senior designer")
        self.assertEqual(len(store.items), 1)
        lr.undo(m["id"])
        self.assertEqual(store.get(m["id"])["text"], "Works at Acme")

    def test_request_mentions_known_memories(self):
        app, store, lr, clock = make()
        store.add("Has a cat called Miso", source="told")
        store.add("Run npm ci before tests", source="agent")
        req = lr.build_request([{"user": "my cat is sick", "reply": "Oh no."}])
        self.assertIn("Has a cat called Miso", req)
        self.assertNotIn("npm ci", req)
        self.assertIn("User: my cat is sick", req)
        self.assertIn("Merope: Oh no.", req)

    def test_store_sources(self):
        store = FakeMemoryStore(sample=False)
        m, created = store.add("Likes green tea", source="learned")
        self.assertTrue(created)
        m2, created = store.add("likes green tea", source="told")
        self.assertFalse(created)
        self.assertEqual(m2["source"], "told")                    # told wins
        store.add("Likes green tea!", source="agent")
        self.assertEqual(store.get(m["id"])["source"], "told")    # never downgraded
        store.update(m["id"], text="Loves green tea")
        self.assertEqual(store.get(m["id"])["text"], "Loves green tea")
        self.assertIsNone(store.update("m42", text="x"))
        legacy = {"id": "m9", "text": "Old memory", "created": 0}
        store.items.append(legacy)
        from merope.memory import source_of
        self.assertEqual(source_of(legacy), "told")


# ================================================================================================ style
class Style(unittest.TestCase):
    def test_detection(self):
        d = learn.detect_style
        self.assertEqual(d("From now on keep it short and no bullet points please"),
                         [("length", "short", True), ("format", "no_lists", True)])
        self.assertEqual(d("shorter"), [("length", "short", False)])
        self.assertEqual(d("talk slower"), [("pace", "slower", False)])
        self.assertEqual(d("your answers are too long"), [("length", "short", True)])
        self.assertEqual(d("less formal please"), [("tone", "casual", False)])
        self.assertEqual(d("more detail"), [("length", "detailed", False)])
        self.assertEqual(d("stop apologizing"), [("filler", "no_filler", True)])
        # a task, not feedback about Merope's answers
        self.assertEqual(d("write a shorter version of the long email to my landlord about the heating please"), [])
        self.assertEqual(d("what time is it"), [])

    def test_profile_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            st = learn.StyleProfile(Path(tmp) / "style.json")
            now = 1000.0
            self.assertEqual(st.observe("shorter", now), [])                  # one bare cue only counts
            self.assertEqual(st.observe("shorter please", now + 60), [("length", "short", "noticed")])
            self.assertEqual(st.observe("don't use bullet points", now + 70), [("format", "no_lists", "said")])
            self.assertEqual(st.observe("more detail", now + 80), [])          # one opposite cue: not yet
            self.assertEqual(st.rules["length"]["value"], "short")
            self.assertEqual(st.observe("more detail", now + 90), [("length", "detailed", "noticed")])
            self.assertEqual(st.observe("from now on talk slower", now + 100), [("pace", "slower", "said")])
            line = st.prompt_line()
            self.assertTrue(line.startswith("Answer style the user asked for:"))
            self.assertIn("no bullet points", line)
            self.assertLess(len(line), 200)
            self.assertNotIn("\n", line)
            # persisted
            st2 = learn.StyleProfile(Path(tmp) / "style.json")
            self.assertEqual([c["label"] for c in st2.chips()], ["More detail", "No bullet points", "Speak slower"])
            self.assertEqual(st2.chips()[0]["origin"], "noticed")
            st2.remove("pace")
            self.assertNotIn("pace", learn.StyleProfile(Path(tmp) / "style.json").rules)
            st2.reset()
            self.assertEqual(st2.prompt_line(), "")
            # cues older than the window don't add up
            self.assertEqual(st2.observe("shorter", now), [])
            self.assertEqual(st2.observe("shorter", now + learn.STYLE_WINDOW_S + 10), [])

    def test_turns_feed_style(self):
        app, store, lr, clock = make()
        turn(lr, 1, "Please stop using bullet points")
        self.assertEqual(lr.prompt_line(), "Answer style the user asked for: no bullet points or lists.")
        turn(lr, 2, "shorter", source="app")    # not the user's words
        self.assertNotIn("length", lr.style.rules)


# ================================================================================================ profile / context
class ProfileContext(unittest.TestCase):
    def test_profile(self):
        app, store, lr, clock = make()
        store.add("Goes by Ana", category="identity")
        store.add("Partner is called Sam", category="person", source="learned")
        store.add("Works as a product designer at a studio in Berlin", category="work")
        store.add("Is building a voice app called Merope", category="project", source="learned")
        store.add("Prefers metric units", category="preference")
        store.add("Run npm ci first", category="project", source="agent")
        eff, auto, used = lr.profile_fields()
        self.assertEqual(eff["name"], "Ana")
        self.assertIn("product designer", eff["role"])
        self.assertIn("Merope", eff["projects"])
        self.assertNotIn("npm", eff["projects"])
        self.assertEqual(eff["preferences"], "Prefers metric units")
        text = lr.profile_text()
        self.assertTrue(text.startswith("Name: Ana | Role: "))
        lr.set_profile_field("role", "Design lead")
        self.assertEqual(lr.profile_fields()[0]["role"], "Design lead")
        lr.set_profile_field("role", None)
        self.assertIn("product designer", lr.profile_fields()[0]["role"])
        for i in range(30):
            store.add(f"Works on client project number {i} with a long description of tools and people {i * 7}",
                      category="project")
        self.assertLessEqual(len(lr.profile_text()), learn.PROFILE_CHARS)

    def test_context_caps_and_recent(self):
        app, store, lr, clock = make(provider=False)
        for i in range(60):
            store.add(f"Fact number {i} about a hobby, a tool and a place they like to visit often {i * 13}",
                      category=["work", "project", "preference", "interest"][i % 4])
        lr.set_profile_field("name", "Ana")
        for n in range(6):
            clock.advance(600)
            turn(lr, n, f"earlier question {n} " + "x" * 200, reply="earlier reply " + "y" * 300)
        app.history = [{"role": "user", "content": f"earlier question 5 {'x' * 200}"},
                       {"role": "assistant", "content": "..."}]
        ctx = lr.context("tell me about the tool")
        self.assertLessEqual(len(ctx), learn.CONTEXT_TOTAL)
        self.assertIn("[About the user] Name: Ana", ctx)
        self.assertIn("[What you remember about the user]", ctx)
        self.assertIn("[Recent conversations with the user, earlier sessions]", ctx)
        self.assertIn("earlier question 4", ctx)
        self.assertNotIn("earlier question 5", ctx)      # already in this session's history
        self.assertNotIn("earlier question 1", ctx)      # only the last RECENT_N
        # no recent ones once they're old
        clock.advance(learn.RECENT_MAX_AGE_S + 1)
        self.assertNotIn("Recent conversations", lr.context("x") or "")
        # empty memory -> no context at all
        app2, store2, lr2, _ = make()
        self.assertIsNone(lr2.context("hello"))

    def test_relevant_agent_notes_need_overlap(self):
        store = FakeMemoryStore(sample=False)
        store.add("Export Figma frames with the REST API", source="agent")
        store.add("Likes tea", source="told")
        self.assertEqual([m["text"] for m in store.relevant("what's for dinner")], ["Likes tea"])
        self.assertIn("Export Figma frames with the REST API",
                      [m["text"] for m in store.relevant("export these figma frames")])


# ================================================================================================ agents / interview
class AgentsInterview(unittest.TestCase):
    def test_agent_notes_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "learned.json"
            p.write_text(json.dumps(["Use the REST API for Figma exports", "api key is sk-live-abcdef0123456789xyz",
                                     "use the rest api for figma exports", "ok"]), encoding="utf-8")
            app, store, lr, clock = make(learned_path=p)
            self.assertEqual(lr.import_agent_notes(), 1)
            m = store.items[0]
            self.assertEqual((m["source"], m["category"]), ("agent", "howto"))
            self.assertEqual(lr.import_agent_notes(), 0)              # unchanged file
            store.remove(m["id"])
            lr.forgot(m)
            self.assertEqual(lr.import_agent_notes(force=True), 0)    # forgotten stays forgotten
            self.assertEqual(store.items, [])
            lr.import_agent_notes()  # no-op
            # missing file is fine
            app, store, lr, clock = make(learned_path=Path(tmp) / "nope.json")
            self.assertEqual(lr.import_agent_notes(), 0)

    def test_interview(self):
        app, store, lr, clock = make()
        st = lr.interview_start("typed")
        self.assertEqual((st["active"], st["step"], st["count"]), (True, 0, 4))
        self.assertEqual(st["question"], "What should I call you?")
        lr.interview_answer("Ana")
        lr.interview_answer("")                       # skipped
        lr.interview_answer("Learning Portuguese for a trip")
        st = lr.interview_answer("Short and quick please.")
        self.assertFalse(st["active"])
        texts = [m["text"] for m in store.items]
        self.assertEqual(texts, ["Wants to be called Ana", "Currently working on: Learning Portuguese for a trip",
                                 "Answer preference: Short and quick please"])
        self.assertTrue(all(m["source"] == "told" for m in store.items))
        self.assertEqual(lr.profile_fields()[0]["name"], "Ana")
        self.assertEqual(lr.style.rules["length"]["value"], "short")

    def test_voice_interview(self):
        app, store, lr, clock = make(provider=False)
        lr.interview_start("voice")
        self.assertTrue(app.spoken[0].startswith("Four quick questions about you. What should I call you?"))
        self.assertIn("What should I call you?", lr.context("Ana"))
        turn(lr, 1, "Call me Ana", reply="Nice to meet you, Ana.")
        self.assertEqual(lr.interview["step"], 1)
        self.assertEqual(app.spoken[-1], "What do you do?")
        self.assertEqual(store.items[0]["text"], "Wants to be called Call me Ana")
        lr.interview_stop()
        turn(lr, 2, "What's the time")
        self.assertEqual(lr.interview["step"], 1)

    def test_forget_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "learned.json"
            p.write_text(json.dumps(["Use the REST API for Figma exports"]), encoding="utf-8")
            app, store, lr, clock = make(data_dir=Path(tmp), learned_path=p)
            lr.import_agent_notes()
            store.add("Likes tea")
            lr.set_profile_field("name", "Ana")
            turn(lr, 1, "From now on keep it short")
            self.assertTrue((Path(tmp) / "style.json").exists())
            lr.forget_all()
            self.assertEqual(store.items, [])
            self.assertEqual(lr.style.rules, {})
            self.assertEqual(lr.recent, [])
            self.assertEqual(lr.profile_fields()[0]["name"], "")
            self.assertEqual(lr.import_agent_notes(force=True), 0)
            state = json.loads((Path(tmp) / "learn.json").read_text(encoding="utf-8"))
            self.assertEqual(state["recent"], [])
            # a fresh learner reads the state back
            lr2 = Learner(app, store, data_dir=Path(tmp), clock=clock, threaded=False, learned_path=p)
            self.assertEqual(lr2.import_agent_notes(force=True), 0)


# ================================================================================================ the page backend
class Backend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from merope.ui import make_qt_app
        cls.qt = make_qt_app()

    def test_backend(self):
        import copy

        from merope.ui.memory_backend import MemoryBackend
        from merope.ui.preview import DEFAULT_CFG, StubApp
        app = StubApp(copy.deepcopy(DEFAULT_CFG))
        store = FakeMemoryStore(sample=False)
        store.add("Goes by Ana", source="told", category="identity")
        store.add("Uses Figma", source="learned", category="tool")
        store.add("Run npm ci first", source="agent", category="howto")
        b = MemoryBackend(app, store)
        self.assertEqual(b.counts, {"all": 3, "told": 1, "learned": 1, "agent": 1})
        b.setFilter("learned")
        self.assertEqual(b.items.count, 1)
        self.assertEqual(b.items.get(0)["sourceLabel"], "Learned")
        r = b.edit(b.items.get(0)["id"], "Uses Figma and Linear")
        self.assertTrue(r["ok"])
        self.assertEqual(b.items.count, 0)                  # edited -> it's the user's now (told)
        b.setFilter("told")
        self.assertEqual(b.items.count, 2)
        self.assertFalse(b.edit("m99", "x y z")["ok"])
        self.assertEqual(b.profile[0]["value"], "Ana")
        b.setProfile("role", "Designer")
        self.assertTrue(b.profile[1]["edited"])
        self.assertIn("Role: Designer", b.profileText)
        b.resetProfile("role")
        self.assertFalse(b.profile[1]["edited"])
        b.learner.style.observe("from now on no bullet points")
        b.refresh()
        self.assertEqual([c["label"] for c in b.styleChips], ["No bullet points"])
        b.removeStyle("format")
        self.assertEqual(b.styleChips, [])
        b.setLearning(False)
        self.assertFalse(app.cfg["memory"]["auto_learn"])
        self.assertFalse(b.learning)
        self.assertIn("paused", b.learnNote)
        b.setLearning(True)
        b.startInterview("typed")
        self.assertTrue(b.interview["active"])
        b.answerInterview("Ana")
        self.assertEqual(b.interview["step"], 1)
        b.stopInterview()
        self.assertFalse(b.interview["active"])
        agent = next(m for m in store.items if m["source"] == "agent")
        self.assertTrue(b.remove(agent["id"]))
        self.assertIn(agent["text"], b.learner.agent_ignored)
        b.clear()
        self.assertEqual(b.total, 0)


if __name__ == "__main__":
    unittest.main()
