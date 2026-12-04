"""do_app recipes (merope/macros/) against a fake merope.plat with a fake WhatsApp accessibility tree modelled on the
real one (WhatsApp Desktop 2.24 WebView2, inspected live): search box, search results with Chats/Messages sections,
header, composer, attachment preview, sent bubble. No real input is sent and nothing is sent anywhere."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from merope import guard as G  # noqa: E402
from merope import macros as M  # noqa: E402
from merope import permits as P  # noqa: E402
from merope.macros import files as F  # noqa: E402
from merope.macros import whatsapp as W  # noqa: E402
from merope.plat.base import Element, Window  # noqa: E402

WIN = Window(handle=101, title="WhatsApp", app="WhatsApp.Root.exe", pid=7, rect=(0, 0, 2560, 1440))
POPUP = (2400, 1250, 150, 100)


class FakeWhatsApp:
    """Enough of merope.plat for the recipes, with WhatsApp's behaviour behind it."""
    name = "win"

    def __init__(self, chats=("Da brotherz", "البيت", "the user (You)"), installed=True, draft=None,
                 elevated=False, composer="Type a message to group {}", popup=False, named_bubbles=True,
                 ocr=False, enter_lost=False, popup_at_enter=False):
        self.chats = list(chats)
        self.composer_name = composer        # "Message {}" is the name learned on the user's PC (data/knowhow)
        self.popup = popup                   # a "ReminderWindow" over the message box: it eats Enter until clicked
        self.named_bubbles = named_bubbles   # False: bubbles have no accessible name (only OCR can see them)
        self.enter_lost = enter_lost         # Enter empties the box but nothing arrives (what failed 4 of 5 times)
        self.popup_at_enter = popup_at_enter  # the popup shows up just as Enter is pressed and takes it
        if ocr:
            self.ocr_lines = self._ocr
        self.installed, self.elevated = installed, elevated
        self.search = ""
        self.open = None
        self.preview = list(draft or [])     # file names in the attachment preview
        self.sent = []                        # (chat, file name) of messages that went out
        self.composer_text = ""
        self.clip = []
        self.keys = []
        self.clicks = []
        self.invoked = []
        self.launched = False
        self.dialog = False
        self._live = {}

    # windows
    def top_windows(self):
        return [101] if self.launched else []

    def window(self, h):
        return WIN

    def is_own_window(self, w):
        return False

    def launch_app(self, name, wait_s=8.0):
        if not self.installed:
            return None
        self.launched = True
        return WIN

    def focus_window(self, w, timeout_s=0.6):
        return True

    def foreground(self):
        return WIN

    def window_elevated(self, w):
        return self.elevated

    # clipboard
    def set_clipboard_files(self, paths):
        self.clip = [str(p) for p in ([paths] if isinstance(paths, str) else paths)]
        return True

    def clipboard_files(self):
        return list(self.clip)

    # input
    def click(self, x, y, button="left", count=1):
        self.clicks.append((x, y))
        px, py, pw, ph = POPUP
        if self.popup and px <= x <= px + pw and py <= y <= py + ph:
            self.popup = False
        return True

    def press_combo(self, combo):
        self.keys.append(combo)
        if combo == "ctrl+v" and self.open and self.clip:
            self.preview += [Path(p).name for p in self.clip]
        elif combo == "escape":
            if self.dialog:
                self.dialog = False         # Esc again = Cancel
            elif self.preview:
                self.dialog = True          # real WhatsApp: "Discard selection?" Discard / Cancel
            elif self.open:
                self.open = None
        elif combo == "enter" and self.popup_at_enter and self.composer_text:
            self.popup_at_enter, self.popup = False, True
        elif combo == "enter" and self.popup:
            pass                            # the popup has the keys: nothing is sent
        elif combo == "enter" and self.enter_lost:
            self.composer_text = ""
        elif combo == "enter" and self.open:
            if self.preview:
                self.sent += [(self.open, f) for f in self.preview]
                self.preview = []
            elif self.composer_text:
                self.sent.append((self.open, "text:" + self.composer_text))
                self.composer_text = ""
        elif combo == "delete":
            self.composer_text = ""
        return True

    def paste_text(self, text, verify=True):
        self.composer_text = text
        return True

    def ax_focused(self):
        return None

    # accessibility
    def _el(self, out, role, name, rect, value="", patterns=(), action=None):
        e = Element(id=f"e{len(out)}", name=name, role=role, rect=rect, value=value, patterns=list(patterns))
        out.append(e)
        self._live[e.id] = action
        return e

    def ax_tree(self, window=None, max_nodes=150, visible_only=True):
        out = []
        self._live = {}
        self._el(out, "Window", "WhatsApp", (0, 0, 2560, 1440))
        self._el(out, "Edit", "" if self.search else "Search or start a new chat", (120, 104, 765, 19),
                 value=self.search, patterns=["value"], action=("search",))
        y = 180
        if self.search:
            self._el(out, "DataGrid", "Search results.", (59, 173, 844, 400))
            self._el(out, "DataItem", "Chats", (59, y, 844, 41))
            y += 41
            hits = [c for c in self.chats if self.search.lower() in c.lower()]
        else:
            self._el(out, "DataGrid", "Chat list", (59, 173, 834, 26000))
            hits = self.chats
        for c in hits:
            self._el(out, "DataItem", f"1 unread message {c} 08:17 someone : hi Pinned chat", (59, y, 844, 69))
            self._el(out, "DataItem", f"1 unread message {c} 08:17", (136, y + 12, 745, 22), patterns=["select"],
                     action=("open", c))
            y += 69
        if self.search:
            self._el(out, "DataItem", "Messages", (59, y, 844, 41))
            self._el(out, "DataItem", "General 8/12/2026 +216 : Da Brothers rocks", (59, y + 41, 844, 69),
                     patterns=["select"], action=("open", "General"))
        if self.open:
            self._el(out, "Button", f"Group info {self.open}", (902, 36, 1469, 58), patterns=["invoke"])
            self._el(out, "Text", self.open, (966, 46, 76, 19))
            for i, (chat, f) in enumerate(self.sent):
                if chat == self.open and not f.startswith("text:"):
                    self._el(out, "Button", f"PDF {f} 7 pages • PDF • 1 MB 07:3{i} Pending", (2094, 900 + i, 298, 60),
                             patterns=["invoke"])
                elif chat == self.open and self.named_bubbles:
                    self._el(out, "Text", f[5:], (2094, 900 + i, 298, 20))
            self._el(out, "Edit", self.composer_name.format(self.open), (1104, 1394, 1291, 21),
                     value=self.composer_text or "\n", patterns=["value"])
            if self.preview:
                self._el(out, "Edit", "Add a caption", (1453, 1306, 529, 23), value="\n", patterns=["value"])
                for f in self.preview:
                    self._el(out, "Text", f, (1559, 113, 367, 16))
                    self._el(out, "Button", f"Open document, {f}, it has 7 pages", (1649, 1365, 57, 64))
                self._el(out, "Button", f"Send {len(self.preview)} selected", (2490, 1367, 55, 55),
                         patterns=["invoke"], action=("send",))
            if self.popup:
                self._el(out, "Window", "ReminderWindow", POPUP)
            if self.dialog:
                self._el(out, "Window", "Discard selection?", (1151, 643, 258, 154))
                self._el(out, "Button", "Discard", (1165, 708, 230, 35), patterns=["invoke"], action=("discard",))
                self._el(out, "Button", "Cancel", (1165, 749, 230, 35), patterns=["invoke"])
        return out[:max_nodes]

    def ax_set_value(self, el, text):
        act = self._live.get(el.id if isinstance(el, Element) else el)
        if act and act[0] == "search":
            self.search = text
            return True
        return False

    def ax_invoke(self, el):
        act = self._live.get(el.id if isinstance(el, Element) else el)
        self.invoked.append(el.name)
        if act and act[0] == "open":
            self.open = act[1]
            return "select"
        if act and act[0] == "discard":
            self.preview, self.dialog = [], False
            return "invoke"
        if act and act[0] == "send":
            self.press_combo("enter")
            return "invoke"
        return "click"

    def open_path(self, path):
        return True

    def _ocr(self, rect):
        """OCR of the conversation: one line per text message in the open chat."""
        out = []
        for i, (chat, f) in enumerate(self.sent):
            if chat == self.open and f.startswith("text:"):
                words, x = [], 2094
                for w in f[5:].split():
                    words.append((w, (x, 900 + i * 30, 10 * len(w), 18)))
                    x += 10 * len(w) + 6
                out.append({"text": f[5:], "rect": (2094, 900 + i * 30, x - 2094, 18), "words": words})
        return out


