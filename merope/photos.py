"""Real photos in answers: MARK {"type":"photo","query":"red panda","caption":"","at":"panda"} becomes a free-licence
photo from Wikimedia, shown on the overlay as a rounded card with its credit and kept in the chat.

find(query) asks Wikipedia for the lead image of the best matching article (pageimages, pilicense=free: only
freely licensed images), then falls back to a Wikimedia Commons file search. Each candidate's licence, author and
categories come from Commons' imageinfo/extmetadata; only CC0, public domain, CC BY and CC BY-SA (and GFDL / other
free licences Commons lists) pass, never NC/ND or fair use. Safe search: a query naming adult, gore or similar
content is refused, and a file whose title, description or categories name such content is skipped (Wikimedia has
no safe-search switch, so this is a word filter, kept strict on purpose). No free result: None, and the mark is
dropped (Merope just doesn't show a photo).

No key, free APIs (the zero-paywall rule). The User-Agent is a generic "Merope/<version>" and the requests carry
only the query words. Downloads: an ~800 px thumbnail, size capped, written atomically to data/photos/ with an
index (data/photos/index.json) of licence, author and source URL per query, so the same query never goes online
twice. Called in the main process before the mark reaches the overlay (like assets3d), so drawing never waits.
"""
import hashlib
import html
import json
import re
import threading
import urllib.parse
import urllib.request
from pathlib import Path

from .config import ROOT

CACHE = ROOT / "data" / "photos"
INDEX = "index.json"
MAX_BYTES = 4_000_000
THUMB_W = 800
TIMEOUT_S = 8.0
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
IMAGE_MIME = ("image/jpeg", "image/png", "image/webp")
_lock = threading.Lock()

# safe search: words that refuse a query, and that skip a file when its title/description/categories carry them
UNSAFE = re.compile(
    r"\b(nude|nudes|nudity|naked|nsfw|porn\w*|sex|sexual\w*|erotic\w*|genital\w*|penis|vagina|vulva|breasts?|"
    r"nipples?|topless|lingerie|fetish\w*|bdsm|hentai|gore|gory|corpse\w*|dead bod(?:y|ies)|autopsy|beheading|"
    r"decapitat\w*|mutilat\w*|execution|suicide|self[- ]harm|lynching|torture\w*|graphic violence|"
    r"explicit)\b", re.I)
FREE = re.compile(r"^(cc0|cc[ -]by(?:[ -]sa)?(?:[ -][\d.]+)?(?: \w+)?|public domain|pd\b.*|gfdl.*|"
                  r"attribution|no restrictions|copyrighted free use|fal|free art license.*)$", re.I)
NOT_FREE = re.compile(r"\b(nc|nd|non[- ]?commercial|no[- ]?deriv\w*|fair use|non-free)\b", re.I)


def _version() -> str:
    try:
        return (ROOT / "VERSION").read_text(encoding="utf-8").strip() or "1"
    except OSError:
        return "1"


def user_agent() -> str:
    """Generic, no personal details (Wikimedia asks clients to name themselves)."""
    return f"Merope/{_version()}"


def _get(url: str, limit: int = MAX_BYTES) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": user_agent()})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        return r.read(limit + 1)


def _api(base: str, params: dict, get) -> dict:
    q = {"action": "query", "format": "json", "formatversion": "2", **params}
    data = get(base + "?" + urllib.parse.urlencode(q))
    try:
        return json.loads(data.decode("utf-8")) if data else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def norm_query(query: str) -> str:
    return " ".join(re.sub(r"[^\w' -]+", " ", str(query or "")).lower().split())[:80]


def safe(text: str) -> bool:
    return not UNSAFE.search(str(text or "").replace("_", " "))


def plain(html_text: str) -> str:
    """Commons' Artist / Credit fields are HTML: the words only."""
    t = re.sub(r"<[^>]+>", " ", str(html_text or ""))
    return " ".join(html.unescape(t).split())[:120]


def licence_ok(short: str) -> bool:
    s = " ".join(str(short or "").split())
    return bool(s) and not NOT_FREE.search(s) and bool(FREE.match(s))


