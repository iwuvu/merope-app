/**
 * JSON-RPC 2.0 client for the Merope protocol. One JSON message (or batch array) per transport frame
 * (one WebSocket text frame). Every outgoing message carries `meta{trace_id, ts}` as the schema requires.
 */
import {
  RpcCodes,
  type Id,
  type JsonRpcErrorResponse,
  type JsonRpcMessage,
  type JsonRpcNotification,
  type JsonRpcRequest,
  type JsonRpcResponse,
  type Meta,
} from "./types";

export interface Transport {
  send(data: string): void;
  /** Subscribe to incoming frames; returns an unsubscribe function. */
  onMessage(cb: (data: string) => void): () => void;
  onClose?(cb: () => void): () => void;
  close(): void;
}

export class RpcError extends Error {
  readonly code: number;
  readonly data: Record<string, unknown> | undefined;
  constructor(code: number, message: string, data?: Record<string, unknown>) {
    super(message);
    this.name = "RpcError";
    this.code = code;
    this.data = data;
  }
}

export function newTraceId(): string {
  const c = globalThis.crypto;
  if (c && "randomUUID" in c) return c.randomUUID().replace(/-/g, "");
  return Math.random().toString(16).slice(2).padEnd(16, "0") + Date.now().toString(16);
}

export function makeMeta(extra?: Partial<Meta>, now: () => number = Date.now): Meta {
  return { trace_id: newTraceId(), ts: now() / 1000, ...extra };
}

export function isRequest(m: JsonRpcMessage): m is JsonRpcRequest {
  return "method" in m && "id" in m && m.id !== undefined && m.id !== null;
}
export function isNotification(m: JsonRpcMessage): m is JsonRpcNotification {
  return "method" in m && !("id" in m && m.id !== undefined);
}
export function isResponse(m: JsonRpcMessage): m is JsonRpcResponse | JsonRpcErrorResponse {
  return !("method" in m) && ("result" in m || "error" in m);
}

/** Parse one frame into messages. Throws RpcError(ParseError) on malformed JSON or non-JSON-RPC payloads. */
export function parseFrame(data: string): JsonRpcMessage[] {
  let raw: unknown;
  try {
    raw = JSON.parse(data);
  } catch {
    throw new RpcError(RpcCodes.ParseError, "Parse error");
  }
  const list = Array.isArray(raw) ? raw : [raw];
  return list.map((m) => {
    if (typeof m !== "object" || m === null || (m as { jsonrpc?: unknown }).jsonrpc !== "2.0") {
      throw new RpcError(RpcCodes.InvalidRequest, "Invalid JSON-RPC message");
    }
    return m as JsonRpcMessage;
  });
}

type Pending = { resolve: (v: unknown) => void; reject: (e: unknown) => void; timer: ReturnType<typeof setTimeout> };
type NotifyHandler = (params: Record<string, unknown>, msg: JsonRpcNotification | JsonRpcRequest) => void;
type RequestHandler = (params: Record<string, unknown>, msg: JsonRpcRequest) => unknown;

export interface RpcClientOptions {
  timeoutMs?: number;
  now?: () => number;
}

export class RpcClient {
  private nextId = 1;
  private pending = new Map<Id, Pending>();
  private handlers = new Map<string, Set<NotifyHandler>>();
  private anyHandlers = new Set<NotifyHandler>();
  private requestHandlers = new Map<string, RequestHandler>();
  private unsub: () => void;
  private closed = false;
  private readonly timeoutMs: number;
  private readonly now: () => number;

  constructor(
    private readonly transport: Transport,
    opts: RpcClientOptions = {},
  ) {
    this.timeoutMs = opts.timeoutMs ?? 15000;
    this.now = opts.now ?? Date.now;
    this.unsub = transport.onMessage((d) => this.handleFrame(d));
    transport.onClose?.(() => this.failAll(new RpcError(RpcCodes.Closed, "Connection closed")));
  }

