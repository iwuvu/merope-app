"""SQLite FTS5 index of MCP servers from every discovery source (blueprint §2b, data/mcp_index.db).

Entry dict (what sources produce, what search returns):
    {id, name, title, description, source: registry|awesome|servers|public_apis|public_apis_api, repo_url,
     install: {kind: npm|pypi|oci|cargo|nuget|mcpb, package, version, transport, ...} | None,
     remote_url, license, updated_at, tags: [..]}
Optional extras kept as given: status (registry), is_latest, version, homepage, remote_type, env_required, ...

Ranking: bm25 over name/title/description/tags, then boosts for an active+latest official-registry entry, recency,
a local stdio package we can launch, 🏠 local hosting (☁️-only is pushed down), a permissive license and 🎖️ official. Results sharing a repository
URL are merged (the best-scored row wins and lists every source in "sources").
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

PERMISSIVE = ("mit", "apache", "bsd", "isc", "mpl", "unlicense", "0bsd", "cc0", "zlib", "python-2.0")
LOCAL_KINDS = ("npm", "pypi", "oci", "cargo", "nuget", "mcpb")
SOURCE_BOOST = {"registry": 0.6, "servers": 0.8, "awesome": 0.4, "public_apis": 0.2, "public_apis_api": 0.0}

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    name TEXT NOT NULL,
    repo_key TEXT,
    status TEXT,
    is_latest INTEGER,
    deleted INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_source ON entries(source);
CREATE INDEX IF NOT EXISTS entries_repo ON entries(repo_key);
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(id UNINDEXED, name, title, description, tags,
    tokenize = 'unicode61 remove_diacritics 2');
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

FIELDS = ("id", "name", "title", "description", "source", "repo_url", "install", "remote_url", "license",
          "updated_at", "tags")


def repo_key(url: str | None) -> str:
    """https://github.com/Owner/Repo(.git)(/tree/...) -> github.com/owner/repo; '' when there is no repo."""
    if not url:
        return ""
    m = re.match(r"(?:https?://)?(?:www\.)?(github\.com|gitlab\.com|codeberg\.org)/([^/#?]+)/([^/#?]+)", url.strip(),
                 re.I)
    if not m:
        return url.strip().lower().rstrip("/")
    repo = re.sub(r"\.git$", "", m.group(3))
    return f"{m.group(1)}/{m.group(2)}/{repo}".lower()


