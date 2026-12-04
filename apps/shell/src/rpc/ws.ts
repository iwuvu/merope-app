import type { Transport } from "./client";

/** WebSocket transport to the Orchestrator: `ws://127.0.0.1:<port>`; one JSON-RPC message per text frame. */
export class WebSocketTransport implements Transport {
  private ws: WebSocket;
  private listeners = new Set<(d: string) => void>();
  private closeListeners = new Set<() => void>();
  readonly opened: Promise<void>;

  constructor(url: string, openTimeoutMs = 1500) {
    this.ws = new WebSocket(url);
    this.opened = new Promise((resolve, reject) => {
      const t = setTimeout(() => {
        reject(new Error(`WebSocket open timed out: ${url}`));
        this.ws.close();
      }, openTimeoutMs);
      this.ws.addEventListener("open", () => {
        clearTimeout(t);
        resolve();
      });
      this.ws.addEventListener("error", () => {
        clearTimeout(t);
        reject(new Error(`WebSocket error: ${url}`));
      });
    });
    this.ws.addEventListener("message", (ev) => {
      if (typeof ev.data === "string") this.listeners.forEach((l) => l(ev.data as string));
    });
    this.ws.addEventListener("close", () => this.closeListeners.forEach((l) => l()));
  }

  send(data: string) {
    this.ws.send(data);
  }
  onMessage(cb: (d: string) => void) {
    this.listeners.add(cb);
    return () => this.listeners.delete(cb);
  }
  onClose(cb: () => void) {
    this.closeListeners.add(cb);
    return () => this.closeListeners.delete(cb);
  }
  close() {
    this.ws.close();
  }
}
