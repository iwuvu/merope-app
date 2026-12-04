"""Zero-token replay of learned skills (merope/skill_replay.py): compile a demo to a plan, run it through the
O-H-V-A-C gate on a fake platform, fall back to the model at the first failing step. Fakes only: no hooks, no real
input, no screen, no model; every name and message is made up.

    .venv\\Scripts\\python -m unittest tests.test_skill_replay -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import skill_hygiene as H  # noqa: E402
from merope import skill_replay as R  # noqa: E402
from merope import skills, teach  # noqa: E402
from merope import takeover as T  # noqa: E402
from merope.plat.base import Element, Window  # noqa: E402

SEARCH = {"name": "Search", "role": "Edit", "automation_id": "search"}
COMPOSE = {"name": "Type a message", "role": "Edit", "automation_id": "compose"}
DRAFT = {"name": "send-chat-message", "title": "send a chat message", "description": "Send a chat message to a contact",
         "params": ["contact", "message"]}
BODY = ("## When to use\nSend a chat message.\n\n## Fill in\n- {contact}: who\n- {message}: the text\n\n## Steps\n"
        "1. Search {contact}\n2. Open the chat\n3. Type {message} and press Enter\n")


def events(who="Nadia K", text="see you at noon", coords_only=False):
    out, t = [], [0.0]

    def add(**e):
        t[0] += 0.2
        e["t"] = round(t[0], 3)
        out.append(e)

    def click(x, y, el):
        add(kind="mouse_down", x=x, y=y, button="left", element=el)
        add(kind="mouse_up", x=x, y=y, button="left", element=el)

    def typing(s, el):
        for ch in s:
            k = "space" if ch == " " else ch
            add(kind="key_down", key=k, element=el)
            add(kind="key_up", key=k, element=el)
    if coords_only:
        for x in (100, 200, 300):
            click(x, x, {})
        return out
    click(10, 10, SEARCH)
    typing(who, SEARCH)
    click(50, 50, {"name": who, "role": "ListItem"})
    click(60, 600, COMPOSE)
    typing(text, COMPOSE)
    add(kind="key_down", key="Enter", element=COMPOSE)
    add(kind="key_up", key="Enter", element=COMPOSE)
    return out


class FakePlat:
    """merope.plat's accessibility + keys, on a made-up chat app. `screen` changes when something really happens."""

    def __init__(self, contacts=("Nadia K", "Omar Z")):
        self.els = {("Edit", "Search"): Element("e1", "Search", "Edit", (0, 0, 200, 30)),
                    ("Edit", "Type a message"): Element("e2", "Type a message", "Edit", (0, 600, 400, 30))}
        for i, c in enumerate(contacts):
            self.els[("ListItem", c)] = Element(f"c{i}", c, "ListItem", (0, 60 + 40 * i, 200, 36))
        self.log, self.screen, self.dead, self.sent = [], 0, set(), []

    def ax_find(self, name=None, role=None, window=None, contains=False):
        return [e for (r, n), e in self.els.items() if (name is None or n == name) and (role is None or r == role)]

    def ax_invoke(self, el):
        self.log.append(("invoke", el.name))
        if el.name not in self.dead:
            self.screen += 1
        return "invoke"

    def ax_set_value(self, el, text):
        self.log.append(("set", el.name, text))
        el.value = text
        self.screen += 1
        return True

    def ax_text(self, el):
        return el.value

    def press_combo(self, combo):
        self.log.append(("key", combo))
        box = self.els[("Edit", "Type a message")]
        if combo.lower() == "enter" and box.value:
            self.sent.append(box.value)
            box.value = ""
            self.screen += 1
        return True

    def type_text(self, text):
        self.log.append(("type", text))
        self.screen += 1
        return len(text)

    def foreground(self):
        return Window(handle=1, title="Chat", app="chat.exe", pid=9, rect=(0, 0, 800, 700))


def motor_for(fp):
    return R.PlatMotor(fp, grab=lambda roi: [[fp.screen * 50 % 250]], sleep=lambda s: None)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.sk = self.data / "skills"
        self.permits = self.data / "permits"
        demo_path = T.save_demo("send a chat message", events(), self.data / "demos")
        self.demo_path = demo_path
        self.demo = json.loads(demo_path.read_text(encoding="utf-8"))
        self.plan = R.compile_plan(self.demo, DRAFT)

    def tearDown(self):
        self.tmp.cleanup()

    def run_plan(self, fp, params=None, ans="Yes", **kw):
        asked = []

        def ask(q, o):
            asked.append(q)
            return ans
        out = R.replay(self.plan, params or {"contact": "Nadia K", "message": "see you at noon"}, motor_for(fp),
                       ask=ask, permit_dir=self.permits, sleep=lambda s: None, **kw)
        return out, asked


