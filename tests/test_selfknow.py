"""Merope knows herself (merope/selfknow.py): BM25 over docs/self sections, the merope_help tool (result cap, Where
lines, open -> app.open_page), the jobs prompt line, and checks that the docs stay true (every settings page id,
valid page ids in Where lines, no personal paths, the v1.6 features covered).

    .venv\\Scripts\\python -m unittest tests.test_selfknow -v
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import selfknow as S  # noqa: E402

INDEX = S.Index().load()
MAIN_PAGES = {"chat", "jobs", "memory", "help", "family", "settings"}


def best(query, topic=""):
    hits = INDEX.search(query, topic)
    return (hits[0][1].topic, hits[0][1].title) if hits else None


class Search(unittest.TestCase):
    def test_queries_find_the_right_section(self):
        cases = {
            "where do I change the talk key": "settings-sound-and-keys",
            "ask bar from any app": "how-to-talk",
            "tap to talk": "how-to-talk",
            "approve a helper from my phone telegram": "jobs-and-agents",
            "watch me teach a task": "memory-and-learning",
            "morning brief what needs you": "proactive-and-quiet",
            "routine when a page changes": "jobs-and-agents",
            "google docs sheets sign in again": "integrations",
            "she doesn't hear me": "troubleshooting",
            "where is the data folder": "privacy-and-data",
            "never drives terminals password manager": "drawing-and-pointing",
            "which files and modules is she built from": "files-and-architecture",
        }
        for q, topic in cases.items():
            top = [s.topic for _, s in INDEX.search(q)]
            self.assertIn(topic, top, f"{q!r} -> {top}")

    def test_topic_filter_and_no_match(self):
        hits = INDEX.search("voice", "settings-sound")
        self.assertTrue(hits)
        self.assertTrue(all(s.topic == "settings-sound-and-keys" for _, s in hits))
        text, secs = S.answer(INDEX, "zzqx flibbertigibbet")
        self.assertEqual(secs, [])
        self.assertIn("Topics:", text)

    def test_words(self):
        self.assertEqual(S.words("The Routines are watching"), ["routine", "watching"])
        self.assertIn("shortcut", S._query_words("change the hotkey"))


class Tool(unittest.TestCase):
    class App:
        def __init__(self):
            self.opened, self.extras, self.tools = [], [], None

        def open_page(self, pid, **a):
            self.opened.append(pid)

        def add_prompt_extra(self, fn, dynamic=False):
            self.extras.append(fn)

    def test_cap_and_where_lines(self):
        for q in ("settings", "voice", "how do jobs work", "permissions full access", "everything about routines"):
            out = S.run(self.App(), INDEX, {"query": q})
            self.assertLessEqual(len(out), S.RESULT_CAP, q)
        out = S.run(self.App(), INDEX, {"query": "dictation language"})
        self.assertIn("Where: Settings", out)
        self.assertIn("[settings/dictation]", out)

    def test_open(self):
        app = self.App()
        out = S.run(app, INDEX, {"query": "telegram approvals from my phone", "open": True})
        self.assertEqual(len(app.opened), 1)
        self.assertIn("Opened", out)
        app = self.App()
        S.run(app, INDEX, {"query": "voice", "open": "settings/voice"})
        self.assertEqual(app.opened, ["settings/voice"])
        app = self.App()
        S.run(app, INDEX, {"query": "voice"})
        self.assertEqual(app.opened, [])

    def test_errors_and_topic_listing(self):
        self.assertTrue(S.run(self.App(), INDEX, {}).startswith("error"))
        self.assertIn("Tap to talk", S.run(self.App(), INDEX, {"topic": "how-to-talk"}))

    def test_setup_registers_tool_and_hint(self):
        from merope.tools import ToolRegistry
        app = self.App()
        app.tools = ToolRegistry(app)
        S.setup(app)
        t = app.tools.tools["merope_help"]
        self.assertEqual(t.risk, "safe")
        self.assertIn("merope_help", app.extras[0]())
        self.assertIn("Where", t.fn({"query": "where is the microphone setting"}, {}))
        main = (Path(S.__file__).parent / "main.py").read_text(encoding="utf-8")
        self.assertIn('"selfknow"', main[main.index("PLUGINS = ["):main.index("]", main.index("PLUGINS = ["))])

    def test_jobs_prompt_line(self):
        class Mgr:
            def system_prompt(self, job=None):
                return "base"

        class App:
            jobs = Mgr()
        S._wrap_jobs(App)
        S._wrap_jobs(App)   # once only
        self.assertEqual(App.jobs.system_prompt({"task": "research flights"}), "base")
        out = App.jobs.system_prompt({"task": "fix Merope's tray menu"})
        self.assertTrue(out.startswith("base\nMerope's own docs"))
        self.assertEqual(out.count("Merope's own docs"), 1)

    def test_reloads_when_a_doc_changes(self):
        d = Path(tempfile.mkdtemp())
        (d / "a.md").write_text("# A\n\n## Kites\nFlying kites.\nWhere: Jobs [jobs]\n", encoding="utf-8")
        ix = S.Index(d).load()
        self.assertEqual(ix.search("kites")[0][1].page(), "jobs")
        (d / "b.md").write_text("# B\n\n## Boats\nSailing boats.\n", encoding="utf-8")
        import os
        os.utime(d / "b.md", None)
        self.assertTrue(ix.search("boats"))


class DocsStayTrue(unittest.TestCase):
    def setUp(self):
        self.files = {p.name: p.read_text(encoding="utf-8") for p in S.DOCS.glob("*.md")}

    def test_new_docs_exist(self):
        for name in ("troubleshooting.md", "shortcuts-and-voice-commands.md", "files-and-architecture.md"):
            self.assertIn(name, self.files)

    def test_every_settings_page_is_in_settings_md(self):
        from merope.ui.bridge import SETTINGS_SECTIONS
        text = self.files["settings.md"]
        for sid, _t, _i, _s, pages in SETTINGS_SECTIONS:
            self.assertIn(f"({sid})", text, sid)
            for pid in pages:
                self.assertIn(f"settings/{pid}", text, pid)

    def test_where_ids_are_real_pages(self):
        from merope.ui.bridge import SECTION_ALIASES, SETTINGS_SECTIONS
        ok = {f"settings/{p}" for s in SETTINGS_SECTIONS for p in s[4]} | {f"settings/{s[0]}" for s in
                                                                          SETTINGS_SECTIONS}
        ok |= {f"settings/{a}" for a in SECTION_ALIASES} | MAIN_PAGES
        for name, text in self.files.items():
            for line in re.findall(r"^Where:.*$", text, re.M):
                for pid in re.findall(r"\[([^\]]+)\]", line):
                    self.assertIn(pid, ok, f"{name}: {line}")

    def test_no_personal_paths(self):
        for name, text in self.files.items():
            self.assertNotRegex(text, r"[A-Za-z]:\\Users\\[^\\\s]+\\", name)

    def test_v16_features_are_covered(self):
        alltext = "\n".join(self.files.values())
        for phrase in ("watch me", "Allow once", "reply 1", "Ctrl+Alt+Space", "Option+Space", "Tap to talk",
                       "morning brief", "watch", "Your turn", "8 sections", "Docs", "Sheets", "Keep running"):
            self.assertIn(phrase.lower(), alltext.lower(), phrase)


if __name__ == "__main__":
    unittest.main()
