"""Face bus: fake signals -> one face.state (throttled, only on change), chat mirroring, approvals both ways,
and the whole thing over the real Orchestrator WebSocket. Every message is checked against the schema."""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ["MEROPE_NO_MOTOR"] = "1"

from merope import face_bus as fb  # noqa: E402
from merope import takeover  # noqa: E402
from merope.rpc import protocol as P  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Sink:
    def __init__(self, test):
        self.test = test
        self.msgs = []

    def __call__(self, method, params):
        errs = P.validate(P.make_notification(method, params))
        self.test.assertEqual(errs, [], f"{method} {params}")
        self.msgs.append((method, params))

    def of(self, method):
        return [p for m, p in self.msgs if m == method]


class FakeMixer:
    def __init__(self, samples):
        self.lock = threading.Lock()
        self.clips = [[samples, 0]]


class FakeSpeaker:
    def __init__(self):
        self.playing = False
        self.mixer = None
        self.line_words = []
        self.recent = []


class FakeCards:
    """The bits of ui.bridge.ConsentQueue the bus uses."""
    def __init__(self):
        self._waits = {}
        self.closed = []

    def close_card(self, rid, result):
        self.closed.append((rid, result))
        self._waits.pop(rid, None)


def make(test, connected=True, **kw):
    clock, sink, sp = Clock(), Sink(test), FakeSpeaker()
    state = {"on": connected}
    bus = fb.FaceBus(broadcast=sink, has_clients=lambda: state["on"], clock=clock, speaker=sp,
                     quiet_fn=kw.pop("quiet_fn", lambda: False), **kw)
    return bus, clock, sink, sp, state


