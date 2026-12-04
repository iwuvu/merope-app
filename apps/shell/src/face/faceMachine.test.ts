import { describe, expect, it } from "vitest";
import { FACE_STATES } from "@/rpc/types";
import { beatScale, VOICE_MAX, voiceOrbMotion, drift, faceMotion, glowFor, jobFaceState, MAX_DRIFT_PX, orbAgentState, popScale, POP_MS, riveInputsFor, statusWords } from "./faceMachine";
import { MEROPE, resolveSister, SISTERS } from "./sisters";
import { duotoneTable, hexToRgb } from "./tint";

/** Hue in degrees, for "distinguishable at a glance". */
function hue(hex: string): number {
  const [r, g, b] = hexToRgb(hex);
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  if (d === 0) return -1;
  const h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return (h * 60 + 360) % 360;
}

const base = { mic: 0, amp: 0, cursor: null, sinceChange: 10_000, now: 0, reduced: false } as const;

describe("state → orb view-model inputs", () => {
  it("maps every state of the one state machine", () => {
    expect(riveInputsFor("idle")).toEqual({ typing: false, loading: false, enter: null, repeat: null });
    expect(riveInputsFor("listening")).toMatchObject({ typing: true, loading: false });
    expect(riveInputsFor("thinking")).toMatchObject({ typing: false, loading: true });
    expect(riveInputsFor("working")).toMatchObject({ loading: true });
    expect(riveInputsFor("speaking")).toEqual({ typing: false, loading: false, enter: null, repeat: null });
    expect(riveInputsFor("done").enter).toBe("correct");
    expect(riveInputsFor("error").enter).toBe("wrong");
    expect(riveInputsFor("waiting_for_you")).toMatchObject({ enter: "jump", repeat: { trigger: "jump" } });
    expect(riveInputsFor("sleeping")).toMatchObject({ typing: false, loading: false, enter: null });
  });

  it("never sets typing and loading together, and has words for every state", () => {
    for (const s of FACE_STATES) {
      const i = riveInputsFor(s);
      expect(i.typing && i.loading).toBe(false);
      expect(statusWords(s)).toMatch(/^[A-Z]/);
      expect(statusWords(s)).not.toMatch(/!/);
    }
  });

  it("glows gold only when waiting for you", () => {
    expect(FACE_STATES.filter((s) => glowFor(s) === "gold")).toEqual(["waiting_for_you"]);
    expect(glowFor("sleeping")).toBe("dim");
  });

  it("maps states to the ElevenLabs orb and jobs to dock faces", () => {
    expect(orbAgentState("listening")).toBe("listening");
    expect(orbAgentState("speaking")).toBe("talking");
    expect(orbAgentState("working")).toBe("thinking");
    expect(orbAgentState("idle")).toBeNull();
    expect(jobFaceState("running")).toBe("working");
    expect(jobFaceState("waiting")).toBe("waiting_for_you");
    expect(jobFaceState("done")).toBe("done");
    expect(jobFaceState("failed")).toBe("error");
    expect(jobFaceState("queued")).toBe("idle");
  });
});

describe("face motion", () => {
  it("pops on a state change and settles", () => {
    expect(popScale(POP_MS / 2)).toBeCloseTo(1.1, 5);
    expect(popScale(POP_MS)).toBe(1);
    expect(popScale(-1)).toBe(1);
    expect(beatScale(80)).toBeGreaterThan(1);
    expect(beatScale(1000)).toBe(1);
  });

  it("scales with the mic while listening and with the voice while speaking", () => {
    const quiet = faceMotion({ ...base, state: "listening", mic: 0 }).scale;
    const loud = faceMotion({ ...base, state: "listening", mic: 1 }).scale;
    expect(loud).toBeGreaterThan(quiet);
    expect(faceMotion({ ...base, state: "speaking", amp: 1 }).scale).toBeGreaterThan(1);
    // amp is ignored unless speaking, mic unless listening
    expect(faceMotion({ ...base, state: "idle", mic: 1, amp: 1 }).scale).toBe(1);
  });

  it("drifts toward the cursor by at most 4 px", () => {
    const far = drift({ dx: 5000, dy: -5000 });
    expect(Math.hypot(far.x, far.y)).toBeCloseTo(MAX_DRIFT_PX, 5);
    expect(far.x).toBeGreaterThan(0);
    expect(far.y).toBeLessThan(0);
    const near = drift({ dx: 20, dy: 0 });
    expect(near.x).toBeGreaterThan(0);
    expect(near.x).toBeLessThan(MAX_DRIFT_PX);
    expect(drift(null)).toEqual({ x: 0, y: 0 });
  });

  it("dims and breathes slowly while sleeping", () => {
    const m = faceMotion({ ...base, state: "sleeping", now: 3000, cursor: { dx: 300, dy: 0 } });
    expect(m.opacity).toBeLessThan(1);
    expect(m.scale).toBeGreaterThan(1);
    expect(m.x).toBe(0);
  });
});

