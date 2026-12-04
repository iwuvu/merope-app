"""Run each tests/test_*.py in its own process (the full suite segfaults in one process: Qt + audio)."""
import os
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
only = sys.argv[1:]
failed = []
for f in sorted((root / "tests").glob("test_*.py")):
    if only and not any(o in f.stem for o in only):
        continue
    cp = subprocess.run([sys.executable, "-m", "unittest", f"tests.{f.stem}"], cwd=root, env=env,
                        capture_output=True, text=True)
    tail = (cp.stderr or cp.stdout).strip().splitlines()[-1:] or [""]
    print(f"{'ok  ' if cp.returncode == 0 else 'FAIL'} {f.stem:<40} {tail[0]}")
    if cp.returncode != 0:
        failed.append(f.stem)
print(f"\n{len(failed)} failing module(s): {', '.join(failed)}" if failed else "\nall modules passed")
sys.exit(1 if failed else 0)
