"""Agent computers on the PC side (merope/boxes): which box a job wants, the brief sent to a box, a job running on an
in-process fake box through the real JobManager (live approval card, files back), a down box (she asks, never a
silent fall back), leases lost -> uncertain, pairing with a pinned certificate, unpair, the screen relay, the
hand-off card and the doctor rows. Nothing real is started or paired; tokens are made at runtime.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_boxes -v
"""
import io
import json
import socket
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import boxes, guided, jobs, jobs_core  # noqa: E402
from merope.box_agent import config as BC  # noqa: E402
from merope.boxes import brief as B  # noqa: E402
from merope.boxes import pick  # noqa: E402
from merope.boxes.client import BoxClient, BoxError  # noqa: E402
from merope.boxes.linux import RemoteProc  # noqa: E402
from merope.boxes.registry import Registry  # noqa: E402
from merope.boxes.relay import Relay, viewer_url  # noqa: E402
from merope.tiers.router import box_step  # noqa: E402
from tests.box_fakes import FakeBox, FakeNoVNC, http, wait  # noqa: E402


def http_client(port):
    return lambda e, tok: BoxClient("127.0.0.1", port, tok, scheme="http")


class Secrets:
    def __init__(self, **kw):
        self.d = dict(kw)

    def get(self, name):
        return self.d.get(name, "")

    def set(self, name, value):
        if value:
            self.d[name] = value
        else:
            self.d.pop(name, None)


class App:
    """Enough of Merope for the jobs loop and the boxes registry."""

    def __init__(self, consent="allow"):
        self.cfg = {"jobs": {"timeout_minutes": 30, "idle_minutes": 20},
                    "boxes": {"where": "auto", "list": []}}
        self.logs, self.earcons, self.cards, self.said = [], [], [], []
        self.verdict = consent
        self.tools = None
        self.provider = None
        self.speaker = None
        self.consents = _AutoConsents()

        class Fx:
            def send(self, **k):
                pass
        self.fx = Fx()

    def save_config(self):
        pass

    def log(self, who, text):
        self.logs.append((who, text))

    def earcon(self, name):
        self.earcons.append(name)

    def speak(self, text, *a, **k):
        self.said.append(text)

    def set_state(self, *a, **k):
        pass

    def consent(self, title, detail="", **k):
        self.cards.append((title, detail, k))
        return self.verdict

    def ask(self, text, **k):
        pass


class _AutoConsents:
    """live_approval's card queue: every sister question is allowed (and recorded)."""

    def __init__(self):
        self.cards = []

    def request_async(self, title, detail, allow_label="Allow", can_always=True, live=None):
        done = threading.Event()
        self.cards.append(title)
        done.set()
        return f"c{len(self.cards)}", done, {"r": "allow"}

    def close_card(self, cid, result="deny"):
        pass


def entry(port, name="made-up-box", **kw):
    return dict({"name": name, "address": "127.0.0.1", "port": port, "fingerprint": "", "use": True}, **kw)


# ============================================================================================== which box
class Pick(unittest.TestCase):
    def cfg(self, **kw):
        return {"boxes": dict({"where": "auto", "list": [entry(1), entry(2, name="lab-vm", kinds=["web"])]}, **kw)}

    def test_web_and_research_go_to_a_box(self):
        self.assertEqual(pick.wanted({"task": "Research made-up fares", "agent": "research"}, self.cfg()),
                         ["made-up-box"])
        self.assertEqual(pick.wanted({"task": "Book the made-up form", "agent": "web"}, self.cfg()),
                         ["made-up-box", "lab-vm"])
        self.assertEqual(box_step({"task": "Research made-up fares", "agent": "research"}, self.cfg()),
                         ["made-up-box"])                         # the router's box step is the same rule

    def test_this_pc_stays_this_pc(self):
        c = self.cfg()
        for job in ({"task": "Reply on WhatsApp to the made-up group", "agent": "writing"},
                    {"task": "Write a summary in Teams", "agent": "writing"},
                    {"task": "Sort my downloads folder", "agent": "research"},
                    {"task": "Remove the date from my bar", "agent": "self", "kind": "task"},
                    {"task": "Research it", "agent": "research", "add_dirs": ["C:/made-up"]},
                    {"task": "Fix the script", "agent": "code"}):
            self.assertEqual(pick.wanted(job, c), [], job["task"])
        self.assertEqual(pick.wanted({"task": "Research", "agent": "research"}, self.cfg(where="pc")), [])
        off = self.cfg()
        off["boxes"]["list"][0]["use"] = False
        self.assertEqual(pick.wanted({"task": "Research", "agent": "research"}, off), [])
        self.assertEqual(pick.wanted({"task": "Research", "agent": "research"}, {}), [])


