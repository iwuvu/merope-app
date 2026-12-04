"""merope/updater.py: the archive update writes only merope/ code, never data, and prunes files that went away."""
import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from merope import updater


def tarball(files: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, (data, mode) in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class UpdaterTest(unittest.TestCase):
    def test_safe_rel(self):
        top = "iwuvu-rea-heyclicky-abc123/"
        self.assertEqual(updater._safe_rel(top + "merope/merope/main.py"), "merope/main.py")
        self.assertIsNone(updater._safe_rel(top + "rea/x.py"))                    # not Merope
        self.assertIsNone(updater._safe_rel(top + "merope/data/chats/a.json"))    # personal data
        self.assertIsNone(updater._safe_rel(top + "merope/config.json"))
        self.assertIsNone(updater._safe_rel(top + "merope/../evil.py"))
        self.assertIsNone(updater._safe_rel(top + "merope/models/x.onnx"))

    def test_unpack_and_prune(self):
        top = "r-abc/"
        blob = tarball({top + "merope/merope/a.py": (b"new", 0o644),
                        top + "merope/scripts/run.sh": (b"#!/bin/sh", 0o755),
                        top + "merope/data/secret.json": (b"x", 0o644),
                        top + "README.md": (b"repo", 0o644)})
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            (dest / "merope").mkdir()
            (dest / "merope" / "a.py").write_text("old")
            (dest / "merope" / "gone.py").write_text("old")
            (dest / "data").mkdir()
            (dest / "data" / "secret.json").write_text("mine")
            written = updater.unpack(blob, dest)
            self.assertEqual(sorted(written), ["merope/a.py", "scripts/run.sh"])
            self.assertEqual((dest / "merope" / "a.py").read_text(), "new")
            self.assertEqual((dest / "data" / "secret.json").read_text(), "mine")
            self.assertFalse((dest / "README.md").exists())
            n = updater.prune(["merope/a.py", "merope/gone.py", "data/secret.json"], written, dest)
            self.assertEqual(n, 1)
            self.assertFalse((dest / "merope" / "gone.py").exists())
            self.assertTrue((dest / "data" / "secret.json").exists())

    def test_build_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "BUILD"
            self.assertEqual(updater.read_build(p), ("", 0))
            updater.write_build("abc", 1700000000, p)
            self.assertEqual(updater.read_build(p), ("abc", 1700000000))

    def test_settings_defaults(self):
        s = updater.settings({"update": {"check_minutes": 5}})
        self.assertEqual(s["check_minutes"], 5)
        self.assertTrue(s["enabled"])
        self.assertEqual(s["branch"], "main")

    def test_snapshot_and_rollback(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d)
            (dest / "merope").mkdir()
            (dest / "merope" / "a.py").write_text("v1")
            (dest / "data").mkdir()
            (dest / "data" / "mine.json").write_text("keep")
            (dest / ".manifest").write_text("merope/a.py\n")
            updater.write_build("aaaaaaa1", 1, dest / "BUILD")
            blob = tarball({"r/merope/merope/a.py": (b"v2", 0o644), "r/merope/merope/new.py": (b"n", 0o644)})
            snap = updater.snapshot(dest, ["merope/a.py"])
            new = updater.unpack(blob, dest)
            (dest / ".manifest").write_text("\n".join(new) + "\n")
            updater.write_build("bbbbbbb2", 2, dest / "BUILD")
            self.assertEqual(snap.name, "aaaaaaa")
            self.assertEqual((dest / "merope" / "a.py").read_text(), "v2")
            msg = updater.rollback(dest)
            self.assertIn("aaaaaaa", msg)
            self.assertEqual((dest / "merope" / "a.py").read_text(), "v1")
            self.assertFalse((dest / "merope" / "new.py").exists())
            self.assertEqual(updater.read_build(dest / "BUILD")[0], "aaaaaaa1")
            self.assertEqual((dest / "data" / "mine.json").read_text(), "keep")
            self.assertIn("bbbbbbb", updater.list_versions(dest / "versions"))   # the newer one is kept too

    def test_whats_new(self):
        with tempfile.TemporaryDirectory() as d:
            c = Path(d) / "CHANGELOG.md"
            c.write_text("# What's new\n\n## v1.3.0 · Dec 3, 2026: Telegram and a guided start\n\n## v1.2.0 · x: y\n",
                         encoding="utf-8")
            self.assertEqual(updater.whats_new(c), ("v1.3.0", "Telegram and a guided start"))


if __name__ == "__main__":
    unittest.main()
