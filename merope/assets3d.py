"""Free 3D models on demand: a figure part {"model": "ambulance"} becomes a real model, drawn in Merope's look.

The index (merope/assets/models_index.json, tools/build_models_index.py) lists ~2000 CC0 public-domain models by
Kenney and Quaternius (vehicles, trees and plants, rocks, food, furniture, people, props, buildings), pinned to one
commit. find() picks the best match for a few words; ensure() downloads it once into data/assets3d/ (atomic, size
capped; the main app does this before the mark reaches the overlay, so drawing never waits on the network);
groups() loads it with trimesh into colour groups the renderers draw as parts.

Colours: Quaternius models carry material colours (linear -> sRGB). Kenney models colour by UV into a palette
image that isn't shipped, so their pieces are coloured by name (wheels dark, glass sky, lights yellow, leaves green)
and otherwise by palette cell, in Merope's pastel set: in the sketch look that reads as a coloured illustration.
"""
import hashlib
import io
import json
import re
import threading
import urllib.request
from pathlib import Path

import numpy as np

from .config import ROOT

INDEX = Path(__file__).resolve().parent / "assets" / "models_index.json"
CACHE = ROOT / "data" / "assets3d"
MAX_BYTES = 3_000_000
MAX_FACES = 30000
_lock = threading.Lock()
_index = None
_loaded: dict[str, list] = {}

PASTELS = ["#F28B82", "#FDD663", "#81C995", "#78D9EC", "#AECBFA", "#D7AEFB", "#FCAD70", "#E6C9A8", "#A7FFEB",
           "#CBF0F8", "#F6AEA9", "#B5D7A0"]
BY_NAME = [(r"wheel|tire|tyre|rubber", "#3B3E48"), (r"glass|window|windshield|screen", "#9CCFF5"),
           (r"light|lamp|bulb|headlight", "#FFE08A"), (r"leaf|leaves|foliage|bush|grass|crown|top", "#7CC47F"),
           (r"trunk|wood|log|stump|branch", "#A9774E"), (r"rock|stone", "#A8ADB8"), (r"water", "#6FB7F2"),
           (r"metal|steel|chrome", "#B8BEC8"), (r"seat|cushion|fabric", "#C9A0DC")]


def index() -> list:
    global _index
    with _lock:
        if _index is None:
            try:
                _index = json.loads(INDEX.read_text(encoding="utf-8")).get("models", [])
            except (OSError, ValueError):
                _index = []
        return _index


SYN = {"person": "character", "people": "character", "man": "male", "woman": "female", "guy": "male",
       "girl": "female", "boy": "male", "human": "character", "automobile": "car", "vehicle": "car",
       "couch": "sofa", "refrigerator": "fridge", "plant": "tree", "flowers": "flower", "ship": "boat",
       "rocket": "spaceship", "hamburger": "burger", "fries": "fries", "tv": "television"}


CAT_HINT = {"character": "characters", "male": "characters", "female": "characters", "house": "buildings",
            "building": "buildings", "car": "vehicles", "boat": "vehicles", "tree": "nature", "rock": "nature"}
# not in the library (it has no animals or aircraft): drawn from shapes instead of a wrong look-alike
NO_MODEL = {"dog", "cat", "horse", "cow", "bird", "fox", "lion", "tiger", "elephant", "animal", "pet", "plane",
            "airplane", "aeroplane", "helicopter", "bicycle", "bike"}


def _toks(s):
    return [w for w in re.split(r"[^a-z0-9]+", str(s).lower()) if w]


