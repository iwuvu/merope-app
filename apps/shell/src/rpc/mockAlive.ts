/**
 * The alive UI half of the mock Orchestrator: a demo script that cycles every face state with live-looking
 * signals (mic / amp at ~30 Hz, a wandering cursor, words), streams chat messages, opens an approval card,
 * and answers `ask.send` / `approval.answer` like the real backend will.
 */
import type { EApprovalRequest, EChatMessage, EFaceState, FaceJob, FaceStateName } from "./types";

export interface AliveHost {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(h: unknown): void;
  event(method: string, params: object): void;
  /** Delay multiplier (tests use 0 for "as fast as possible" only where noted). */
  speed: number;
}

export interface AliveDemoOptions {
  /** Hold one state (screenshots); signals keep moving. */
  pin?: FaceStateName;
  loop?: boolean;
}

const TICK_MS = 33;

const JOBS_RUNNING: FaceJob[] = [
  { id: "j1", sister: "research", title: "Comparing train times to Brightwater", status: "working" },
  { id: "j2", sister: "data", title: "Tidying the Downloads folder", status: "working" },
  { id: "j3", sister: "writing", title: "Drafting the thank-you note", status: "done" },
];
const JOBS_WAITING: FaceJob[] = [
  { id: "j1", sister: "research", title: "Comparing train times to Brightwater", status: "done" },
  { id: "j2", sister: "data", title: "Tidying the Downloads folder", status: "needs_you" },
  { id: "j3", sister: "writing", title: "Drafting the thank-you note", status: "done" },
];
const JOBS_ERROR: FaceJob[] = [
  { id: "j2", sister: "data", title: "Tidying the Downloads folder", status: "failed" },
  { id: "j4", sister: "web", title: "Checking the bank holiday dates", status: "working" },
];

const HISTORY: EChatMessage[] = [
  { id: "h1", role: "user", text: "Can you find me a train to Brightwater next weekend?", done: true },
  { id: "h2", role: "assistant", text: "Sure. I asked Electra to compare the morning trains; she will tell us what she finds.", done: true },
  { id: "h3", role: "sister", sister: "research", text: "Two good options: the 07:40 express for 48 credits, or the 09:15 slow train for 39 credits.", done: true },
];

const REPLY = "Tomorrow you have two things: the team call at 10:00 and dentist at 16:30. I can move the call if you like.";
const APPROVAL: EApprovalRequest = {
  id: "ap-1",
  title: "Move 37 files into Downloads/Old",
  exact: "Move 37 files older than 90 days from the Downloads folder into Downloads/Old",
  can_always: true,
};

export class AliveDemo {
  private timers = new Set<unknown>();
  private ticker: unknown = null;
  private clock = 0;
  private face: EFaceState = { state: "idle" };
  private seq = 0;
  private opts: AliveDemoOptions = {};
  private open = new Map<string, EApprovalRequest>();
  running = false;

  constructor(private host: AliveHost) {}

  private later(fn: () => void, ms: number) {
    const h = this.host.setTimeout(() => {
      this.timers.delete(h);
      fn();
    }, ms * this.host.speed);
    this.timers.add(h);
  }

  private clearScript() {
    for (const h of this.timers) this.host.clearTimeout(h);
    this.timers.clear();
  }

  stop() {
    this.clearScript();
    if (this.ticker !== null) this.host.clearTimeout(this.ticker);
    this.ticker = null;
    this.running = false;
  }

  private setFace(f: EFaceState) {
    this.face = f;
    this.emitFace();
  }

  /** Live signals: mic while listening, amp while speaking, a slowly wandering cursor. */
  private emitFace() {
    const t = this.clock / 1000;
    const f: EFaceState = { ...this.face, cursor: { x: 0.5 + 0.35 * Math.cos(t * 0.6), y: 0.5 + 0.3 * Math.sin(t * 0.45) } };
    if (f.state === "listening") f.mic = clamp01(0.35 + 0.28 * Math.sin(t * 8.3) + 0.17 * Math.sin(t * 21.7));
    if (f.state === "speaking") f.amp = clamp01(0.4 + 0.3 * Math.sin(t * 11.1) + 0.2 * Math.sin(t * 27.3));
    this.host.event("face.state", f);
  }

  private tick = () => {
    this.clock += TICK_MS;
    this.emitFace();
    this.ticker = this.host.setTimeout(this.tick, TICK_MS);
  };

  private startTicker() {
    if (this.ticker === null) this.ticker = this.host.setTimeout(this.tick, TICK_MS);
  }

  private msg(m: EChatMessage) {
    this.host.event("chat.message", m);
  }

  /** Stream `text` word by word as message `id`, starting `at` ms; returns when it ends. */
  private stream(id: string, role: EChatMessage["role"], text: string, at: number, sister?: string, speak = false): number {
    const words = text.split(" ");
    const step = 90;
    words.forEach((w, i) => {
      this.later(() => {
        const part = words.slice(0, i + 1).join(" ");
        this.msg({ id, role, text: part, done: i === words.length - 1, ...(sister ? { sister } : {}) });
        if (speak) this.setFace({ ...this.face, word: w });
      }, at + i * step);
    });
    return at + words.length * step;
  }