  request<T = unknown>(method: string, params?: object, timeoutMs = this.timeoutMs): Promise<T> {
    if (this.closed) return Promise.reject(new RpcError(RpcCodes.Closed, "Connection closed"));
    const id = this.nextId++;
    const msg: JsonRpcRequest = { jsonrpc: "2.0", id, method, meta: makeMeta(undefined, this.now) };
    if (params !== undefined) msg.params = params as Record<string, unknown>;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new RpcError(RpcCodes.Timeout, `Timed out waiting for ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      try {
        this.transport.send(JSON.stringify(msg));
      } catch (e) {
        clearTimeout(timer);
        this.pending.delete(id);
        reject(e);
      }
    });
  }

  notify(method: string, params?: object): void {
    if (this.closed) return;
    const msg: JsonRpcNotification = { jsonrpc: "2.0", method, meta: makeMeta(undefined, this.now) };
    if (params !== undefined) msg.params = params as Record<string, unknown>;
    this.transport.send(JSON.stringify(msg));
  }

  /** Listen for a notification (event) by method name. */
  on(method: string, handler: NotifyHandler): () => void {
    let set = this.handlers.get(method);
    if (!set) this.handlers.set(method, (set = new Set()));
    set.add(handler);
    return () => set.delete(handler);
  }

  /** Listen for every incoming notification and server→client request (telemetry reducers use this). */
  onAny(handler: NotifyHandler): () => void {
    this.anyHandlers.add(handler);
    return () => this.anyHandlers.delete(handler);
  }

  /** Answer server→client requests (e.g. `gate.confirm_request`). Return value (or promise) becomes the result. */
  handle(method: string, handler: RequestHandler): () => void {
    this.requestHandlers.set(method, handler);
    return () => {
      if (this.requestHandlers.get(method) === handler) this.requestHandlers.delete(method);
    };
  }

  /** Stop listening without closing the transport (hand it to another client). */
  dispose(): void {
    this.unsub();
    this.failAll(new RpcError(RpcCodes.Closed, "Client disposed"));
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    this.unsub();
    this.failAll(new RpcError(RpcCodes.Closed, "Connection closed"));
    this.transport.close();
  }

  private failAll(err: RpcError) {
    for (const [, p] of this.pending) {
      clearTimeout(p.timer);
      p.reject(err);
    }
    this.pending.clear();
  }

  private handleFrame(data: string) {
    let msgs: JsonRpcMessage[];
    try {
      msgs = parseFrame(data);
    } catch (e) {
      console.warn("[rpc] dropped frame:", e);
      return;
    }
    for (const m of msgs) this.dispatch(m);
  }

  private dispatch(m: JsonRpcMessage) {
    if (isResponse(m)) {
      if (m.id === null) return;
      const p = this.pending.get(m.id);
      if (!p) return;
      clearTimeout(p.timer);
      this.pending.delete(m.id);
      if ("error" in m) p.reject(new RpcError(m.error.code, m.error.message, m.error.data));
      else p.resolve(m.result);
      return;
    }
    const params = (m.params ?? {}) as Record<string, unknown>;
    for (const h of this.anyHandlers) safeCall(() => h(params, m));
    this.handlers.get(m.method)?.forEach((h) => safeCall(() => h(params, m)));
    if (isRequest(m)) void this.answer(m, params);
  }

  private async answer(m: JsonRpcRequest, params: Record<string, unknown>) {
    const h = this.requestHandlers.get(m.method);
    if (!h) return; // another window (via the hub) may answer it
    try {
      const result = await h(params, m);
      this.send({ jsonrpc: "2.0", id: m.id, result: result ?? null });
    } catch (e) {
      const err = e instanceof RpcError ? e : new RpcError(RpcCodes.Internal, String(e));
      this.send({ jsonrpc: "2.0", id: m.id, error: { code: err.code, message: err.message } });
    }
  }

  private send(m: JsonRpcMessage) {
    if (!this.closed) this.transport.send(JSON.stringify(m));
  }
}

function safeCall(fn: () => void) {
  try {
    fn();
  } catch (e) {
    console.error("[rpc] handler failed:", e);
  }
}