# ============================================================================================== the brief
class Brief(unittest.TestCase):
    def test_from_the_real_command_line(self):
        folder = "C:\\made-up\\jobs\\20261204-1"
        tools = jobs_core.allowed_tools(True, ["browser", "gmail"])
        cmd = jobs_core.build_command("claude", "", model="opus", folder=folder, tools=tools, system="SYS",
                                      mcp_config="C:\\made-up\\mcp.json", resume="sess-9", live=True,
                                      add_dirs=["C:\\made-up\\skills"])
        b = B.from_command(cmd, folder)
        self.assertEqual((b["live"], b["model"], b["resume"], b["system"]), (True, "opus", "sess-9", "SYS"))
        self.assertNotIn("mcp__gmail", b["tools"] + b["allowed"])     # the PC's MCP servers (and tokens) stay here
        self.assertIsNone(b["prompt"])
        old = jobs_core.build_command("claude", f"Do it\n\n(Job folder: {folder}. Save results in output\\.)",
                                      model="sonnet", folder=folder, tools=tools, system="S")
        self.assertIn("{BOX_JOB_DIR}", B.from_command(old, folder)["prompt"])
        line = json.dumps({"message": {"content": f"(Job folder: {folder}.)"}})
        self.assertNotIn("made-up", B.mark_folder(line, folder))