def credit_line(entry: dict) -> str:
    """"Photo: Mathias Appel · CC0 · Wikimedia Commons" (what the card and the chat show)."""
    who = entry.get("author") or "unknown author"
    return f"Photo: {who} · {entry.get('licence') or 'free licence'} · Wikimedia Commons"


# ------------------------------------------------------------------------------------------------ search
def _wikipedia_files(query: str, get) -> list[str]:
    """Lead images ("File:...") of the best matching Wikipedia articles, free licences only."""
    d = _api(WIKIPEDIA_API, {"generator": "search", "gsrsearch": query, "gsrlimit": "3", "prop": "pageimages",
                             "piprop": "original|name", "pilicense": "free", "redirects": "1"}, get)
    pages = sorted(((d.get("query") or {}).get("pages") or []), key=lambda p: p.get("index", 99))
    return ["File:" + p["pageimage"] for p in pages if p.get("pageimage")]


def _commons_files(query: str, get) -> list[str]:
    d = _api(COMMONS_API, {"generator": "search", "gsrsearch": f"{query} filetype:bitmap", "gsrnamespace": "6",
                           "gsrlimit": "6"}, get)
    pages = sorted(((d.get("query") or {}).get("pages") or []), key=lambda p: p.get("index", 99))
    return [p["title"] for p in pages if str(p.get("title", "")).startswith("File:")]


def _infos(titles: list[str], get) -> list[dict]:
    """imageinfo for these files, in the order asked."""
    if not titles:
        return []
    d = _api(COMMONS_API, {"titles": "|".join(titles[:10]), "prop": "imageinfo", "iiprop": "url|extmetadata|mime|size",
                           "iiurlwidth": str(THUMB_W),
                           "iiextmetadatafilter": "LicenseShortName|LicenseUrl|Artist|Credit|Categories|"
                                                  "ImageDescription|ObjectName|Restrictions"}, get)
    q = d.get("query") or {}
    alias = {n.get("to"): n.get("from") for n in q.get("normalized") or []}
    by_title = {}
    for p in q.get("pages") or []:
        info = (p.get("imageinfo") or [None])[0]
        if info:
            t = p.get("title", "")
            by_title[t] = by_title[alias.get(t, t)] = {"title": t, **info}
    out = []
    for t in titles:
        v = by_title.get(t) or by_title.get(t.replace("_", " "))
        if v is not None and v not in out:
            out.append(v)
    return out


def pick(info: dict) -> dict | None:
    """A usable entry from one imageinfo record, or None (not free, not a photo, or not safe)."""
    meta = info.get("extmetadata") or {}

    def mv(k):
        return str((meta.get(k) or {}).get("value") or "")

    lic = " ".join(plain(mv("LicenseShortName")).split())
    if not licence_ok(lic):
        return None
    if str(info.get("mime") or "") not in IMAGE_MIME:
        return None
    words = " ".join([info.get("title", ""), plain(mv("ImageDescription")), plain(mv("ObjectName")),
                      mv("Categories")])
    if not safe(words):
        return None
    url = info.get("thumburl") or info.get("url")
    if not url or not str(url).startswith("https://"):
        return None
    w = int(info.get("thumbwidth") or info.get("width") or 0)
    h = int(info.get("thumbheight") or info.get("height") or 0)
    return {"title": re.sub(r"^File:|\.\w+$", "", info.get("title", "")).replace("_", " "),
            "licence": lic, "licence_url": mv("LicenseUrl"), "author": plain(mv("Artist")) or plain(mv("Credit")),
            "source": info.get("descriptionurl") or "", "url": url, "w": w, "h": h}


