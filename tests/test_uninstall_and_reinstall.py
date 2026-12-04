"""Uninstall (Settings > General) and installing a new Merope.app over the old copy."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import extras, uninstall  # noqa: E402

PKG = Path(__file__).resolve().parents[1] / "packaging" / "mac"


class Uninstall(unittest.TestCase):
    def test_remove_everything(self):
        sh = uninstall.mac_script("/Users/a/Library/Application Support/Merope", "/Applications/Merope.app", False,
                                  agent="/Users/a/Library/LaunchAgents/com.merope.app.plist")
        self.assertIn("rm -rf '/Users/a/Library/Application Support/Merope'", sh)
        self.assertIn("tccutil reset All com.iwuvu.merope", sh)
        self.assertIn("launchctl bootout", sh)
        self.assertIn("/Applications/Merope.app", sh)
        self.assertLess(sh.index("pkill"), sh.index("rm -rf"))

    def test_keep_chats_keeps_data(self):
        sh = uninstall.mac_script("/h/Merope", None, True)
        self.assertNotIn("rm -rf /h/Merope\n", sh)
        for k in ("data", "config.json", "secrets.bin"):
            self.assertIn(f"! -name {k}", sh)

    def test_translocated_app_is_not_trashed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "data").mkdir()
            (Path(d) / "data" / "app-path").write_text("/private/var/folders/x/AppTranslocation/y/Merope.app\n")
            self.assertIsNone(uninstall.app_bundle(Path(d)))
            (Path(d) / "data" / "app-path").write_text("/Applications/Merope.app\n")
            self.assertEqual(uninstall.app_bundle(Path(d)), "/Applications/Merope.app")

    def test_settings_row(self):
        rows = [r for g in extras.general_schema(None) for r in g["rows"]]
        self.assertIn("uninstall", [r.get("action") for r in rows])


class LineEndings(unittest.TestCase):
    def test_mac_scripts_have_no_cr(self):
        root = PKG.parents[1]
        for f in [PKG / "Merope", *sorted((root / "scripts").glob("*.sh")), *sorted((root / "scripts").glob("*.command"))]:
            self.assertNotIn(b"\r", f.read_bytes(), f.name)


class Reinstall(unittest.TestCase):
    def test_new_app_installs_over_old_code(self):
        sh = (PKG / "Merope").read_text(encoding="utf-8")
        self.assertIn(".bundle-build", sh)
        self.assertIn("|| fresh_app; then", sh)
        self.assertLess(sh.index("fresh_app()"), sh.index('exec "$APP/Contents/MacOS/MeropeSetup"'))

    def test_setup_records_bundle_and_no_repair_prompt(self):
        sw = (PKG / "Setup.swift").read_text(encoding="utf-8")
        self.assertIn('"/.bundle-build"', sw)
        self.assertNotIn("Repair it?", sw)

    def test_stale_running_copy_is_restarted(self):
        sh = (PKG / "Merope").read_text(encoding="utf-8")
        block = sh[sh.index('if [ -n "$ours" ]'):]
        self.assertIn("running-build", block[:400])


if __name__ == "__main__":
    unittest.main()
