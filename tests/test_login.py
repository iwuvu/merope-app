"""Claude sign-in with pipes: URL + prompt parsing, code hand-over, success / failure, timeout, Terminal fallback.
A fake process stands in for `claude auth login`; no network, no real CLI."""
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import login  # noqa: E402

URL = "https://claude.ai/oauth/authorize?code=true&client_id=abc&redirect_uri=https%3A%2F%2Fplatform.claude.com%2Foauth%2Fcode%2Fcallback&state=xyz"
OUT = ("Opening browser to sign in…\nIf the browser didn't open, visit:\n" + URL + "\nPaste code here if prompted > ")


class FakeProc:
    def __init__(self, out=OUT, exit_on_code=0, error=""):
        self.stdout = io.BytesIO(out.encode())
        self.stdin = io.BytesIO()
        self.code = None
        self.exit_on_code = exit_on_code
        self.error = error
        self.killed = False

    def poll(self):
        if self.code is None and self.stdin.getvalue().endswith(b"\n"):
            self.code = self.exit_on_code
            if self.error:
                self.stdout = io.BytesIO(self.error.encode())
        return self.code

    @property
    def returncode(self):
        return self.code

    def kill(self):
        self.killed = True
        self.code = -9


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(proc=None, signed=None, popen_error=None):
    clock = Clock()
    state = {"signed": False, "console": []}

    def status(_k):
        return {"signedIn": state["signed"] if signed is None else signed(state), "detail": "Signed in · Max plan"}

    def popen(args, env):
        if popen_error:
            raise popen_error
        state["args"] = args
        return proc

    s = login.LoginSession("claude_cli", popen=popen, status=status, console=state["console"].append, clock=clock)
    login.accounts._exe = lambda kind: "/x/claude"
    return s, clock, state


class Parse(unittest.TestCase):
    def test_finds_url_and_prompt(self):
        p = login.parse(OUT)
        self.assertEqual(p["url"], URL)
        self.assertTrue(p["prompt"])
        self.assertTrue(p["browser"])

    def test_ansi_and_nothing(self):
        self.assertEqual(login.parse("\x1b[2m" + URL + "\x1b[0m")["url"], URL)
        self.assertEqual(login.parse("hello"), {"url": None, "prompt": False, "browser": False})

    def test_expired_errors(self):
        for t in ("Failed to authenticate: this login reached its time limit and cannot be renewed",
                  "Not logged in · Please run /login", "API Error: 401 authentication_error"):
            self.assertTrue(login.is_expired_error(t), t)
        self.assertFalse(login.is_expired_error("rate limited, try later"))

    def test_error_text_skips_url_and_prompt(self):
        self.assertEqual(login.error_text(OUT + "\nOAuth error: invalid code\n"), "OAuth error: invalid code")


class Flow(unittest.TestCase):
    def tearDown(self):
        import importlib
        importlib.reload(login.accounts)

    def test_success(self):
        proc = FakeProc()
        s, clock, st = make(proc)
        s.start()
        s._read(proc)                       # what the reader thread does
        self.assertEqual(s.poll(), "waiting_code")
        self.assertEqual(s.url, URL)
        self.assertTrue(s.submit("  AbC123#xyz  "))
        self.assertEqual(proc.stdin.getvalue(), b"AbC123#xyz\n")
        st["signed"] = True
        self.assertEqual(s.poll(), "done")
        self.assertNotIn("AbC123", repr(s.snapshot()))     # the code is never kept

    def test_failure_shows_cli_error(self):
        proc = FakeProc(exit_on_code=1)
        s, clock, st = make(proc)
        s.start()
        s._read(proc)
        s.poll()
        s.submit("bad")
        proc.stdout = io.BytesIO(b"OAuth error: Invalid code\n")
        s._read(proc)
        self.assertEqual(s.poll(), "failed")
        self.assertIn("Invalid code", s.error)

    def test_already_signed_in(self):
        s, _, _ = make(FakeProc(), signed=lambda st: True)
        self.assertEqual(s.start(), "done")

    def test_timeout(self):
        proc = FakeProc()
        s, clock, _ = make(proc)
        s.start()
        s._read(proc)
        s.poll()
        clock.t += login.TOTAL_S + 1
        self.assertEqual(s.poll(), "timeout")
        self.assertTrue(proc.killed)

    def test_no_url_falls_back_to_terminal(self):
        proc = FakeProc(out="")
        s, clock, st = make(proc)
        s.start()
        clock.t += login.URL_WAIT_S + 1
        self.assertEqual(s.poll(), "terminal")
        self.assertEqual(len(st["console"]), 1)
        self.assertIn("auth login", st["console"][0])
        st["signed"] = True
        clock.t += 5
        self.assertEqual(s.poll(), "done")

    def test_cannot_start_falls_back(self):
        s, _, st = make(None, popen_error=OSError("nope"))
        self.assertEqual(s.start(), "terminal")
        self.assertIn("couldn't start", s.fallback_reason)

    def test_use_terminal_button(self):
        proc = FakeProc()
        s, _, st = make(proc)
        s.start()
        self.assertEqual(s.use_terminal("you chose Terminal"), "terminal")
        self.assertTrue(proc.killed)




class MacSetup(unittest.TestCase):
    """The Mac setup window signs in with a paste field (stdin pipe), Terminal as fallback."""

    def test_setup_swift_login(self):
        import pathlib
        src = (pathlib.Path(__file__).resolve().parents[1] / "packaging" / "mac" / "Setup.swift").read_text("utf-8")
        self.assertIn("Paste the code from your browser", src)
        self.assertIn("Use Terminal instead", src)
        self.assertIn("p.standardInput = inPipe", src)
        self.assertNotIn("\r", src)


if __name__ == "__main__":
    unittest.main()
