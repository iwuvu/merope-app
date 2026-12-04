/**
 * The alive UI's view of the Orchestrator: `face.state`, `chat.message` and `approval.request` notifications.
 * Low-rate facts (state, sister, jobs, messages, approvals) go through a reducer and re-render React;
 * high-rate signals (mic, amp, cursor) are written to a mutable object the face reads in its rAF loop,
 * so a 60 Hz mic level never re-renders the tree.
 */
import type { RpcClient } from "@/rpc/client";
import type { EApprovalRequest, EChatMessage, EFaceState, FaceJob, FaceStateName } from "@/rpc/types";
import { FACE_STATES } from "@/rpc/types";

export interface AliveState {
  state: FaceStateName;
  sister: string | null;
  word: string | null;
  jobs: FaceJob[];
  /** Bumps on every state change (drives the pop). */
  stateSeq: number;
  messages: EChatMessage[];
  approvals: EApprovalRequest[];
}

export interface Signals {
  mic: number;
  amp: number;
  /** 0..1 of the screen, from the Orchestrator. */
  cursor: { x: number; y: number } | null;
}

export const initialAlive: AliveState = { state: "idle", sister: null, word: null, jobs: [], stateSeq: 0, messages: [], approvals: [] };

const MAX_MESSAGES = 200;

function isFaceState(s: unknown): s is FaceStateName {
  return typeof s === "string" && (FACE_STATES as readonly string[]).includes(s);
}

export function reduceAlive(s: AliveState, method: string, params: Record<string, unknown>): AliveState {
  switch (method) {
    case "face.state": {
      const p = params as Partial<EFaceState>;
      if (!isFaceState(p.state)) return s;
      const sister = typeof p.sister === "string" && p.sister ? p.sister : null;
      const word = typeof p.word === "string" && p.word ? p.word : null;
      const sameJobs = !Array.isArray(p.jobs) || JSON.stringify(p.jobs) === JSON.stringify(s.jobs);
      const jobs = sameJobs ? s.jobs : (p.jobs as FaceJob[]);
      const changed = p.state !== s.state || sister !== s.sister;
      if (!changed && word === s.word && sameJobs) return s;
      return { ...s, state: p.state, sister, word, jobs, stateSeq: changed ? s.stateSeq + 1 : s.stateSeq };
    }
    case "chat.message": {
      const m = params as Partial<EChatMessage>;
      if (typeof m.id !== "string" || typeof m.text !== "string") return s;
      const role = m.role === "user" || m.role === "sister" ? m.role : "assistant";
      const msg: EChatMessage = { id: m.id, role, text: m.text, done: m.done === true, ...(m.sister ? { sister: m.sister } : {}) };
      const i = s.messages.findIndex((x) => x.id === msg.id);
      const messages = i >= 0 ? s.messages.map((x, j) => (j === i ? msg : x)) : [...s.messages, msg].slice(-MAX_MESSAGES);
      return { ...s, messages };
    }
    case "approval.request": {
      const a = params as Partial<EApprovalRequest>;
      if (typeof a.id !== "string" || s.approvals.some((x) => x.id === a.id)) return s;
      const req: EApprovalRequest = { id: a.id, title: String(a.title ?? "Merope needs your OK"), exact: String(a.exact ?? ""), can_always: a.can_always === true };
      return { ...s, approvals: [...s.approvals, req] };
    }
    case "approval.closed":
      return typeof params.id === "string" && s.approvals.some((a) => a.id === params.id) ? dropApproval(s, params.id) : s;
    default:
      return s;
  }
}

export function dropApproval(s: AliveState, id: string): AliveState {
  return { ...s, approvals: s.approvals.filter((a) => a.id !== id) };
}

const clamp01 = (n: unknown) => (typeof n === "number" && Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0);

/** One store per RPC client (every alive view in a window shares it). */
export class AliveStore {
  private s: AliveState = initialAlive;
  private listeners = new Set<() => void>();
  readonly signals: Signals = { mic: 0, amp: 0, cursor: null };
  private unsub: Array<() => void> = [];

  constructor(readonly client: RpcClient) {
    for (const m of ["face.state", "chat.message", "approval.request", "approval.closed"]) {
      this.unsub.push(client.on(m, (params) => this.apply(m, params)));
    }
    // Ask for the whole current face and any open cards (a window opened after they were sent).
    client.request("face.hello", {}).catch(() => {});
  }

  apply(method: string, params: Record<string, unknown>) {
    if (method === "face.state") {
      this.signals.mic = clamp01(params.mic);
      this.signals.amp = clamp01(params.amp);
      const c = params.cursor as { x?: unknown; y?: unknown } | undefined;
      this.signals.cursor = c && typeof c.x === "number" && typeof c.y === "number" ? { x: clamp01(c.x), y: clamp01(c.y) } : null;
    }
    this.set(reduceAlive(this.s, method, params));
  }

  private set(next: AliveState) {
    if (next === this.s) return;
    this.s = next;
    this.listeners.forEach((l) => l());
  }

  get = () => this.s;
  subscribe = (l: () => void) => {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  };

  async send(text: string) {
    const t = text.trim();
    if (!t) return;
    await this.client.request("ask.send", { text: t });
  }

  /** Open another view (the chat, the Ask bar) in its own window. */
  async show(view: "island" | "ask" | "chat" | "voice") {
    await this.client.request("view.show", { view }).catch(() => undefined);
  }

  async answer(id: string, verdict: "allow_once" | "always" | "deny") {
    this.set(dropApproval(this.s, id));
    await this.client.request("approval.answer", { id, verdict });
  }

  dispose() {
    this.unsub.forEach((u) => u());
    this.listeners.clear();
  }
}

const stores = new WeakMap<RpcClient, AliveStore>();
export function aliveStoreFor(client: RpcClient): AliveStore {
  let s = stores.get(client);
  if (!s) stores.set(client, (s = new AliveStore(client)));
  return s;
}
