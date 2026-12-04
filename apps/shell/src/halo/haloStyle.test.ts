import { describe, expect, it } from "vitest";
import type { HaloState } from "@/rpc/types";
import { HALO_COLORS, haloCssVars, haloVisual } from "./haloStyle";
import { haloWindowRect, pillWindowPos } from "./geometry";
import { finishedSummary, initialTelemetry, reduceTelemetry, stepText } from "@/pill/telemetry";

const STATES: HaloState[] = ["idle", "observing", "executing", "verifying", "paused", "error"];

describe("haloVisual", () => {
  it("observing breathes slowly in cool starlight", () => {
    const v = haloVisual("observing");
    expect(v.animation).toMatch(/^halo-breathe [3-9](\.\d+)?s/);
    expect(v.color).toBe(HALO_COLORS.starlight);
    expect(v.sweep).toBe(false);
  });
  it("executing is brighter with a moving sweep", () => {
    const v = haloVisual("executing");
    expect(v.sweep).toBe(true);
    expect(v.period).toBeGreaterThan(0);
    expect(v.opacity).toBeGreaterThan(haloVisual("observing").opacity);
    expect(v.blur).toBeGreaterThan(haloVisual("observing").blur);
  });
  it("verifying pulses", () => expect(haloVisual("verifying").animation).toMatch(/^halo-pulse/));
  it("paused is amber and static", () => {
    const v = haloVisual("paused");
    expect(v.color).toBe(HALO_COLORS.amber);
    expect(v.animation).toBe("none");
    expect(v.sweep).toBe(false);
  });
  it("error is red", () => expect(haloVisual("error").color).toBe(HALO_COLORS.red));
  it("idle is invisible", () => expect(haloVisual("idle").opacity).toBe(0));
  it("reduced motion makes every state static", () => {
    for (const s of STATES) {
      const v = haloVisual(s, true);
      expect(v.animation).toBe("none");
      expect(v.sweep).toBe(false);
    }
  });
  it("only animates composited keyframes (opacity/transform)", () => {
    const allowed = /^(none|halo-(breathe|pulse|flash) )/;
    for (const s of STATES) expect(haloVisual(s).animation).toMatch(allowed);
  });
  it("exposes CSS vars", () => {
    expect(haloCssVars(haloVisual("executing"))).toMatchObject({ "--halo-width": "3px", "--halo-period": "2.4s" });
  });
});

describe("geometry (physical px)", () => {
  it("pads the halo by dpi-scaled glow room", () => {
    expect(haloWindowRect({ x: 100, y: 50, w: 800, h: 600 }, 1.5, 24)).toEqual({ x: 64, y: 14, w: 872, h: 672 });
  });
  it("centres the pill at the target's top", () => {
    expect(pillWindowPos({ x: 100, y: 50, w: 800, h: 600 }, 2, 200, 10)).toEqual({ x: 300, y: 70 });
    expect(pillWindowPos({ x: 0, y: -100, w: 100, h: 100 }, 1, 50).y).toBe(0);
  });
});

describe("telemetry reducer", () => {
  it("builds step text and cards, escalations and verifies", () => {
    let t = reduceTelemetry(initialTelemetry, "tier.step", { tier: 3, step: 3, of: 5, label: "Writing the message" });
    expect(stepText(t)).toBe("Step 3/5 · Writing the message");
    expect(t.haloState).toBe("executing");
    t = reduceTelemetry(t, "tier.escalated", { from: 3, to: 4, reason: "control not found" });
    expect(t.cards[0]!.title).toBe("Escalated T3→T4: control not found");
    t = reduceTelemetry(t, "tier.verified", { step: 3, ok: true });
    expect(t.cards[0]!.title).toBe("Verified ✓");
    expect(t.tier).toBe(4);
  });
  it("gate request/reply and yield", () => {
    let t = reduceTelemetry(initialTelemetry, "gate.confirm_request", { gate_id: "g", action: "Send it", risk: "external" });
    expect(t.gate?.gate_id).toBe("g");
    expect(t.haloState).toBe("paused");
    t = reduceTelemetry(t, "gate.confirm_reply", { gate_id: "g", ok: true });
    expect(t.gate).toBeNull();
    t = reduceTelemetry(t, "mutex.preempted", { task_id: "t", cause: "physical_mouse" });
    expect(t.haloState).toBe("paused");
    expect(reduceTelemetry(t, "gate.confirm_request", { gate_id: "x", action: "y", risk: "bogus" })).toBe(t);
  });
  it("task.finished summarises in plain words", () => {
    expect(finishedSummary(true, 2, undefined, false)).toBe("Done · finished at T2.");
    expect(finishedSummary(false, null, "no route", false)).toBe("Stopped: no route");
    const t = reduceTelemetry({ ...initialTelemetry, active: true }, "task.finished", { task_id: "t", ok: false, error: "x" });
    expect(t.active).toBe(false);
    expect(t.haloState).toBe("error");
  });
  it("caps the card list", () => {
    let t = initialTelemetry;
    for (let i = 0; i < 50; i++) t = reduceTelemetry(t, "tier.verified", { step: i, ok: true });
    expect(t.cards).toHaveLength(30);
  });
});
