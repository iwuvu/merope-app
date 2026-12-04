"""The Linux box agent (merope/box_agent), run in-process in test mode with a fake Claude Code CLI: the checked brief,
the job API with its pairing token and LAN check, leases with fencing tokens, interrupted -> uncertain (never
replayed), the hand-off tool, take over, files out, unpair.

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_box_agent -v
"""
import json
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope.box_agent import config as BC  # noqa: E402
from merope.box_agent import handoff_mcp as HM  # noqa: E402
from merope.box_agent import runner as R  # noqa: E402
from tests.box_fakes import FakeBox, http, make_cert, wait  # noqa: E402

LIVE_BRIEF = {"live": True, "model": "sonnet", "permission_mode": "acceptEdits", "tools": ["Read", "Write"],
              "allowed": ["Read"], "system": "made-up contract", "host_job": "20261204-120000-ab12",
              "title": "Made-up fares", "sister": "research"}


def user_line(text):
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}})


class Brief(unittest.TestCase):
    def test_only_known_values(self):
        b = R.check_brief(dict(LIVE_BRIEF, tools=["Read", "mcp__gmail__send"]))
        self.assertEqual(b["tools"], ["Read"])                      # the PC's MCP servers never reach the box
        for bad in ({"live": False}, dict(LIVE_BRIEF, model="sonnet; rm -rf /"),
                    dict(LIVE_BRIEF, permission_mode="yolo"), dict(LIVE_BRIEF, tools=["Bash --evil"]),
                    dict(LIVE_BRIEF, resume="../x"), dict(LIVE_BRIEF, settings='{"env": {"X": "1"}}')):
            with self.assertRaises(R.BriefError, msg=bad):
                R.check_brief(bad)

    def test_command_line(self):
        cfg = {"claude": ["claude"], "internal_port": 1, "cdp_port": 9222, "test": False}
        b = R.check_brief(dict(LIVE_BRIEF, settings='{"permissions": {"ask": ["mcp__google__docs_create"]}}',
                               resume="sess-1"))
        cmd = R.build_command(cfg, b, Path("/w/j"), Path("/w/j/.box/mcp.json"))
        self.assertEqual(cmd[:2], ["claude", "-p"])
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "acceptEdits")
        self.assertEqual(cmd[cmd.index("--permission-prompt-tool") + 1], "stdio")
        self.assertIn("mcp__box__handoff", cmd[cmd.index("--allowedTools") + 1])
        self.assertIn("Merope's Linux box", cmd[cmd.index("--append-system-prompt") + 1])
        self.assertEqual(cmd[cmd.index("--resume") + 1], "sess-1")
        self.assertEqual(cmd[-3:], ["--mcp-config", str(Path("/w/j/.box/mcp.json")), "--strict-mcp-config"])
        plain = R.build_command(cfg, R.check_brief({"prompt": "go to {BOX_JOB_DIR}/output", "model": "opus"}),
                                Path("/w/j"), Path("/m.json"))
        self.assertEqual(plain[2], f"go to {Path('/w/j')}/output")
        self.assertNotIn("--permission-prompt-tool", plain)

    def test_mcp_config_has_the_box_browser_and_handoff(self):
        job = R.Job("j1", "h1", Path("/w"), {})
        conf = R.mcp_config({"python": "python3", "internal_port": 8766, "cdp_port": 9222}, job)["mcpServers"]
        self.assertEqual(set(conf), {"box", "browser"})
        self.assertIn("--cdp-endpoint", conf["browser"]["args"])
        self.assertEqual(conf["box"]["env"]["MEROPE_BOX_SECRET"], job.secret)


class Config(unittest.TestCase):
    def test_lan_only(self):
        cfg = {"allow": ["192.168.100.0/24"]}
        self.assertTrue(BC.lan_ok(cfg, "127.0.0.1"))
        self.assertTrue(BC.lan_ok(cfg, "192.168.100.7"))
        self.assertTrue(BC.lan_ok(cfg, "::ffff:192.168.100.7"))
        self.assertFalse(BC.lan_ok(cfg, "192.168.101.7"))
        self.assertFalse(BC.lan_ok(cfg, "8.8.8.8"))
        self.assertFalse(BC.lan_ok(cfg, "not an ip"))

    def test_token_hash_only_and_pairing_code(self):
        box = FakeBox(tls=True)
        try:
            stored = BC.token_file(box.cfg).read_text()
            self.assertNotIn(box.token, stored)
            self.assertTrue(BC.check_token(box.cfg, box.token))
            self.assertFalse(BC.check_token(box.cfg, box.token + "x"))
            code = BC.pairing_code(box.cfg, box.token)
            self.assertEqual(code, box.token + "." + BC.fingerprint(box.cfg["tls_cert"])[:16])
            BC.unpair(box.cfg)
            self.assertFalse(BC.check_token(box.cfg, box.token))
        finally:
            box.close()


