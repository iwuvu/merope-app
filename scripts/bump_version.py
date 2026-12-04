"""Bump VERSION and check that CHANGELOG.md and CHANGELOG_ONBOARDING.json mention the new version."""
import json
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
v = sys.argv[1].lstrip("v")
if not re.fullmatch(r"\d+\.\d+\.\d+", v):
    sys.exit("version must be X.Y.Z")
if f"## v{v} " not in (root / "CHANGELOG.md").read_text(encoding="utf-8"):
    sys.exit(f"CHANGELOG.md has no '## v{v} · date: headline' entry")
ob = json.loads((root / "CHANGELOG_ONBOARDING.json").read_text(encoding="utf-8"))
if not any(r.get("version") == v for r in ob.get("releases", [])):
    sys.exit(f"CHANGELOG_ONBOARDING.json has no release {v} (summary + permissions + Try This Now)")
(root / "VERSION").write_text(v + "\n", encoding="utf-8")
print(f"VERSION = {v}")
