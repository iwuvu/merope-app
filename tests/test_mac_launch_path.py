"""Launch at login never points at a translocated copy, and follows the app when it moves."""
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from merope import extras  # noqa: E402

LAUNCHER = Path(__file__).resolve().parents[1] / "packaging" / "mac" / "Merope"


def args(b):
    return plistlib.loads(b)["ProgramArguments"]


class LaunchPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write_app(self, p):
        (self.root / "data" / "app-path").write_text(p + "\n", encoding="utf-8")

    def test_translocated_path_is_ignored(self):
        self.write_app("/private/var/folders/x/T/AppTranslocation/ABC/d/Merope.app")
        self.assertNotIn("/usr/bin/open", args(extras.launch_agent_plist(root=self.root)))

    def test_rewrites_stale_agent(self):
        agent = self.root / "com.merope.app.plist"
        self.write_app("/private/var/folders/x/T/AppTranslocation/ABC/d/Merope.app")
        agent.write_bytes(plistlib.dumps({"Label": "com.merope.app", "RunAtLoad": True,
                                          "ProgramArguments": ["/usr/bin/open", "-g", "-a", "/gone/Merope.app"]}))
        self.write_app("/Applications/Merope.app")
        self.assertTrue(extras.refresh_launch_agent(agent, self.root))
        self.assertEqual(args(agent.read_bytes())[-1], "/Applications/Merope.app")
        self.assertFalse(extras.refresh_launch_agent(agent, self.root))     # already current

    def test_no_agent_no_write(self):
        self.assertFalse(extras.refresh_launch_agent(self.root / "none.plist", self.root))

    def test_launcher_refuses_translocation_before_writing_app_path(self):
        sh = LAUNCHER.read_text(encoding="utf-8")
        self.assertLess(sh.index("*/AppTranslocation/*)"), sh.index('> data/app-path'))
        block = sh[sh.index("*/AppTranslocation/*)"):sh.index("esac", sh.index("*/AppTranslocation/*)"))]
        self.assertIn("open -R", block)
        self.assertIn("exit 0", block)


if __name__ == "__main__":
    unittest.main()
