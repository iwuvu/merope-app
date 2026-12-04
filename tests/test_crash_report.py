"""Crash summaries (merope/crash_report.py) and the error-code table (merope/errors.py, docs/errors.md).

No real Telegram message is sent: the link is a fake that records what it would send.

    .venv\\Scripts\\python -m unittest tests.test_crash_report -v
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from merope import crash_report as cr  # noqa: E402
from merope import errors  # noqa: E402

WIN_CRASH = r'''
=== start 2026-12-04 12:05:28 ===
Windows fatal exception: access violation

Thread 0x000093dc (most recent call first):
  File "C:\Users\someone\AppData\Local\Programs\Python\Python310\lib\threading.py", line 324 in wait
  File "C:\Users\someone\rea-heyclicky\merope\merope\wake.py", line 940 in _vad_loop

Current thread 0x0000b6dc (most recent call first):
  File "C:\Users\someone\.venv\lib\site-packages\sounddevice.py", line 881 in _wrap
  File "C:\Users\someone\rea-heyclicky\merope\merope\audio.py", line 212 in _callback
  File "C:\Users\someone\AppData\Local\Programs\Python\Python310\lib\threading.py", line 953 in run

=== start 2026-12-04 12:13:35 ===
'''

COM_NOISE = '''
=== start 2026-12-04 12:05:28 ===
=== start 2026-12-04 12:13:35 ===
Windows fatal exception: code 0x80010108

Thread 0x000093dc (most recent call first):
  File "C:\\Users\\someone\\merope\\merope\\wake.py", line 952 in _work_loop

=== start 2026-12-04 13:00:00 ===
'''

MAC_CRASH = '''=== start 2026-12-04 09:00:00 ===
Fatal Python error: Segmentation fault

Current thread 0x00000001 (most recent call first):
  File "/Applications/Merope.app/Contents/Resources/merope/merope/plat/mac.py", line 61 in grab_image
  File "/Users/someone/x.py", line 1 in main

=== start 2026-12-04 09:01:00 ===
'''

PY_FATAL = '''=== start a ===
Fatal Python error: _enter_buffered_busy: could not acquire lock

Current thread 0x00000001 (most recent call first):
  File "/opt/py/lib/python3.12/threading.py", line 1 in run

=== start b ===
'''


class Summary(unittest.TestCase):
    def test_windows_access_violation(self):
        key, body = cr.sessions(WIN_CRASH)[-2]
        s = cr.summarize(body)
        self.assertEqual(s, {"code": "MER-E0901", "kind": "access violation",
                             "frame": "merope/audio.py:212 in _callback"})
        line = cr.one_line(s, "1.6.2", "beta")
        self.assertEqual(line, "Merope crashed · 1.6.2 (beta) · MER-E0901 access violation · "
                               "merope/audio.py:212 in _callback")
        self.assertNotIn("someone", line)
        self.assertNotIn("\\", line)

    def test_com_noise_is_not_a_crash(self):
        self.assertIsNone(cr.summarize(cr.sessions(COM_NOISE)[-2][1]))

    def test_mac_segfault_in_a_subpackage(self):
        s = cr.summarize(cr.sessions(MAC_CRASH)[-2][1])
        self.assertEqual(s["code"], "MER-E0901")
        self.assertEqual(s["frame"], "merope/plat/mac.py:61 in grab_image")

    def test_python_fatal_outside_merope(self):
        s = cr.summarize(cr.sessions(PY_FATAL)[-2][1])
        self.assertEqual(s["code"], "MER-E0902")
        self.assertEqual(s["frame"], "outside merope (threading.py:1 in run)")
        self.assertNotIn("/", s["kind"])

    def test_package_dir_match(self):
        lab = cr.frame_label("D:\\Apps\\M\\merope\\tts.py", "9", "speak", pkg_dir="D:\\Apps\\M\\merope")
        self.assertEqual(lab, "merope/tts.py:9 in speak")
        self.assertEqual(cr.frame_label("/home/u/secret/thing.py", "3", "f"), "outside merope (thing.py:3 in f)")

    def test_channel_is_clean(self):
        s = {"code": "MER-E0901", "kind": "k", "frame": "f"}
        self.assertIn("(stable)", cr.one_line(s, "1.0", "/Users/x"))


class FakeLink:
    def __init__(self, cfg, bot=True):
        self.cfg = cfg
        self.bot = object() if bot else None
        self.sent = []

    def notify(self, text, markup=None, only_owner=False):
        self.sent.append((text, only_owner))


class Report(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "data").mkdir()
        (self.root / "VERSION").write_text("1.6.2\n")
        (self.root / "data" / "crash.log").write_text(WIN_CRASH, encoding="utf-8")
        self.app = SimpleNamespace(cfg={"update": {"channel": "beta"}})

    def test_sends_one_line_once(self):
        link = FakeLink({"owner": 42})
        line = cr.report(self.app, link, self.root)
        self.assertEqual(link.sent, [(line, True)])
        self.assertIn("1.6.2 (beta) · MER-E0901", line)
        self.assertEqual(cr.report(self.app, link, self.root), "")      # the same crash is never sent twice
        self.assertEqual(len(link.sent), 1)

    def test_off_or_not_set_up(self):
        for link in (FakeLink({"owner": 42, "crash_reports": False}), FakeLink({}), FakeLink({"owner": 1}, bot=False),
                     None):
            (self.root / "data" / "crash_reported.json").unlink(missing_ok=True)
            line = cr.report(self.app, link, self.root)
            self.assertTrue(line)                     # still logged with its code
            if link is not None:
                self.assertEqual(link.sent, [])

    def test_no_crash(self):
        (self.root / "data" / "crash.log").write_text(COM_NOISE, encoding="utf-8")
        link = FakeLink({"owner": 42})
        self.assertEqual(cr.report(self.app, link, self.root), "")
        self.assertEqual(link.sent, [])

    def test_only_the_session_before_this_one(self):
        (self.root / "data" / "crash.log").write_text(WIN_CRASH + "=== start later ===\n", encoding="utf-8")
        link = FakeLink({"owner": 42})
        self.assertEqual(cr.report(self.app, link, self.root), "")       # an older crash, already past

    def test_wants_reports_default(self):
        self.assertTrue(cr.wants_reports({"owner": 1}))
        self.assertFalse(cr.wants_reports({}))


class Codes(unittest.TestCase):
    def test_table_matches_docs(self):
        doc = (ROOT / "docs" / "errors.md").read_text(encoding="utf-8")
        for code, (name, area, retry, summary) in errors.CODES.items():
            self.assertRegex(code, r"^MER-E\d{4}$")
            self.assertIn(f"| {code} | `{name}` |", doc)
        self.assertEqual(set(re.findall(r"MER-E\d{4}", doc)) - set(errors.CODES), set())

    def test_log_and_tag(self):
        line = errors.log("MER-E0103", "bad sha", prefix="[update]")
        self.assertEqual(line, "[update] [MER-E0103] bad sha")
        self.assertEqual(errors.last["code"], "MER-E0103")
        self.assertEqual(errors.tag("MER-E0101", "offline"), "offline (MER-E0101)")
        self.assertIn("sha256", errors.describe("MER-E0103"))

    def test_codes_used_in_the_code_exist(self):
        used = set()
        for f in (ROOT / "merope").rglob("*.py"):
            used |= set(re.findall(r"MER-E\d{4}", f.read_text(encoding="utf-8", errors="replace")))
        self.assertEqual(used - set(errors.CODES), set())
        for area in ("updater", "stt", "tts", "jobs", "drive"):
            text = (ROOT / "merope" / f"{area}.py").read_text(encoding="utf-8")
            self.assertRegex(text, r"MER-E\d{4}", area)


if __name__ == "__main__":
    unittest.main()
