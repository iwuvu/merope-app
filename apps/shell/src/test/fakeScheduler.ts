import type { Scheduler } from "@/rpc/mock";

/** Deterministic virtual clock for the mock orchestrator. */
export class FakeScheduler implements Scheduler {
  now = 0;
  private seq = 0;
  private q: { id: number; at: number; fn: () => void }[] = [];
  setTimeout(fn: () => void, ms: number) {
    const id = ++this.seq;
    this.q.push({ id, at: this.now + Math.max(0, ms), fn });
    return id;
  }
  clearTimeout(h: unknown) {
    this.q = this.q.filter((t) => t.id !== h);
  }
  /** Run timers due up to now+ms, in time order (including ones scheduled meanwhile). */
  advance(ms: number) {
    const end = this.now + ms;
    for (;;) {
      this.q.sort((a, b) => a.at - b.at || a.id - b.id);
      const next = this.q[0];
      if (!next || next.at > end) break;
      this.q.shift();
      this.now = next.at;
      next.fn();
    }
    this.now = end;
  }
  runAll(limitMs = 60_000) {
    this.advance(limitMs);
  }
  get pending() {
    return this.q.length;
  }
}