def find(query: str):
    """The best model for a few words ("police car", "pine tree", "burger"), or None."""
    q = [SYN.get(w, w) for w in _toks(query) if w not in ("a", "an", "the", "of", "model", "3d")]
    if not q or set(q) & NO_MODEL:
        return None
    best, best_s = None, 0.0
    for m in index():
        tags = set(m.get("tags") or []) | set(_toks(m["name"]))
        hit = 0
        for w in q:
            if w in tags or (w.endswith("s") and w[:-1] in tags) or                     any(t.startswith(w) and len(t) - len(w) <= 2 for t in tags if len(w) >= 4):
                hit += 1
            elif len(w) >= 4 and any(w in t for t in tags):            # fridge in kitchenfridgelarge
                hit += 0.8
            elif any(len(t) >= 4 and t in w for t in tags):              # boat in sailboat
                hit += 0.6
        if not hit:
            continue
        s = hit / len(q) * 10 - 0.25 * len(m.get("tags") or []) + (1.5 if m.get("source") == "Quaternius" else 0)
        mt = m.get("tags") or []
        if mt and mt[-1] in (q[-1], q[-1].rstrip("s")):        # the thing itself, not a part of something else
            s += 2.0
        if any(CAT_HINT.get(w) == m.get("category") for w in q):
            s += 3.0
        if re.search(r"enemy|eyebrow|decal|detail|damaged|broken", m["name"]):
            s -= 4.0
        s += 0.5 if m.get("category") in ("vehicles", "props", "nature", "characters") else 0
        if s > best_s:
            best, best_s = m, s
    return best if best is not None and best_s >= 4.0 else None


def path_for(m: dict) -> Path:
    h = hashlib.sha1(m["url"].encode()).hexdigest()[:10]
    return CACHE / f"{m['name']}-{h}.glb"


def ensure(m: dict, timeout=15.0, fetch=None) -> Path | None:
    """The model's local file, downloaded once (None when it can't be had)."""
    p = path_for(m)
    if p.exists() and p.stat().st_size > 0:
        return p
    try:
        if fetch is not None:
            data = fetch(m["url"])
        else:
            req = urllib.request.Request(m["url"], headers={"User-Agent": "Merope 3D"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read(MAX_BYTES + 1)
        if not data or len(data) > MAX_BYTES or data[:4] != b"glTF":
            return None
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(p)
        return p
    except Exception:  # noqa: BLE001 - offline or gone: the part falls back to a plain shape
        return None


def resolve(query: str):
    """(entry, local path) or (None, None): find + download (main process, before drawing)."""
    m = find(query)
    if m is None:
        return None, None
    return m, ensure(m)


def _srgb(c):
    c = np.clip(np.asarray(c, np.float64)[:3] / 255.0, 0, 1)
    return np.clip(c ** (1 / 2.2), 0, 1)


def _hex(h):
    h = h.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)]) / 255.0


# words that name nothing a person would click ("Cube.001", "mesh_3", "Node", "Material")
_GENERIC = {"mesh", "node", "object", "obj", "cube", "sphere", "cylinder", "plane", "primitive", "geometry", "geo",
            "material", "mat", "default", "root", "scene", "group", "model", "polysurface", "polygon", "shape",
            "body", "part", "piece", "untitled", "gltf", "glb", "colormap", "low", "high", "lod"}


_HEXLIKE_WORDS = {"bed", "face", "cafe", "deaf", "bead", "fade", "dead", "feed", "beef", "bad", "add", "cab", "dab",
                  "fed", "ebb", "deed", "babe"}


def clean_name(raw: str) -> str:
    """A node / mesh name as words a person says ("Left_Ventricle.001" -> "left ventricle"), or "" when it names
    nothing (numbers, "Cube.003", "mesh_0")."""
    s = re.sub(r"([a-z])([A-Z])", r"\1 \2", str(raw or ""))
    words = [w for w in re.split(r"[^A-Za-z]+", s.lower()) if w]
    words = [w for w in words if len(w) > 1]
    while len(words) > 1 and re.fullmatch(r"[a-f]{2,4}", words[-1]) and words[-1] not in _HEXLIKE_WORDS:
        words.pop()   # "Sniper_7dc" / "Revolver_Small_fbe": an exporter's hash suffix, not a word
    if not words or all(w in _GENERIC for w in words):
        return ""
    return " ".join(words)[:40]


_names: dict[str, list] = {}


def part_names(path, size=2.0) -> list:
    """[(name, centre (3,), radius)] of the model's named nodes, in groups()' coordinates (centred, largest side =
    size): the click targets of a model on the overlay. Nodes that share a name are one target."""
    key = f"{path}|{float(size):.3f}"
    if key not in _names:
        groups(path, size)
    return list(_names.get(key) or [])


