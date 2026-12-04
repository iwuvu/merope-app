/**
 * A fake Orchestrator that speaks the same JSON-RPC frames as the real one, so the shell UI can be
 * built and tested without the Python backend. Used with `?mock=1` or when no Orchestrator is reachable.
 *
 * Scripted demo (started by any `palette.run`): tier steps with escalations T1→T2→T3→T4, O-H-V-A-C
 * verifies, a 1-click confirm gate, a physical-input yield (pause + auto resume) and `task.finished`.
 */
import { makeMeta, parseFrame, isRequest, isResponse, type Transport } from "./client";
import { AliveDemo, type AliveDemoOptions } from "./mockAlive";
import {
  PROMPT_SEND,
  PROTOCOL_VERSION,
  RpcCodes,
  type EHaloGeometry,
  type JsonRpcMessage,
  type JsonRpcRequest,
  type PaletteAction,
  type PreflightCheck,
} from "./types";

export interface Scheduler {
  setTimeout(fn: () => void, ms: number): unknown;
  clearTimeout(handle: unknown): void;
}
const realScheduler: Scheduler = {
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
};

export type MockPlatform = "windows" | "macos";

export interface MockOptions {
  scheduler?: Scheduler;
  platform?: MockPlatform;
  /** Physical-pixel rect of the fake target window used for `halo.geometry`. */
  targetRect?: EHaloGeometry["rect"];
  dpi?: number;
  /** Multiply every scripted delay (tests use 0). */
  speed?: number;
}

export const MOCK_ACTIONS: PaletteAction[] = [
  { action_id: "skill.whatsapp.send_message", verb: "Send", label: "WhatsApp message", shortcut: null, tier_badge: 2, group: "Skills", keywords: ["chat", "text"] },
  { action_id: "skill.notepad.shopping_list", verb: "Write", label: "Shopping list in Notepad", shortcut: null, tier_badge: 3, group: "Skills", keywords: ["note"] },
  { action_id: "skill.outlook.ooo", verb: "Set", label: "Out-of-office reply in Outlook", shortcut: null, tier_badge: 1, group: "Skills", keywords: ["mail", "email", "away"] },
  { action_id: "skill.browser.summarize", verb: "Summarize", label: "The page I'm reading", shortcut: null, tier_badge: 2, group: "Skills", keywords: ["web", "article"] },
  { action_id: "skill.files.rename_photos", verb: "Rename", label: "Photos by date taken", shortcut: null, tier_badge: 1, group: "Skills", keywords: ["files", "images"] },
  { action_id: "merope.record_skill", verb: "Record", label: "A new skill (show me once)", shortcut: "Ctrl+Shift+R", tier_badge: null, group: "Merope", keywords: ["teach", "demonstrate"] },
  { action_id: "merope.preflight", verb: "Check", label: "Permissions and setup", shortcut: null, tier_badge: null, group: "Merope", keywords: ["preflight", "doctor"] },
  { action_id: "merope.whats_new", verb: "Show", label: "What's new", shortcut: null, tier_badge: null, group: "Merope", keywords: ["changelog", "onboarding"] },
  { action_id: "merope.pause", verb: "Pause", label: "Merope", shortcut: "Esc", tier_badge: null, group: "Merope", keywords: ["stop"] },
  // v1.6.x feature actions, the same shape as merope/palette_features.py (made-up demo data)
  { action_id: "merope.meeting_start", verb: "Take meeting notes", label: "Asks you first, then keeps rolling notes of your mic and the call", shortcut: null, tier_badge: 1, group: "Merope", feature: "meeting_start", since: "1.6.3", step: "Taking meeting notes", prompt: "Take notes of this meeting." },
  { action_id: "merope.team", verb: "Make a team for…", label: "The sisters split the job; you see the plan and can change, start or undo it", shortcut: null, tier_badge: 1, group: "Merope", feature: "team_plan", since: "1.6.2", step: "Planning the team", prefill: "Make me a team to ", params: { text: { type: "string", required: true } } },
  { action_id: "merope.own_browser", verb: "Open Merope's browser", label: "Her own Chrome or Edge window and profile, with her pointer drawn in the page", shortcut: null, tier_badge: 3, group: "Merope", feature: "own_browser", since: "1.6.4", step: "Opening her browser", prompt: "Open your own browser window." },
];

