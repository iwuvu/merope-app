import { describe, expect, it } from "vitest";
import { RpcClient } from "@/rpc/client";
import { MockOrchestrator } from "@/rpc/mock";
import { FACE_STATES, type FaceStateName } from "@/rpc/types";
import { FakeScheduler } from "@/test/fakeScheduler";
import { AliveStore, initialAlive, reduceAlive } from "./store";
import { appendText, isBusy, toThreadMessage } from "./thread";

describe("reduceAlive", () => {
  it("tracks state changes, ignores junk and keeps identity on repeats", () => {
    const a = reduceAlive(initialAlive, "face.state", { state: "thinking" });
    expect(a.state).toBe("thinking");
    expect(a.stateSeq).toBe(1);
    expect(reduceAlive(a, "face.state", { state: "thinking", mic: 0.4, jobs: [] })).toBe(a);
    expect(reduceAlive(a, "face.state", { state: "dancing" })).toBe(a);
    const b = reduceAlive(a, "face.state", { state: "working", sister: "research", jobs: [{ id: "j", sister: "research", title: "x", status: "running" }] });
    expect(b).toMatchObject({ state: "working", sister: "research", stateSeq: 2 });
    expect(reduceAlive(b, "face.state", { state: "working", sister: "research", jobs: [{ id: "j", sister: "research", title: "x", status: "running" }] })).toBe(b);
  });

  it("streams chat messages by id and queues approvals once", () => {
    let s = reduceAlive(initialAlive, "chat.message", { id: "m", role: "assistant", text: "Hel", done: false });
    s = reduceAlive(s, "chat.message", { id: "m", role: "assistant", text: "Hello", done: true });
    expect(s.messages).toEqual([{ id: "m", role: "assistant", text: "Hello", done: true }]);
    s = reduceAlive(s, "approval.request", { id: "a", title: "T", exact: "E", can_always: true });
    s = reduceAlive(s, "approval.request", { id: "a", title: "T", exact: "E", can_always: true });
    expect(s.approvals).toHaveLength(1);
    // answered elsewhere (QML, phone, timeout)
    expect(reduceAlive(s, "approval.closed", { id: "a", verdict: "timeout" }).approvals).toHaveLength(0);
    expect(reduceAlive(s, "approval.closed", { id: "zzz" })).toBe(s);
  });
});

describe("assistant-ui bridge", () => {
  it("converts messages and reads busy state", () => {
    expect(toThreadMessage({ id: "u", role: "user", text: "hi", done: true })).toMatchObject({ role: "user", content: [{ type: "text", text: "hi" }] });
    expect(toThreadMessage({ id: "s", role: "sister", sister: "research", text: "x", done: false })).toMatchObject({ role: "assistant", status: { type: "running" }, metadata: { custom: { kind: "sister", sister: "research" } } });
    expect(isBusy({ ...initialAlive, state: "thinking" })).toBe(true);
    expect(isBusy(initialAlive)).toBe(false);
    expect(appendText({ content: [{ type: "text", text: " hey " }] } as never)).toBe("hey");
  });
});

function setup() {
  const sched = new FakeScheduler();
  const mock = new MockOrchestrator({ scheduler: sched });
  const client = new RpcClient(mock, { timeoutMs: 100_000 });
  const store = new AliveStore(client);
  const seen = new Set<FaceStateName>();
  store.subscribe(() => seen.add(store.get().state));
  return { sched, mock, client, store, seen };
}

describe("mock alive demo", () => {
  it("cycles every face state with live mic/amp signals", () => {
    const { sched, mock, store, seen } = setup();
    let maxMic = 0, maxAmp = 0;
    store.subscribe(() => {});
    mock.startAliveDemo({ loop: false });
    for (let t = 0; t < 30_000; t += 33) {
      sched.advance(33);
      maxMic = Math.max(maxMic, store.signals.mic);
      maxAmp = Math.max(maxAmp, store.signals.amp);
    }
    seen.add(store.get().state);
    expect([...FACE_STATES].filter((s) => s !== "idle" && !seen.has(s))).toEqual([]);
    expect(maxMic).toBeGreaterThan(0.3);
    expect(maxAmp).toBeGreaterThan(0.3);
    expect(store.get().messages.some((m) => m.role === "sister")).toBe(true);
    expect(store.get().approvals.length).toBeGreaterThan(0);
    expect(store.signals.cursor).not.toBeNull();
    mock.stopAliveDemo();
  });

  it("replays the current face and open cards on face.hello", async () => {
    const { sched, mock, client } = setup();
    mock.startAliveDemo({ pin: "waiting_for_you" });
    sched.advance(50);
    const late = new AliveStore(client); // a window that connects late
    sched.advance(50);
    expect(late.get().state).toBe("waiting_for_you");
    expect(late.get().approvals).toHaveLength(1);
    mock.stopAliveDemo();
  });

  it("answers ask.send and approval.answer", async () => {
    const { sched, mock, store, client } = setup();
    mock.startAliveDemo({ pin: "waiting_for_you" });
    sched.advance(50);
    expect(store.get().state).toBe("waiting_for_you");
    const ap = store.get().approvals[0]!;
    const p = store.answer(ap.id, "allow_once");
    sched.advance(5);
    await p;
    expect(store.get().approvals).toHaveLength(0);
    mock.stopAliveDemo();
    const q = store.send("hello there");
    sched.advance(5);
    await q;
    sched.advance(1000);
    expect(store.get().messages.some((m) => m.role === "user" && m.text === "hello there")).toBe(true);
    sched.advance(5000);
    expect(store.get().messages.at(-1)?.text).toContain("hello there");
    expect(mock.received.map((m) => ("method" in m ? m.method : ""))).toEqual(expect.arrayContaining(["face.hello", "approval.answer", "ask.send"]));
    // first answer wins
    const again = client.request<{ ok: boolean }>("approval.answer", { id: ap.id, verdict: "deny" });
    sched.advance(5);
    await expect(again).resolves.toEqual({ ok: false });
    mock.stopAliveDemo();
  });
});