# ============================================================================================== a job on a box
class OnABox(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App()
        self.app.cfg["boxes"]["list"] = [entry(self.box.port)]
        self.secrets = Secrets(**{"made-up-box": self.box.token})
        self.reg = Registry(self.app, client_factory=http_client(self.box.port), secret_get=self.secrets.get,
                            secret_set=self.secrets.set)
        self.app.boxes = self.reg
        self.mgr = jobs.JobManager(self.app, "claude", Path(self.tmp.name))
        self.mgr.pump = lambda: None
        self.events = []
        self.reg.listeners.append(self.events.append)

    def test_a_research_job_runs_on_the_box_and_files_come_back(self):
        job = self.mgr.start("Research made-up fares to Muscat [ask]", consent=False)
        self.assertEqual(job["agent"], "research")
        done = self.mgr.run(job["id"], job["task"])
        self.assertEqual(done["state"], "Done", done)
        self.assertEqual((done["box"], done["where"]), ("made-up-box", "linux"))
        self.assertIn("three made-up fares", done["summary"])
        out = Path(done["folder"]) / "output"
        self.assertEqual((out / "report.txt").read_text(), "made-up fares: 3")
        self.assertEqual((out / "sub" / "note.md").read_text(), "# made-up note")
        self.assertEqual(len(self.app.consents.cards), 1)          # the Bash question came to Merope's card
        box_job = self.box.runner.get(done["box_job"])
        prompt = (box_job.dir / ".box" / "prompt.txt").read_text(encoding="utf-8")
        self.assertIn(str(box_job.dir), prompt)                    # the box's own folder, not this PC's
        self.assertNotIn(self.tmp.name, prompt)
        self.assertTrue(any(s["boxes"] for s in self.events))

    def test_a_down_box_asks_and_runs_here_only_on_yes(self):
        self.secrets.set("made-up-box", "made-up-wrong-token")
        job = self.mgr.start("Research made-up fares", consent=False)
        self.app.verdict = "deny"
        p = boxes.spawn(self.mgr, self.mgr.store.get(job["id"]), ["claude", "-p", "x"], folder=job["folder"],
                        live=False, stderr=io.StringIO())
        self.assertIsInstance(p, boxes.FailedProc)
        title, detail, kw = self.app.cards[-1]
        self.assertIn("on this PC instead", title)
        self.assertIn("made-up-box isn't ready", detail)
        self.assertEqual(kw["allow_label"], "Run on this PC")
        self.app.verdict = "allow"
        p = boxes.spawn(self.mgr, self.mgr.store.get(job["id"]), ["claude", "-p", "x"], folder=job["folder"],
                        live=False)
        self.assertIsNone(p)                                       # None: jobs.py runs it here
        self.assertEqual(self.mgr.store.get(job["id"])["box"], "host")
        self.assertTrue(any("Asking before running" in t for _, t in self.app.logs))

    def test_a_desktop_job_never_asks_and_stays_here(self):
        job = self.mgr.start("Send the made-up file on WhatsApp", consent=False)
        self.assertIsNone(boxes.spawn(self.mgr, self.mgr.store.get(job["id"]), ["claude"], folder=job["folder"],
                                      live=False))
        self.assertEqual(self.app.cards, [])
        self.assertEqual(self.mgr.store.get(job["id"])["where"], "pc")

    def remote(self, prompt="[slow]", lease_s=60.0):
        client = BoxClient("127.0.0.1", self.box.port, self.box.token, scheme="http")
        err = io.StringIO()
        p = RemoteProc(client, {"prompt": prompt, "live": False}, stderr=err, lease_s=lease_s, poll_wait=0.5).start()
        return p, err

    def test_lease_expired_on_the_box_is_uncertain(self):
        p, err = self.remote()
        wait(lambda: (self.box.runner.get(p.job).dir / ".box" / "prompt.txt").exists())
        self.box.runner.get(p.job).lease_until = 1.0
        self.box.runner.sweep()
        list(p.stdout)
        self.assertEqual((p.returncode, p.uncertain), (1, "lease_expired"))
        self.assertIn("won't run it again on my own", err.getvalue())

    def test_someone_else_took_the_lease(self):
        p, err = self.remote(lease_s=3.0)
        http(self.box.port, "POST", f"/jobs/{p.job}/take", self.box.token, {})
        list(p.stdout)
        self.assertEqual(p.uncertain, "lease_lost")
        st, r = http(self.box.port, "GET", f"/jobs/{p.job}", self.box.token)
        http(self.box.port, "POST", f"/jobs/{p.job}/stop", self.box.token, {"fence": r["fence"]})

    def test_after_run_marks_uncertain_never_retried(self):
        job = self.mgr.start("Research made-up fares", consent=False)
        p, err = self.remote()
        self.box.runner.get(p.job).lease_until = 1.0
        self.box.runner.sweep()
        list(p.stdout)
        boxes.after_run(self.mgr, job["id"], p)
        j = self.mgr.store.get(job["id"])
        self.assertEqual((j["state"], j["stop_reason"], j["retryable"]), ("Failed", "uncertain", False))
        self.assertIn("Check the result first", j["error"])

    def test_stop_from_merope_stops_the_box_job(self):
        p, err = self.remote()
        jobs._kill(p)
        list(p.stdout)
        self.assertEqual(self.box.runner.get(p.job).state, "stopped")
        self.assertEqual(p.uncertain, "")

    def test_handoff_card_and_done(self):
        self.app.box_handoff = guided.BoxHandoff(self.app)
        shown = []
        self.reg.open_viewer = lambda name: shown.append(name) or True
        box = self.reg.get("made-up-box")
        box.poll_wait = 0.5
        p = box.run_job({"prompt": "[slow]", "live": False}, host_job="h1", on_event=self.reg.on_event,
                        stderr=io.StringIO())
        threading.Thread(target=lambda: list(p.stdout), daemon=True).start()
        bj = self.box.runner.get(p.job)
        out = {}
        threading.Thread(target=lambda: out.setdefault("r", self.box.runner.handoff_begin(
            p.job, bj.secret, "Sign in to your made-up airline")), daemon=True).start()
        wait(lambda: self.app.box_handoff.cards())
        self.assertEqual(shown, ["made-up-box"])                     # the box screen opened by itself
        self.assertIn("needs you on the made-up-box screen: Sign in to your made-up airline", self.app.said[-1])
        st = self.reg.state()["boxes"][0]
        self.assertEqual(st["handoff"], {"reason": "Sign in to your made-up airline"})
        self.assertFalse(self.app.box_handoff.on_user_text("what's the weather"))
        self.assertTrue(self.app.box_handoff.on_user_text("ok, I'm done"))
        wait(lambda: "r" in out)
        self.assertIn("done", out["r"])
        wait(lambda: not self.app.box_handoff.cards())
        r = self.reg.takeover("made-up-box", True)
        self.assertTrue(r["paused"])
        self.reg.takeover("made-up-box", False)
        p.kill()


# ============================================================================================== pairing
class Pairing(unittest.TestCase):
    def test_pair_pins_the_certificate_and_unpair_rotates(self):
        box = FakeBox(tls=True)
        self.addCleanup(box.close)
        app = App()
        sec = Secrets()
        reg = Registry(app, secret_get=sec.get, secret_set=sec.set)
        code = BC.pairing_code(box.cfg, box.token)
        msg = reg.pair("Made-Up-Box", "127.0.0.1", code, port=box.port)
        self.assertIn("Paired with made-up-box", msg)
        e = reg.entry("made-up-box")
        self.assertEqual(e["fingerprint"], BC.fingerprint(box.cfg["tls_cert"]))   # the full fingerprint is pinned
        self.assertEqual(sec.get("made-up-box"), box.token)
        self.assertNotIn(box.token, json.dumps(app.cfg))               # the token is a secret, never in config
        self.assertTrue(reg.get("made-up-box").status(fresh=True).ready)
        bad = BoxClient("127.0.0.1", box.port, box.token, "0" * 64)
        with self.assertRaises(BoxError) as cm:
            bad.status()
        self.assertEqual(cm.exception.code, "cert_mismatch")
        self.assertIn("Unpaired made-up-box", reg.unpair("made-up-box"))
        self.assertEqual((reg.names(), sec.get("made-up-box")), ([], ""))
        self.assertFalse(BC.check_token(box.cfg, box.token))          # the box forgot it too

    def test_bad_input_is_refused_plainly(self):
        reg = Registry(App(), secret_get=lambda n: "", secret_set=lambda n, v: None)
        for name, addr, code in (("host", "1.2.3.4", "x" * 40 + ".abcdef0123456789"),
                                 ("ok-name", "", "x" * 40 + ".abcdef0123456789"),
                                 ("ok-name", "10.0.0.2", "short"),
                                 ("ok-name", "10.0.0.2", "x" * 40)):
            with self.assertRaises(ValueError):
                reg.pair(name, addr, code)

    def test_several_boxes_each_with_its_own_settings(self):
        app = App()
        sec = Secrets()
        boxes_ = [FakeBox(), FakeBox()]
        for b in boxes_:
            self.addCleanup(b.close)
        made = {}

        def factory(e, tok):
            return BoxClient("127.0.0.1", e["port"], tok, scheme="http")
        reg = Registry(app, client_factory=factory, secret_get=sec.get, secret_set=sec.set)
        for name, b in zip(("studio-box", "lab-vm"), boxes_, strict=True):
            reg.pair(name, "127.0.0.1", b.token, port=b.port)
            made[name] = b
        self.assertEqual(reg.names(), ["studio-box", "lab-vm"])
        reg.set_use("lab-vm", False)
        self.assertEqual(pick.wanted({"task": "Research", "agent": "research"}, app.cfg), ["studio-box"])
        self.assertIn("lab-vm: Ready (agents off here)", reg.status_text())
        reg.set_where("pc")
        self.assertEqual(pick.wanted({"task": "Research", "agent": "research"}, app.cfg), [])
        app.boxes = reg
        rows = boxes.doctor_checks(app)
        self.assertEqual([r[0] for r in rows], ["box_studio-box", "box_lab-vm"])
        self.assertEqual(rows[0][3](app)["state"], "ok")
        self.assertEqual(rows[1][3](app)["state"], "warn")
        sec.set("studio-box", "made-up-wrong")
        reg._boxes.clear()
        bad = rows[0][3](app)
        self.assertEqual((bad["state"], bad["fix"]), ("fail", "open_boxes"))

    def test_no_box_no_doctor_rows(self):
        app = App()
        app.boxes = Registry(app, secret_get=lambda n: "", secret_set=lambda n, v: None)
        self.assertEqual(boxes.doctor_checks(app), [])


# ============================================================================================== the screen relay
class Screen(unittest.TestCase):
    def test_relay_pins_and_passes_bytes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        from tests.box_fakes import make_cert
        cert, key = make_cert(Path(tmp.name))
        nv = FakeNoVNC(cert, key)
        self.addCleanup(nv.close)
        r = Relay("127.0.0.1", nv.port, BC.fingerprint(str(cert)))
        self.addCleanup(r.stop)
        port = r.start()
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(b"GET /vnc.html HTTP/1.1\r\n\r\n")
        data = b""
        while b"made-up noVNC" not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
        self.assertIn(b"made-up noVNC", data)
        wrong = Relay("127.0.0.1", nv.port, "0" * 64)
        self.addCleanup(wrong.stop)
        s = socket.create_connection(("127.0.0.1", wrong.start()), timeout=5)
        s.sendall(b"GET /vnc.html HTTP/1.1\r\n\r\n")
        try:
            got = s.recv(4096)
        except ConnectionError:
            got = b""
        self.assertEqual(got, b"")                               # wrong certificate: nothing gets through
        s.close()

    def test_viewer_url(self):
        u = viewer_url(5123, "made-up", view_only=True)
        self.assertTrue(u.startswith("http://127.0.0.1:5123/vnc.html?"))
        self.assertIn("view_only=1", u)
        self.assertIn("autoconnect=1", u)
        self.assertIn("view_only=0", viewer_url(5123, "made-up", view_only=False))


# ============================================================================================== face bus + host box
class Faces(unittest.TestCase):
    def test_dock_knows_where_each_sister_works(self):
        from merope.face_bus import FaceBus
        bus = FaceBus()
        bus.note_jobs([{"id": "a", "agent": "research", "title": "t", "state": "Working", "where": "linux",
                        "box": "made-up-box"},
                       {"id": "b", "agent": "writing", "title": "u", "state": "Working", "where": "pc"},
                       {"id": "c", "agent": "data", "title": "v", "state": "Working"}])
        jobs_ = {j["id"]: j for j in bus.snapshot()["jobs"]}
        self.assertEqual((jobs_["a"]["where"], jobs_["a"]["box"]), ("linux", "made-up-box"))
        self.assertEqual(jobs_["b"]["where"], "pc")
        self.assertNotIn("where", jobs_["c"])

    def test_extra_shell_handlers_before_and_after_register(self):
        from merope.face_bus import FaceBus

        class Orch:
            handlers, on_connect, clients = {}, [], []

            def broadcast(self, m, p):
                pass
        bus = FaceBus()
        bus.add_handler("box.list", lambda p: {"boxes": []})
        orch = Orch()
        bus.register(orch)
        self.assertIn("box.list", orch.handlers)
        bus.add_handler("box.screen", lambda p: {})
        self.assertIn("box.screen", orch.handlers)

    def test_host_box_is_todays_behaviour(self):
        h = boxes.HostBox()
        self.assertTrue(h.status().ready)
        self.assertIsNone(h.run_job({}))
        self.assertEqual(h.where, "pc")
        with self.assertRaises(PermissionError):
            h.exec(["ls"])


if __name__ == "__main__":
    unittest.main()
