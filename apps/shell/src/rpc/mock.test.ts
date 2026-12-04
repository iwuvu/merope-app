import { describe, expect, it } from "vitest";
import { RpcClient } from "./client";
import { MockOrchestrator, MOCK_ACTIONS } from "./mock";
import { Multiplexer, PortTransport } from "./mux";
import { PROMPT_SEND, type PaletteAction, type PreflightCheck } from "./types";
import { FakeScheduler } from "@/test/fakeScheduler";
import { initialTelemetry, reduceTelemetry, type TelemetryState } from "@/pill/telemetry";

function setup() {
  const sched = new FakeScheduler();
  const mock = new MockOrchestrator({ scheduler: sched });
  const client = new RpcClient(mock, { timeoutMs: 100_000 });
  const events: { method: string; params: Record<string, unknown> }[] = [];
  let t: TelemetryState = initialTelemetry;
  client.onAny((params, msg) => {
    events.push({ method: msg.method, params });
    t = reduceTelemetry(t, msg.method, params);
  });
  return { sched, mock, client, events, tel: () => t };
}

async function settle<T>(sched: FakeScheduler, p: Promise<T>, ms = 1): Promise<T> {
  sched.advance(ms);
  return p;
}

describe("MockOrchestrator", () => {
  it("answers hello, palette actions and preflight (re-check fixes a failing check)", async () => {
    const { sched, client } = setup();
    await expect(settle(sched, client.request("sys.hello", { protocol_version: "1.0.0", role: "shell" }))).resolves.toMatchObject({ role: "orchestrator" });
    const actions = await settle(sched, client.request<PaletteAction[]>("palette.list_actions"));
    expect(actions).toEqual(MOCK_ACTIONS);
    expect(actions.every((a) => a.verb && a.label && a.action_id)).toBe(true);
    const first = await settle(sched, client.request<PreflightCheck[]>("preflight.run"));
    expect(first.some((c) => !c.ok)).toBe(true);
    const second = await settle(sched, client.request<PreflightCheck[]>("preflight.run"));
    expect(second.filter((c) => !c.ok).length).toBeLessThan(first.filter((c) => !c.ok).length);
  });

  it("returns MethodNotFound for unknown methods", async () => {
    const { sched, client } = setup();
    await expect(settle(sched, client.request("nope.nope"))).rejects.toMatchObject({ code: -32601 });
  });

  it("plays the scripted demo: steps, escalations, verifies, gate → allow → yield → finished", async () => {
    const { sched, client, events, tel } = setup();
    await expect(settle(sched, client.request("palette.run", { action_id: PROMPT_SEND, params: { text: "Send hi to Sam" } }))).resolves.toEqual({ queued: true });
    sched.advance(7500);
    const methods = events.map((e) => e.method);
    expect(methods).toContain("halo.geometry");
    expect(methods.filter((m) => m === "tier.escalated")).toHaveLength(3);
    expect(methods).toContain("tier.verified");
    expect(methods[methods.length - 1]).toBe("gate.confirm_request");
    expect(tel().gate?.risk).toBe("external");
    expect(tel().haloState).toBe("paused");
    expect(tel().tier).toBe(4);

    // gate.confirm_request is a notification: the shell answers with the gate.confirm_reply event.
    const gateMsg = events[events.length - 1]!;
    expect(gateMsg.params.gate_id).toBeTypeOf("string");
    client.notify("gate.confirm_reply", { gate_id: gateMsg.params.gate_id, ok: true });
    sched.advance(1000);
    expect(events.some((e) => e.method === "mutex.preempted")).toBe(true);
    expect(tel().haloState).toBe("paused");
    sched.advance(10_000);
    const done = events.find((e) => e.method === "task.finished");
    expect(done?.params).toMatchObject({ ok: true, tier: 4 });
    expect(tel().active).toBe(false);
    expect(tel().summary).toMatch(/Done/);
  });

  it("deny ends the task without acting", async () => {
    const { sched, client, events, tel } = setup();
    void client.request("palette.run", { action_id: "skill.whatsapp.send_message" });
    sched.advance(7500);
    const gate = events.find((e) => e.method === "gate.confirm_request")!;
    client.notify("gate.confirm_reply", { gate_id: gate.params.gate_id, ok: false });
    sched.advance(10);
    expect(events.find((e) => e.method === "task.finished")?.params).toMatchObject({ ok: false });
    expect(events.some((e) => e.method === "mutex.preempted")).toBe(false);
    expect(tel().summary).toMatch(/said no/);
  });

  it("task.abort (Esc) stops the script and reports mutex.killed", async () => {
    const { sched, client, events, mock } = setup();
    void client.request("palette.run", { action_id: "skill.notepad.shopping_list" });
    sched.advance(2000);
    const n = events.length;
    await settle(sched, client.request("task.abort"));
    sched.advance(30_000);
    const after = events.slice(n).map((e) => e.method);
    expect(after).toContain("mutex.killed");
    expect(after).toContain("task.finished");
    expect(after).not.toContain("tier.step");
    expect(mock.isRunning).toBe(false);
  });
});

describe("Multiplexer (one Orchestrator link shared by all windows)", () => {
  it("routes responses back to the asking window by original id and broadcasts events", async () => {
    const sched = new FakeScheduler();
    const mock = new MockOrchestrator({ scheduler: sched });
    const broadcasts: string[] = [];
    const a = new PortTransport((d) => portA.send(d));
    const b = new PortTransport((d) => portB.send(d));
    const mux = new Multiplexer(mock, (d) => {
      broadcasts.push(d);
      a.push(d);
      b.push(d);
    });
    const portA = mux.port("pill", (d) => a.push(d));
    const portB = mux.port("palette", (d) => b.push(d));
    const ca = new RpcClient(a, { timeoutMs: 100_000 });
    const cb = new RpcClient(b, { timeoutMs: 100_000 });
    // both windows use id 1: the hub must not mix them up
    const pa = ca.request("sys.ping");
    const pb = cb.request<PaletteAction[]>("palette.list_actions");
    sched.advance(1);
    await expect(pa).resolves.toEqual({ pong: true });
    await expect(pb).resolves.toHaveLength(MOCK_ACTIONS.length);
    expect(broadcasts).toHaveLength(0);
    const seen: string[] = [];
    cb.onAny((_, m) => seen.push(m.method));
    void cb.request("palette.run", { action_id: PROMPT_SEND, params: { text: "x" } });
    sched.advance(500);
    expect(seen).toContain("halo.geometry");
    expect(broadcasts.length).toBeGreaterThan(0);
  });
});
