# Portions copyright the Suparagent contributors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
#
# Modified from Suparagent computers/grants.py (backend/app/computers/grants.py, Apache-2.0; licence text in
# third_party/suparagent/LICENSE). Changes: Merope's data folder, revoke(), spent markers ("sent once already"),
# canonical text (whitespace and Unicode form) so the same words always give the same key.
"""One-use permits: an approval is spent once, and only on exactly what was approved.

When a send is approved (the consent card's Send, or a reason that needs no card), the recipe issues a permit for
exactly that tool and those arguments ({"chat": <the real chat title>, "text": <the exact text>}). Right before the
commit (pressing Enter, or calling the linked device's API) it must consume a matching permit, keyed over what is
really about to go out (the message box's own text). So:
  - the approval runs once: the permit is removed when it is used, and a second send needs a new approval;
  - changed text means a new approval: the key covers the exact words, so an edited message finds no permit;
  - a stale approval expires (TTL_SECONDS).
A consumed permit leaves a "spent" marker for a while, so a repeat of the same message to the same chat (the model
calling the tool again after "I couldn't see it arrive") is noticed and asks first instead of sending twice.

The folder is data/permits (gitignored, private to this user). Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import unicodedata
from pathlib import Path

# A permit not used within this long is ignored (and removed when seen).
TTL_SECONDS = 15 * 60
# How long a used permit is remembered as "sent once already".
SPENT_SECONDS = 30 * 60

_override: Path | None = None


def folder() -> Path:
    """data/permits under Merope's folder (tests: use_folder())."""
    if _override is not None:
        return _override
    from .config import ROOT
    return ROOT / "data" / "permits"


def use_folder(path) -> None:
    """Tests (and tools) point permits at another folder; None goes back to data/permits."""
    global _override
    _override = Path(path) if path is not None else None


def _clean(v):
    if isinstance(v, str):
        return " ".join(unicodedata.normalize("NFC", v).split())
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


def canonical(arguments: object) -> str:
    return json.dumps(_clean(arguments), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def key(tool: str, arguments: object) -> str:
    return hashlib.sha256(f"{tool}\n{canonical(arguments)}".encode("utf-8")).hexdigest()


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


def _entries(where: Path, prefix: str) -> list:
    try:
        return sorted(n for n in os.listdir(where) if n.startswith(prefix))
    except OSError:
        return []


def revoke(tool: str, arguments: object, where: Path | None = None) -> int:
    """Remove every outstanding permit for exactly this call. -> how many."""
    where = Path(where) if where is not None else folder()
    n = 0
    for name in _entries(where, key(tool, arguments) + "-"):
        try:
            os.unlink(where / name)
            n += 1
        except OSError:
            pass
    return n


def issue(tool: str, arguments: object, where: Path | None = None) -> Path:
    """Write one permit for exactly this call. Earlier unused permits for the same call are revoked first, so
    there is never more than one outstanding (one approval = one send)."""
    where = private_dir(Path(where) if where is not None else folder())
    revoke(tool, arguments, where)
    path = where / f"{key(tool, arguments)}-{secrets.token_hex(8)}"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    return path


def consume(tool: str, arguments: object, where: Path | None = None, *, now: float | None = None) -> bool:
    """Remove one matching, unexpired permit. True if this call took one (and marks the call as spent)."""
    where = Path(where) if where is not None else folder()
    k = key(tool, arguments)
    now = time.time() if now is None else now
    for name in _entries(where, k + "-"):
        path = where / name
        try:
            fresh = now - path.stat().st_mtime <= TTL_SECONDS
            os.unlink(path)  # whoever unlinks it first owns it
        except OSError:
            continue
        if fresh:
            _mark_spent(where, k, now)
            return True
    return False


def refund(tool: str, arguments: object, where: Path | None = None) -> Path:
    """The consumed permit was never used after all (the send call failed before anything went out): forget the
    spent marker and issue the one permit again."""
    where = Path(where) if where is not None else folder()
    try:
        os.unlink(where / f"spent-{key(tool, arguments)}")
    except OSError:
        pass
    return issue(tool, arguments, where)


def _mark_spent(where: Path, k: str, now: float):
    try:
        p = where / f"spent-{k}"
        p.write_text(str(now), encoding="utf-8")
        os.utime(p, (now, now))
    except OSError:
        pass


def spent(tool: str, arguments: object, where: Path | None = None, *, now: float | None = None,
          within: float = SPENT_SECONDS) -> bool:
    """True when exactly this call already used a permit in the last `within` seconds (it went out once)."""
    where = Path(where) if where is not None else folder()
    now = time.time() if now is None else now
    p = where / f"spent-{key(tool, arguments)}"
    try:
        return now - p.stat().st_mtime <= within
    except OSError:
        return False


def sweep(where: Path | None = None, *, now: float | None = None) -> int:
    """Remove expired permits and old spent markers. -> how many."""
    where = Path(where) if where is not None else folder()
    now = time.time() if now is None else now
    n = 0
    for name in _entries(where, ""):
        p = where / name
        limit = SPENT_SECONDS if name.startswith("spent-") else TTL_SECONDS
        try:
            if now - p.stat().st_mtime > limit:
                os.unlink(p)
                n += 1
        except OSError:
            pass
    return n