class FaceBusTests(unittest.TestCase):
    def test_idle_then_listening_with_mic_level(self):
        bus, clock, sink, _, _ = make(self)
        self.assertEqual(bus.tick(), {"state": "idle"})
        bus.note_state("listening")
        bus.note_mic(np.full(480, 0.1, dtype=np.float32))
        clock.t += 0.05
        face = bus.tick()
        self.assertEqual(face["state"], "listening")
        self.assertAlmostEqual(face["mic"], 0.4, places=2)
        bus.note_mic((np.full(480, 0.2) * 32767).astype(np.int16))   # int16 blocks too
        clock.t += 0.05
        self.assertAlmostEqual(bus.tick()["mic"], 0.8, places=2)

    def test_only_on_change_and_at_most_30_hz(self):
        bus, clock, sink, _, _ = make(self)
        bus.tick()
        clock.t += 0.05
        self.assertIsNone(bus.tick(), "nothing changed: nothing sent")
        bus.note_state("speaking")
        self.assertEqual(bus.tick()["state"], "speaking")
        bus.note_state("thinking")
        clock.t += 0.005
        self.assertIsNone(bus.tick(), "changed, but within 1/30 s of the last send")
        clock.t += 0.03
        self.assertEqual(bus.tick()["state"], "thinking")
        self.assertEqual(len(sink.of("face.state")), 3)

    def test_zero_cost_without_a_shell(self):
        bus, clock, sink, _, conn = make(self, connected=False)
        bus.note_state("listening")
        bus.note_mic(np.ones(480, dtype=np.float32))
        bus.note_chat("user", turn=1, text="hello")
        self.assertIsNone(bus.tick())
        self.assertEqual(bus.mic, 0.0, "no RMS computed while nobody listens")
        self.assertEqual(sink.msgs, [])
        conn["on"] = True
        bus.client_connected()
        self.assertEqual(sink.of("face.state")[-1]["state"], "listening")

    def test_speaking_amp_and_word(self):
        bus, clock, sink, sp, _ = make(self)
        import time
        sp.playing = True
        sp.mixer = FakeMixer(np.full(2400, 0.2, dtype=np.float32))
        sp.recent = [(time.time() - 0.5, "hello there friend")]
        sp.line_words = [(0.0, "hello"), (0.4, "there"), (0.9, "friend")]
        bus.speaking_sister = ""
        face = bus.tick()
        self.assertEqual(face["state"], "speaking")
        self.assertAlmostEqual(face["amp"], 0.6, places=2)
        self.assertEqual(face["word"], "there")

    def test_working_from_jobs_and_halo_then_done(self):
        bus, clock, sink, _, _ = make(self)
        bus.note_jobs([{"id": "j1", "agent": "atlas", "title": "Sort photos", "state": "Working"}])
        face = bus.tick()
        self.assertEqual((face["state"], face["sister"]), ("working", "atlas"))
        self.assertEqual(face["jobs"], [{"id": "j1", "sister": "atlas", "title": "Sort photos", "status": "working"}])
        bus.note_jobs([{"id": "j1", "agent": "atlas", "title": "Sort photos", "state": "Done"}])
        clock.t += 0.1
        self.assertEqual(bus.tick()["state"], "done")
        clock.t += fb.DONE_HOLD_S + 0.1
        self.assertEqual(bus.tick()["state"], "idle")
        clock.t += fb.JOB_KEEP_S + 1
        self.assertNotIn("jobs", bus.tick() or bus.snapshot())
        takeover.halo(None, True, label="Click Save")       # the drive's halo hook
        try:
            bus.note_halo(True)
            clock.t += 0.1
            self.assertEqual(bus.tick()["state"], "working")
        finally:
            bus.note_halo(False)

    def test_halo_listener_hook(self):
        got = []
        takeover.halo_listeners.append(lambda on, label: got.append((on, label)))
        try:
            takeover.halo(None, True, label="Step 1")
            takeover.halo(None, False)
        finally:
            takeover.halo_listeners.pop()
        self.assertEqual(got, [(True, "Step 1"), (False, "")])

    def test_error_and_quiet_hours(self):
        bus, clock, sink, _, _ = make(self, quiet_fn=lambda: True)
        self.assertEqual(bus.tick()["state"], "sleeping")
        bus.note_chat("error", turn=3, text="No model")
        clock.t += 0.1
        self.assertEqual(bus.tick()["state"], "error")
        clock.t += fb.ERROR_HOLD_S + 0.1
        self.assertEqual(bus.tick()["state"], "sleeping")

    def test_cards_make_waiting_and_mirror_approvals(self):
        bus, clock, sink, _, _ = make(self)
        cq = FakeCards()
        bus._answer = lambda rid, v: fb._answer_card(cq, rid, v)
        card = {"id": "c1", "title": "Atlas wants to run a command", "detail": "rm -rf build", "canAlways": True}
        cq._waits["c1"] = object()
        bus.note_cards([card])
        self.assertEqual(sink.of("approval.request"),
                         [{"id": "c1", "title": "Atlas wants to run a command", "exact": "rm -rf build",
                           "can_always": True}])
        self.assertEqual(bus.tick()["state"], "waiting_for_you")
        self.assertEqual(bus.handle("approval.answer", {"id": "c1", "verdict": "allow_once"}), {"ok": True})
        self.assertEqual(cq.closed, [("c1", "allow")])
        self.assertEqual(bus.handle("approval.answer", {"id": "c1", "verdict": "deny"}), {"ok": False},
                         "first answer wins")
        bus.note_cards([])
        self.assertEqual(sink.of("approval.closed"), [{"id": "c1"}])
        clock.t += 0.1
        self.assertEqual(bus.tick()["state"], "idle")

    def test_always_downgrades_when_not_offered(self):
        bus, _, _, _, _ = make(self)
        cq = FakeCards()
        cq._waits["c2"] = object()
        bus._answer = lambda rid, v: fb._answer_card(cq, rid, v)
        bus.note_cards([{"id": "c2", "title": "t", "detail": "d", "canAlways": False}])
        bus.handle("approval.answer", {"id": "c2", "verdict": "always"})
        self.assertEqual(cq.closed, [("c2", "allow")])
        with self.assertRaises(ValueError):
            bus.handle("approval.answer", {"id": "c2", "verdict": "maybe"})

    def test_question_card_waits_without_an_approval(self):
        bus, _, sink, _, _ = make(self)
        bus.note_cards([{"id": "q1", "kind": "ask", "title": "Which one?"}])
        self.assertEqual(sink.of("approval.request"), [])
        self.assertEqual(bus.tick()["state"], "waiting_for_you")

    def test_chat_stream_same_id_growing_text(self):
        bus, _, sink, _, _ = make(self)
        bus.note_chat("user", turn=7, text="what's the weather", source="voice")
        bus.note_chat("say", turn=7, text="Sunny.")
        bus.note_chat("say", turn=7, text="About 30 degrees.")
        bus.note_chat("end", turn=7)
        bus.note_chat("aside", turn=7, who="atlas", text="Bring water.")
        msgs = sink.of("chat.message")
        self.assertEqual(msgs[0], {"id": "u-7", "role": "user", "text": "what's the weather", "done": True})
        self.assertEqual([m["id"] for m in msgs[1:4]], ["t-7"] * 3)
        self.assertEqual(msgs[2]["text"], "Sunny. About 30 degrees.")
        self.assertFalse(msgs[2]["done"])
        self.assertTrue(msgs[3]["done"])
        self.assertEqual((msgs[4]["role"], msgs[4]["sister"]), ("sister", "atlas"))

    def test_ask_send_uses_app_ask(self):
        bus, _, _, _, _ = make(self)
        seen = []

        class App:
            def ask(self, text, typed=False, quiet=False, source=None):
                seen.append((text, typed, source))
        bus._ask = lambda t: fb._ask(App(), t)
        self.assertEqual(bus.handle("ask.send", {"text": " hi "}), {"queued": True})
        self.assertEqual(seen, [("hi", True, "shell")])
        with self.assertRaises(ValueError):
            bus.handle("ask.send", {"text": ""})

    def test_cursor_only_while_a_view_is_visible(self):
        bus, clock, _, _, _ = make(self, cursor_fn=lambda: (0.25, 1.4))
        self.assertNotIn("cursor", bus.tick())
        bus.views_visible = True
        clock.t += 0.1
        self.assertEqual(bus.tick()["cursor"], {"x": 0.25, "y": 1.0})