class FakeApp:
    def __init__(self, verdicts=("allow",), mode="auto"):
        self.cfg = {"permissions": {"mode": mode}}
        self.verdicts = list(verdicts)
        self.asked = []
        self.turn_id = 1

    def consent(self, title, detail, **kw):
        self.asked.append(title)
        return self.verdicts.pop(0) if self.verdicts else "deny"


class Base(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        (d / "Desktop").mkdir()
        (d / "Documents").mkdir()
        (d / "Downloads").mkdir()
        self.pdf = d / "Desktop" / "eMushrif_SmartBus_Deal_Playbook_AR.pdf"
        self.pdf.write_bytes(b"%PDF-1.4 x" * 100)
        (d / "Desktop" / "eMushrif_SmartBus_New_Findings_AR.pdf").write_bytes(b"%PDF")
        (d / "Documents" / "notes.txt").write_text("x")
        self.home = d
        self._roots = F.search_roots
        F.search_roots = lambda home=None: self._roots(d)
        W.set_trusted(W.DEFAULT_TRUSTED)
        P.use_folder(d / "permits")                 # one-use permits never touch data/
        self._nudge = W._nudge_path
        W._nudge_path = lambda: d / "wa_link_nudge.json"

    def tearDown(self):
        F.search_roots = self._roots
        P.use_folder(None)
        W._nudge_path = self._nudge

    def run_macro(self, p, app, action, args, text=""):
        return M.run(app, {"app": "whatsapp", "action": action, "args": args}, {"text": text}, p=p,
                     sleep=lambda s: None)


class Names(unittest.TestCase):
    def test_titles_and_tiers(self):
        self.assertEqual(W.chat_title("1 unread message Da brotherz 08:17 اليسع : 0:29 Pinned chat"), "Da brotherz")
        self.assertEqual(W.chat_title("Med 2020 🧠 🧬 Yesterday MD : Surgery"), "Med 2020 🧠 🧬")
        self.assertEqual(W.chat_title("24 unread messages App Dev FPMP Yesterday ~Ali"), "App Dev FPMP")
        self.assertEqual(W.match_tier("Da brotherz", "da brotherz"), 3)
        self.assertEqual(W.match_tier("Da brotherz", "Da Brothers"), 1)
        self.assertEqual(W.match_tier("Sam Jones", "Sam"), 2)
        self.assertEqual(W.match_tier("Samir", "Sam"), 0)

    def test_trusted_pattern_is_forgiving_but_specific(self):
        rx = W.chat_pattern("Da Brothers")
        for s in ("send it to Da brotherz", "dabrothers chat", "Da Brothers", "da  brothers"):
            self.assertTrue(rx.search(s), s)
        for s in ("my brothers", "Dad brothers", "da brothersome"):
            self.assertFalse(rx.search(s), s)

    def test_guard_uses_the_config_list(self):
        G.set_trusted_chats(["Da Brothers"])
        self.assertTrue(G.trusted_chat_send("send the pdf to Da brotherz"))
        self.assertEqual(G.check_drive_goal("Send the PDF to Da Brothers on WhatsApp").decision, "allow")
        G.set_trusted_chats(["Family"])
        self.assertFalse(G.trusted_chat_send("send the pdf to Da brotherz"))
        self.assertEqual(G.check_drive_goal("Send the PDF to Da Brothers on WhatsApp").decision, "ask")
        G.set_trusted_chats(["Da Brothers"])

    def test_setup_reads_config(self):
        class A:
            cfg = {"macros": {"whatsapp": {"trusted_chats": ["Team"]}}}
        W.setup(A())
        self.assertEqual(W.trusted_chats(), ["Team"])
        self.assertTrue(G.trusted_chat_send("send the file to team"))
        A.cfg = {}
        W.setup(A())
        self.assertEqual(W.trusted_chats(), ["Da Brothers"])


class Files(Base):
    def test_resolve_exact_and_ambiguous(self):
        path, err = F.resolve_file(str(self.pdf))
        self.assertEqual(path, str(self.pdf.resolve()))
        path, err = F.resolve_file("eMushrif Deal Playbook")
        self.assertEqual(Path(path).name, self.pdf.name)
        path, err = F.resolve_file("eMushrif pdf")
        self.assertIsNone(path)
        self.assertEqual(err["ending"], "NeedsYou")
        self.assertIn("New_Findings", err["ask"])
        self.assertIn("Deal_Playbook", err["ask"])
        path, err = F.resolve_file("nothing like this")
        self.assertEqual(err["ending"], "Failed")
        path, err = F.resolve_file("notes txt")
        self.assertTrue(path.endswith("notes.txt"))


class SendFile(Base):
    def test_full_flow_sends_once_with_evidence(self):
        p, app = FakeWhatsApp(), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "name": "eMushrif Deal Playbook"},
                           text="what's that")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["ending"], "Finished")
        self.assertEqual(p.sent, [("Da brotherz", self.pdf.name)])
        ev = "\n".join(r["evidence"])
        for want in ("Da brotherz", "clipboard holds", "attachment preview is open", "Send 1 selected",
                     "new message in 'Da brotherz'"):
            self.assertIn(want, ev)
        self.assertEqual(app.asked, [])          # Da Brothers is trusted for files: no card
        self.assertEqual(p.search, "")           # search box cleared again
        self.assertIn("Da brotherz", " ".join(p.invoked))

    def test_untrusted_chat_asks_and_no_means_nothing_sent(self):
        p = FakeWhatsApp(chats=("Sam Jones", "Sami"))
        app = FakeApp(["deny"])
        r = self.run_macro(p, app, "send_file", {"chat": "Sam Jones", "path": str(self.pdf)}, text="hmm")
        self.assertFalse(r["ok"])
        self.assertEqual(r["ending"], "SafetyStop")
        self.assertEqual(p.sent, [])
        self.assertEqual(p.preview, [])          # the preview was removed again
        self.assertEqual(len(app.asked), 1)
        # the no is remembered for the rest of the turn: no second card
        r = self.run_macro(p, app, "send_file", {"chat": "Sam Jones", "path": str(self.pdf)}, text="hmm")
        self.assertEqual(r["ending"], "SafetyStop")
        self.assertEqual(len(app.asked), 1)
        app.turn_id += 1                         # next turn: asks again
        app.verdicts = ["allow"]
        r = self.run_macro(p, app, "send_file", {"chat": "Sam Jones", "path": str(self.pdf)}, text="hmm")
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(app.asked), 2)

    def test_request_naming_chat_and_file_is_the_approval(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), FakeApp([])
        r = self.run_macro(p, app, "send_file", {"chat": "Sam Jones", "path": str(self.pdf)},
                           text="send the eMushrif playbook to Sam Jones on WhatsApp")
        self.assertTrue(r["ok"], r)
        self.assertEqual(app.asked, [])
        self.assertIn("your request is the approval", "\n".join(r["evidence"]))

    def test_dry_run_never_sends_and_clears_the_preview(self):
        p, app = FakeWhatsApp(), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "path": str(self.pdf), "dry_run": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [])
        self.assertEqual(p.preview, [])
        self.assertNotIn("enter", p.keys)
        self.assertEqual(app.asked, [])
        self.assertIn("dry run: stopped before Send", "\n".join(r["evidence"]))
        self.assertEqual(p.open, "Da brotherz")  # Esc + Discard removed the preview only, the chat stayed open
        self.assertIn("Discard", p.invoked)
        self.assertFalse(p.dialog)

    def test_ambiguous_chat_asks_and_does_nothing(self):
        p, app = FakeWhatsApp(chats=("Team Alpha", "Team Beta")), FakeApp()
        r = self.run_macro(p, app, "send_file", {"chat": "Team", "path": str(self.pdf)})
        self.assertEqual(r["ending"], "NeedsYou")
        self.assertIn("Team Alpha", r["ask"])
        self.assertIn("Team Beta", r["ask"])
        self.assertIsNone(p.open)
        self.assertEqual(p.sent, [])
        self.assertEqual(p.clip, [])

    def test_ambiguous_file_asks_before_touching_whatsapp(self):
        p, app = FakeWhatsApp(), FakeApp()
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "name": "eMushrif"})
        self.assertEqual(r["ending"], "NeedsYou")
        self.assertFalse(p.launched)

    def test_message_hits_are_not_chats(self):
        p, app = FakeWhatsApp(chats=("Family",)), FakeApp()
        r = self.run_macro(p, app, "open_chat", {"chat": "General"})
        self.assertFalse(r["ok"])
        self.assertIsNone(p.open)

    def test_existing_draft_is_discarded_never_sent_along(self):
        # default: a leftover unsent attachment is discarded first (the user asked Merope to clear it herself)
        p, app = FakeWhatsApp(draft=["Lenses.html"]), FakeApp(["allow"])
        p.open = "Da brotherz"
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "path": str(self.pdf)})
        self.assertNotIn(("Da brotherz", "Lenses.html"), p.sent)
        self.assertIn("Discard", p.invoked)
        self.assertTrue(any("Lenses.html" in e and "not sent" in e for e in r["evidence"]), r["evidence"])

    def test_existing_draft_left_alone_when_auto_discard_is_off(self):
        p, app = FakeWhatsApp(draft=["Lenses.html"]), FakeApp(["allow"])
        app.cfg["macros"] = {"whatsapp": {"discard_stale_attachments": False}}
        p.open = "Da brotherz"
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "path": str(self.pdf)})
        self.assertEqual(r["ending"], "NeedsYou")
        self.assertIn("Lenses.html", r["ask"])
        self.assertEqual(p.preview, ["Lenses.html"])  # left exactly as found
        self.assertEqual(p.sent, [])

    def test_no_desktop_app_routes_to_the_browser(self):
        p, app = FakeWhatsApp(installed=False), FakeApp()
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "path": str(self.pdf)})
        self.assertFalse(r["ok"])
        self.assertIn("web.whatsapp.com", r["route"])

    def test_elevated_window_is_a_safety_stop(self):
        p, app = FakeWhatsApp(elevated=True), FakeApp()
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "path": str(self.pdf)})
        self.assertEqual(r["ending"], "SafetyStop")


