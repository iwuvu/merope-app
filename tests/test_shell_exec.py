"""shell_exec (merope/system_tools.py): exit codes, OK/FAILED wording, timeouts, head+tail truncation, cwd, and the
refusal of GUI scripting (SendKeys & co.) in both the guard and the tool itself. Runs real PowerShell commands."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import guard as G  # noqa: E402
from merope import system_tools as S  # noqa: E402
from merope.tools import Tool, ToolRegistry  # noqa: E402


class FakeApp:
    def __init__(self):
        self.cfg = {"permissions": {"mode": "auto"}}
        self.asked = []

    def consent(self, title, detail, **kw):
        self.asked.append(title)
        return "allow"

    def save_config(self):
        pass

    def log(self, *a):
        pass


class Format(unittest.TestCase):
    def test_ok_and_failed_heads(self):
        ok = S.format_shell({"code": 0, "out": "hi\n", "err": "", "why": "", "seconds": 0.1}, "C:/w", 60)
        self.assertTrue(ok.startswith("OK: exit code 0."))
        self.assertIn("stdout:\nhi", ok)
        bad = S.format_shell({"code": 3, "out": "", "err": "boom", "why": "", "seconds": 0.1}, "C:/w", 60)
        self.assertTrue(bad.startswith("FAILED: exit code 3."))
        self.assertIn("stderr:\nboom", bad)
        self.assertIn("stdout: (empty)", bad)
        warn = S.format_shell({"code": 0, "out": "", "err": "careful", "why": "", "seconds": 0}, "C:/w", 60)
        self.assertIn("stderr is not empty", warn)
        slow = S.format_shell({"code": 1, "out": "", "err": "", "why": "timed out", "seconds": 60}, "C:/w", 60)
        self.assertTrue(slow.startswith("FAILED: timed out after 60 s"))
        self.assertIn("start_job", slow)

    def test_clip_keeps_head_and_tail(self):
        text = "\n".join(f"line {i}" for i in range(5000))
        c = S._clip(text, 400)
        self.assertTrue(c.startswith("line 0\n"))
        self.assertTrue(c.endswith("line 4999"))
        self.assertIn("chars,", c)
        self.assertLess(len(c), 520)
        self.assertEqual(S._clip("short"), "short")

    def test_timeout_arg(self):
        self.assertEqual(S._shell_timeout({}), 60)
        self.assertEqual(S._shell_timeout({"timeout_s": 120}), 120)
        self.assertEqual(S._shell_timeout({"timeout_s": 9999}), 300)
        self.assertEqual(S._shell_timeout({"timeout_s": "0"}), 1)
        with self.assertRaises(ValueError):
            S._shell_timeout({"timeout_s": "soon"})

    def test_argv(self):
        argv = S.shell_argv("Get-Date")
        if sys.platform.startswith("win"):
            self.assertEqual(argv[:3], ["powershell", "-NoProfile", "-NonInteractive"])
            self.assertIn("UTF8", argv[-1])
        else:
            self.assertEqual(argv[1], "-c")


GUI = [
    "$ws = New-Object -ComObject WScript.Shell; $ws.AppActivate('WhatsApp'); $ws.SendKeys('^f')",
    "[System.Windows.Forms.SendKeys]::SendWait('{ENTER}')",
    "osascript -e 'tell application \"System Events\" to keystroke \"v\" using command down'",
    "cliclick c:100,200",
    "nircmd sendkeypress ctrl+v",
    "& 'C:\\Program Files\\AutoHotkey\\AutoHotkey.exe' paste.ahk",
    "python -c \"import pyautogui; pyautogui.click(10, 10)\"",
]
FINE = ["Get-ChildItem $HOME\\Desktop", "git status", "python -m unittest tests.test_guard",
        "Get-Content keys.txt | Select-String 'send'", "echo 'appointment'"]


class GuiScripting(unittest.TestCase):
    def test_patterns(self):
        for c in GUI:
            self.assertTrue(S.gui_scripting(c), c)
        for c in FINE:
            self.assertFalse(S.gui_scripting(c), c)

    def test_guard_refuses_with_a_pointer_to_the_right_tools(self):
        v = S.guard_shell({"command": GUI[0]}, {}, None)
        self.assertEqual(v.decision, "refuse")
        app = FakeApp()
        reg = ToolRegistry(app)
        app.tools = reg
        S._app = app
        reg.register(Tool("shell_exec", "", "", "ask", S.shell_exec, S.shell_describe, guard=S.guard_shell))
        out = reg.run({"name": "shell_exec", "args": {"command": GUI[0]}}, {"text": "send it"})
        self.assertTrue(out.startswith("error: refused:"), out)
        self.assertIn("do_app", out)
        self.assertNotIn("Don't try another way", out)
        self.assertEqual(app.asked, [])

    def test_tool_refuses_even_without_the_guard(self):
        out = S.shell_exec({"command": GUI[1]}, {})
        self.assertTrue(out.startswith("error: refused:"))


@unittest.skipUnless(sys.platform.startswith("win"), "runs PowerShell")
class Live(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def test_exit_code_and_streams(self):
        out = S.shell_exec({"command": "Write-Output 'hello'; [Console]::Error.WriteLine('oops'); exit 4",
                            "cwd": self.dir}, {})
        self.assertTrue(out.startswith("FAILED: exit code 4."), out)
        self.assertIn("stdout:\nhello", out)
        self.assertIn("stderr:\noops", out)
        self.assertIn(f"cwd: {self.dir}", out)

    def test_success_and_cwd(self):
        out = S.shell_exec({"command": "(Get-Location).Path", "cwd": self.dir}, {})
        self.assertTrue(out.startswith("OK: exit code 0."), out)
        self.assertIn(Path(self.dir).name, out)

    def test_utf8(self):
        out = S.shell_exec({"command": "Write-Output 'café ✓'", "cwd": self.dir}, {})
        self.assertIn("café ✓", out)

    def test_timeout_kills(self):
        out = S.shell_exec({"command": "Start-Sleep -Seconds 30", "cwd": self.dir, "timeout_s": 2}, {})
        self.assertTrue(out.startswith("FAILED: timed out after 2 s"), out)

    def test_missing_cwd(self):
        self.assertTrue(S.shell_exec({"command": "dir", "cwd": self.dir + "\\nope"}, {}).startswith("error:"))

    def test_long_output_truncated(self):
        out = S.shell_exec({"command": "1..3000 | ForEach-Object { \"row $_\" }", "cwd": self.dir}, {})
        self.assertIn("row 1\n", out)
        self.assertIn("row 3000", out)
        self.assertIn("lines cut", out)


class Evidence(unittest.TestCase):
    def test_task_contract_asks_for_evidence(self):
        from merope import jobs_core as core
        self.assertIn("EVIDENCE:", core.TASK_CONTRACT)
        fin = core.parse_final("SUMMARY: Removed the date.\nEVIDENCE: edited C:/x/bar.html; reload exit 0")
        self.assertIn("bar.html", fin["evidence"])
        self.assertEqual(core.parse_final("SUMMARY: done\nEVIDENCE: none")["evidence"], "")


if __name__ == "__main__":
    unittest.main()
