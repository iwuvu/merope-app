"""Skill hygiene: run stats per skill, and a weekly local tidy that only ever SUGGESTS (Grok Bot's review queue,
Hermes' skill upkeep; rea-grokbot findings/3 "propose, don't silently change"). Zero tokens: no model call.

data/skills/.hygiene.json
    {"skills": {name: {runs, ok, fail, fails_in_row, last_used, last_ok, last_fail, last_fail_step, last_fail_why,
                       screen_runs, via: {replay|model|...: n}, demo_steps, steps_last, steps_avg, tokens_saved,
                       repair_demo, promoted}},
     "last_review": epoch, "pending_repair": {skill, step, at}}
    steps_avg against demo_steps is the step-efficiency check (CLAUDE.md §6 WES+): `bloated` when a run takes
    more than BLOAT x the demo's steps.
data/skills/.suggestions.json   the review queue, like memory_tidy.ProposalQueue: {"items", "decided", "n"}

Weekly (review(), when due and she is idle) she adds suggestions; nothing changes until the user approves one:
    merge    two near-duplicate skills (skills.similar's rule)   approve: keep the more used one, archive the other
    retire   unused for RETIRE_DAYS                              approve: move it to data/skills/.archive (kept)
    repair   failed FAILS_TO_REPAIR times in a row               approve: learn_demo on the failing step: the
             recording of that step (the user's take-over during the failed run, or one they show now with
             watch_me "repair <skill> step <k>") replaces it in the replay plan (skill_replay.repair_with_demo)
    promote  ran through the screen PROMOTE_RUNS times (§0.4)     approve: build a faster route (API / CLI / MCP /
             AX) as a background job registered on the skill ladder (progress.best_option / _build)
The cards sit on the Memory page under "Waiting for your OK" next to the memory suggestions (ids s1, s2 ...;
ui/memory_backend.py); by voice: skill_review next / approve / reject, one at a time. A rejected suggestion is
never made again.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import threading
import time
import traceback
from pathlib import Path

from . import skills

WEEK_S = 7 * 86400
RETIRE_DAYS = 60
FAILS_TO_REPAIR = 2
PROMOTE_RUNS = 2
BLOAT = 1.5
REPAIR_WINDOW_S = 3600        # a "watch me" for a repair counts within an hour of approving it
CHECK_S = 3600
MAX_PENDING = 30
MAX_DECIDED = 400
SCREEN_VIA = ("replay", "model", "screen", "drive")


def _read(path: Path, default):
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, type(default)) else default
    except (OSError, ValueError):
        return default


def _write(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


class Suggestions:
    """The skill review queue: {"id": "s<n>", "at", "kind", "summary", "change"}; decided keys never come back."""

    def __init__(self, path: Path, clock=time.time):
        self.path, self.clock = Path(path), clock
        self.lock = threading.RLock()
        d = _read(self.path, {})
        self.items = [p for p in d.get("items") or [] if isinstance(p, dict) and p.get("id")]
        self.decided = [str(x) for x in d.get("decided") or []]
        self._n = int(d.get("n") or 0)
        self.listeners: list = []

    @staticmethod
    def key(change: dict) -> str:
        return json.dumps(change, sort_keys=True, ensure_ascii=False).lower()

    def _save(self):
        try:
            _write(self.path, {"items": self.items, "decided": self.decided[-MAX_DECIDED:], "n": self._n})
        except OSError:
            traceback.print_exc()
        for fn in list(self.listeners):
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass

    def pending(self) -> list[dict]:
        with self.lock:
            return [dict(p) for p in self.items]

    def get(self, pid) -> dict | None:
        with self.lock:
            return next((p for p in self.items if p["id"] == str(pid)), None)

    def add(self, kind: str, summary: str, change: dict) -> dict | None:
        with self.lock:
            k = self.key(change)
            if k in self.decided or any(self.key(p["change"]) == k for p in self.items) \
                    or len(self.items) >= MAX_PENDING:
                return None
            self._n += 1
            p = {"id": f"s{self._n}", "at": self.clock(), "kind": kind, "summary": summary[:200], "change": change,
                 "source": "skills"}
            self.items.append(p)
            self._save()
            return p

    def close(self, pid) -> dict | None:
        with self.lock:
            p = self.get(pid)
            if p is None:
                return None
            self.items.remove(p)
            self.decided.append(self.key(p["change"]))
            self._save()
            return p


class Hygiene:
    def __init__(self, base=None, *, clock=time.time, promote=None):
        self.base = skills._base(base)
        self._b = base
        self.clock = clock
        self.path = self.base / ".hygiene.json"
        self.queue = Suggestions(self.base / ".suggestions.json", clock)
        self.promote = promote            # fn(skill) -> str: build a faster route (setup wires progress / ladder)
        self.lock = threading.RLock()

    # ---- stats -------------------------------------------------------------------------------------------------
    def _load(self) -> dict:
        d = _read(self.path, {})
        d.setdefault("skills", {})
        return d

    def stats(self, name) -> dict:
        return dict(self._load()["skills"].get(skills.slug(name), {}))

    def _entry(self, d, name) -> dict:
        return d["skills"].setdefault(skills.slug(name), {"runs": 0, "ok": 0, "fail": 0, "fails_in_row": 0,
                                                           "screen_runs": 0, "tokens_saved": 0, "via": {}})

    def note_learned(self, name, demo_steps: int):
        with self.lock:
            d = self._load()
            e = self._entry(d, name)
            e["demo_steps"] = int(demo_steps)
            e["fails_in_row"] = 0
            _write(self.path, d)

    def record_run(self, name, ok: bool | None, *, via: str = "replay", steps: int = 0, failed_step=None,
                   why: str = "", tokens_saved: int = 0, demo=None, counted: bool = True) -> dict:
        """One run of a skill. ok None = outcome unknown (the model ran it). counted False = it was stopped or
        declined by the user: last used moves, success/failure don't."""
        now = self.clock()
        with self.lock:
            d = self._load()
            e = self._entry(d, name)
            e["last_used"] = now
            e["tokens_saved"] = int(e.get("tokens_saved", 0)) + int(tokens_saved or 0)
            if counted:
                e["runs"] = int(e.get("runs", 0)) + 1
                e.setdefault("via", {})[via] = int(e.get("via", {}).get(via, 0)) + 1
                if ok:
                    e["ok"] = int(e.get("ok", 0)) + 1
                    e["fails_in_row"] = 0
                    e["last_ok"] = now
                    if via in SCREEN_VIA:
                        e["screen_runs"] = int(e.get("screen_runs", 0)) + 1
                elif ok is False:
                    e["fail"] = int(e.get("fail", 0)) + 1
                    e["fails_in_row"] = int(e.get("fails_in_row", 0)) + 1
                    e["last_fail"] = now
                    e["last_fail_step"] = int(failed_step or 0) or None
                    e["last_fail_why"] = str(why or "")[:200]
                    if demo:
                        e["repair_demo"] = str(demo)
                if steps and ok:
                    n = int(e.get("ok", 1))
                    e["steps_last"] = int(steps)
                    e["steps_avg"] = round((float(e.get("steps_avg", steps)) * (n - 1) + steps) / n, 2)
                    ds = int(e.get("demo_steps") or 0)
                    e["bloated"] = bool(ds and e["steps_avg"] > BLOAT * ds)
            _write(self.path, d)
            return dict(e)

    # ---- check after (merope/skill_checks.py) --------------------------------------------------------------------
    def record_check(self, name, passed: bool, *, why: str = "", step: int = 0) -> dict:
        """The skill's "check after" ran. CHECK_FAILS_TO_BENCH failures in a row bench it (not used automatically)
        and put a repair card in the queue right away; a pass resets the count and unbenches it."""
        from .skill_checks import CHECK_FAILS_TO_BENCH
        now = self.clock()
        bench = False
        with self.lock:
            d = self._load()
            e = self._entry(d, name)
            if passed:
                e["checks_failed_in_row"] = 0
                e["last_check_ok"] = now
                e.pop("benched", None)
            else:
                e["checks_failed_in_row"] = int(e.get("checks_failed_in_row", 0)) + 1
                e["last_check_fail"] = now
                e["last_check_why"] = str(why or "")[:200]
                if e["checks_failed_in_row"] >= CHECK_FAILS_TO_BENCH and not e.get("benched"):
                    e["benched"] = now
                    bench = True
            _write(self.path, d)
            out = dict(e)
        if bench:
            n = skills.slug(name)
            k = int(step or out.get("last_fail_step") or 1)
            self.queue.add("repair", f"Repair '{n}'? Its check after failed {out['checks_failed_in_row']} times in a "
                           f"row ({str(why or 'it did not show it worked')[:70]}), so I stopped running it by myself. "
                           f"Show me step {k} again and I'll fix it.",
                           {"op": "repair", "skill": n, "step": k, "fail": int(out.get("fail", 0)), "benched": True})
        return out

    def benched(self, name) -> bool:
        return bool(self.stats(name).get("benched"))

    # ---- the weekly review -------------------------------------------------------------------------------------
    def due(self, now=None) -> bool:
        now = self.clock() if now is None else now
        return now - float(self._load().get("last_review", 0)) >= WEEK_S

    def review(self, now=None) -> list[dict]:
        """Look at every skill and queue suggestions. Changes nothing else."""
        now = self.clock() if now is None else now
        added: list[dict] = []
        sk = skills.list_skills(self._b)
        usage = skills._usage(self._b)
        with self.lock:
            d = self._load()
            d["last_review"] = now
            _write(self.path, d)
        st = d["skills"]

        def add(kind, summary, change):
            p = self.queue.add(kind, summary, change)
            if p:
                added.append(p)

        names = {s["name"] for s in sk}
        # retire
        for s in sk:
            u, e = usage.get(s["name"], {}), st.get(s["name"], {})
            last = max(float(u.get("used", 0) or 0), float(u.get("created", 0) or 0), float(e.get("last_used", 0) or 0))
            if last and now - last > RETIRE_DAYS * 86400:
                days = int((now - last) // 86400)
                add("retire", f"Retire the skill '{s['name']}'? Not used for {days} days. It goes to the archive, "
                    "not deleted.", {"op": "retire", "skill": s["name"], "since": int(last)})
        # merge near-duplicates
        seen = set()
        for i, a in enumerate(sk):
            for b in sk[i + 1:]:
                if (a["name"], b["name"]) in seen or not self._near(a, b):
                    continue
                seen.add((a["name"], b["name"]))
                ra = int(st.get(a["name"], {}).get("runs", 0)) + a["uses"]
                rb = int(st.get(b["name"], {}).get("runs", 0)) + b["uses"]
                keep, drop = (a, b) if ra >= rb else (b, a)
                add("merge", f"Merge '{drop['name']}' into '{keep['name']}'? They do the same thing and "
                    f"'{keep['name']}' is used more.", {"op": "merge", "keep": keep["name"], "drop": drop["name"]})
        # repair + promote
        for n, e in st.items():
            if n not in names:
                continue
            waiting = any(p["change"].get("op") == "repair" and p["change"].get("skill") == n
                          for p in self.queue.pending())       # a benched skill's card is already there
            if int(e.get("fails_in_row", 0)) >= FAILS_TO_REPAIR and not waiting:
                k = int(e.get("last_fail_step") or 0) or 1
                how = "I have your take-over to learn it from" if e.get("repair_demo") else \
                    "you show me just that step"
                add("repair", f"Fix step {k} of '{n}'? It failed {e['fails_in_row']} times in a row "
                    f"({str(e.get('last_fail_why') or 'it went wrong')[:70]}); {how}.",
                    {"op": "repair", "skill": n, "step": k, "fail": int(e.get("fail", 0))})
            if int(e.get("screen_runs", 0)) >= PROMOTE_RUNS and not e.get("promoted"):
                add("promote", f"Find a faster way for '{n}' (an API, the command line or MCP)? It ran through the "
                    f"screen {e['screen_runs']} times.", {"op": "promote", "skill": n})
        return added

    @staticmethod
    def _near(a: dict, b: dict) -> bool:
        r1 = difflib.SequenceMatcher(None, a["name"], b["name"]).ratio()
        r2 = difflib.SequenceMatcher(None, a["description"].lower(), b["description"].lower()).ratio()
        wa, wb = set(re.findall(r"[a-z0-9]+", a["name"])), set(re.findall(r"[a-z0-9]+", b["name"]))
        jac = len(wa & wb) / max(1, len(wa | wb))
        return r1 >= 0.85 or (r2 >= 0.8 and len(a["description"]) > 20) or (jac >= 0.75 and r2 >= 0.6)

    # ---- approve / reject --------------------------------------------------------------------------------------
    def reject(self, pid) -> tuple[bool, str]:
        p = self.queue.close(pid)
        if p is None:
            return False, "That suggestion is gone."
        return True, "Okay, I won't suggest that again."

    def approve(self, pid) -> tuple[bool, str]:
        p = self.queue.get(pid)
        if p is None:
            return False, "That suggestion is gone."
        c = p["change"]
        try:
            ok, msg = getattr(self, "_do_" + c["op"])(c)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            ok, msg = False, f"That didn't work: {e}"
        if ok:
            self.queue.close(pid)
        return ok, msg

    def _archive(self, name) -> bool:
        src = self.base / skills.slug(name)
        dst = self.base / ".archive" / skills.slug(name)
        if not src.is_dir():
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst = dst.with_name(f"{dst.name}-{time.strftime('%Y%m%d-%H%M%S')}")
        src.rename(dst)
        return True

    def _do_retire(self, c):
        if not self._archive(c["skill"]):
            return False, f"'{c['skill']}' is already gone."
        return True, f"Retired '{c['skill']}'. It's in the archive if you want it back."

    def _do_merge(self, c):
        keep, drop = c["keep"], c["drop"]
        if not (self.base / keep / "SKILL.md").is_file():
            return False, f"'{keep}' is gone, so I left '{drop}' as it is."
        if not self._archive(drop):
            return False, f"'{drop}' is already gone."
        with self.lock:
            d = self._load()
            a, b = self._entry(d, keep), d["skills"].pop(drop, {})
            for k in ("runs", "ok", "fail", "screen_runs", "tokens_saved"):
                a[k] = int(a.get(k, 0)) + int(b.get(k, 0))
            a.setdefault("merged", []).append(drop)
            _write(self.path, d)
        return True, f"Merged '{drop}' into '{keep}'; '{drop}' is in the archive."

    def _do_repair(self, c):
        n, k = c["skill"], int(c.get("step") or 1)
        demo = self.stats(n).get("repair_demo")
        if demo and Path(demo).is_file():
            from . import skill_replay
            res = skill_replay.repair_with_demo(n, k, demo, self._b)
            if res.startswith("ok"):
                self._repaired(n)
                return True, f"Fixed step {k} of '{n}' from what you showed me."
        with self.lock:
            d = self._load()
            d["pending_repair"] = {"skill": n, "step": k, "at": self.clock()}
            _write(self.path, d)
        return True, (f"Okay. Show me just step {k} of '{n}': call watch_me with goal \"repair {n} step {k}\" "
                      "and do that one step; I'll fix the skill from it.")

    def _repaired(self, n):
        with self.lock:
            d = self._load()
            e = self._entry(d, n)
            e["fails_in_row"] = 0
            e.pop("repair_demo", None)
            e["repaired"] = self.clock()
            e["checks_failed_in_row"] = 0       # repaired: back in use (skill_checks.py)
            e.pop("benched", None)
            if (d.get("pending_repair") or {}).get("skill") == n:
                d.pop("pending_repair", None)
            _write(self.path, d)

    def take_repair_demo(self, demo_path, goal: str = "") -> str | None:
        """A watch_me recording made for an approved repair: splice it in instead of learning a new skill."""
        with self.lock:
            pr = self._load().get("pending_repair") or {}
        if not pr or self.clock() - float(pr.get("at", 0)) > REPAIR_WINDOW_S:
            return None
        if goal and not re.search(r"(?i)\b(repair|fix)\b", goal) and pr["skill"].replace("-", " ") not in goal.lower():
            return None
        from . import skill_replay
        res = skill_replay.repair_with_demo(pr["skill"], int(pr.get("step") or 1), demo_path, self._b)
        if not res.startswith("ok"):
            return f"I couldn't fix '{pr['skill']}' from that ({res[7:]}). Ask whether to try again."
        self._repaired(pr["skill"])
        return f"Fixed step {pr.get('step')} of '{pr['skill']}' from what the user just showed. Tell them briefly."

    def _do_promote(self, c):
        n = c["skill"]
        if self.promote is None:
            return False, "I can't build a faster route right now."
        msg = self.promote(n) or f"Looking for a faster way to do '{n}'."
        with self.lock:
            d = self._load()
            self._entry(d, n)["promoted"] = self.clock()
            _write(self.path, d)
        return True, msg

    # ---- words -------------------------------------------------------------------------------------------------
    def review_text(self) -> str:
        items = self.queue.pending()
        if not items:
            return "No skill suggestions are waiting."
        p = items[0]
        return (f"{len(items)} skill suggestion{'s' if len(items) != 1 else ''} waiting. Next is {p['id']}: "
                f"{p['summary']} Read it to the user in plain words, ask yes or no, then call skill_review with op "
                f"approve or reject and id {p['id']}; then op next. One at a time.")


_inst: dict = {}
_inst_lock = threading.Lock()


def get(base=None) -> Hygiene:
    key = str(skills._base(base))
    with _inst_lock:
        if key not in _inst:
            _inst[key] = Hygiene(base)
        return _inst[key]


def tool_fn(hy: Hygiene):
    def skill_review(args, ctx):
        op = str((args or {}).get("op") or "next").lower()
        pid = str((args or {}).get("id") or "").strip()
        if op == "list":
            return "\n".join(f"{p['id']}: {p['summary']}" for p in hy.queue.pending()) or \
                "No skill suggestions are waiting."
        if op == "next":
            return hy.review_text()
        if op in ("approve", "reject"):
            if not pid:
                nxt = hy.queue.pending()
                pid = nxt[0]["id"] if nxt else ""
            ok, msg = (hy.approve if op == "approve" else hy.reject)(pid)
            left = len(hy.queue.pending())
            return msg + (f" {left} more waiting." if left else " That was the last one.")
        return "error: op is next, list, approve or reject"
    return skill_review


_ASK_RE = re.compile(r"(?i)\b(suggestions?|walk me through|tidy|skills?)\b")


def context_line(hy: Hygiene, text: str) -> str | None:
    n = len(hy.queue.pending())
    if n and _ASK_RE.search(str(text or "")):
        return (f"{n} skill tidy-up suggestion{'s' if n != 1 else ''} wait for the user's OK (merge, retire, "
                "repair or promote). If they want to go through them: skill_review op next, one at a time.")
    return None


def _promote_fn(app):
    def promote(name):
        prog = getattr(app, "progress", None)
        if prog is None:
            return None
        try:
            label, tier, kind = prog.best_option(name, "", name.replace("-", " "))
            prog._build(name, "", name.replace("-", " "), tier, kind, label)
            return f"Building a faster way for '{name}' in the background ({label})."
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            return None
    return promote


def start(app, hy: Hygiene, check_s: float = CHECK_S):
    """Every check_s: when the weekly review is due and she is idle, run it (local, no model)."""
    def loop():
        while True:
            time.sleep(check_s)
            try:
                if getattr(app, "is_idle", lambda: True)() and hy.due():
                    new = hy.review()
                    if new:
                        print(f"[skills] {len(new)} tidy-up suggestion(s) waiting", flush=True)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
    threading.Thread(target=loop, daemon=True, name="merope-skill-hygiene").start()


def setup(app):
    from .tools import Tool
    hy = get()
    hy.promote = _promote_fn(app)
    app.skill_hygiene = hy
    app.tools.register(Tool(
        "skill_review", "walk the user through skill tidy-up suggestions (merge near-duplicates, retire unused, "
        "repair a failing step, promote to a faster route) waiting for their OK, one at a time",
        '{"op": "next"|"list"|"approve"|"reject", "id"?: str}', "safe", tool_fn(hy)))
    if hasattr(app, "add_context"):
        app.add_context(lambda text, shot=None: context_line(hy, text))
    start(app, hy)
