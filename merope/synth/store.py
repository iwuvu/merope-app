"""Versioned operation files, one folder per site:  <dir>/<site>/<op_id>.v<N>.json  (+ _status.json).
Old versions are never deleted; get() returns the highest version."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from .operation import Operation

VFILE = re.compile(r"^(?P<id>.+)\.v(?P<v>\d+)\.json$")


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(s)).strip("._") or "_"


class OperationStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.lock = threading.RLock()

    def _dir(self, site: str) -> Path:
        return self.root / _safe(site)

    def _write_json(self, p: Path, data):
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)

    def versions(self, site: str, op_id: str) -> list[int]:
        d = self._dir(site)
        if not d.exists():
            return []
        out = []
        for f in d.iterdir():
            m = VFILE.match(f.name)
            if m and m.group("id") == _safe(op_id):
                out.append(int(m.group("v")))
        return sorted(out)

    def save(self, op: Operation, *, new_version: bool = False) -> Operation:
        """Write op. new_version=True stores it as latest+1 and keeps every older file."""
        with self.lock:
            vs = self.versions(op.site, op.id)
            if new_version and vs:
                op.version = max(vs[-1], op.version - 1) + 1
            self._write_json(self._dir(op.site) / f"{_safe(op.id)}.v{op.version}.json", op.to_dict())
            return op

    def get(self, site: str, op_id: str, version: int | None = None) -> Operation | None:
        vs = self.versions(site, op_id)
        if not vs:
            return None
        v = version if version is not None else vs[-1]
        if v not in vs:
            return None
        p = self._dir(site) / f"{_safe(op_id)}.v{v}.json"
        return Operation.from_dict(json.loads(p.read_text(encoding="utf-8")))

    def list_ops(self, site: str) -> list[Operation]:
        d = self._dir(site)
        if not d.exists():
            return []
        ids = sorted({VFILE.match(f.name).group("id") for f in d.iterdir() if VFILE.match(f.name)})  # type: ignore[union-attr]
        return [op for op in (self.get(site, i) for i in ids) if op is not None]

    def sites(self) -> list[str]:
        if not self.root.exists():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())

    # ------------------------------------------------------------------ run status (last good replay)
    def _status_path(self, site: str) -> Path:
        return self._dir(site) / "_status.json"

    def status(self, site: str) -> dict:
        try:
            return json.loads(self._status_path(site).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def mark_ok(self, site: str, op_id: str, version: int, now=time.time):
        with self.lock:
            st = self.status(site)
            st[op_id] = {"last_ok": now(), "version": version}
            self._write_json(self._status_path(site), st)

    def last_ok(self, site: str, op_id: str) -> float | None:
        return (self.status(site).get(op_id) or {}).get("last_ok")