def _parse_time(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def normalize(entry: dict) -> dict:
    e = dict(entry)
    for k in FIELDS:
        e.setdefault(k, None)
    if not e["id"]:
        raise ValueError("entry needs an id")
    e["name"] = str(e["name"] or e["id"])
    e["tags"] = [str(t) for t in (e.get("tags") or [])]
    return e


def fts_query(q: str, mode: str = "AND") -> str:
    """User text -> a safe FTS5 query: quoted prefix terms joined by AND/OR (no FTS syntax injection)."""
    toks = [t for t in re.findall(r"\w+", q.lower(), re.UNICODE) if t]
    return f" {mode} ".join(f'"{t}"*' for t in toks)


class McpIndex:
    def __init__(self, db_path: str | Path = ":memory:", now=time.time):
        self.path = str(db_path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.lock = threading.RLock()
        self.now = now
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.commit()

    def close(self):
        with self.lock:
            self.db.close()

    # ------------------------------------------------------------------ writes
    def upsert(self, entry: dict, *, commit: bool = True) -> bool:
        """Insert or replace one entry. A registry row that is not the latest version never replaces the latest one.
        Returns True when the row was written."""
        e = normalize(entry)
        with self.lock:
            if e.get("is_latest") is False:
                row = self.db.execute("SELECT is_latest FROM entries WHERE id=? AND deleted=0", (e["id"],)).fetchone()
                if row and row[0]:
                    return False
            self.db.execute("DELETE FROM entries_fts WHERE id=?", (e["id"],))
            self.db.execute(
                "INSERT OR REPLACE INTO entries(id, source, name, repo_key, status, is_latest, deleted, updated_at, data)"
                " VALUES (?,?,?,?,?,?,0,?,?)",
                (e["id"], e["source"] or "", e["name"], repo_key(e.get("repo_url")), e.get("status"),
                 None if e.get("is_latest") is None else int(bool(e["is_latest"])), e.get("updated_at"),
                 json.dumps(e, ensure_ascii=False)))
            self.db.execute("INSERT INTO entries_fts(id, name, title, description, tags) VALUES (?,?,?,?,?)",
                            (e["id"], _words(e["name"]), e.get("title") or "", e.get("description") or "",
                             " ".join(e["tags"])))
            if commit:
                self.db.commit()
        return True

    def upsert_many(self, entries) -> int:
        n = 0
        with self.lock:
            for e in entries:
                n += bool(self.upsert(e, commit=False))
            self.db.commit()
        return n

    def mark_deleted(self, entry_id: str) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE entries SET deleted=1, status='deleted' WHERE id=?", (entry_id,))
            self.db.execute("DELETE FROM entries_fts WHERE id=?", (entry_id,))
            self.db.commit()
            return cur.rowcount > 0

    def ids(self, source: str, include_deleted: bool = False) -> set[str]:
        with self.lock:
            sql = "SELECT id FROM entries WHERE source=?" + ("" if include_deleted else " AND deleted=0")
            return {r[0] for r in self.db.execute(sql, (source,))}

    # ------------------------------------------------------------------ reads
    def get(self, entry_id: str) -> dict | None:
        with self.lock:
            row = self.db.execute("SELECT data, deleted FROM entries WHERE id=?", (entry_id,)).fetchone()
        if not row:
            return None
        e = json.loads(row[0])
        e["deleted"] = bool(row[1])
        return e

    def count(self, source: str | None = None) -> int:
        with self.lock:
            if source:
                return self.db.execute("SELECT COUNT(*) FROM entries WHERE deleted=0 AND source=?",
                                       (source,)).fetchone()[0]
            return self.db.execute("SELECT COUNT(*) FROM entries WHERE deleted=0").fetchone()[0]

    def search(self, q: str, limit: int = 10) -> list[dict]:
        """Ranked hits (best first). Each hit is the entry plus score and sources."""
        q = (q or "").strip()
        if not q:
            return []
        rows: list[Any] = []
        for mode in ("AND", "OR"):
            fq = fts_query(q, mode)
            if not fq:
                return []
            with self.lock:
                rows = self.db.execute(
                    "SELECT e.data, bm25(entries_fts, 0.0, 10.0, 6.0, 2.0, 3.0) FROM entries_fts "
                    "JOIN entries e ON e.id = entries_fts.id WHERE entries_fts MATCH ? AND e.deleted=0 "
                    "ORDER BY 2 LIMIT ?", (fq, max(limit * 8, 50))).fetchall()
            if rows:
                break
        hits = []
        for data, bm in rows:
            e = json.loads(data)
            e["score"] = round(-float(bm) + self.boost(e, q), 4)
            hits.append(e)
        hits.sort(key=lambda h: -h["score"])
        merged: dict[str, dict] = {}
        out = []
        for h in hits:
            key = repo_key(h.get("repo_url")) or h["id"]
            if key in merged:
                srcs = merged[key]["sources"]
                if h["source"] not in srcs:
                    srcs.append(h["source"])
                continue
            h["sources"] = [h["source"]]
            merged[key] = h
            out.append(h)
            if len(out) >= limit:
                break
        return out

    def boost(self, e: dict, q: str) -> float:
        b = SOURCE_BOOST.get(e.get("source") or "", 0.0)
        if e.get("source") == "registry" and (e.get("status") or "active") == "active" and e.get("is_latest"):
            b += 2.0
        t = _parse_time(e.get("updated_at"))
        if t:
            age_days = (self.now() - t) / 86400
            b += 1.5 if age_days < 90 else 0.8 if age_days < 365 else 0.0
        inst = e.get("install") or {}
        if inst.get("kind") in LOCAL_KINDS and (inst.get("transport") or "stdio") == "stdio":
            b += 1.5
        elif e.get("remote_url"):
            b += 0.5
        lic = str(e.get("license") or "").lower()
        if lic and any(p in lic for p in PERMISSIVE):
            b += 1.0
        tags = e.get("tags") or []
        if "official" in tags:
            b += 1.5
        if "local" in tags:                    # 🏠 self-hosted, zero cost (CLAUDE.md §1.1)
            b += 2.0
        elif "cloud" in tags:
            b -= 1.0
        if "archived" in tags:
            b -= 1.5
        if e.get("kind") == "api" and e.get("auth") == "none":
            b += 0.5
        ql = q.lower().strip()
        name = str(e.get("name") or "").lower()
        last = re.split(r"[/.]", name)[-1]
        if ql in (name, last, str(e.get("title") or "").lower()):
            b += 3.0
        elif ql in name:
            b += 1.0
        return b

    # ------------------------------------------------------------------ metadata (sync state, per-source status)
    def set_meta(self, key: str, value: Any):
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?,?)", (key, json.dumps(value)))
            self.db.commit()

    def get_meta(self, key: str, default: Any = None) -> Any:
        with self.lock:
            row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def source_status(self) -> dict:
        with self.lock:
            rows = self.db.execute("SELECT key, value FROM meta WHERE key LIKE 'status.%'").fetchall()
        return {k[len("status."):]: json.loads(v) for k, v in rows}


def _words(name: str) -> str:
    """'io.github.foo/bar-mcp' -> 'io.github.foo/bar-mcp io github foo bar mcp' so parts match too."""
    parts = re.split(r"[^\w]+|_", name)
    return name + " " + " ".join(p for p in parts if p)