const WIN_CHECKS: PreflightCheck[] = [
  { check: "windows.dpi_per_monitor_v2", label: "Sharp on every monitor (per-monitor DPI)", ok: true, group: "os" },
  { check: "windows.uia", label: "Read app controls (UI Automation)", ok: true, group: "os" },
  {
    check: "windows.integrity",
    label: "Work with apps run as administrator",
    ok: false,
    group: "os", optional: true,
    fix_hint: "An app is running as administrator, so Merope can't click in it. Restart that app normally, or run Merope as administrator too.",
    deeplink: "ms-settings:developers",
  },
  { check: "motor.daemon", label: "Merope's input helper is running", ok: true, group: "merope" },
  { check: "tool.node", label: "Node.js 22.13 or newer (for app connectors)", ok: true, group: "toolchain", optional: true },
];
const MAC_CHECKS: PreflightCheck[] = [
  {
    check: "macos.accessibility",
    label: "Accessibility (read and press controls)",
    ok: false,
    group: "os",
    fix_hint: "Turn on Merope in Privacy & Security › Accessibility, then come back and re-check.",
    deeplink: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
  },
  {
    check: "macos.screen_recording",
    label: "Screen Recording (see what's on screen)",
    ok: true,
    group: "os",
    deeplink: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
  },
  {
    check: "macos.input_monitoring",
    label: "Input Monitoring (notice your mouse and keys)",
    ok: true,
    group: "os",
    deeplink: "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
  },
  {
    check: "macos.apple_events",
    label: "Automation (talk to other apps)",
    ok: true,
    group: "os", optional: true,
    deeplink: "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
  },
  { check: "macos.microphone", label: "Microphone", ok: true, group: "os", optional: true },
];

type Step = { at: number; run: () => void };

export class MockOrchestrator implements Transport {
  private listeners = new Set<(d: string) => void>();
  private timers = new Set<unknown>();
  private sched: Scheduler;
  private opts: Required<Omit<MockOptions, "scheduler">>;
  private preflightRuns = 0;
  private running = false;
  private gateSeq = 0;
  private pendingGate: { gateId: string; onReply: (ok: boolean) => void } | null = null;
  private readonly escalations = [
    { from: 1, to: 2, reason: "No API or CLI for WhatsApp Desktop" },
    { from: 2, to: 3, reason: "No MCP server found for WhatsApp" },
    { from: 3, to: 4, reason: "Control not found: Send button" },
  ];
  private closed = false;
  /** Every frame the mock received (tests inspect it). */
  readonly received: JsonRpcMessage[] = [];
  /** The alive UI demo (face.state / chat.message / approval.request). */
  readonly alive: AliveDemo;

  constructor(opts: MockOptions = {}) {
    this.sched = opts.scheduler ?? realScheduler;
    this.opts = {
      platform: opts.platform ?? "windows",
      targetRect: opts.targetRect ?? { x: 240, y: 160, w: 1280, h: 800 },
      dpi: opts.dpi ?? 1,
      speed: opts.speed ?? 1,
    };
    this.alive = new AliveDemo({
      setTimeout: (fn, ms) => this.sched.setTimeout(fn, ms),
      clearTimeout: (h) => this.sched.clearTimeout(h),
      event: (method, params) => this.event(method, params),
      speed: this.opts.speed,
    });
  }

  /** Start the alive demo: cycles every face state, or holds `pin`. */
  startAliveDemo(opts: AliveDemoOptions = {}) {
    this.alive.start(opts);
  }
  stopAliveDemo() {
    this.alive.stop();
  }

  get isRunning() {
    return this.running;
  }

  // ── Transport (the client's view) ──
  send(data: string) {
    if (this.closed) return;
    for (const m of parseFrame(data)) {
      this.received.push(m);
      this.receive(m);
    }
  }
  onMessage(cb: (d: string) => void) {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }
  close() {
    this.closed = true;
    this.stop();
    this.alive.stop();
    this.listeners.clear();
  }

  // ── server side ──
  private emit(m: object) {
    const s = JSON.stringify(m);
    // Deliver asynchronously like a socket would. Not tracked in `timers`, so stopping the script
    // never swallows a reply that is already on the wire.
    this.sched.setTimeout(() => {
      if (!this.closed) this.listeners.forEach((l) => l(s));
    }, 0);
  }
  private event(method: string, params: object) {
    this.emit({ jsonrpc: "2.0", method, params, meta: makeMeta() });
  }
  private reply(id: JsonRpcRequest["id"], result: unknown) {
    this.emit({ jsonrpc: "2.0", id, result });
  }
  private error(id: JsonRpcRequest["id"], code: number, message: string) {
    this.emit({ jsonrpc: "2.0", id, error: { code, message } });
  }
  private later(fn: () => void, ms: number) {
    const h = this.sched.setTimeout(() => {
      this.timers.delete(h);
      fn();
    }, ms * this.opts.speed);
    this.timers.add(h);
  }