describe("reduced motion", () => {
  it("keeps the face still: no drift, no scale, no pop, whatever the signals", () => {
    for (const state of FACE_STATES) {
      const m = faceMotion({ state, mic: 1, amp: 1, cursor: { dx: 400, dy: 400 }, sinceChange: POP_MS / 2, sinceBeat: 50, now: 1500, reduced: true });
      expect(m.scale).toBe(1);
      expect(m.x).toBe(0);
      expect(m.y).toBe(0);
    }
  });
  it("still shows sleeping as dim (state is not only motion)", () => {
    expect(faceMotion({ ...base, state: "sleeping", reduced: true }).opacity).toBeLessThan(1);
  });
});

describe("voice orb", () => {
  it("moves scale and brightness by at most 6% and holds still with reduced motion", () => {
    for (const state of ["listening", "speaking", "idle"] as const)
      for (let now = 0; now < 6000; now += 250) {
        const m = voiceOrbMotion({ state, mic: 1, amp: 1, now, reduced: false });
        expect(m.scale).toBeLessThanOrEqual(1 + VOICE_MAX + 1e-9);
        expect(m.scale).toBeGreaterThanOrEqual(1);
      }
    expect(voiceOrbMotion({ state: "speaking", mic: 0, amp: 1, now: 0, reduced: false }).scale).toBeCloseTo(1 + VOICE_MAX);
    expect(voiceOrbMotion({ state: "idle", mic: 1, amp: 1, now: 2500, reduced: false }).scale).toBeLessThan(1.01);
    expect(voiceOrbMotion({ state: "speaking", mic: 1, amp: 1, now: 0, reduced: true })).toEqual({ scale: 1, brightness: 1 });
  });
});

describe("sisters and recolour", () => {
  it("resolves by key or name, defaulting to Merope", () => {
    expect(resolveSister(undefined)).toBe(MEROPE);
    expect(resolveSister("research").name).toBe("Electra");
    expect(resolveSister("electra").key).toBe("research");
    expect(resolveSister("Nova")).toMatchObject({ name: "Nova", color: MEROPE.color });
    expect(new Set(SISTERS.map((s) => s.color)).size).toBe(SISTERS.length);
  });
  it("keeps every dock face apart from the others and from Merope's blue", () => {
    const all = [MEROPE, ...SISTERS];
    for (const a of all)
      for (const b of all) {
        if (a === b) continue;
        const [x, y] = [hexToRgb(a.color), hexToRgb(b.color)];
        const dist = Math.hypot(x[0] - y[0], x[1] - y[1], x[2] - y[2]);
        const dh = Math.abs(hue(a.color) - hue(b.color));
        // either clearly different hue or clearly different colour
        expect(Math.min(dh, 360 - dh) > 25 || dist > 0.25, `${a.name} vs ${b.name}`).toBe(true);
      }
  });
  it("builds a duotone ramp from black through the accent to white", () => {
    expect(hexToRgb("#9DB8FF")).toEqual([157 / 255, 184 / 255, 1]);
    const t = duotoneTable("#9DB8FF");
    for (const ch of [t.r, t.g, t.b]) {
      const v = ch.split(" ").map(Number);
      expect(v[0]).toBe(0);
      expect(v[v.length - 1]).toBe(1);
      expect([...v].sort((a, b) => a - b)).toEqual(v);
    }
  });
});