  start(opts: AliveDemoOptions = {}) {
    this.stop();
    this.opts = { loop: true, ...opts };
    this.running = true;
    HISTORY.forEach((m) => this.msg(m));
    this.startTicker();
    if (opts.pin) return this.pin(opts.pin);
    this.cycle();
  }

  private pin(state: FaceStateName) {
    const jobs = state === "waiting_for_you" ? JOBS_WAITING : state === "error" ? JOBS_ERROR : JOBS_RUNNING;
    const sister = state === "working" ? "research" : undefined;
    this.setFace({ state, jobs, ...(sister ? { sister } : {}), ...(state === "speaking" ? { word: "Tomorrow" } : {}) });
    if (state === "waiting_for_you") this.ask(APPROVAL);
    if (state === "thinking") this.msg({ id: "u-pin", role: "user", text: "What's on my calendar tomorrow?", done: true });
    if (state === "speaking") {
      this.msg({ id: "u-pin", role: "user", text: "What's on my calendar tomorrow?", done: true });
      this.msg({ id: "a-pin", role: "assistant", text: REPLY.split(" ").slice(0, 9).join(" "), done: false });
    }
  }

  /** One full cycle through every state, then loop. */
  private cycle() {
    const n = ++this.seq;
    // A card left open from the last cycle timed out.
    this.open.forEach((_, id) => this.host.event("approval.closed", { id, verdict: "timeout" }));
    this.open.clear();
    const uid = `u-${n}`, aid = `a-${n}`, sid = `s-${n}`;
    this.setFace({ state: "idle", jobs: [] });
    this.later(() => this.setFace({ state: "listening", jobs: [] }), 1500);
    this.later(() => {
      this.msg({ id: uid, role: "user", text: "What's on my calendar tomorrow?", done: true });
      this.setFace({ state: "thinking", jobs: [] });
    }, 4000);
    this.later(() => this.setFace({ state: "speaking", jobs: [] }), 5600);
    const spoke = this.stream(aid, "assistant", REPLY, 5600, undefined, true);
    this.later(() => this.setFace({ state: "done", jobs: [] }), spoke + 200);
    const w = spoke + 1700;
    this.later(() => this.setFace({ state: "working", sister: "research", jobs: JOBS_RUNNING }), w);
    const found = this.stream(sid, "sister", "Found two morning trains to Brightwater under 50 credits.", w + 900, "research");
    this.later(() => {
      this.setFace({ state: "waiting_for_you", jobs: JOBS_WAITING });
      this.ask({ ...APPROVAL, id: `ap-${n}` });
    }, found + 600);
    const err = found + 6600;
    this.later(() => this.setFace({ state: "error", jobs: JOBS_ERROR }), err);
    this.later(() => this.setFace({ state: "sleeping", jobs: [] }), err + 1800);
    if (this.opts.loop) this.later(() => this.cycle(), err + 5000);
  }

  /** `ask.send`: the user's message, then think → speak → done → idle. Pauses the demo loop. */
  onAsk(text: string) {
    this.clearScript();
    this.running = true;
    this.startTicker();
    const n = ++this.seq;
    this.msg({ id: `u-${n}`, role: "user", text, done: true });
    this.setFace({ state: "thinking", jobs: this.face.jobs ?? [] });
    this.later(() => this.setFace({ state: "speaking", jobs: this.face.jobs ?? [] }), 900);
    const end = this.stream(`a-${n}`, "assistant", `You said: “${text}”. In the real app I would get on it now.`, 900, undefined, true);
    this.later(() => this.setFace({ state: "done", jobs: this.face.jobs ?? [] }), end + 150);
    this.later(() => (this.opts.loop && !this.opts.pin ? this.cycle() : this.setFace({ state: "idle", jobs: [] })), end + 1600);
  }

  private ask(a: EApprovalRequest) {
    this.open.set(a.id, a);
    this.host.event("approval.request", a);
  }

  /** `face.hello`: the whole current face and every open card, now (a window that just connected). */
  hello() {
    this.emitFace();
    this.open.forEach((a) => this.host.event("approval.request", a));
  }

  /** `approval.answer`: first answer wins (false when already answered); allow → done, deny → idle with a note. */
  onAnswer(id: string, verdict: string): boolean {
    if (!this.open.delete(id)) return false;
    this.host.event("approval.closed", { id, verdict });
    if (this.opts.pin) return true;
    this.clearScript();
    const n = ++this.seq;
    const ok = verdict === "allow_once" || verdict === "always";
    this.msg({ id: `a-${n}`, role: "assistant", text: ok ? "Done. 37 files moved to Downloads\\Old." : "Okay, I left the files where they are.", done: true });
    this.setFace({ state: ok ? "done" : "idle", jobs: [] });
    if (this.opts.loop) this.later(() => this.cycle(), 2500);
    return true;
  }
}

function clamp01(n: number) {
  return Math.min(1, Math.max(0, n));
}