class TestCompile(Base):
    def test_concrete_demo_compiles_with_named_blanks(self):
        p = self.plan
        self.assertIsNotNone(p)
        self.assertEqual(p["blanks"], ["contact", "message"])
        says = [s["say"] for s in p["steps"]]
        self.assertEqual(says, ["fill 'Search' with {contact}", "press '{contact}'",
                                "fill 'Type a message' with {message}", "press Enter"])   # clicks into fields pruned
        self.assertTrue(p["steps"][-1]["commit"])                  # Enter in a "send" skill needs the user's OK
        self.assertFalse(any(s["commit"] for s in p["steps"][:-1]))
        self.assertNotIn("see you at noon", json.dumps(p))           # typed values never stored
        self.assertNotIn("Nadia K", json.dumps(p))
        self.assertEqual(p["platform"], "windows" if sys.platform != "darwin" else "macos")

    def test_coordinate_clicks_are_not_compiled(self):
        demo = json.loads(T.save_demo("click around", events(coords_only=True), self.data / "d2")
                          .read_text(encoding="utf-8"))
        self.assertIsNone(R.compile_plan(demo, {"name": "click-around", "params": []}))

    def test_offer_saves_skill_and_plan_and_lf(self):
        ans = teach.offer(None, {**DRAFT, "body": BODY}, self.demo_path, ask_fn=lambda q, o, c: "Save",
                          data=self.data)
        self.assertTrue(ans.startswith("ok"))
        plan = R.load_plan("send-chat-message", self.sk)
        self.assertEqual(len(plan["steps"]), 4)
        self.assertNotIn(b"\r\n", (self.sk / "send-chat-message" / R.PLAN).read_bytes())
        self.assertEqual(H.get(self.sk).stats("send-chat-message")["demo_steps"], 4)
        R.save_plan("send-chat-message", plan, self.sk)             # the old one is kept as a version
        self.assertEqual(len(list((self.sk / "send-chat-message" / "versions").glob("*-replay.json"))), 1)
        self.assertEqual(skills.versions("send-chat-message", self.sk), [])   # SKILL.md versions are unaffected


class TestReplay(Base):
    def test_all_steps_run_checked_without_the_model(self):
        fp = FakePlat()
        out, asked = self.run_plan(fp)
        self.assertTrue(out.ok, out.why)
        self.assertEqual(out.done, 4)
        self.assertEqual(fp.sent, ["see you at noon"])
        self.assertEqual(fp.log[1], ("invoke", "Nadia K"))           # the blank filled the click target too
        self.assertEqual(asked, ["Go ahead and press Enter?"])
        self.assertEqual(out.tokens_saved, 4 * R.STEP_TOKENS)

    def test_missing_target_stops_before_acting_and_hands_over(self):
        fp = FakePlat(contacts=("Omar Z",))
        out, _ = self.run_plan(fp)
        self.assertFalse(out.ok)
        self.assertEqual((out.failed_at, out.done, out.phase), (2, 1, "before"))
        self.assertIn("not found", out.why)
        self.assertEqual(fp.sent, [])
        self.assertEqual(fp.log, [("set", "Search", "Nadia K")])     # nothing after the failing step

    def test_no_visible_change_is_unconfirmed(self):
        fp = FakePlat()
        fp.dead.add("Nadia K")
        out, _ = self.run_plan(fp)
        self.assertEqual((out.failed_at, out.phase), (2, "after"))
        self.assertIn("couldn't see it change", out.why)

    def test_disabled_control_is_refused(self):
        fp = FakePlat()
        fp.els[("ListItem", "Nadia K")].enabled = False
        out, _ = self.run_plan(fp)
        self.assertEqual((out.failed_at, out.phase), (2, "before"))
        self.assertIn("disabled", out.why)

    def test_no_to_the_send_sends_nothing(self):
        fp = FakePlat()
        out, asked = self.run_plan(fp, ans="No")
        self.assertEqual((out.failed_at, out.phase, out.done), (4, "declined", 3))
        self.assertEqual(fp.sent, [])
        self.assertNotIn(("key", "enter"), fp.log)

    def test_never_list_cancel_and_take_over_stop(self):
        out, _ = self.run_plan(FakePlat(), never=lambda: "Terminal is on the never-list")
        self.assertEqual(out.phase, "blocked")
        out, _ = self.run_plan(FakePlat(), cancelled=lambda: True)
        self.assertEqual(out.phase, "cancelled")
        out, _ = self.run_plan(FakePlat(), user_leads=lambda: True)
        self.assertEqual(out.phase, "user")

    def test_missing_blank_is_not_guessed(self):
        out, _ = self.run_plan(FakePlat(), params={"contact": "Nadia K"})
        self.assertEqual(out.phase, "blanks")
        self.assertIn("{message}", out.why)


