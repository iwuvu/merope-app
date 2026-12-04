"""Download brand logos for the Integrations catalog from Simple Icons (CC0, simpleicons.org) into
merope/assets/brands/<id>.svg, and their brand colours into merope/assets/brands/brands.json.

    .venv\\Scripts\\python tools\\fetch_brand_icons.py

Logos identify the apps you connect (nominative use); Simple Icons' data and SVG paths are CC0. Apps Simple Icons
doesn't have keep the colour monogram tile.
"""
import json
import sys
import urllib.request
from pathlib import Path

VERSION = "16.38.1"
BASE = f"https://cdn.jsdelivr.net/npm/simple-icons@{VERSION}"
OUT = Path(__file__).resolve().parents[1] / "merope" / "assets" / "brands"

# catalog id -> Simple Icons slugs to try, in order
SLUGS = {
    "notion": ["notion"], "linear": ["linear"], "github": ["github"], "atlassian": ["atlassian"],
    "sentry": ["sentry"], "stripe": ["stripe"], "zapier": ["zapier"], "cloudflare": ["cloudflare"],
    "cloudflare-docs": ["cloudflare"], "intercom": ["intercom"], "paypal": ["paypal"], "square": ["square"],
    "webflow": ["webflow"], "canva": ["canva"], "supabase": ["supabase"], "huggingface": ["huggingface"],
    "neon": ["neon"], "monday": ["mondaydotcom"], "netlify": ["netlify"], "wix": ["wix"], "airtable": ["airtable"],
    "clickup": ["clickup"], "todoist": ["todoist"], "granola": ["granola"], "jam": ["jam"], "exa": ["exa"],
    "deepwiki": ["deepwiki", "devin"], "google": ["google"], "gmail": ["gmail"], "googlecalendar": ["googlecalendar"],
    "googledrive": ["googledrive"], "obsidian": ["obsidian"],
    "browser": ["googlechrome"],
}


def glyph_color(hexv: str) -> str:
    """White logo on its brand tile, dark when the brand colour is very light (readable either way)."""
    r, g, b = (int(hexv[i:i + 2], 16) / 255 for i in (1, 3, 5))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#141833" if lum > 0.62 else "#FFFFFF"


def tint(svg: str, color: str) -> str:
    return svg.replace("<svg ", f'<svg fill="{color}" ', 1) if "fill=" not in svg.split(">", 1)[0] else svg


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Merope icon fetch"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data = json.loads(get(f"{BASE}/data/simple-icons.json"))
    icons = data if isinstance(data, list) else data.get("icons", [])
    by_slug = {}
    for ic in icons:
        slug = ic.get("slug") or ic.get("title", "").lower().replace(" ", "").replace(".", "dot")
        by_slug[slug] = ic
    meta = {}
    for iid, slugs in SLUGS.items():
        for slug in slugs:
            if slug not in by_slug:
                continue
            try:
                svg = get(f"{BASE}/icons/{slug}.svg").decode("utf-8")
            except Exception as e:  # noqa: BLE001
                print(f"{iid}: {slug} failed ({e})")
                continue
            hexv = "#" + by_slug[slug].get("hex", "888888")
            (OUT / f"{iid}.svg").write_text(tint(svg, glyph_color(hexv)), encoding="utf-8")
            meta[iid] = {"slug": slug, "title": by_slug[slug].get("title", ""), "hex": hexv}
            break
        else:
            print(f"{iid}: not in Simple Icons (monogram)")
    meta["_source"] = f"Simple Icons {VERSION} (CC0 1.0), https://simpleicons.org"
    (OUT / "brands.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    print(f"{len(meta) - 1} logos in {OUT}")


if __name__ == "__main__":
    sys.exit(main())
