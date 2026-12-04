/**
 * One Orchestrator connection shared by every shell window. The hub window (the pill) owns the real
 * transport; other windows reach it through ports. Request ids are rewritten per port so replies go
 * back to the window that asked; notifications and server→client requests are broadcast to all.
 */
import { parseFrame, isResponse } from "./client";
import type { Id, JsonRpcMessage } from "./types";
import type { Transport } from "./client";

export interface Port {
  send(data: string): void;
}

export class Multiplexer {
  private seq = 0;
  private routes = new Map<string, { port: string; id: Id }>();
  private deliver = new Map<string, (data: string) => void>();
  private unsub: () => void;

  constructor(
    private readonly upstream: Transport,
    private readonly broadcast: (data: string) => void,
  ) {
    this.unsub = upstream.onMessage((d) => this.fromUpstream(d));
  }

  /** Register a port (a window). `deliver` gets responses meant for this port only. */
  port(name: string, deliver: (data: string) => void): Port {
    this.deliver.set(name, deliver);
    return { send: (data) => this.fromPort(name, data) };
  }

  /** Send a frame on behalf of a port that has no local deliver (remote windows use `routeReply`). */
  fromPort(name: string, data: string) {
    let msgs: JsonRpcMessage[];
    try {
      msgs = parseFrame(data);
    } catch {
      return;
    }
    for (const m of msgs) {
      if ("method" in m && "id" in m && m.id !== undefined && m.id !== null) {
        const hubId = `${name}#${++this.seq}`;
        this.routes.set(hubId, { port: name, id: m.id });
        this.upstream.send(JSON.stringify({ ...m, id: hubId }));
      } else {
        // Notifications and responses to server requests pass straight through.
        this.upstream.send(JSON.stringify(m));
      }
    }
  }

  private fromUpstream(data: string) {
    let msgs: JsonRpcMessage[];
    try {
      msgs = parseFrame(data);
    } catch {
      return;
    }
    for (const m of msgs) {
      if (isResponse(m) && typeof m.id === "string" && this.routes.has(m.id)) {
        const r = this.routes.get(m.id)!;
        this.routes.delete(m.id);
        this.deliver.get(r.port)?.(JSON.stringify({ ...m, id: r.id }));
      } else if (!isResponse(m)) {
        this.broadcast(JSON.stringify(m));
      }
    }
  }

  close() {
    this.unsub();
    this.upstream.close();
  }
}

/** A Transport for a window that talks to the hub through two callbacks (Tauri events in the app). */
export class PortTransport implements Transport {
  private listeners = new Set<(d: string) => void>();
  constructor(
    private readonly sendUp: (data: string) => void,
    private readonly onClosed: () => void = () => {},
  ) {}
  send(data: string) {
    this.sendUp(data);
  }
  /** Called by the owner when a frame arrives for this window. */
  push(data: string) {
    this.listeners.forEach((l) => l(data));
  }
  onMessage(cb: (d: string) => void) {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }
  close() {
    this.listeners.clear();
    this.onClosed();
  }
}
