import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { RpcClient, RpcError, parseFrame, type Transport } from "./client";
import { RpcCodes } from "./types";

class Loopback implements Transport {
  sent: string[] = [];
  private ls = new Set<(d: string) => void>();
  private cls = new Set<() => void>();
  send(d: string) {
    this.sent.push(d);
  }
  onMessage(cb: (d: string) => void) {
    this.ls.add(cb);
    return () => this.ls.delete(cb);
  }
  onClose(cb: () => void) {
    this.cls.add(cb);
    return () => this.cls.delete(cb);
  }
  close() {}
  push(o: unknown) {
    const d = typeof o === "string" ? o : JSON.stringify(o);
    this.ls.forEach((l) => l(d));
  }
  drop() {
    this.cls.forEach((l) => l());
  }
  last() {
    return JSON.parse(this.sent[this.sent.length - 1]!);
  }
}

describe("RpcClient framing", () => {
  let t: Loopback;
  let c: RpcClient;
  beforeEach(() => {
    t = new Loopback();
    c = new RpcClient(t, { timeoutMs: 1000 });
  });
  afterEach(() => vi.useRealTimers());

  it("sends JSON-RPC 2.0 requests with id and meta{trace_id, ts}", () => {
    void c.request("palette.list_actions");
    const m = t.last();
    expect(m).toMatchObject({ jsonrpc: "2.0", id: 1, method: "palette.list_actions" });
    expect(m.params).toBeUndefined();
    expect(typeof m.meta.trace_id).toBe("string");
    expect(m.meta.trace_id.length).toBeGreaterThanOrEqual(8);
    expect(typeof m.meta.ts).toBe("number");
    expect(m.meta.ts).toBeLessThan(1e11); // seconds, not ms
  });

  it("increments ids and resolves the matching response", async () => {
    const a = c.request("sys.ping");
    const b = c.request("preflight.run", {});
    t.push({ jsonrpc: "2.0", id: 2, result: [{ check: "x", ok: true }] });
    t.push({ jsonrpc: "2.0", id: 1, result: { pong: true } });
    await expect(a).resolves.toEqual({ pong: true });
    await expect(b).resolves.toEqual([{ check: "x", ok: true }]);
  });

  it("rejects with RpcError carrying the Merope error code", async () => {
    const p = c.request("palette.run", { action_id: "x" });
    t.push({ jsonrpc: "2.0", id: 1, error: { code: RpcCodes.PermissionMissing, message: "need accessibility", data: { check: "macos.accessibility" } } });
    const err = await p.catch((e: unknown) => e);
    expect(err).toBeInstanceOf(RpcError);
    expect((err as RpcError).code).toBe(-32012);
    expect((err as RpcError).data).toEqual({ check: "macos.accessibility" });
  });

  it("notifications have no id", () => {
    c.notify("gate.confirm_reply", { gate_id: "g1", ok: true });
    const m = t.last();
    expect("id" in m).toBe(false);
    expect(m).toMatchObject({ jsonrpc: "2.0", method: "gate.confirm_reply", params: { gate_id: "g1", ok: true } });
  });

  it("dispatches notifications to on() and onAny(), including batches", () => {
    const step = vi.fn();
    const any = vi.fn();
    c.on("tier.step", step);
    c.onAny(any);
    t.push([
      { jsonrpc: "2.0", method: "tier.step", params: { tier: 3, step: 1, of: 2, label: "x" }, meta: { trace_id: "abcdefgh", ts: 1 } },
      { jsonrpc: "2.0", method: "halo.state", params: { state: "observing" }, meta: { trace_id: "abcdefgh", ts: 1 } },
    ]);
    expect(step).toHaveBeenCalledTimes(1);
    expect(step.mock.calls[0]![0]).toEqual({ tier: 3, step: 1, of: 2, label: "x" });
    expect(any).toHaveBeenCalledTimes(2);
  });

  it("ignores malformed frames without throwing", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => {});
    expect(() => t.push("{not json")).not.toThrow();
    expect(() => t.push({ hello: 1 })).not.toThrow();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it("answers server→client requests through handle()", async () => {
    c.handle("sys.ping", () => ({ pong: true }));
    t.push({ jsonrpc: "2.0", id: "srv-1", method: "sys.ping", meta: { trace_id: "abcdefgh", ts: 1 } });
    await Promise.resolve();
    await Promise.resolve();
    expect(t.last()).toEqual({ jsonrpc: "2.0", id: "srv-1", result: { pong: true } });
  });

  it("times out and rejects pending requests when the transport closes", async () => {
    vi.useFakeTimers();
    const p = c.request("sys.ping", undefined, 50);
    vi.advanceTimersByTime(60);
    await expect(p).rejects.toMatchObject({ code: RpcCodes.Timeout });
    const q = c.request("sys.ping");
    t.drop();
    await expect(q).rejects.toMatchObject({ code: RpcCodes.Closed });
  });
});

describe("parseFrame", () => {
  it("rejects non JSON-RPC payloads", () => {
    expect(() => parseFrame('{"jsonrpc":"1.0"}')).toThrowError(RpcError);
    expect(parseFrame('{"jsonrpc":"2.0","id":1,"result":null}')).toHaveLength(1);
  });
});
