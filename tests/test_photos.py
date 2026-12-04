"""Real photos in answers (merope/photos.py) and the overlay's PhotoMark. Fakes only: no network.

    .venv\\Scripts\\python -m unittest tests.test_photos -v
"""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import photos, protocol  # noqa: E402


def jpeg_bytes(w=40, h=30):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 80, 40)).save(buf, format="JPEG")
    return buf.getvalue()


def info(title, lic="CC0", mime="image/jpeg", cats="Ailurus fulgens", desc="Red panda at a zoo", artist="A. Person"):
    return {"title": title, "imageinfo": [{
        "thumburl": f"https://upload.wikimedia.org/thumb/{title}.jpg", "thumbwidth": 800, "thumbheight": 530,
        "url": f"https://upload.wikimedia.org/{title}.jpg", "width": 3900, "height": 2583, "mime": mime,
        "descriptionurl": f"https://commons.wikimedia.org/wiki/{title.replace(' ', '_')}",
        "extmetadata": {"LicenseShortName": {"value": lic}, "LicenseUrl": {"value": "http://cc.org/x"},
                        "Artist": {"value": f"<a href='https://x'>{artist}</a>"},
                        "Categories": {"value": cats}, "ImageDescription": {"value": desc},
                        "ObjectName": {"value": title}}}]}


class FakeNet:
    """Answers the three Wikimedia calls photos.find makes (shapes checked against the live API, Dec 2026)."""

    def __init__(self, wiki_files=("Red_Panda_(1).jpg",), commons_files=(), infos=None, image=None):
        self.calls, self.wiki_files, self.commons_files = [], list(wiki_files), list(commons_files)
        self.infos = infos or {}
        self.image = jpeg_bytes() if image is None else image

    def __call__(self, url):
        self.calls.append(url)
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.netloc == "en.wikipedia.org":
            pages = [{"pageid": i, "title": f"T{i}", "index": i + 1, "pageimage": f}
                     for i, f in enumerate(self.wiki_files)]
            return json.dumps({"query": {"pages": pages}}).encode()
        if u.netloc == "commons.wikimedia.org" and q.get("generator") == "search":
            pages = [{"title": t, "index": i + 1, "ns": 6} for i, t in enumerate(self.commons_files)]
            return json.dumps({"query": {"pages": pages}}).encode()
        if u.netloc == "commons.wikimedia.org" and q.get("prop") == "imageinfo":
            titles = q["titles"].split("|")
            norm = [{"from": t, "to": t.replace("_", " ")} for t in titles if "_" in t]
            pages = [self.infos.get(t, info(t.replace("_", " "))) for t in titles]
            for p in pages:
                p["title"] = p["title"].replace("_", " ")
            return json.dumps({"query": {"normalized": norm, "pages": pages}}).encode()
        if u.netloc == "upload.wikimedia.org":
            return self.image
        raise AssertionError(f"unexpected url {url}")