class SendText(Base):
    def test_text_flow_and_dry_run(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way", "dry_run": True})
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [])
        self.assertEqual(p.composer_text, "")
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertEqual(len(app.asked), 1)


class Tool(Base):
    def test_format_and_registry_wiring(self):
        p, app = FakeWhatsApp(), FakeApp()
        r = self.run_macro(p, app, "send_file", {"chat": "Da Brothers", "name": "eMushrif"})
        txt = M.format_result("whatsapp", "send_file", r)
        self.assertTrue(txt.startswith("NEEDS YOU"))
        r = M.run(app, {"app": "whatsapp", "action": "fly"}, {}, p=p)
        self.assertIn("no action", r["detail"])
        self.assertTrue(M.format_result("whatsapp", "fly", r).startswith("FAILED"))
        self.assertEqual(M._split({"action": "whatsapp.send_file", "chat": "x"})[:2], ("whatsapp", "send_file"))

    def test_hint_keys_live_in_the_recipe(self):
        self.assertEqual(M.hint_keys("click the WhatsApp search bar"), ["ctrl+f", "ctrl+alt+/"])
        self.assertEqual(M.hint_keys("click the search bar"), [])


class ScreenTextHardened(Base):
    """The screen route for text, with what was learned on the user's PC (data/knowhow/whatsapp.jsonl): the box is
    the Edit named 'Message <chat>', Enter (never the Send button), a ReminderWindow popup, proof by the newest
    bubble or OCR, and one approval used once for exactly the text."""

    def test_message_box_named_message_chat(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",), composer="Message {}"), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertNotIn("Send", " ".join(p.invoked))           # Enter, never a Send button
        ev = "\n".join(r["evidence"])
        self.assertIn("chat header checked before typing", ev)
        self.assertIn("approval used once", ev)

    def test_popup_is_dismissed_before_typing(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",), popup=True), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertFalse(p.popup)
        self.assertIn("ReminderWindow", "\n".join(r["evidence"]))
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])

    def test_popup_that_eats_enter_gets_one_more_enter_and_sends_once(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",), popup_at_enter=True), FakeApp(["allow"])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])
        self.assertEqual(p.keys.count("enter"), 2)

    def test_ocr_proves_it_when_bubbles_have_no_names(self):
        p = FakeWhatsApp(chats=("Sam Jones",), named_bubbles=False, ocr=True)
        r = self.run_macro(p, FakeApp(["allow"]), "send_text", {"chat": "Sam Jones", "text": "update it bro"},
                           text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertIn("(OCR)", "\n".join(r["evidence"]))

    def test_no_proof_is_an_honest_failure(self):
        p = FakeWhatsApp(chats=("Sam Jones",), enter_lost=True, ocr=True)
        r = self.run_macro(p, FakeApp(["allow"]), "send_text", {"chat": "Sam Jones", "text": "on my way"},
                           text="tell Sam")
        self.assertFalse(r["ok"])
        self.assertEqual(r["ending"], "CouldNotSee")
        self.assertTrue(r.get("pressed_send"))                   # never pressed again by itself
        self.assertIn("couldn't see the new message", r["detail"])
        self.assertEqual(p.keys.count("enter"), 1)

    def test_changed_text_asks_again(self):
        p = FakeWhatsApp(chats=("Sam Jones",))
        app = FakeApp(["allow", "deny"])
        first = app.consent

        def consent(title, detail, **kw):         # the user edits the box while the card is up
            v = first(title, detail, **kw)
            if len(app.asked) == 1:
                p.composer_text = "on my way, 5 min"
            return v
        app.consent = consent
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertFalse(r["ok"])
        self.assertEqual(r["ending"], "SafetyStop")
        self.assertEqual(len(app.asked), 2)
        self.assertIn("changed", app.asked[1])
        self.assertEqual(p.sent, [])

    def test_request_approval_is_spent_once(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), FakeApp(["deny"])
        said = "send on my way to Sam Jones on whatsapp"
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text=said)
        self.assertTrue(r["ok"], r)
        self.assertEqual(app.asked, [])                         # the request named chat and text
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text=said)
        self.assertFalse(r["ok"])                                # the same message again: asked, and said no
        self.assertEqual(len(app.asked), 1)
        self.assertIn("already went", app.asked[0])
        self.assertEqual(p.sent, [("Sam Jones", "text:on my way")])

    def test_tree_proof_helpers(self):
        from merope.plat.base import Element
        box = Element(id="b", name="Message Sam", role="Edit", rect=(1100, 1390, 1290, 21), value="\n")
        head = Element(id="h", name="Contact info Sam", role="Button", rect=(900, 36, 1400, 58))
        old = Element(id="o", name="hi 08:10 Read", role="Text", rect=(2090, 800, 200, 20))
        mine = Element(id="m", name="on my way 08:17 Delivered", role="Text", rect=(2090, 900, 200, 20))
        theirs = Element(id="t", name="on my way", role="Text", rect=(1000, 950, 150, 20))
        self.assertIs(W.last_bubble([box, head, old, mine], box), mine)
        self.assertTrue(W.outgoing(mine, box))
        self.assertFalse(W.outgoing(theirs, box))
        self.assertFalse(W.sent_by_tree([box, head, old, mine], "on my way", 1, (mine.name, mine.rect))[0])
        self.assertTrue(W.sent_by_tree([box, head, old, mine], "on my way", 0)[0])
        self.assertTrue(W.sent_by_tree([box, head, old, mine], "on my way", 1, ("x", (0, 0, 0, 0)))[0])
        full = Element(id="b", name="Message Sam", role="Edit", rect=box.rect, value="on my way")
        self.assertFalse(W.sent_by_tree([full, head, mine], "on my way", 0)[0])
        self.assertTrue(W.same_text(" on  my\nway ", "on my way"))
        self.assertEqual(W.open_title([box, head]), "Sam")
        lines = [{"text": "on my way", "rect": (0, 0, 90, 18),
                  "words": [("on", (0, 0, 20, 18)), ("my", (26, 0, 20, 18)), ("way", (52, 0, 30, 18))]}]
        self.assertEqual(W.ocr_hits("on my way", lines), 1)
        self.assertEqual(W.ocr_hits("see you", lines), 0)


