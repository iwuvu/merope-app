"""A fake Claude Code CLI for the job-proof tests (test_job_proof, test_effects_ledger, test_loud_failures).

run_job(mgr, jid, lines) runs JobManager.run with subprocess.Popen replaced by a fake process that prints the given
stream-json lines, so the real stream parsing, ledger, proof check and failure notices all run. No CLI, no network,
no messages; every name and address is made up.
"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("MEROPE_IGNORE_QUIET_CONTEXT", "1")
from test_result_queue import FakeApp as _BaseApp  # noqa: E402

from merope import jobs  # noqa: E402

SID = "sess-1"


def ev(**k) -> str:
    return json.dumps(k) + "\n"


def init():
    return ev(type="system", subtype="init", session_id=SID, mcp_servers=[], permissionMode="auto")


def say(text):
    return ev(type="assistant", session_id=SID, message={"content": [{"type": "text", "text": text}]})


def tool(name, inp, tid="t1"):
    return ev(type="assistant", session_id=SID,
              message={"content": [{"type": "tool_use", "id": tid, "name": name, "input": inp}]})


def tool_ok(tid="t1", text="ok", error=False):
    return ev(type="user", message={"content": [{"type": "tool_result", "tool_use_id": tid, "is_error": error,
                                                 "content": [{"type": "text", "text": text}]}]})


def result(text, ok=True):
    return ev(type="result", subtype="success" if ok else "error_during_execution", is_error=not ok, result=text,
              total_cost_usd=0.01, session_id=SID)


class FakeProc:
    def __init__(self, lines, rc=0, on_start=None):
        self._lines, self.returncode = list(lines), rc
        self.stdin = mock.Mock()
        self.on_start = on_start
        self.pid = 4242

    @property
    def stdout(self):
        if self.on_start:
            self.on_start()
        return iter(self._lines)

    def wait(self, *a, **k):
        return self.returncode

    def poll(self):
        return self.returncode

    def kill(self):
        pass


class Consents:
    """app.consents: the non-blocking card. answer: what the user presses ("allow" / "deny")."""

    def __init__(self, answer="deny"):
        self.answer = answer
        self.cards = []
        self.answered = threading.Event()

    def request_async(self, title, detail, allow_label="Allow", can_always=False, **kw):
        self.cards.append({"title": title, "detail": detail, "label": allow_label})
        done = threading.Event()
        box = {"r": self.answer}
        done.set()
        return len(self.cards), done, box

    def close_card(self, card, result):
        pass


class Phone:
    """app.telegram: a linked bot whose notify() is recorded."""

    def __init__(self):
        self.bot = object()
        self.cfg = {"owner": 1, "notify": True}
        self.sent = []

    def notify(self, text, markup=None, only_owner=False):
        self.sent.append(text)


class App(_BaseApp):
    def __init__(self):
        super().__init__()
        self.cfg["jobs"]["live_approval"] = False
        self.states, self.logins, self.consent_calls = [], [], []
        self.consent_answer = "deny"

    def set_state(self, state="", detail="", **k):
        self.states.append((state, detail))

    def open_login(self, kind="claude_cli"):
        self.logins.append(kind)

    def consent(self, title, detail="", allow_label="Allow", can_always=True, **k):
        self.consent_calls.append((title, detail, allow_label))
        return self.consent_answer


def manager(app=None):
    tmp = tempfile.TemporaryDirectory()
    app = app or App()
    mgr = jobs.JobManager(app, "claude", Path(tmp.name))
    mgr.pump = lambda: None
    return mgr, app, tmp


def new_job(mgr, task, kind="job", routine_id=None):
    """A job made the way start() makes one (criterion included), without running it."""
    with mock.patch.object(mgr, "pump", lambda: None):
        job = mgr.start(task, consent=False, kind=kind, routine_id=routine_id)
    with mgr.lock:
        mgr.pending.pop(job["id"], None)
    return job


def run_job(mgr, jid, lines, rc=0, prompt="go", on_start=None):
    p = FakeProc(lines, rc, on_start)
    with mock.patch.object(jobs.subprocess, "Popen", return_value=p) as popen, \
            mock.patch.object(mgr, "_skill_review"):
        mgr.run(jid, prompt)
    return mgr.store.get(jid), popen
