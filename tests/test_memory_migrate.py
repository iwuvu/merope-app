"""Migration of data/memory.json + data/learn.json into data/memory/ (merope/memory_migrate.py).

    PYTHONIOENCODING=utf-8 .venv\\Scripts\\python -m unittest tests.test_memory_migrate -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from merope import memory_migrate as M  # noqa: E402
from merope import memory_profile as P  # noqa: E402
from merope.memory import MemoryStore, open_tiers  # noqa: E402

OLD = [{"id": "m1", "text": "Goes by Ana", "created": 1_700_000_000, "last_used": 1_700_000_000, "uses": 2,
        "source": "told", "category": "identity"},
       {"id": "m2", "text": "Works as a nurse in Leeds", "created": 1_700_100_000, "last_used": 1_700_100_000,
        "uses": 0, "source": "learned", "category": "work", "confidence": 0.9},
       {"id": "m7", "text": "Run npm ci first", "created": 1_700_200_000, "uses": 0, "source": "agent"},
       {"id": "m8", "text": "Legacy item without source", "created": 1_700_300_000}]
LEARN = {"recent": [{"at": 1, "user": "hi", "reply": "hello"}], "feed": [], "profile": {"preferences": "Short"},
         "agent_ignored": []}


def write(d, name, data):
    (Path(d) / name).write_text(json.dumps(data), encoding="utf-8")


class MigrateTests(unittest.TestCase):
    def test_migrates_everything_with_backup_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "memory.json", OLD)
            write(tmp, "learn.json", LEARN)
            write(tmp, "style.json", {"rules": {}})
            rep = M.migrate(Path(tmp))
            self.assertEqual(rep["status"], "migrated")
            self.assertTrue(M.is_migrated(Path(tmp)))
            backup = Path(rep["backup"])
            self.assertEqual(sorted(p.name for p in backup.iterdir()), ["learn.json", "memory.json", "style.json"])
            self.assertEqual(json.loads((backup / "memory.json").read_text(encoding="utf-8")), OLD)
            log = json.loads((Path(tmp) / "memory" / "log.json").read_text(encoding="utf-8"))
            self.assertEqual([m["id"] for m in log], ["m1", "m2", "m7", "m8"])
            for old, new in zip(OLD, log, strict=True):        # nothing lost, only "day" added
                self.assertEqual({k: v for k, v in new.items() if k != "day"}, old)
                self.assertRegex(new["day"], r"^\d{4}-\d{2}-\d{2}$")
            prof = P.Profile(Path(tmp) / "memory" / "profile.json")
            self.assertEqual(prof.fields.get("name"), "Ana")
            self.assertIn("nurse", prof.fields.get("role", ""))
            self.assertEqual(prof.fields.get("preferences"), "Short")      # the user's typed edit wins
            # old files untouched, migration does not run twice
            self.assertEqual(json.loads((Path(tmp) / "memory.json").read_text(encoding="utf-8")), OLD)
            self.assertEqual(M.migrate(Path(tmp))["status"], "done-before")
            hist = P.History(Path(tmp) / "memory" / "history").records()
            self.assertEqual(hist[-1]["op"], "migrate")

    def test_fresh_install_and_broken_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(M.migrate(Path(tmp))["status"], "migrated")
            self.assertEqual(json.loads((Path(tmp) / "memory" / "log.json").read_text(encoding="utf-8")), [])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "memory.json").write_text("{not json", encoding="utf-8")
            rep = M.migrate(Path(tmp))
            self.assertEqual(rep["status"], "failed")
            self.assertFalse(M.is_migrated(Path(tmp)))
            self.assertIsNone(open_tiers(Path(tmp)))                    # memory.py stays on the old file
            self.assertEqual((Path(tmp) / "memory.json").read_text(encoding="utf-8"), "{not json")

    def test_open_tiers_uses_new_layout_and_existing_log_keeps_items(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "memory.json", OLD)
            (Path(tmp) / "memory").mkdir()
            write(Path(tmp) / "memory", "log.json", [{"id": "m20", "text": "Already in the new log", "created": 5}])
            t = open_tiers(Path(tmp))
            self.assertIsInstance(t.store, MemoryStore)
            self.assertEqual(t.store.path, Path(tmp) / "memory" / "log.json")
            self.assertEqual(len(t.store.items), 5)
            m, _ = t.store.add("A new fact after migration")
            self.assertEqual(m["id"], "m21")
            self.assertEqual(t.history.records()[0]["op"], "add")


if __name__ == "__main__":
    unittest.main()
