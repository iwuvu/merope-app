"""Move the old one-list memory (data/memory.json + the profile edits in data/learn.json) into the two-tier layout
(data/memory/, see merope/memory_profile.py) on startup, without losing anything.

1. Back up data/memory.json, data/learn.json and data/style.json to data/memory/backup/<stamp>/ first.
2. Every old memory becomes a log item (same id, text and fields, plus its "day"). A log that already exists keeps
   its items; old ones it lacks are added.
3. The profile starts as what Merope already loaded every turn: the fields the user typed on the Memory page, else
   the ones built from memories (learn.auto_profile). It is cut to fit PROFILE_CAP; nothing is lost because the
   memories it came from stay in the log.
4. Check every old id is in the new log, then write data/memory/migrated.json. Without that marker memory.py keeps
   using the old file, so a failed migration changes nothing. The old files stay where they were (an older Merope
   still reads them).
"""
import shutil
import time
from pathlib import Path

from .memory_profile import PROFILE_CAP, PROFILE_FIELDS, History, Profile, _read_json, _write_json, day_of

MARKER = "migrated.json"


def is_migrated(data_dir: Path) -> bool:
    return (Path(data_dir) / "memory" / MARKER).exists()


def migrate(data_dir: Path, clock=time.time) -> dict:
    data = Path(data_dir)
    mdir = data / "memory"
    if (mdir / MARKER).exists():
        return {"status": "done-before"}
    old_mem, old_learn = data / "memory.json", data / "learn.json"
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(clock()))
    backup = mdir / "backup" / stamp
    for p in (old_mem, old_learn, data / "style.json"):
        if p.exists():
            backup.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, backup / p.name)

    raw = _read_json(old_mem, None) if old_mem.exists() else []
    old = [dict(m) for m in raw if isinstance(m, dict) and m.get("text")] if isinstance(raw, list) else []
    if old_mem.exists() and not isinstance(raw, list):
        return {"status": "failed", "reason": "data/memory.json could not be read; left as it is",
                "backup": str(backup)}
    log_path = mdir / "log.json"
    cur = _read_json(log_path, [])
    cur = [m for m in cur if isinstance(m, dict) and m.get("text")] if isinstance(cur, list) else []
    have = {str(m.get("id")) for m in cur}
    for m in old:
        m.setdefault("day", day_of(m.get("created") or m.get("last_used")))
        if str(m.get("id")) not in have:
            cur.append(m)
            have.add(str(m.get("id")))
    cur.sort(key=lambda m: float(m.get("created") or 0))
    _write_json(log_path, cur)

    check = _read_json(log_path, [])
    ids = {str(m.get("id")) for m in check if isinstance(m, dict)}
    missing = [m.get("id") for m in old if str(m.get("id")) not in ids]
    if missing:
        return {"status": "failed", "reason": f"{len(missing)} memories did not reach the new log",
                "backup": str(backup)}

    prof_path = mdir / "profile.json"
    fields = {}
    if not prof_path.exists():
        from .learn import auto_profile
        auto, _ = auto_profile(old)
        learn = _read_json(old_learn, {})
        typed = (learn.get("profile") or {}) if isinstance(learn, dict) else {}
        for k in PROFILE_FIELDS:
            v = typed.get(k) if k in typed else auto.get(k, "")
            if str(v or "").strip():
                fields[k] = " ".join(str(v).split())[:220]
        while fields and len(Profile.render(fields, [])) > PROFILE_CAP:   # longest field gives way first
            k = max(fields, key=lambda f: len(fields[f]))
            fields[k] = fields[k][: max(20, len(fields[k]) - 100)].rstrip() + "…"
        _write_json(prof_path, {"fields": fields, "instructions": [], "updated": clock()})

    hist = History(mdir / "history", clock=clock)
    hist.record("migrate", "migrate", "merope", before=None, after={"items": len(old), "profile": fields},
                note=f"from data/memory.json + data/learn.json, backup {backup.name}")
    report = {"status": "migrated", "at": clock(), "items": len(old), "log_items": len(check),
              "profile_fields": sorted(fields), "backup": str(backup) if backup.exists() else ""}
    _write_json(mdir / MARKER, report)
    print(f"[memory] moved {len(old)} memories into data/memory (backup {backup.name})", flush=True)
    return report
