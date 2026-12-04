"""Updates with no GitHub key: the public feed (latest.json in iwuvu/merope-releases) names a tarball of merope/ and
its sha256; a damaged download is never unpacked; with the feed down and no key, she says so plainly.

    .venv\Scripts\python -m unittest tests.test_update_feed -v
"""
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import updater  # noqa: E402

FEED = "https://raw.githubusercontent.com/iwuvu/merope-releases/main/latest.json"


def bundle(files: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(f"Merope-abc/merope/{name}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class Feed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.blob = bundle({"merope/__init__.py": b"x = 2\n", "CHANGELOG.md": b"## v9.9.9 \xc2\xb7 d: new\n"})
        self.latest = {"version": "v9.9.9", "sha": "abc123", "epoch": 2000000000,
                       "bundle": "update/merope.tar.gz", "sha256": hashlib.sha256(self.blob).hexdigest()}
        self.urls = []

    def api(self, url, tok, accept="", timeout=60):
        self.urls.append((url, tok))
        if url == FEED:
            return json.dumps(self.latest).encode()
        if url.endswith("update/merope.tar.gz"):
            return self.blob
        raise AssertionError(url)

    def run_check(self, **kw):
        with mock.patch.object(updater, "_api", self.api), \
                mock.patch.object(updater, "mode", lambda: "archive"), \
                mock.patch.object(updater, "token", kw.get("token", lambda: "")), \
                mock.patch.object(updater, "BUILD", self.tmp / "BUILD"), \
                mock.patch.object(updater, "ROOT", self.tmp), \
                mock.patch.object(updater, "snapshot", lambda *a, **k: None), \
                mock.patch.object(updater, "archive_apply",
                                  lambda info, repo, tok: updater.apply_blob(info, updater.feed_download(info),
                                                                             self.tmp)):
            return updater.check({"update": {"feed": FEED}})

    def test_updates_without_a_key(self):
        msg = self.run_check()
        self.assertIn("updated to abc123", msg)
        self.assertEqual((self.tmp / "merope" / "__init__.py").read_bytes(), b"x = 2\n")
        self.assertEqual(updater.read_build(self.tmp / "BUILD"), ("abc123", 2000000000))
        self.assertTrue(all(tok == "" for _, tok in self.urls))
        self.assertIn(("https://raw.githubusercontent.com/iwuvu/merope-releases/main/update/merope.tar.gz", ""),
                      self.urls)

    def test_damaged_download_changes_nothing(self):
        self.latest["sha256"] = "0" * 64
        msg = self.run_check()
        self.assertIn("damaged", msg)
        self.assertFalse((self.tmp / "merope").exists())

    def test_up_to_date(self):
        updater.write_build("abc123", 2000000000, self.tmp / "BUILD")
        self.assertIn("up to date", self.run_check())

    def test_feed_down_without_key(self):
        def down(url, tok, accept="", timeout=60):
            raise OSError("offline")
        with mock.patch.object(updater, "_api", down), mock.patch.object(updater, "mode", lambda: "archive"), \
                mock.patch.object(updater, "token", lambda: ""):
            msg = updater.check({})
        self.assertIn("couldn't reach the update feed", msg)

    def test_default_feed_is_public(self):
        self.assertEqual(updater.settings({})["feed"], FEED)


if __name__ == "__main__":
    unittest.main()
