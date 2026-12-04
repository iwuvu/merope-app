import { describe, expect, it } from "vitest";
import { RpcClient } from "@/rpc/client";
import { MockOrchestrator } from "@/rpc/mock";
import type { BoxInfo } from "@/rpc/types";
import { FakeScheduler } from "@/test/fakeScheduler";
import { BoxStore, boxFaceState, boxScreenUrl, boxWords, initialBoxView, pickBox, reduceBoxState, whereBadge } from "./boxStore";

const box = (over: Partial<BoxInfo> = {}): BoxInfo => ({ name: "made-up-box", kind: "linux", ready: true, detail: "Ready", ...over });

/** A fake noVNC page: reads the options the real vnc.html reads from its query string. */
function fakeNoVnc(url: string) {
  const u = new URL(url);
  const q = (k: string) => u.searchParams.get(k);
  return {
    host: u.host,
    page: u.pathname,
    autoconnect: q("autoconnect") === "1",
    viewOnly: q("view_only") === "1",
    path: q("path"),
    password: q("password"),
    scale: q("resize") === "scale",
  };
}

describe("box view model", () => {
  it("builds the local relay noVNC url, view-only until Take over", () => {
    expect(boxScreenUrl(null, true)).toBeNull();
    expect(boxScreenUrl({ box: "b", port: 0, password: "x", path: "websockify" }, true)).toBeNull();
    const sc = { box: "made-up-box", port: 51234, password: "made&up", path: "websockify" };
    const watch = fakeNoVnc(boxScreenUrl(sc, true)!);
    expect(watch).toMatchObject({ host: "127.0.0.1:51234", page: "/vnc.html", autoconnect: true, viewOnly: true, path: "websockify", password: "made&up", scale: true });
    expect(fakeNoVnc(boxScreenUrl(sc, false)!).viewOnly).toBe(false);
  });

  it("picks the box that needs the user, and keeps a choice otherwise", () => {
    const a = box({ name: "a" });
    const b = box({ name: "b", job: { id: "j", title: "t", sister: "research" } });
    const c = box({ name: "c", handoff: { reason: "Sign in" } });
    expect(pickBox([a, b], null)).toBe("b");
    expect(pickBox([a, b], "a")).toBe("a");
    expect(pickBox([a, b, c], "a")).toBe("c");
    expect(pickBox([], "a")).toBeNull();
  });

  it("reduces box.state, ignores junk and follows a pause from elsewhere", () => {
    expect(reduceBoxState(initialBoxView, {})).toBe(initialBoxView);
    let s = reduceBoxState(initialBoxView, { where: "auto", boxes: [box()] });
    expect(s.selected).toBe("made-up-box");
    s = { ...s, screen: { box: "made-up-box", port: 1, password: "p", path: "websockify" } };
    s = reduceBoxState(s, { where: "pc", boxes: [box({ paused: true })] });
    expect(s).toMatchObject({ where: "pc", takenOver: true });
    expect(s.screen?.port).toBe(1);
    s = reduceBoxState(s, { where: "auto", boxes: [] });
    expect(s).toMatchObject({ selected: null, screen: null, takenOver: false });
  });

  it("shows the sister's state in the same words and states as everywhere else", () => {
    expect(boxFaceState(null)).toBe("sleeping");
    expect(boxFaceState(box({ ready: false, detail: "Not answering" }))).toBe("error");
    expect(boxFaceState(box({ handoff: { reason: "x" } }))).toBe("waiting_for_you");
    expect(boxFaceState(box({ job: { title: "t" } }))).toBe("working");
    expect(boxFaceState(box())).toBe("idle");
    expect(boxWords(box({ handoff: { reason: "Sign in to the made-up airline" } }), "Electra")).toBe("Electra needs you: Sign in to the made-up airline");
    expect(boxWords(null, "Merope")).toBe("No Linux box paired yet");
  });

  it("badges where a sister works", () => {
    expect(whereBadge({ where: "linux", box: "made-up-box" })).toEqual({ short: "Linux", long: "on the Linux box made-up-box" });
    expect(whereBadge({ where: "pc" })?.short).toBe("PC");
    expect(whereBadge({})).toBeNull();
  });
});

describe("BoxStore against the mock orchestrator", () => {
  it("lists, takes over, gives back and finishes the hand-off", async () => {
    const sched = new FakeScheduler();
    const client = new RpcClient(new MockOrchestrator({ scheduler: sched }), { timeoutMs: 100_000 });
    const store = new BoxStore(client);
    const tick = async () => {
      for (let i = 0; i < 6; i++) {
        sched.advance(1);
        await Promise.resolve();
      }
    };
    await tick();
    expect(store.get().selected).toBe("made-up-box");
    expect(store.get().boxes[0]?.handoff?.reason).toContain("made-up airline");
    expect(store.get().error).toBe("The screen isn't available right now.");
    const t = store.takeOver(true);
    await tick();
    await t;
    expect(store.get().takenOver).toBe(true);
    const d = store.done();
    await tick();
    await d;
    await tick();
    expect(store.get().takenOver).toBe(false);
    expect(store.get().boxes[0]?.handoff).toBeNull();
    store.dispose();
  });
});