class FaceOverWebSocket(unittest.TestCase):
    """The bus registered on a real Orchestrator: hello -> face.state, ask.send / approval.answer round trips."""

    @classmethod
    def setUpClass(cls):
        from merope import orchestrator
        cls.tmp = tempfile.mkdtemp()
        cls.orch = orchestrator.Orchestrator(Path(cls.tmp), motor=False)
        cls.asked = []
        cls.cq = FakeCards()
        cls.bus = fb.FaceBus(speaker=FakeSpeaker(), quiet_fn=lambda: False).register(cls.orch)
        cls.bus._ask = cls.asked.append
        cls.bus._answer = lambda rid, v: fb._answer_card(cls.cq, rid, v)
        ready, box = threading.Event(), {}

        def on_ready(port, server, orch):
            box.update(port=port, server=server)
            ready.set()
        threading.Thread(target=orchestrator.serve, kwargs={"port": 0, "token": "k", "orch": cls.orch,
                                                            "on_ready": on_ready}, daemon=True).start()
        assert ready.wait(20)
        cls.port, cls.server = box["port"], box["server"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_round_trip(self):
        from websockets.sync.client import connect
        self.assertFalse(self.bus.active)
        ws = connect(f"ws://127.0.0.1:{self.port}")
        ws.send(json.dumps({"jsonrpc": "2.0", "id": 0, "method": "sys.hello",
                            "params": {"protocol_version": P.PROTOCOL_VERSION, "role": "shell", "token": "k"}}))
        hello = json.loads(ws.recv(timeout=5))
        self.assertIn("face", hello["result"]["caps"])
        first = json.loads(ws.recv(timeout=5))
        self.assertEqual((first["method"], first["params"]["state"]), ("face.state", "idle"))
        self.assertEqual(P.validate(first), [])
        self.assertTrue(self.bus.active)

        def call(i, method, params, valid=True):
            req = P.make_request(method, params, id=i)
            self.assertEqual(P.validate(req) == [], valid, method)
            ws.send(json.dumps(req))
            while True:
                m = json.loads(ws.recv(timeout=5))
                if m.get("id") == i:
                    return m
        self.assertEqual(call(1, "ask.send", {"text": "open my mail"})["result"], {"queued": True})
        self.assertEqual(self.asked, ["open my mail"])
        self.cq._waits["c9"] = object()
        self.bus.note_cards([{"id": "c9", "title": "Send?", "detail": "Hi Mum", "canAlways": False}])
        req = None
        while req is None:
            m = json.loads(ws.recv(timeout=5))
            if m.get("method") == "approval.request":
                req = m["params"]
        self.assertEqual(req["exact"], "Hi Mum")
        self.assertEqual(call(2, "approval.answer", {"id": "c9", "verdict": "deny"})["result"], {"ok": True})
        self.assertEqual(self.cq.closed, [("c9", "deny")])
        self.assertEqual(call(3, "approval.answer", {"id": "c9", "verdict": "x"}, valid=False)["error"]["code"], -32602)
        ws.close()


if __name__ == "__main__":
    unittest.main()