def groups(path, size=2.0, base_rgb=None) -> list:
    """[(V (n, 3) float32, F (m, 3) int32, rgb (3,) 0..1)] for the model at path: centred, its largest side = size,
    y up, one group per colour. Cached per (path, size). Also fills part_names() for the same (path, size)."""
    key = f"{path}|{float(size):.3f}"
    if key in _loaded:
        return _loaded[key]
    import trimesh
    sc = trimesh.load(str(path), file_type="glb", force="scene")
    pieces = []
    by_node: dict[str, list] = {}
    for node in sc.graph.nodes_geometry:
        T, gname = sc.graph[node]
        g = sc.geometry[gname]
        if not hasattr(g, "faces") or not len(g.faces):
            continue
        V = trimesh.transformations.transform_points(np.asarray(g.vertices, np.float64), T)
        F = np.asarray(g.faces, np.int64)
        nm = clean_name(node) or clean_name(gname)
        if nm:
            by_node.setdefault(nm, []).append(V)
        mat = getattr(g.visual, "material", None)
        fac = getattr(mat, "baseColorFactor", None)
        label = f"{node} {gname} {getattr(mat, 'name', '') or ''}".lower()
        if fac is not None and getattr(mat, "baseColorTexture", None) is None and (getattr(mat, "name", "") or "") != "colormap":
            pieces.append((V, F, _srgb(fac)))
            continue
        named = next((c for pat, c in BY_NAME if re.search(pat, label)), None)
        uv = getattr(g.visual, "uv", None)
        if named is not None or uv is None or len(uv) != len(V):
            rgb = _hex(named) if named else (np.asarray(base_rgb) if base_rgb is not None else _hex(PASTELS[0]))
            pieces.append((V, F, rgb))
            continue
        # Kenney palette: faces whose UVs fall in the same palette cell share a colour
        # (shades of one colour: the palette's real colours aren't shipped, and a single hue reads as a design)
        cu = uv[F].mean(1)
        cell = (np.clip(cu[:, 0], 0, 0.999) * 8).astype(int) * 8 + (np.clip(cu[:, 1], 0, 0.999) * 8).astype(int)
        base = np.asarray(base_rgb) if base_rgb is not None else _hex(PASTELS[int(hashlib.sha1(str(path).encode())
                                                                                   .hexdigest(), 16) % len(PASTELS)])
        for c in np.unique(cell):
            sel = cell == c
            k = (int(c) * 37) % 5          # five shades, light to deep
            shade = np.clip(base * (0.72 + 0.11 * k) + 0.06 * (k == 4), 0, 1)
            pieces.append((V, F[sel], shade))
    if not pieces:
        _names[key] = []
        return []
    allv = np.concatenate([p[0][np.unique(p[1])] for p in pieces])
    lo, hi = allv.min(0), allv.max(0)
    centre, ext = (lo + hi) / 2, float((hi - lo).max()) or 1.0
    k = float(size) / ext
    targets = []
    if 1 < len(by_node) <= 64 or (len(by_node) == 1 and len(sc.graph.nodes_geometry) > 1):
        for nm, vs in by_node.items():
            P = (np.concatenate(vs) - centre) * k
            c = (P.min(0) + P.max(0)) / 2
            targets.append((nm, c, float(np.linalg.norm(P - c, axis=1).max()) * 0.8))
    _names[key] = targets
    merged = {}
    for V, F, rgb in pieces:   # one group per colour (fewer draw calls)
        key_c = tuple(np.round(rgb, 3))
        used = np.unique(F)
        remap = -np.ones(len(V), np.int64)
        remap[used] = np.arange(len(used))
        Vn = (V[used] - centre) * k
        Fn = remap[F]
        if key_c in merged:
            v0, f0, _ = merged[key_c]
            merged[key_c] = (np.vstack([v0, Vn]), np.vstack([f0, Fn + len(v0)]), rgb)
        else:
            merged[key_c] = (Vn, Fn, rgb)
    out, total = [], 0
    for V, F, rgb in merged.values():
        if total + len(F) > MAX_FACES:
            break
        total += len(F)
        out.append((V.astype(np.float32), F.astype(np.int32), np.asarray(rgb, np.float64)))
    _loaded[key] = out
    return out


def catalog_words(n=60) -> list[str]:
    """The most useful words to tell the model (most common tags that name things)."""
    from collections import Counter
    c = Counter(t for m in index() for t in set(m.get("tags") or []) if len(t) > 2 and not t.isdigit())
    return [w for w, _ in c.most_common(n)]