class Api(unittest.TestCase):
    def setUp(self):
        self.box = FakeBox()
        self.addCleanup(self.box.close)
        self.port, self.tok = self.box.port, self.box.token

    def create(self, **over):
        st, r = http(self.port, "POST", "/jobs", self.tok, {"brief": dict(LIVE_BRIEF, **over), "lease_s": 60})
        self.assertEqual(st, 200, r)
        return r["job"], r["fence"]

    def lines_until(self, jid, pred, since=0):
        got = []

        def look():
            st, r = http(self.port, "GET", f"/jobs/{jid}/lines?since={since + len(got)}&wait=1", self.tok)
            got.extend(r["lines"])
            return pred(got, r)
        wait(look)
        return got

    def test_token_needed_and_health_says_nothing(self):
        self.assertEqual(http(self.port, "GET", "/status")[0], 401)
        self.assertEqual(http(self.port, "GET", "/status", "made-up-wrong-token")[0], 401)
        st, r = http(self.port, "GET", "/health")
        self.assertEqual((st, set(r)), (200, {"ok", "version"}))
        st, r = http(self.port, "GET", "/status", self.tok)
        self.assertEqual((st, r["name"]), (200, "made-up-box"))

    def test_a_live_job_end_to_end(self):
        jid, fence = self.create(title="[ask] fares")
        self.assertEqual(http(self.port, "POST", f"/jobs/{jid}/input", self.tok,
                              {"fence": fence, "line": user_line("[ask] find fares in {BOX_JOB_DIR}")})[1]["ok"], True)
        got = self.lines_until(jid, lambda g, r: any('"control_request"' in x for x in g))
        req = json.loads(next(x for x in got if '"control_request"' in x))
        self.assertEqual(req["request"]["tool_name"], "Bash")
        answer = {"type": "control_response", "response": {"subtype": "success", "request_id": "q1",
                                                           "response": {"behavior": "deny", "message": "no"}}}
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": json.dumps(answer)})
        got = self.lines_until(jid, lambda g, r: r["state"] == "exited")
        self.assertTrue(any("bash was deny" in x for x in got))
        self.assertTrue(any('"type": "result"' in x for x in got))
        job_dir = Path(self.box.runner.get(jid).dir)
        self.assertEqual(job_dir.name, LIVE_BRIEF["host_job"])
        self.assertIn(str(job_dir), (job_dir / ".box" / "prompt.txt").read_text(encoding="utf-8"))
        st, r = http(self.port, "GET", f"/jobs/{jid}/files", self.tok)
        self.assertEqual(sorted(f["path"] for f in r["files"]), ["report.txt", "sub/note.md"])
        st, data = http(self.port, "GET", f"/jobs/{jid}/file?path=report.txt", self.tok)
        self.assertEqual(data, b"made-up fares: 3")
        self.assertEqual(http(self.port, "GET", f"/jobs/{jid}/file?path=../.box/args.json", self.tok)[0], 404)

    def test_fencing(self):
        jid, fence = self.create(title="slow")
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": user_line("[slow]")})
        st, r = http(self.port, "POST", f"/jobs/{jid}/take", self.tok, {})
        self.assertGreater(r["fence"], fence)
        st, r = http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": "{}"})
        self.assertEqual((st, r["error"]), (409, "stale_fence"))      # the old holder can't write any more
        self.assertEqual(http(self.port, "POST", f"/jobs/{jid}/lease", self.tok, {"fence": fence})[0], 409)
        new = http(self.port, "GET", f"/jobs/{jid}", self.tok)[1]["fence"]
        self.assertEqual(http(self.port, "POST", f"/jobs/{jid}/stop", self.tok, {"fence": new})[1]["state"], "stopped")

    def test_lease_runs_out_then_uncertain_never_replayed(self):
        jid, fence = self.create()
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": user_line("[slow]")})
        wait(lambda: (Path(self.box.runner.get(jid).dir) / ".box" / "prompt.txt").exists())
        self.box.runner.get(jid).lease_until = 1.0                  # Merope went away
        self.assertEqual(self.box.runner.sweep(), [jid])
        info = http(self.port, "GET", f"/jobs/{jid}", self.tok)[1]
        self.assertEqual((info["state"], info["reason"]), ("uncertain", "lease_expired"))
        got = self.lines_until(jid, lambda g, r: any('"uncertain"' in x for x in g))
        self.assertTrue(got)
        wait(lambda: self.box.runner.get(jid).proc.poll() is not None)   # the CLI was ended

    def test_restart_marks_running_jobs_uncertain(self):
        jid, fence = self.create()
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": user_line("[slow]")})
        proc = self.box.runner.get(jid).proc
        self.box.restart()
        self.port = self.box.port
        proc.kill()
        self.assertEqual(self.box.runner.recovered, [jid])
        info = http(self.port, "GET", f"/jobs/{jid}", self.tok)[1]
        self.assertEqual((info["state"], info["reason"]), ("uncertain", "box_restarted"))
        st, r = http(self.port, "POST", f"/jobs/{jid}/take", self.tok, {})
        self.assertGreater(r["fence"], fence)                       # fences only grow, across restarts too
        self.assertEqual(r["state"], "uncertain")

    def test_busy_box_says_so(self):
        self.box.cfg["max_jobs"] = 1
        jid, fence = self.create()
        st, r = http(self.port, "POST", "/jobs", self.tok, {"brief": LIVE_BRIEF})
        self.assertEqual((st, r["error"]), (409, "busy"))
        http(self.port, "POST", f"/jobs/{jid}/stop", self.tok, {"fence": fence})

    def test_handoff_waits_for_done(self):
        jid, fence = self.create()
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": user_line("[slow]")})
        job = self.box.runner.get(jid)
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("r", self.box.runner.handoff_begin(
            jid, job.secret, "Sign in to your made-up airline")), daemon=True)
        t.start()
        wait(lambda: job.handoff)
        self.assertEqual(http(self.port, "GET", f"/jobs/{jid}", self.tok)[1]["handoff"]["reason"],
                         "Sign in to your made-up airline")
        with self.assertRaises(PermissionError):
            self.box.runner.handoff_begin(jid, "made-up-wrong-secret", "x")
        st, r = http(self.port, "POST", f"/jobs/{jid}/handoff_end", self.tok, {"fence": fence, "note": "signed in"})
        self.assertTrue(r["ok"])
        t.join(5)
        self.assertIn("done (signed in)", out["r"])
        lines = self.box.runner.lines(jid, 0)["lines"]
        self.assertEqual([json.loads(x)["state"] for x in lines if '"handoff"' in x], ["begin", "end"])
        http(self.port, "POST", f"/jobs/{jid}/stop", self.tok, {"fence": fence})

    def test_internal_handoff_route_is_local_and_secret(self):
        st, _ = http(self.port, "POST", "/internal/handoff", self.tok, {"job": "x", "secret": "y"})
        self.assertEqual(st, 404)                                  # never on the LAN API
        st, _ = http(self.box.internal.server_address[1], "POST", "/internal/handoff", None,
                     {"job": "nope", "secret": "y"})
        self.assertEqual(st, 404)

    def test_takeover_pauses_and_gives_back(self):
        jid, fence = self.create()
        http(self.port, "POST", f"/jobs/{jid}/input", self.tok, {"fence": fence, "line": user_line("[slow]")})
        r = http(self.port, "POST", f"/jobs/{jid}/takeover", self.tok, {"fence": fence, "on": True})[1]
        self.assertEqual((r["state"], r["paused"]), ("paused", True))
        r = http(self.port, "POST", f"/jobs/{jid}/takeover", self.tok, {"fence": fence, "on": False})[1]
        self.assertEqual((r["state"], r["paused"]), ("running", False))
        http(self.port, "POST", f"/jobs/{jid}/stop", self.tok, {"fence": fence})

    def test_unpair_rotates(self):
        self.assertEqual(http(self.port, "POST", "/unpair", self.tok, {})[0], 200)
        self.assertEqual(http(self.port, "GET", "/status", self.tok)[0], 401)


class HandoffTool(unittest.TestCase):
    def test_mcp_protocol(self):
        self.assertEqual(HM.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})["result"]
                         ["serverInfo"]["name"], "merope-box")
        self.assertEqual(HM.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"][0]["name"],
                         "handoff")
        self.assertIsNone(HM.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        seen = {}

        def post(url, body):
            seen.update(json.loads(body), url=url)
            return "The user says they are done."
        r = HM.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                       "params": {"name": "handoff", "arguments": {"instruction": "Sign in"}}}, post)
        self.assertEqual(r["result"]["content"][0]["text"], "The user says they are done.")
        self.assertEqual(seen["reason"], "Sign in")
        self.assertTrue(seen["url"].endswith("/internal/handoff"))
        self.assertIn("error", HM.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                          "params": {"name": "shell"}}))


class Tls(unittest.TestCase):
    def test_server_speaks_tls_with_its_certificate(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            cert, key = make_cert(Path(t))
            ctx = BC.server_context({"tls_cert": str(cert), "tls_key": str(key)})
            self.assertIsNotNone(ctx)
        self.assertIsNone(BC.server_context({"tls_cert": "", "tls_key": ""}))


if __name__ == "__main__":
    unittest.main()
