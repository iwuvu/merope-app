"""Watch me and learn (merope/teach.py) + skill versions/rollback (merope/skills.py). Fakes only: no hooks, no real
input, no model, nothing sent.

    .venv\\Scripts\\python -m unittest tests.test_learn_demo -v
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import skills  # noqa: E402
from merope import takeover as T  # noqa: E402
from merope import teach  # noqa: E402
from merope.fx_halo import pill_text  # noqa: E402

SKILL_REPLY = """---
name: send-whatsapp-text
description: Send a WhatsApp text to a contact
title: send a WhatsApp text
---

## When to use
The user asks to text someone on WhatsApp.

## Fill in
- {contact}: who to send to
- {message}: the text

## Preferred route
Screen steps below (no API known)

## Steps
1. Click 'Search' and type {contact}
2. Click the chat, type hello there friend
3. Press Enter
"""


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class FakeBlocker:
    def __init__(self):
        self.on_user, self.leading, self.stopped = None, False, False

    def stop(self):
        self.stopped = True


class RecFx:
    def __init__(self):
        self.cmds = []

    def send(self, **cmd):
        self.cmds.append(cmd)


class FakeApp:
    def __init__(self):
        self.fx = RecFx()
        self.said = []

    def speak(self, text):
        self.said.append(text)


ELEMS = {(10, 10): {"name": "Search", "role": "Edit", "automation_id": "search"},
         (50, 50): {"name": "Ahmed", "role": "ListItem", "automation_id": ""},
         (900, 5): {"name": "Done", "role": "Button", "automation_id": "QGuiApplication.Island.Done"}}


def make_lead(clock):
    w = T.TakeoverWatch(clock=clock, locate=lambda x, y: ELEMS.get((x, y), {}), focused=lambda: {})
    return T.Lead(w, FakeBlocker(), "whatsapp text")


def user_does(lead, clock, typed="Ahmed"):
    feed = lead.blocker.on_user
    for x, y in ((10, 10),):
        clock.t += 0.5
        feed(kind="mouse_down", x=x, y=y)
        feed(kind="mouse_up", x=x, y=y)
    for ch in typed:
        clock.t += 0.1
        feed(kind="key_down", key=ch)
        feed(kind="key_up", key=ch)
    clock.t += 0.5
    feed(kind="mouse_down", x=50, y=50)
    feed(kind="mouse_up", x=50, y=50)
    clock.t += 0.5
    feed(kind="mouse_down", x=900, y=5)        # the Done button on Merope's own card
    feed(kind="mouse_up", x=900, y=5)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.sk = self.data / "skills"

    def tearDown(self):
        self.tmp.cleanup()


class TestWatch(Base):
    def test_done_records_and_saves_a_watch_demo(self):
        clock, app = Clock(), FakeApp()
        holder = {}

        def factory(goal):
            holder["lead"] = make_lead(clock)
            return holder["lead"]

        def ask(q, opts, cancelled):
            self.assertIn("done", q.lower())
            self.assertEqual(opts, [teach.DONE])
            user_does(holder["lead"], clock)
            return "Done"

        path, line = teach.record(app, "send a whatsapp text", lead_factory=factory, ask_fn=ask, clock=clock,
                                  data=self.data)
        self.assertEqual(line, "")
        demo = json.loads(Path(path).read_text(encoding="utf-8"))
        self.assertEqual(demo["source"], "watch")
        self.assertNotIn("Done", json.dumps(demo["events"]))          # Merope's own card is never a step
        self.assertIn("Ahmed", demo["summary"])
        halos = [c for c in app.fx.cmds if c.get("op") == "halo"]
        self.assertEqual(halos[0]["label"], teach.WATCH_LABEL)
        self.assertFalse(halos[-1]["on"])
        self.assertTrue(holder["lead"].blocker.stopped)

    def test_esc_stops_the_recording(self):
        clock = Clock()
        holder = {}

        def factory(goal):
            holder["lead"] = make_lead(clock)
            return holder["lead"]

        def ask(q, opts, cancelled):
            user_does(holder["lead"], clock)
            self.assertFalse(cancelled())
            holder["lead"].blocker.on_user(kind="key_down", key="Escape")
            self.assertTrue(cancelled())
            return None

        path, _ = teach.record(FakeApp(), "x", lead_factory=factory, ask_fn=ask, clock=clock, data=self.data)
        self.assertIsNotNone(path)
        self.assertNotIn("Escape", Path(path).read_text(encoding="utf-8"))

    def test_ten_minutes_max(self):
        clock = Clock()
        holder = {}

        def factory(goal):
            holder["lead"] = make_lead(clock)
            return holder["lead"]

        def ask(q, opts, cancelled):
            user_does(holder["lead"], clock)
            clock.t += teach.MAX_S
            self.assertTrue(cancelled())
            return None

        path, _ = teach.record(FakeApp(), "x", lead_factory=factory, ask_fn=ask, clock=clock, data=self.data)
        self.assertIsNotNone(path)

    def test_nothing_done_or_no_hook(self):
        clock = Clock()
        path, line = teach.record(FakeApp(), "x", lead_factory=lambda g: make_lead(clock),
                                  ask_fn=lambda q, o, c: "Done", clock=clock, data=self.data)
        self.assertIsNone(path)
        self.assertIn("didn't do anything", line)

        def boom(goal):
            raise OSError("no tap")
        path, line = teach.record(FakeApp(), "x", lead_factory=boom, ask_fn=lambda q, o, c: "Done", data=self.data)
        self.assertIsNone(path)
        self.assertIn("permission", line)

    def test_pill_has_one_esc(self):
        self.assertEqual(pill_text(teach.WATCH_LABEL), teach.WATCH_LABEL)
        self.assertEqual(pill_text(T.LEAD_LABEL), T.LEAD_LABEL + " · Esc to stop")


def demo_file(data, text="hello there friend"):
    evs = [{"t": 0.0, "kind": "mouse_down", "x": 10, "y": 10, "button": "left",
            "element": {"name": "Search", "role": "Edit", "automation_id": "search"}},
           {"t": 0.1, "kind": "mouse_up", "x": 10, "y": 10, "button": "left"}]
    t = 0.2
    for ch in text:
        evs.append({"t": t, "kind": "key_down", "x": 0, "y": 0, "key": " " if ch == " " else ch,
                    "element": {"name": "Search", "role": "Edit"}})
        evs.append({"t": t + 0.01, "kind": "key_up", "x": 0, "y": 0, "key": ch})
        t += 0.05
    evs.append({"t": t, "kind": "key_down", "x": 0, "y": 0, "key": "Enter", "element": {"name": "Search",
                                                                                        "role": "Edit"}})
    return T.save_demo("whatsapp-send_text", evs, data / "demos")


class FakeCaps:
    def match(self, text, limit=4):
        return [{"kind": "mcp", "server": "whatsapp", "tool": "send_message", "desc": "send a text"}] \
            if "whatsapp" in text.lower() else []

    @staticmethod
    def line_for(e):
        return f"{e['server']}.{e['tool']} — {e['desc']}"


class TestLearn(Base):
    def test_steps_and_prompt(self):
        demo = json.loads(Path(demo_file(self.data)).read_text(encoding="utf-8"))
        lines, values = teach.steps_of(demo)
        self.assertTrue(lines[0].startswith("1. click 'Search'"))
        self.assertEqual(values[0]["value"], "hello there friend")
        prompt = teach.learn_text(demo, ["whatsapp.send_message — send a text"])
        self.assertIn("whatsapp.send_message", prompt)
        self.assertIn("{search}", prompt)

    def test_learn_placeholders_and_when_to_use(self):
        demo = json.loads(Path(demo_file(self.data)).read_text(encoding="utf-8"))
        seen = {}

        def model(system, text):
            seen["system"], seen["text"] = system, text
            return "```markdown\n" + SKILL_REPLY + "```"
        d = teach.learn(model, demo, ["whatsapp.send_message — send a text"])
        self.assertIn("placeholders", seen["system"])
        self.assertEqual(d["name"], "send-whatsapp-text")
        self.assertEqual(d["title"], "send a WhatsApp text")
        self.assertNotIn("hello there friend", d["body"])                 # a typed literal -> placeholder
        self.assertIn("{search}", d["body"])
        self.assertEqual(d["params"], ["contact", "message", "search"])
        self.assertIn("## When to use", d["body"])
        self.assertIsNone(teach.parse_skill("I can't"))
        d2 = teach.parse_skill(SKILL_REPLY.replace("## When to use\nThe user asks to text someone on WhatsApp.\n", ""))
        self.assertTrue(d2["body"].startswith("## When to use"))

    def test_routes_from_capabilities(self):
        app = FakeApp()
        app.capabilities = FakeCaps()
        self.assertEqual(teach.routes_for(app, "whatsapp-send_text"), ["whatsapp.send_message — send a text"])
        self.assertEqual(teach.routes_for(FakeApp(), "x"), [])


class TestOfferOutbox(Base):
    def test_yes_saves_no_declines_cancel_keeps(self):
        app = FakeApp()
        demo = demo_file(self.data)
        entry = teach.queue(demo, self.data)
        calls = []

        def model(s, t):
            calls.append(1)
            return SKILL_REPLY
        # cancelled: the draft is kept, the entry stays for the next start
        r = teach.process(app, entry, complete=model, ask_fn=lambda q, o, c: None, data=self.data)
        self.assertIn("ask again", r)
        e = json.loads(entry.read_text(encoding="utf-8"))
        self.assertEqual(e["state"], "ask")
        # the next start: no second model call, the question again
        asked = []

        def yes(q, o, c):
            asked.append(q)
            return "Save"
        out = teach.retry_outbox(app, self.data, complete=model, ask_fn=yes)
        self.assertEqual(len(calls), 1)
        self.assertEqual(asked, ["I learned 'send a WhatsApp text' — save it?"])
        self.assertTrue(out[0].startswith("ok: created"))
        self.assertFalse(entry.exists())
        self.assertIn("send-whatsapp-text", skills.view("send-whatsapp-text", self.sk, touch=False))
        self.assertEqual(skills.info("send-whatsapp-text", self.sk)["source"], "demo")
        self.assertTrue(app.said[-1].startswith("Saved."))
        self.assertEqual(teach.unlearned(self.data), [])                  # not offered again

        demo2 = demo_file(self.data, "bye now")
        entry2 = teach.queue(demo2, self.data)
        q2 = []
        r = teach.process(app, entry2, complete=model, ask_fn=lambda q, o, c: q2.append(q) or "No", data=self.data)
        self.assertIn("update", q2[0])                                      # same name exists
        self.assertIn("nothing was kept", r)
        self.assertFalse(entry2.exists())
        self.assertEqual(skills.versions("send-whatsapp-text", self.sk), [])

    def test_model_down_keeps_entry_and_gives_up_after_max(self):
        app = FakeApp()
        entry = teach.queue(demo_file(self.data), self.data)

        def down(s, t):
            raise RuntimeError("no model configured")
        r = teach.process(app, entry, complete=down, ask_fn=lambda q, o, c: "Save", data=self.data)
        self.assertIn("try again", r)
        self.assertTrue(entry.exists())
        for _ in range(teach.MAX_TRIES + 1):
            teach.retry_outbox(app, self.data, complete=down, ask_fn=lambda q, o, c: "Save")
        self.assertFalse(entry.exists())

    def test_learn_demo_tool_list_and_latest(self):
        app = FakeApp()
        fn = teach.learn_demo_tool(app, self.data, background=False)
        self.assertIn("No saved", fn({"demo": "list"}, {}))
        demo_file(self.data)
        self.assertIn("whatsapp-send_text", fn({"demo": "list"}, {}))
        self.assertIn("Learning from", fn({}, {}))
        self.assertEqual(len(list((self.data / "pending" / "learn").glob("*.json"))), 1)


class TestVersions(Base):
    def test_patch_keeps_old_and_rollback(self):
        self.assertTrue(skills.create("notepad-save", "Save a file in Notepad", "## Steps\n1. Press Ctrl+S\n2. Type "
                                      "the name and press Enter", "Merope", self.sk).startswith("ok"))
        self.assertEqual(skills.versions("notepad-save", self.sk), [])
        self.assertTrue(skills.patch("notepad-save", "Press Ctrl+S", "Press Ctrl+Shift+S", self.sk).startswith("ok"))
        vs = skills.versions("notepad-save", self.sk)
        self.assertEqual(len(vs), 1)
        self.assertEqual(vs[0]["by"], "merope")
        # the user edits it by hand: the next write keeps that version as theirs
        f = self.sk / "notepad-save" / "SKILL.md"
        f.write_text(f.read_text(encoding="utf-8") + "\n3. Done\n", encoding="utf-8")
        later = time.time() + 5
        os.utime(f, (later, later))
        time.sleep(1.1)       # a new version stamp
        skills.patch("notepad-save", "3. Done", "3. Close Notepad", self.sk)
        vs = skills.versions("notepad-save", self.sk)
        self.assertEqual([v["by"] for v in vs], ["user", "merope"])
        tool = skills.tool_fn(self.sk)
        self.assertIn("(by user)", tool({"op": "versions", "name": "notepad-save"}, {}))
        r = tool({"op": "rollback", "name": "notepad-save"}, {})
        self.assertTrue(r.startswith("ok"), r)
        self.assertIn("3. Done", f.read_text(encoding="utf-8"))
        r = tool({"op": "rollback", "name": "notepad-save", "version": vs[1]["id"]}, {})
        self.assertTrue(r.startswith("ok"), r)
        self.assertIn("1. Press Ctrl+S\n", f.read_text(encoding="utf-8"))
        self.assertNotIn("versions/", skills.view("notepad-save", self.sk, touch=False))
        self.assertIn("error", tool({"op": "rollback", "name": "nope"}, {}))

    def test_lf_on_disk(self):
        skills.put("lf-check", "Check line endings", "## Steps\n1. one step here\n2. another step here", "", self.sk)
        self.assertNotIn(b"\r\n", (self.sk / "lf-check" / "SKILL.md").read_bytes())


class TestReplay(Base):
    def setUp(self):
        super().setUp()
        d = teach.parse_skill(SKILL_REPLY)
        skills.put(d["name"], d["description"], d["body"], "merope", self.sk,
                   extra={"source": "demo", "params": d["params"], "title": d["title"]})
        skills.put("comparing-products", "Compare two products by price and reviews",
                   "## Steps\n1. Search both\n2. Make a table of price and reviews", "", self.sk)

    def test_matching_and_context(self):
        self.assertEqual(teach.matching("send a whatsapp text to Ahmed saying hi", self.sk)["name"],
                         "send-whatsapp-text")
        self.assertIsNone(teach.matching("what's the weather", self.sk))
        self.assertIsNone(teach.matching("compare products", self.sk))     # not a taught skill
        self.assertIn("op run", teach.context_line("text Ahmed on whatsapp: send hi", self.sk))
        self.assertIn("watch_me", teach.context_line("watch me, let me show you how I do this"))
        self.assertIsNone(teach.context_line("hello", self.sk))

    def test_run_fills_placeholders(self):
        out = teach.run_text("send-whatsapp-text", {"contact": "Ahmed"}, self.sk)
        self.assertIn("type Ahmed", out)
        self.assertIn("- contact = Ahmed: who to send to", out)
        self.assertIn("Still missing: {message}", out)
        self.assertIn("ask_user", out)
        out = skills.tool_fn(self.sk)({"op": "run", "name": "send-whatsapp-text",
                                       "params": {"contact": "A", "message": "m"}}, {})
        self.assertNotIn("Still missing", out)
        self.assertTrue(out.startswith("Do the skill"))


if __name__ == "__main__":
    unittest.main()
