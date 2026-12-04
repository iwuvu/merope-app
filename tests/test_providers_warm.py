"""ClaudeCodeCLI keeps one warm `claude -p` process per distinct system prompt (merope/providers.py), so the drive's
step prompt and the verifier's prompt don't respawn the CLI on every call. Fake processes, no CLI needed."""
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope.providers import ClaudeCodeCLI  # noqa: E402


class FakeProc:
    n = 0

    def __init__(self, system, reply="ok"):
        FakeProc.n += 1
        self.id = FakeProc.n
        self.system = system
        self.killed = False
        self.returncode = None
        self.stdin = io.StringIO()
        self.stderr = io.StringIO("")
        ev = [{"type": "stream_event", "event": {"type": "content_block_delta",
                                                  "delta": {"type": "text_delta", "text": f"{reply}@{system}"}}},
              {"type": "result", "result": "", "usage": {"input_tokens": 1, "output_tokens": 1}}]
        self.stdout = iter(json.dumps(e) + "\n" for e in ev)

    def poll(self):
        return 0 if self.killed or self.returncode is not None else None

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.returncode = 0
        return 0


def make():
    c = object.__new__(ClaudeCodeCLI)
    c.s, c.system, c.exe, c.usage = {}, "MAIN", "claude", {}
    import threading
    c._lock = threading.Lock()
    c._standby = {}
    c._sync = True
    c.spawned = []

    def spawn(system=None):
        p = FakeProc(system or c.system)
        c.spawned.append(p)
        return p
    c._spawn = spawn
    c._spawn_standby(c.system)
    return c


def ask(c, system):
    return "".join(c.stream(system, [], "hi", []))


class Warm(unittest.TestCase):
    def test_alternating_prompts_use_warm_processes(self):
        c = make()
        self.assertEqual(len(c.spawned), 1)                       # MAIN warmed at start
        self.assertIn("ok@DRIVE", ask(c, "DRIVE"))                # cold: spawned in the foreground
        cold = len(c.spawned)
        for _ in range(3):                                        # drive step / verify / step / verify ...
            self.assertIn("ok@VERIFY", ask(c, "VERIFY"))
            self.assertIn("ok@DRIVE", ask(c, "DRIVE"))
        # after the first VERIFY call every call found a warm process: exactly one new standby per call,
        # no foreground spawns
        self.assertEqual(len(c.spawned), cold + 1 + 1 + 6 - 1)
        self.assertEqual(set(c._standby), {"MAIN", "DRIVE", "VERIFY"})
        # every process answered with the prompt it was started with
        self.assertIn("ok@MAIN", ask(c, "MAIN"))
        self.assertFalse(c._standby["MAIN"].killed)

    def test_no_foreground_spawn_when_warm(self):
        c = make()
        ask(c, "DRIVE")
        ask(c, "VERIFY")
        before = len(c.spawned)
        warm_drive = c._standby["DRIVE"]
        ask(c, "DRIVE")
        self.assertTrue(warm_drive.stdin.closed)                  # the warm one took the message
        self.assertEqual(len(c.spawned), before + 1)              # only its replacement standby

    def test_at_most_max_warm_and_lru_eviction(self):
        c = make()
        for s in ("A", "B", "C", "D"):
            ask(c, s)
        self.assertLessEqual(len(c._standby), ClaudeCodeCLI.MAX_WARM)
        self.assertNotIn("MAIN", c._standby)                      # least recently used went first
        self.assertTrue(all(not p.killed for p in c._standby.values()))
        evicted = [p for p in c.spawned if p.system == "MAIN"]
        self.assertTrue(evicted[0].killed)

    def test_close_and_error_drop_every_standby(self):
        c = make()
        ask(c, "DRIVE")
        procs = list(c._standby.values())
        c.close()
        self.assertEqual(c._standby, {})
        self.assertTrue(all(p.killed for p in procs))

    def test_dead_standby_is_replaced(self):
        c = make()
        c._standby["MAIN"].kill()
        self.assertIn("ok@MAIN", ask(c, "MAIN"))


if __name__ == "__main__":
    unittest.main()