class TestRunOp(Base):
    def setUp(self):
        super().setUp()
        skills.put("send-chat-message", DRAFT["description"], BODY, "merope", self.sk,
                   extra={"source": "demo", "params": ["contact", "message"], "title": DRAFT["title"]})
        R.save_plan("send-chat-message", self.plan, self.sk)
        self.hy = H.Hygiene(self.sk)

    def op(self, fp, params, ans="Yes", **kw):
        return R.run_op("send-chat-message", params, self.sk, motor=motor_for(fp), ask=lambda q, o: ans,
                        never=lambda: None, permit_dir=self.permits, hygiene=self.hy, user_leads=lambda: False, **kw)

    def test_done_records_a_run_and_tokens_saved(self):
        fp = FakePlat()
        res = self.op(fp, {"contact": "Nadia K", "message": "see you at noon"})
        self.assertTrue(res.startswith("Done:"), res)
        st = self.hy.stats("send-chat-message")
        self.assertEqual((st["runs"], st["ok"], st["screen_runs"]), (1, 1, 1))
        self.assertGreater(st["tokens_saved"], 4 * R.STEP_TOKENS)     # + the skill text the model didn't read

    def test_failure_hands_the_model_the_rest_only(self):
        fp = FakePlat(contacts=("Omar Z",))
        res = self.op(fp, {"contact": "Nadia K", "message": "see you at noon"})
        self.assertIn("I replayed steps 1-1", res)
        self.assertIn("Step 2 needs you", res)
        self.assertIn("2. press '{contact}'", res)
        self.assertNotIn("1. fill 'Search'", res.split("Recorded steps left:")[1].split("\n\n")[0])
        self.assertIn("Do the skill 'send-chat-message'", res)       # the skill text for the model
        st = self.hy.stats("send-chat-message")
        self.assertEqual((st["fail"], st["fails_in_row"], st["last_fail_step"]), (1, 1, 2))

    def test_missing_params_or_other_computer_use_the_model(self):
        res = self.op(FakePlat(), {"contact": "Nadia K"})
        self.assertIn("Still missing: {message}", res)
        self.assertEqual(self.hy.stats("send-chat-message"), {})
        plan = dict(self.plan, platform="linux")
        R.save_plan("send-chat-message", plan, self.sk)
        res = self.op(FakePlat(), {"contact": "Nadia K", "message": "hi"})
        self.assertTrue(res.startswith("Do the skill"))

    def test_declined_is_not_a_failure(self):
        res = self.op(FakePlat(), {"contact": "Nadia K", "message": "hi"}, ans="No")
        self.assertIn("Nothing was sent", res)
        st = self.hy.stats("send-chat-message")
        self.assertEqual((st.get("runs"), st.get("fail")), (0, 0))

    def test_skill_tool_run_uses_the_replay(self):
        called = {}

        def fake(name, params, base, **kw):
            called.update(name=name, params=params)
            return "Done: replayed"
        old = R.run_op
        R.run_op = fake
        try:
            res = skills.tool_fn(self.sk)({"op": "run", "name": "send-chat-message", "params": {"contact": "x"}}, {})
        finally:
            R.run_op = old
        self.assertEqual(res, "Done: replayed")
        self.assertEqual(called["params"], {"contact": "x"})


class TestRepairSplice(Base):
    def test_repair_from_a_demo_of_the_failing_step(self):
        R.save_plan("send-chat-message", self.plan, self.sk)
        ev, t = [], 0.0
        for k in ("ctrl", "k"):
            t += 0.1
            ev.append({"t": t, "kind": "key_down", "key": k, "element": COMPOSE})
        for k in ("k", "ctrl"):
            t += 0.1
            ev.append({"t": t, "kind": "key_up", "key": k, "element": COMPOSE})
        fix = T.save_demo("repair step 2", ev, self.data / "demos")
        res = R.repair_with_demo("send-chat-message", 2, fix, self.sk)
        self.assertTrue(res.startswith("ok"), res)
        plan = R.load_plan("send-chat-message", self.sk)
        self.assertEqual([s["say"] for s in plan["steps"]][1], "press ctrl+k")
        self.assertEqual(plan["repaired"], 1)
        self.assertEqual(len(plan["steps"]), 4)


if __name__ == "__main__":
    unittest.main()