def _image_ok(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ""


# ------------------------------------------------------------------------------------------------ cache
def _load_index(folder: Path) -> dict:
    try:
        return json.loads((folder / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_index(folder: Path, idx: dict):
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (INDEX + ".tmp")
    tmp.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(folder / INDEX)


def path_of(entry: dict, folder: Path | None = None) -> Path:
    return Path(folder or CACHE) / str(entry.get("file") or "")


def find(query: str, get=None, folder: Path | None = None) -> dict | None:
    """{file, path, title, licence, licence_url, author, source, credit, w, h, query} for a real photo of `query`,
    or None. get(url) -> bytes (tests pass a fake; default: urllib with the generic User-Agent)."""
    q = norm_query(query)
    if not q or not safe(q):
        return None
    folder = Path(folder or CACHE)
    get = get or _get
    with _lock:
        hit = _load_index(folder).get(q)
    if hit and path_of(hit, folder).is_file():
        return {**hit, "path": str(path_of(hit, folder)), "credit": credit_line(hit)}
    try:
        tried = set()
        for files in (lambda: _wikipedia_files(q, get), lambda: _commons_files(q, get)):
            names = [f for f in files() if f not in tried]
            tried.update(names)
            for info in _infos(names, get):
                e = pick(info)
                if e is None:
                    continue
                data = get(e["url"])
                ext = _image_ok(data or b"")
                if not ext or len(data) > MAX_BYTES:
                    continue
                slug = re.sub(r"[^a-z0-9]+", "-", q)[:40].strip("-") or "photo"
                name = f"{slug}-{hashlib.sha1(e['url'].encode()).hexdigest()[:8]}{ext}"
                folder.mkdir(parents=True, exist_ok=True)
                tmp = folder / (name + ".part")
                tmp.write_bytes(data)
                tmp.replace(folder / name)
                entry = {k: v for k, v in e.items() if k != "url"}
                entry.update(file=name, query=q, image_url=e["url"])
                with _lock:
                    idx = _load_index(folder)
                    idx[q] = entry
                    _save_index(folder, idx)
                return {**entry, "path": str(folder / name), "credit": credit_line(entry)}
    except Exception as e:  # noqa: BLE001 - offline, API change: no photo this time
        print(f"[photo] {q!r}: {type(e).__name__}: {e}", flush=True)
    return None


# ------------------------------------------------------------------------------------------------ marks
DEFAULT_W = 300.0      # 0-1000 of the screen's width
CAPTION_PX = 46.0      # caption band under the picture (overlay DIP at ~1080p)


def resolve_mark(mark: dict, shot=None, avoid=(), get=None, folder: Path | None = None) -> dict | None:
    """A photo MARK with its photo: path, credit, title and a place on calm space (no x/y given); None when there
    is no free photo (the caller drops the mark)."""
    q = mark.get("query") or mark.get("of") or mark.get("caption") or mark.get("text")
    e = find(str(q or ""), get=get, folder=folder)
    if e is None:
        return None
    m = {k: v for k, v in mark.items() if k != "in"}
    m.update(type="photo", path=e["path"], file=e["file"], credit=e["credit"], title=e.get("title", ""),
             licence=e.get("licence", ""), author=e.get("author", ""), source=e.get("source", ""),
             query=e.get("query", ""))
    m["caption"] = str(mark.get("caption") or e.get("title") or "")[:80]
    iw, ih = max(1, int(e.get("w") or 4)), max(1, int(e.get("h") or 3))
    sw = float(getattr(shot, "width", 0) or 1920)
    sh = float(getattr(shot, "height", 0) or 1080)
    w = float(m.get("w") or DEFAULT_W)
    if not isinstance(m.get("h"), (int, float)):
        px_w = w / 1000 * sw
        m["h"] = round(min(700.0, (px_w * ih / iw + CAPTION_PX) / sh * 1000), 1)
    m["w"] = w
    if not (isinstance(m.get("x"), (int, float)) and isinstance(m.get("y"), (int, float))):
        x, y = 1000 - w - 24, 90.0
        try:
            from .calm import calm_spot, gray_from_shot
            gray = gray_from_shot(shot) if shot is not None else None
            if gray is not None:
                x, y, _ = calm_spot(gray, w / 1000, m["h"] / 1000, avoid=avoid)
        except Exception:  # noqa: BLE001
            pass
        m["x"], m["y"] = round(x, 1), round(y, 1)
    return m
