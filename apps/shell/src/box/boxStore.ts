/**
 * The box view's model: the paired Linux boxes (`box.state` / `box.list`), which one is shown, its screen
 * (`box.screen` -> a 127.0.0.1 relay to the box's noVNC) and the user's turn (`box.takeover`, `box.handoff_done`).
 * Pure parts (reducer, face state, viewer URL, dock badge) are exported for tests; the store is per RPC client.
 */
import type { RpcClient } from "@/rpc/client";
import type { BoxInfo, EBoxState, FaceJob, FaceStateName } from "@/rpc/types";

export interface BoxScreen {
  box: string;
  port: number;
  password: string;
  path: string;
}

export interface BoxViewState {
  where: "auto" | "pc";
  boxes: BoxInfo[];
  selected: string | null;
  screen: BoxScreen | null;
  /** The user has the box's mouse and keyboard (the sister is paused). */
  takenOver: boolean;
  error: string | null;
}

export const initialBoxView: BoxViewState = { where: "auto", boxes: [], selected: null, screen: null, takenOver: false, error: null };

/** The box worth showing: one waiting for the user, else one working, else the first. */
export function pickBox(boxes: BoxInfo[], current: string | null): string | null {
  if (current && boxes.some((b) => b.name === current)) {
    const cur = boxes.find((b) => b.name === current)!;
    const waiting = boxes.find((b) => b.handoff);
    return waiting && !cur.handoff ? waiting.name : current;
  }
  return (boxes.find((b) => b.handoff) ?? boxes.find((b) => b.job) ?? boxes[0])?.name ?? null;
}

export function reduceBoxState(s: BoxViewState, p: Partial<EBoxState>): BoxViewState {
  if (!Array.isArray(p.boxes)) return s;
  const boxes = p.boxes.filter((b): b is BoxInfo => !!b && typeof b.name === "string");
  const selected = pickBox(boxes, s.selected);
  const cur = boxes.find((b) => b.name === selected);
  return {
    ...s,
    where: p.where === "pc" ? "pc" : "auto",
    boxes,
    selected,
    screen: s.screen && s.screen.box === selected ? s.screen : null,
    takenOver: !!cur?.paused || (s.takenOver && selected === s.selected && !!cur),
  };
}

/** The sister's face in the box view follows the box (CLAUDE.md section 7: one state machine everywhere). */
export function boxFaceState(b: BoxInfo | undefined | null): FaceStateName {
  if (!b) return "sleeping";
  if (!b.ready) return "error";
  if (b.handoff || b.paused) return "waiting_for_you";
  if (b.job) return "working";
  return "idle";
}

/** What the card says under the face. */
export function boxWords(b: BoxInfo | undefined | null, sisterName: string): string {
  if (!b) return "No Linux box paired yet";
  if (!b.ready) return b.detail || "Not answering";
  if (b.handoff) return `${sisterName} needs you: ${b.handoff.reason ?? "please take over"}`;
  if (b.paused) return `You have the screen. ${sisterName} waits`;
  if (b.job) return `${sisterName} is working: ${b.job.title ?? ""}`.trim();
  return "Free";
}

/** noVNC's own page through the local relay, with its documented options; view-only until the user takes over. */
export function boxScreenUrl(sc: BoxScreen | null, viewOnly: boolean): string | null {
  if (!sc || !sc.port) return null;
  const q = new URLSearchParams({
    autoconnect: "1",
    resize: "scale",
    reconnect: "1",
    show_dot: "1",
    path: sc.path || "websockify",
    view_only: viewOnly ? "1" : "0",
    password: sc.password,
  });
  return `http://127.0.0.1:${sc.port}/vnc.html?${q.toString()}`;
}

/** The dock badge: where a sister works. */
export function whereBadge(j: Pick<FaceJob, "where" | "box"> | null | undefined): { short: string; long: string } | null {
  if (!j?.where) return null;
  if (j.where === "linux") return { short: "Linux", long: j.box ? `on the Linux box ${j.box}` : "on a Linux box" };
  return { short: "PC", long: "on this PC" };
}

export class BoxStore {
  private s: BoxViewState = initialBoxView;
  private listeners = new Set<() => void>();
  private unsub: () => void;

  constructor(readonly client: RpcClient) {
    this.unsub = client.on("box.state", (p) => this.apply(p as Partial<EBoxState>));
    client
      .request<EBoxState>("box.list", {})
      .then((p) => this.apply(p))
      .catch(() => {});
  }

  get = () => this.s;
  subscribe = (l: () => void) => {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  };

  private set(next: BoxViewState) {
    if (next === this.s) return;
    this.s = next;
    this.listeners.forEach((l) => l());
  }

  apply(p: Partial<EBoxState>) {
    const before = this.s.selected;
    this.set(reduceBoxState(this.s, p));
    if (this.s.selected && (this.s.selected !== before || !this.s.screen)) void this.openScreen(this.s.selected);
  }

  select(name: string) {
    if (name === this.s.selected) return;
    this.set({ ...this.s, selected: name, screen: null, takenOver: false });
    void this.openScreen(name);
  }

  async openScreen(name: string) {
    const cur = this.s.boxes.find((b) => b.name === name);
    if (cur && !cur.ready) return;
    try {
      const sc = await this.client.request<BoxScreen>("box.screen", { box: name });
      if (this.s.selected !== name) return;
      this.set({ ...this.s, screen: sc.port ? sc : null, error: sc.port ? null : "The screen isn't available right now." });
    } catch {
      this.set({ ...this.s, error: "The screen isn't available right now." });
    }
  }

  /** Take over: the sister pauses and the viewer takes input; Done gives control back. */
  async takeOver(on: boolean) {
    const name = this.s.selected;
    if (!name) return;
    this.set({ ...this.s, takenOver: on });
    try {
      await this.client.request("box.takeover", { box: name, on });
    } catch {
      this.set({ ...this.s, takenOver: !on, error: on ? "Couldn't take over the box." : "Couldn't give the box back." });
    }
  }

  /** The hand-off card's Done: what the sister asked for is finished. Also ends a take-over. */
  async done() {
    const name = this.s.selected;
    if (!name) return;
    const cur = this.s.boxes.find((b) => b.name === name);
    if (this.s.takenOver) await this.takeOver(false);
    if (cur?.handoff) await this.client.request("box.handoff_done", { box: name }).catch(() => {});
  }

  dispose() {
    this.unsub();
    this.listeners.clear();
  }
}

const stores = new WeakMap<RpcClient, BoxStore>();
export function boxStoreFor(client: RpcClient): BoxStore {
  let s = stores.get(client);
  if (!s) stores.set(client, (s = new BoxStore(client)));
  return s;
}
