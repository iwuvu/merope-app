import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = ROOT / "config.default.json"   # a fresh install's settings (the release packages ship no config.json)


def load_config(path: Path | None = None) -> dict:
    path = path or ROOT / "config.json"
    if not Path(path).exists() and DEFAULT.exists():
        shutil.copyfile(DEFAULT, path)
    with open(path, encoding="utf-8") as f:
        return json.load(f)