  private receive(m: JsonRpcMessage) {
    if (isResponse(m)) return;
    const params = (m.params ?? {}) as Record<string, unknown>;
    if (!isRequest(m)) {
      if (m.method === "gate.confirm_reply" && this.pendingGate && params.gate_id === this.pendingGate.gateId) {
        this.resolveGate(params.ok === true);
      }
      return;
    }
    switch (m.method) {
      case "sys.hello":
        return this.reply(m.id, { protocol_version: PROTOCOL_VERSION, role: "orchestrator", caps: ["mock"] });
      case "sys.ping":
        return this.reply(m.id, { pong: true });
      case "palette.list_actions":
        return this.reply(m.id, MOCK_ACTIONS);
      case "palette.run": {
        const id = String(params.action_id ?? "");
        if (!id) return this.error(m.id, RpcCodes.InvalidParams, "action_id is required");
        if (id === "merope.preflight") return this.reply(m.id, { checks: this.checks() });
        if (id === "merope.whats_new") return this.reply(m.id, { ok: true });
        if (id === PROMPT_SEND) {
          const text = String((params.params as { text?: unknown } | undefined)?.text ?? "");
          this.reply(m.id, { queued: true });
          this.startDemo(text || undefined);
          return;
        }
        this.reply(m.id, { task_id: "mock-task" });
        this.startDemo(labelFor(id));
        return;
      }
      case "preflight.run":
        return this.reply(m.id, this.checks());
      case "task.abort":
        this.reply(m.id, { ok: true });
        this.abort();
        return;
      case "ask.send": {
        const text = String(params.text ?? "").trim();
        if (!text) return this.error(m.id, RpcCodes.InvalidParams, "text is required");
        this.reply(m.id, { ok: true });
        this.alive.onAsk(text);
        return;
      }
      case "view.show":
        this.reply(m.id, { ok: true });
        return;
      case "approval.answer": {
        const verdict = String(params.verdict ?? "");
        if (!params.id || !["allow_once", "always", "deny"].includes(verdict)) return this.error(m.id, RpcCodes.InvalidParams, "id and verdict are required");
        this.reply(m.id, { ok: this.alive.onAnswer(String(params.id), verdict) });
        return;
      }
      case "face.hello":
        this.reply(m.id, { ok: true });
        this.alive.hello();
        return;
      case "box.list":
        return this.reply(m.id, this.boxState());
      case "box.screen": {
        // No real box in the mock: port 0 means "screen not available" (the view says so plainly).
        if (!params.box) return this.error(m.id, RpcCodes.InvalidParams, "box is required");
        return this.reply(m.id, { box: String(params.box), port: 0, password: "", path: "websockify" });
      }
      case "box.takeover": {
        if (!params.box || typeof params.on !== "boolean") return this.error(m.id, RpcCodes.InvalidParams, "box and on are required");
        this.boxPaused = params.on;
        this.reply(m.id, { ok: true, paused: this.boxPaused });
        this.event("box.state", this.boxState());
        return;
      }
      case "box.handoff_done":
        this.boxHandoff = false;
        this.reply(m.id, { ok: true });
        this.event("box.state", this.boxState());
        return;
      default:
        return this.error(m.id, RpcCodes.MethodNotFound, `Method not found: ${m.method}`);
    }
  }

  private boxPaused = false;
  private boxHandoff = true;
  /** One made-up Linux box with Electra signing in there. */
  private boxState() {
    return {
      where: "auto",
      boxes: [
        {
          name: "made-up-box",
          kind: "linux",
          ready: true,
          detail: "Ready, busy with 1 job(s)",
          busy: 1,
          use: true,
          address: "192.0.2.10",
          job: { id: "mock-box-job", title: "Compare made-up fares", sister: "research" },
          handoff: this.boxHandoff ? { reason: "Sign in to the made-up airline" } : null,
          paused: this.boxPaused,
        },
      ],
    };
  }

  private checks(): PreflightCheck[] {
    this.preflightRuns++;
    const base = this.opts.platform === "macos" ? MAC_CHECKS : WIN_CHECKS;
    // The second run pretends the user fixed the first failing check, so "Re-check" visibly works.
    let fixed = this.preflightRuns <= 1;
    return base.map((c) => {
      if (!fixed && !c.ok) {
        fixed = true;
        return { ...c, ok: true };
      }
      return { ...c };
    });
  }

  private resolveGate(ok: boolean) {
    const g = this.pendingGate;
    if (!g) return;
    this.pendingGate = null;
    g.onReply(ok);
  }

  private stop() {
    for (const h of this.timers) this.sched.clearTimeout(h);
    this.timers.clear();
    this.running = false;
    this.pendingGate = null;
  }

  private abort() {
    if (!this.running) return;
    this.stop();
    this.event("mutex.killed", {});
    this.event("halo.state", { state: "idle", reason: "Stopped with Esc" });
    this.event("task.finished", { task_id: "mock-task", ok: false, tier: null, paused: false, error: "you pressed Esc", escalations: [] });
  }