class FakeAsks:
    def __init__(self, answers):
        self.answers, self.questions = list(answers), []

    def ask(self, question, options=(), cancelled=None, speak=True):
        self.questions.append((question, list(options)))
        return self.answers.pop(0) if self.answers else None


class LinkNudge(Base):
    def app(self, answers, bridge_state="off"):
        app = FakeApp(["allow", "allow"])
        app.asks = FakeAsks(answers)
        app.opened, app.ran = [], []
        app.open_page = lambda pid, **kw: app.opened.append(pid)
        app.ui = lambda fn, *a: app.ran.append(fn)

        class B:
            def status(self):
                return bridge_state

            def has_session(self):
                return False
        app.wa_bridge = B()
        return app

    def test_screen_send_offers_link_once_a_day(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",)), self.app([W.LINK_YES])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(app.asks.questions[-1][0], W.LINK_ASK)
        self.assertEqual(app.opened, ["settings/integrations"])
        self.assertEqual(len(app.ran), 1)                        # Link WhatsApp started on the GUI thread
        self.assertIn("Linked devices", "\n".join(r["evidence"]))
        n = len(app.asks.questions)
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "see you"}, text="tell Sam")
        self.assertTrue(r["ok"], r)
        self.assertEqual(len(app.asks.questions), n)             # not again today
        self.assertTrue(W.nudge_due(now=__import__("time").time() + W.NUDGE_EVERY + 1))

    def test_failed_screen_send_says_so_and_not_now_opens_nothing(self):
        p, app = FakeWhatsApp(chats=("Sam Jones",), enter_lost=True), self.app([W.LINK_NO])
        r = self.run_macro(p, app, "send_text", {"chat": "Sam Jones", "text": "on my way"}, text="tell Sam")
        self.assertFalse(r["ok"])
        self.assertTrue(app.asks.questions[-1][0].startswith("That didn't go through on screen."))
        self.assertEqual(app.opened, [])
        self.assertFalse(W.nudge_due())

    def test_no_offer_when_linked_or_dry_run(self):
        app = self.app([W.LINK_YES], bridge_state="linked")
        self.assertEqual(W.offer_link(M.Ctx(app), False), "")
        app2 = self.app([W.LINK_YES])
        self.assertEqual(W.offer_link(M.Ctx(app2, dry_run=True), True), "")
        self.assertEqual(app2.asks.questions, [])


if __name__ == "__main__":
    unittest.main()
