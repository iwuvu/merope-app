"""Episodic memory per character (docs/soul-architecture.md §1.3): what happened and how SHE felt about it.

data/soul/<key>/episodes.sqlite. Retrieval follows genagents' memory stream, with wall-clock recency and an emotion
term (strong feelings are remembered better):

    score = 1.0*relevance' + 0.6*recency' + 0.5*importance' + 0.3*emotion'     (each min-max normalised)
    recency = 0.995 ** hours since last retrieved (or created); relevance = BM25 (FTS5)
Retrieving an episode refreshes it (reinforcement). Low-importance episodes not used for 30 days are archived (flag),
never deleted.
"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from .characters import DIR

_lock = threading.Lock()
_conns: dict = {}

SCHEMA = """
CREATE TABLE IF NOT EXISTS episode (
  id INTEGER PRIMARY KEY, t REAL, kind TEXT, content TEXT, feeling TEXT, importance REAL,
  last_retrieved REAL, uses INTEGER DEFAULT 0, pointers TEXT, tags TEXT, archived INTEGER DEFAULT 0);
CREATE VIRTUAL TABLE IF NOT EXISTS episode_fts USING fts5(content, tags, content='episode', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS ep_ai AFTER INSERT ON episode BEGIN
  INSERT INTO episode_fts(rowid, content, tags) VALUES (new.id, new.content, new.tags); END;
"""


def _db(key: str, base: Path | None = None) -> sqlite3.Connection:
    p = (base or DIR) / key / "episodes.sqlite"
    k = str(p)
    c = _conns.get(k)
    if c is None:
        p.parent.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(k, check_same_thread=False)
        c.executescript(SCHEMA)
        _conns[k] = c
    return c


def close_all():
    with _lock:
        for c in _conns.values():
            try:
                c.close()
            except sqlite3.Error:
                pass
        _conns.clear()


def add(key, content, kind="observation", feeling=None, importance=5.0, tags="", pointers=None, base=None,
        now=None) -> int:
    now = time.time() if now is None else now
    with _lock:
        c = _db(key, base)
        cur = c.execute("INSERT INTO episode(t, kind, content, feeling, importance, last_retrieved, pointers, tags) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (now, kind, str(content)[:1200], json.dumps(feeling or {}), float(importance), None,
                         json.dumps(pointers or []), str(tags or "")))
        c.commit()
        return cur.lastrowid


def _fts_query(text: str) -> str:
    words = [w for w in re.findall(r"[a-zA-Z][a-zA-Z0-9]{2,}", text or "") if w.lower() not in _STOP][:12]
    return " OR ".join(f'"{w}"' for w in words)


_STOP = set("the and you your for are was were this that with have has had not but what when where which who how "
            "can could would should will just about from they them their there here then than into over very really "
            "please okay yes".split())


def _norm(xs):
    lo, hi = min(xs), max(xs)
    return [0.5 if hi - lo < 1e-9 else (x - lo) / (hi - lo) for x in xs]


def retrieve(key, query, n=4, base=None, now=None, kinds=None, touch=True) -> list[dict]:
    now = time.time() if now is None else now
    with _lock:
        c = _db(key, base)
        q = _fts_query(query)
        rows = []
        if q:
            try:
                rows = c.execute("SELECT e.id, e.t, e.kind, e.content, e.feeling, e.importance, e.last_retrieved, "
                                 "bm25(episode_fts) FROM episode_fts JOIN episode e ON e.id = episode_fts.rowid "
                                 "WHERE episode_fts MATCH ? AND e.archived = 0 LIMIT 80", (q,)).fetchall()
            except sqlite3.Error:
                rows = []
        recent = c.execute("SELECT id, t, kind, content, feeling, importance, last_retrieved, 0 FROM episode "
                           "WHERE archived = 0 ORDER BY t DESC LIMIT 20").fetchall()
        seen, cands = set(), []
        for r in rows + recent:
            if r[0] in seen or (kinds and r[2] not in kinds):
                continue
            seen.add(r[0])
            cands.append(r)
        if not cands:
            return []
        rel = _norm([-float(r[7]) for r in cands])          # bm25: lower is better
        rec = _norm([0.995 ** ((now - (r[6] or r[1])) / 3600.0) for r in cands])
        imp = _norm([float(r[5] or 5) for r in cands])
        emo = []
        for r in cands:
            try:
                f = json.loads(r[4] or "{}")
            except ValueError:
                f = {}
            emo.append(abs(float(f.get("valence", 0))) + float(f.get("anger", 0)) + float(f.get("pride", 0)))
        emo = _norm(emo)
        scored = sorted(((1.0 * a + 0.6 * b + 0.5 * i + 0.3 * e, r) for a, b, i, e, r in zip(rel, rec, imp, emo, cands)),
                        key=lambda x: -x[0])[:n]
        out = [{"id": r[0], "t": r[1], "kind": r[2], "content": r[3], "score": round(s, 3)} for s, r in scored]
        if touch and out:
            c.executemany("UPDATE episode SET last_retrieved = ?, uses = uses + 1 WHERE id = ?",
                          [(now, o["id"]) for o in out])
            c.commit()
        return out


def recent(key, hours=24.0, base=None, now=None, kinds=None, limit=60) -> list[dict]:
    now = time.time() if now is None else now
    with _lock:
        rows = _db(key, base).execute("SELECT id, t, kind, content, importance FROM episode WHERE t >= ? AND "
                                      "archived = 0 ORDER BY t", (now - hours * 3600,)).fetchall()
    out = [{"id": r[0], "t": r[1], "kind": r[2], "content": r[3], "importance": r[4]} for r in rows
           if not kinds or r[2] in kinds]
    return out[-limit:]


def importance_since(key, since, base=None) -> float:
    with _lock:
        r = _db(key, base).execute("SELECT COALESCE(SUM(importance), 0) FROM episode WHERE t > ? AND kind != 'diary'",
                                   (since,)).fetchone()
    return float(r[0] or 0)


def archive_stale(key, base=None, now=None, days=30) -> int:
    now = time.time() if now is None else now
    with _lock:
        c = _db(key, base)
        cur = c.execute("UPDATE episode SET archived = 1 WHERE archived = 0 AND importance < 3 AND "
                        "COALESCE(last_retrieved, t) < ?", (now - days * 86400,))
        c.commit()
        return cur.rowcount


def ago(t: float, now: float | None = None) -> str:
    s = max(0, (time.time() if now is None else now) - t)
    if s < 3600:
        return "just now" if s < 600 else f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    d = int(s // 86400)
    return "yesterday" if d == 1 else f"{d} days ago"