class PhotoFind(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_finds_caches_and_credits(self):
        net = FakeNet()
        e = photos.find("Red panda", get=net, folder=self.dir)
        self.assertIsNotNone(e)
        self.assertTrue(Path(e["path"]).is_file())
        self.assertEqual(e["licence"], "CC0")
        self.assertEqual(e["author"], "A. Person")
        self.assertTrue(e["source"].startswith("https://commons.wikimedia.org/wiki/File:"))
        self.assertIn("Photo: A. Person", e["credit"])
        self.assertIn("Wikimedia Commons", e["credit"])
        idx = json.loads((self.dir / "index.json").read_text(encoding="utf-8"))
        self.assertIn("red panda", idx)
        self.assertEqual(idx["red panda"]["licence_url"], "http://cc.org/x")
        n = len(net.calls)
        again = photos.find("red  panda!", get=net, folder=self.dir)   # the same query: from the cache
        self.assertEqual(again["file"], e["file"])
        self.assertEqual(len(net.calls), n)
        # the request carries only the query words
        self.assertTrue(any("red+panda" in c for c in net.calls))

    def test_user_agent_is_generic(self):
        ua = photos.user_agent()
        self.assertTrue(ua.startswith("Merope/"))
        self.assertNotIn("@", ua)
        self.assertNotIn("you", ua.lower())

    def test_unsafe_query_never_goes_online(self):
        net = FakeNet()
        for q in ("nude beach", "porn", "autopsy photo", "gore", ""):
            self.assertIsNone(photos.find(q, get=net, folder=self.dir))
        self.assertEqual(net.calls, [])

    def test_unsafe_or_unfree_files_are_skipped(self):
        infos = {"A.jpg": info("A.jpg", lic="CC BY-NC 2.0"),
                 "B.jpg": info("B.jpg", cats="Nude women|Beaches"),
                 "C.jpg": info("C.jpg", lic="Fair use"),
                 "File:D.jpg": info("File:D.jpg", lic="CC BY-SA 4.0")}
        net = FakeNet(wiki_files=("A.jpg", "B.jpg", "C.jpg"), commons_files=("File:D.jpg",), infos={
            "File:A.jpg": infos["A.jpg"], "File:B.jpg": infos["B.jpg"], "File:C.jpg": infos["C.jpg"],
            "File:D.jpg": infos["File:D.jpg"]})
        e = photos.find("beach", get=net, folder=self.dir)
        self.assertIsNotNone(e)
        self.assertEqual(e["licence"], "CC BY-SA 4.0")
        self.assertIn("D", e["title"])

    def test_no_free_result_is_none(self):
        net = FakeNet(wiki_files=("A.jpg",), infos={"File:A.jpg": info("File:A.jpg", lic="All rights reserved")})
        self.assertIsNone(photos.find("thing", get=net, folder=self.dir))
        self.assertFalse(any(self.dir.glob("*.jpg")))

    def test_not_an_image_is_rejected(self):
        net = FakeNet(image=b"<html>nope</html>")
        self.assertIsNone(photos.find("red panda", get=net, folder=self.dir))

    def test_offline_is_none(self):
        def down(url):
            raise OSError("offline")
        self.assertIsNone(photos.find("red panda", get=down, folder=self.dir))

    def test_licences(self):
        for ok in ("CC0", "CC BY 4.0", "CC BY-SA 3.0", "Public domain", "PD-US", "CC-BY-SA-4.0"):
            self.assertTrue(photos.licence_ok(ok), ok)
        for bad in ("CC BY-NC 2.0", "CC BY-ND 4.0", "Fair use", "", "All rights reserved"):
            self.assertFalse(photos.licence_ok(bad), bad)

    def test_resolve_mark_places_it_and_keeps_its_word(self):
        net = FakeNet()
        m = photos.resolve_mark({"type": "photo", "query": "red panda", "caption": "A red panda", "at": "panda",
                                 "in": "c1"}, None, get=net, folder=self.dir)
        self.assertEqual(m["type"], "photo")
        self.assertEqual(m["at"], "panda")
        self.assertEqual(m["caption"], "A red panda")
        self.assertNotIn("in", m)
        for k in ("x", "y", "w", "h", "path", "file", "credit"):
            self.assertIn(k, m)
        self.assertTrue(0 <= m["x"] <= 1000 and 0 <= m["y"] <= 1000)
        self.assertIsNone(photos.resolve_mark({"type": "photo", "query": "naked"}, None, get=net, folder=self.dir))

    def test_prompt_offers_photos(self):
        for s in (protocol.SYSTEM_NORM, protocol.SYSTEM_PX):
            self.assertIn('"type":"photo","query"', s)
            self.assertIn('"caption"', s)


class PhotoOverlay(unittest.TestCase):
    def test_photo_mark_paints_with_caption(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QImage, QPainter
        from PySide6.QtWidgets import QApplication
        from merope import fx
        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.jpg"
            p.write_bytes(jpeg_bytes(400, 300))
            mk = fx.PhotoMark(QRectF(100, 100, 320, 400), p, "A red panda", "Photo: A · CC0 · Wikimedia Commons", 0.0)
            self.assertIsNotNone(mk.scaled)
            self.assertLess(mk.rect.height(), 400)          # fitted to the photo's aspect, plus the caption
            img = QImage(800, 700, QImage.Format_ARGB32_Premultiplied)
            img.fill(0)
            painter = QPainter(img)
            mk.paint(painter, 5.0, 1.0)
            painter.end()
            self.assertNotEqual(img.pixelColor(260, 200).alpha(), 0)
            bad = fx.PhotoMark(QRectF(0, 0, 300, 300), Path(d) / "missing.jpg", "", "", 0.0)
            self.assertIsNone(bad.scaled)
        self.assertIn("photo", fx.PINNED_TYPES)


if __name__ == "__main__":
    unittest.main()
