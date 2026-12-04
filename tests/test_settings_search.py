"""The search box in Settings (merope/ui/settings_search.py + pages/Settings.qml). Offscreen.

    .venv\\Scripts\\python -m unittest tests.test_settings_search -v

Covers: normalising and word matching (prefix, inside a word, typos), ranking and AND-ing of query words, the
"No results" case, schema pages indexed from their schema, entries registered with app.add_settings_search, the
hotkeys on Shortcuts, the real page set (Merope's pages + General + Updates), and in QML: typing in the box,
Enter / openResult landing on the right page and row, Esc-clear, with no QML warnings.
"""
import os
import sys
import time
import unittest
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"))
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QObject, QTimer, QtMsgType, qInstallMessageHandler  # noqa: E402

from merope.ui import settings_search as ss  # noqa: E402

ALLOWED = ("SetProcessDpiAwarenessContext", "DPI awareness", "QWindowsContext", "propagateSizeHints",
           "This plugin does not support")
MESSAGES: list[str] = []


def _handler(mode, ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        if not any(a in msg for a in ALLOWED):
            MESSAGES.append(f"{msg} ({ctx.file}:{ctx.line})" if ctx.file else msg)


def pump(ms=50, until=None, timeout=5.0):
    end = time.time() + timeout
    while True:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()
        if until is None or until() or time.time() > end:
            return


def entries(*raw, page="p", page_title="Page"):
    return [ss.prepare({"page": page, "pageTitle": page_title, **e}) for e in raw]


class Matching(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(ss.normalize("  Push-to-Talk!  "), "push to talk")
        self.assertEqual(ss.normalize("Café  Crème"), "cafe creme")
        self.assertEqual(ss.normalize("API_key"), "api key")
        self.assertEqual(ss.normalize(None), "")

    def test_word_score(self):
        self.assertEqual(ss.word_score("voice", "voice"), 1.0)
        self.assertEqual(ss.word_score("mic", "microphone"), 0.9)          # word prefix
        self.assertEqual(ss.word_score("phone", "microphone"), 0.6)        # inside a word
        self.assertEqual(ss.word_score("microphne", "microphone"), 0.5)    # a letter missing
        self.assertEqual(ss.word_score("vocie", "voice"), 0.5)             # two letters swapped
        self.assertEqual(ss.word_score("microhp", "microphone"), 0.5)      # typo in what was typed so far
        self.assertEqual(ss.word_score("xyz", "voice"), 0.0)
        self.assertEqual(ss.word_score("ab", "cab"), 0.0)                  # too short to match inside

    def test_edit_distance(self):
        self.assertEqual(ss._edit_distance("kitten", "sitting", 5), 3)
        self.assertEqual(ss._edit_distance("ab", "ba", 2), 1)
        self.assertGreater(ss._edit_distance("a", "abcdef", 1), 1)


class Search(unittest.TestCase):
    def setUp(self):
        self.idx = entries(
            {"title": "Push to talk", "subtitle": "Hold it, talk, let go", "section": "Keys", "keywords": ["ptt"]},
            {"title": "Hold before listening", "section": "Push to talk", "keywords": ["delay"]},
            {"title": "Speaker", "subtitle": "Where Merope's voice plays", "section": "Output"},
            {"title": "Voice volume", "section": "Speaking"},
            {"title": "Launch at login", "subtitle": "Start Merope when you sign in", "section": "Startup"},
        )

    def titles(self, q):
        return [r["title"] for r in ss.search(self.idx, q)]

    def test_case_insensitive_prefixes(self):
        self.assertEqual(self.titles("PUSH")[0], "Push to talk")
        self.assertEqual(self.titles("push to")[0], "Push to talk")
        self.assertEqual(self.titles("laun log"), ["Launch at login"])

    def test_title_beats_subtitle_and_section(self):
        # "voice" is the title of one entry and only in the subtitle of another
        self.assertEqual(self.titles("voice"), ["Voice volume", "Speaker"])
        # "push" is a title word in one, a section word in the other
        self.assertEqual(self.titles("push"), ["Push to talk", "Hold before listening"])

    def test_every_word_must_match(self):
        self.assertEqual(self.titles("talk delay"), ["Hold before listening"])
        self.assertEqual(self.titles("voice login"), [])

    def test_keywords_and_fuzzy(self):
        self.assertEqual(self.titles("ptt")[0], "Push to talk")
        self.assertEqual(self.titles("lanch")[0], "Launch at login")

    def test_no_results_and_blank(self):
        self.assertEqual(self.titles("zzzz"), [])
        self.assertEqual(self.titles("   "), [])
        self.assertEqual(self.titles("!!"), [])

    def test_result_shape(self):
        r = ss.search(self.idx, "speaker")[0]
        for k in ("page", "pageTitle", "title", "subtitle", "section", "keywords", "anchor", "score"):
            self.assertIn(k, r)
        self.assertEqual(r["anchor"], "Speaker")                 # anchor defaults to the title
        self.assertFalse(any(k.startswith("_") for k in r))     # no private fields reach QML

    def test_limit_and_dedupe(self):
        many = entries(*[{"title": f"Item {i}"} for i in range(80)], {"title": "Item 1"})
        res = ss.search(many, "item")
        self.assertEqual(len(res), ss.MAX_RESULTS)
        self.assertEqual(len({(r["page"], r["anchor"]) for r in res}), len(res))


class Index(unittest.TestCase):
    SCHEMA = [
        {"title": "Updates", "footer": "Merope checks GitHub", "rows": [
            {"type": "info", "key": "update.status", "text": "status"},
            {"type": "toggle", "key": "update.enabled", "title": "Update myself automatically"},
            {"type": "secret", "secret": "github", "title": "GitHub key", "subtitle": "Read-only access",
             "keywords": ["token", "pat"]},
            {"type": "button", "label": "Get a key", "title": "Make a key on GitHub"},
        ]},
    ]

    def test_schema_entries(self):
        got = ss.schema_entries(self.SCHEMA)
        self.assertEqual([e["title"] for e in got], ["Updates", "Update myself automatically", "GitHub key",
                                                      "Make a key on GitHub"])
        key = got[2]
        self.assertEqual((key["section"], key["anchor"]), ("Updates", "GitHub key"))
        self.assertIn("token", key["keywords"])
        self.assertIn("Get a key", got[3]["keywords"])
        flat = ss.schema_entries([{"type": "toggle", "title": "Alone"}])     # a flat list of rows
        self.assertEqual([e["title"] for e in flat], ["Alone"])

    def test_build_pages_schema_registered_and_providers(self):
        idx = ss.SearchIndex()
        idx.register("voice", [{"title": "Speed", "section": "Speaking"}, {"subtitle": "no title: dropped"}])
        idx.provider("keys", lambda: [{"title": "Push to talk"}])
        idx.provider("broken", lambda: 1 / 0)
        built = idx.build([
            {"id": "voice", "title": "Voice", "subtitle": "How Merope sounds", "icon": "volume", "schema": []},
            {"id": "updates", "title": "Updates", "subtitle": "New versions", "schema": self.SCHEMA},
            {"id": "keys", "title": "Shortcuts", "subtitle": "", "schema": []},
            {"id": "broken", "title": "Broken", "subtitle": "", "schema": []},
        ])
        pages = [e for e in built if e["kind"] == "page"]
        self.assertEqual([e["page"] for e in pages], ["voice", "updates", "keys", "broken"])
        self.assertEqual(pages[0]["anchor"], "")
        speed = next(e for e in built if e["title"] == "Speed")
        self.assertEqual((speed["page"], speed["pageTitle"], speed["icon"]), ("voice", "Voice", "volume"))
        self.assertEqual(len([e for e in built if e["page"] == "voice"]), 2)
        self.assertEqual(ss.search(built, "github key")[0]["title"], "GitHub key")
        self.assertEqual(ss.search(built, "push")[0]["page"], "keys")
        # a page for a registered id that isn't in the registry is not searchable
        self.assertEqual(ss.search(built, "nothing here"), [])

    def test_core_entries_are_well_formed(self):
        for pid, items in ss.CORE_ENTRIES.items():
            for e in items:
                self.assertTrue(e.get("title"), pid)
                self.assertTrue(set(e) <= {"title", "subtitle", "section", "keywords", "anchor"}, (pid, e))
                self.assertIsInstance(e.get("keywords", []), list, (pid, e))


class RealPages(unittest.TestCase):
    """The page set the app registers, through app.settings_search (no window)."""

    @classmethod
    def setUpClass(cls):
        from merope import updater
        from merope.ui import make_qt_app
        from merope.ui import settings_backend as sb
        from merope.ui.preview import make_app, register_plugin_pages
        cls.qt = make_qt_app()
        cls.app = make_app()
        try:
            register_plugin_pages(cls.app)
        except Exception:  # noqa: BLE001 - preview pages are optional here
            pass
        if "general" not in cls.app.pages.ids("settings"):
            from merope import extras
            extras.register_ui(cls.app)
        cls.app.add_settings_page("updates", "Updates", "New versions, and going back", schema=updater.SCHEMA)
        sb.register(cls.app)
        pump(50)

    def first(self, q):
        res = self.app.settings_search.search(q)
        self.assertTrue(res, q)
        return res[0]

    def test_queries_land_on_the_right_page(self):
        cases = {
            "push to talk": ("shortcuts", "Push to talk"),
            "push": ("shortcuts", "Push to talk"),
            "microphone": ("microphone", "Microphone"),
            "voice": ("voice", "Voice"),
            "launch at login": ("general", "Launch at login"),
            "updates": ("updates", "Updates"),
            "restart update": ("updates", "Load a downloaded update"),
            "dictation key": ("dictation", "Dictation key"),
            "reduce motion": ("general", "Reduce motion"),
        }
        for q, (page, title) in cases.items():
            r = self.first(q)
            self.assertEqual((r["page"], r["title"]), (page, title), q)

    def test_registered_entries_and_invalidation(self):
        before = self.app.settings_search.count
        self.app.add_settings_search("voice", [{"title": "Whisper mode", "keywords": ["quiet"]}])
        self.assertEqual(self.app.settings_search.count, before + 1)
        self.assertEqual(self.first("whisper mode")["page"], "voice")
        self.app.add_settings_page("telescope", "Telescope", "Stars", schema=[{"type": "toggle", "title": "Lens cap"}])
        self.assertEqual(self.first("lens")["page"], "telescope")

    def test_plugin_hotkeys_are_searchable(self):
        self.app._hotkey_titles = {"screenshot_note": "Screenshot note"}
        self.app.settings_search.invalidate()
        r = self.first("screenshot note")
        self.assertEqual((r["page"], r["anchor"]), ("shortcuts", "Screenshot note"))


class SettingsQml(unittest.TestCase):
    """The box in the real window: typing filters, Enter opens and reveals, Esc clears, no QML warnings."""

    @classmethod
    def setUpClass(cls):
        from merope.ui import create_shell, make_qt_app
        from merope.ui.preview import make_app
        qInstallMessageHandler(_handler)
        cls.qt = make_qt_app()
        cls.app = make_app()
        cls.shell = create_shell(cls.app, native=False)
        cls.win = cls.shell.main
        cls.win.resize(1100, 720)
        cls.win.show()
        cls.app.open_page("settings")
        pump(300)

    @classmethod
    def tearDownClass(cls):
        cls.shell.hide()
        qInstallMessageHandler(None)

    def setUp(self):
        MESSAGES.clear()
        self.page = self.win.findChild(QObject, "settingsPage")
        self.box = self.win.findChild(QObject, "settingsSearch")
        self.assertIsNotNone(self.page, "Settings page not found")
        self.assertIsNotNone(self.box, "search box not found")

    def tearDown(self):
        self.box.setProperty("text", "")
        pump(80)
        self.assertEqual(MESSAGES, [], "QML warnings:\n" + "\n".join(MESSAGES))

    def results(self):
        v = self.page.property("results")
        return v.toVariant() if hasattr(v, "toVariant") else v

    def test_type_and_open(self):
        self.box.setProperty("text", "launch login")
        pump(50)
        res = self.results()
        self.assertTrue(res)
        self.assertEqual(res[0]["title"], "Launch at login")
        self.box.setProperty("focus", True)
        self.box.accepted.emit()                      # Enter
        pump(100, until=lambda: self.page.property("revealed") == "Launch at login")
        self.assertEqual(self.page.property("currentSub"), "general")
        self.assertEqual(self.page.property("revealed"), "Launch at login")

    def test_open_row_on_qml_page(self):
        self.box.setProperty("text", "hold before listening")
        pump(50)
        self.assertEqual(self.results()[0]["page"], "shortcuts")
        self.box.accepted.emit()
        pump(100, until=lambda: self.page.property("revealed") == "Hold before listening")
        self.assertEqual(self.page.property("currentSub"), "shortcuts")
        self.assertEqual(self.page.property("revealed"), "Hold before listening")

    def test_row_in_a_folded_group_opens_the_fold(self):
        # Models > Seeing your screen sits under "More options": search opens the fold, then flashes the row
        self.box.setProperty("text", "screenshot width")
        pump(50)
        r = self.results()[0]
        self.assertEqual((r["page"], r["title"]), ("models", "Screenshot width"))
        self.assertEqual(r["group"], "General")          # the section the page sits in
        self.box.accepted.emit()
        pump(200, until=lambda: self.page.property("revealed") == "Screenshot width")
        self.assertEqual(self.page.property("currentSub"), "models")
        self.assertEqual(self.page.property("revealed"), "Screenshot width")

    def test_section_title_is_searchable(self):
        self.box.setProperty("text", "listening microphone")
        pump(50)
        self.assertEqual(self.results()[0]["page"], "microphone")

    def test_no_results_then_clear(self):
        self.box.setProperty("text", "qqqqzz")
        pump(50)
        self.assertEqual(self.results(), [])
        self.assertTrue(self.page.property("searching"))
        self.box.setProperty("text", "")
        pump(50)
        self.assertFalse(self.page.property("searching"))


if __name__ == "__main__":
    unittest.main()