  /** Run the scripted demo. Times are ms from start (scaled by `speed`). */
  startDemo(goal = "Send “On my way” to Sam on WhatsApp") {
    if (this.running) this.stop();
    this.running = true;
    const geo = { window: { hwnd: 0x1a2b, title: "WhatsApp" }, rect: this.opts.targetRect, dpi: this.opts.dpi };
    const part1: Step[] = [
      { at: 0, run: () => this.event("halo.geometry", geo) },
      { at: 0, run: () => this.event("halo.state", { state: "observing", reason: goal }) },
      { at: 300, run: () => this.event("tier.step", { tier: 1, step: 1, of: 5, label: "Looking for an app API" }) },
      { at: 1300, run: () => this.event("tier.escalated", { from: 1, to: 2, reason: "No API or CLI for WhatsApp Desktop" }) },
      { at: 1900, run: () => this.event("tier.escalated", { from: 2, to: 3, reason: "No MCP server found for WhatsApp" }) },
      { at: 2400, run: () => this.event("halo.state", { state: "executing" }) },
      { at: 2400, run: () => this.event("tier.step", { tier: 3, step: 2, of: 5, label: "Opening the chat with Sam" }) },
      { at: 3600, run: () => this.event("halo.state", { state: "verifying" }) },
      { at: 3700, run: () => this.event("tier.verified", { step: 2, ok: true, how: "Chat header reads “Sam”", ratio: 0.31 }) },
      { at: 4000, run: () => this.event("halo.state", { state: "executing" }) },
      { at: 4000, run: () => this.event("tier.step", { tier: 3, step: 3, of: 5, label: "Writing the message" }) },
      { at: 5400, run: () => this.event("tier.escalated", { from: 3, to: 4, reason: "Control not found: Send button" }) },
      { at: 5500, run: () => this.event("tier.step", { tier: 4, step: 4, of: 5, label: "Finding the Send button on screen" }) },
      { at: 6600, run: () => this.event("halo.state", { state: "verifying" }) },
      { at: 6700, run: () => this.event("tier.verified", { step: 4, ok: true, how: "Text box has text and the button is Send, not the microphone" }) },
      { at: 7000, run: () => this.askGate(goal) },
    ];
    for (const s of part1) this.later(s.run, s.at);
  }

  private askGate(goal: string) {
    const gateId = `gate-${++this.gateSeq}`;
    this.event("halo.state", { state: "paused", reason: "Waiting for your OK" });
    this.pendingGate = {
      gateId,
      onReply: (ok) => (ok ? this.afterAllow() : this.afterDeny()),
    };
    this.emit({
      jsonrpc: "2.0",
      method: "gate.confirm_request",
      params: {
        gate_id: gateId,
        action: goal.startsWith("Send") ? goal : `Send: ${goal}`,
        risk: "external",
        detail: { skill: "whatsapp.send_message", route: { tier: 4, kind: "vision" }, params: { contact: "Sam", text: "On my way" } },
      },
      meta: makeMeta({ tier: 4 }),
    });
  }

  private afterAllow() {
    const steps: Step[] = [
      { at: 0, run: () => this.event("halo.state", { state: "executing" }) },
      { at: 0, run: () => this.event("tier.step", { tier: 4, step: 5, of: 5, label: "Sending" }) },
      { at: 900, run: () => this.event("mutex.preempted", { task_id: "mock-task", cause: "physical_mouse" }) },
      { at: 900, run: () => this.event("halo.state", { state: "paused", reason: "You moved the mouse, so Merope stepped aside" }) },
      { at: 3200, run: () => this.event("halo.state", { state: "executing", reason: "Resumed" }) },
      { at: 3900, run: () => this.event("halo.state", { state: "verifying" }) },
      { at: 4100, run: () => this.event("tier.verified", { step: 5, ok: true, how: "New message appeared in the chat", ratio: 0.04 }) },
      { at: 4600, run: () => this.event("task.finished", { task_id: "mock-task", ok: true, tier: 4, paused: false, error: null, escalations: this.escalations }) },
      { at: 4600, run: () => this.event("halo.state", { state: "idle" }) },
      { at: 4600, run: () => (this.running = false) },
    ];
    for (const s of steps) this.later(s.run, s.at);
  }

  private afterDeny() {
    this.event("halo.state", { state: "idle", reason: "You said no" });
    this.event("task.finished", { task_id: "mock-task", ok: false, tier: 4, paused: false, error: "you said no, so nothing was sent", escalations: this.escalations });
    this.running = false;
  }
}

function labelFor(actionId: string): string {
  const a = MOCK_ACTIONS.find((x) => x.action_id === actionId);
  return a ? `${a.verb} ${a.label.charAt(0).toLowerCase()}${a.label.slice(1)}` : actionId;
}
