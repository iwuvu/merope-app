"""Build merope/assets/models_index.json: free 3D models Merope can fetch on demand (merope/assets3d.py).

Source: github.com/Touhid-HZ/shooter-asset-library, whose models (assets/*.glb) come from the CC0 public-domain
packs of Kenney (kenney.nl, files "k-...") and Quaternius (quaternius.com, files "q-..."). Links are pinned to one
commit so they never change under Merope.

    .venv\\Scripts\\python tools\\build_models_index.py
"""
import json
import re
import subprocess
from pathlib import Path

REPO = "Touhid-HZ/shooter-asset-library"
OUT = Path(__file__).resolve().parents[1] / "merope" / "assets" / "models_index.json"
SKIP_CATS = {"weapons", "prototype", "enemies"}
# pieces of kits (road tiles, track parts, walls) are not objects anyone asks to see
SKIP_WORDS = {"track", "road", "roadstraight", "rail", "railroad", "wall", "walls", "paneling", "floor", "corner",
              "debris", "cliff", "ground", "path", "fence", "fencecurved", "raildouble", "tile", "street", "sidewalk",
              "lane", "intersection", "asphalt", "curb", "catwalk", "indicator", "stairs", "doorway", "doorwayopen",
              "roof", "window", "item", "coin", "gate", "piece", "edge", "slope", "block", "trim", "border", "pole"}
STOP = {"k", "q", "a", "b", "c", "d", "e", "f", "large", "small", "detailed", "mini", "kit", "nature150", "stylized",
        "nature", "food", "furniture", "survival", "city", "retro", "urban", "toy", "car", "cars", "train",
        "watercraft", "characters", "character", "blocky", "market", "graveyard", "downtown", "suburban", "factory"}


def gh(*args):
    return subprocess.run(["gh", "api", *args], capture_output=True, text=True, check=True).stdout


def words(stem):
    w = re.split(r"[-_ ]+", stem.lower())
    return [x for x in w if x and not x.isdigit()]


def main():
    sha = json.loads(gh(f"repos/{REPO}/commits/main"))["sha"]
    tree = json.loads(gh(f"repos/{REPO}/git/trees/{sha}?recursive=1"))
    items = []
    for t in tree["tree"]:
        p = t["path"]
        if not (p.startswith("assets/") and p.endswith(".glb")):
            continue
        cat = p.split("/")[1]
        stem = p.rsplit("/", 1)[-1][:-4]
        ws = words(stem)
        if cat in SKIP_CATS or SKIP_WORDS & set(ws) or t.get("size", 0) > 1_500_000:
            continue
        tags = [w for w in ws if w not in STOP and len(w) > 1]
        if not tags:
            continue
        items.append({"name": stem, "tags": tags, "category": cat, "size": t.get("size", 0),
                      "source": "Kenney" if stem.startswith("k-") else "Quaternius",
                      "url": f"https://raw.githubusercontent.com/{REPO}/{sha}/{p}"})
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"license": "CC0-1.0 (Kenney, Quaternius)", "repo": REPO, "commit": sha,
                               "models": items}, indent=0), encoding="utf-8")
    print(f"{len(items)} models -> {OUT}")


if __name__ == "__main__":
    main()
