"""Self-healing on schema drift (CLAUDE.md §1.3): when a success answer no longer fits the learned response shape,
or a previously working operation now gets a 4xx, ask a relearn hook for a candidate, replay the candidate, and save
it as a NEW version only if that replay succeeds (and fits its shape). The old version file is always kept."""
from __future__ import annotations

from collections.abc import Callable

from .operation import Operation, shape_matches, shape_of
from .replay import Replayer, ReplayResult
from .store import OperationStore

Relearn = Callable[[Operation, ReplayResult], "Operation | None"]


def needs_repair(op: Operation, res: ReplayResult, previously_ok: bool) -> str | None:
    if res.ok and op.response_shape is not None and res.tier_used in ("http", "page_fetch") and             not shape_matches(op.response_shape, shape_of(res.data)):
        return "response shape drifted"
    if not res.ok and res.status is not None and 400 <= res.status < 500 and previously_ok:
        return f"previously working operation now answers {res.status}"
    return None


class Repairer:
    def __init__(self, store: OperationStore, replayer: Replayer, relearn: Relearn | None = None):
        self.store, self.replayer, self.relearn = store, replayer, relearn

    def run(self, op: Operation, args: dict | None = None, **kw) -> ReplayResult:
        res = self.replayer.replay(op, args, **kw)
        prev_ok = self.store.last_ok(op.site, op.id) is not None
        why = needs_repair(op, res, prev_ok)
        if why is None:
            if res.ok:
                self.store.mark_ok(op.site, op.id, op.version)
            return res
        if op.write and not res.ok:
            res.error = f"{res.error or why}; writes are not auto-repaired"
            return res
        cand = self.relearn(op, res) if self.relearn else None
        if cand is None:
            res.ok = False
            res.error = f"{why}; no repair available" + (f" ({res.error})" if res.error else "")
            return res
        cand.site, cand.id = op.site, op.id
        cand.version = op.version + 1
        r2 = self.replayer.replay(cand, args, **kw)
        if not r2.ok:
            res.ok = False
            res.error = f"{why}; repair candidate failed: {r2.error}"
            return res
        if cand.response_shape is None:
            cand.response_shape = shape_of(r2.data)
        elif not shape_matches(cand.response_shape, shape_of(r2.data)):
            res.ok = False
            res.error = f"{why}; repair candidate answered with an unexpected shape"
            return res
        self.store.save(cand, new_version=True)
        self.store.mark_ok(cand.site, cand.id, cand.version)
        r2.repaired = True
        return r2
