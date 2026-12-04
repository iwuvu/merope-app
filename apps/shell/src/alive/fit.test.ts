import { describe, expect, it } from "vitest";
import { islandFit, voiceFit } from "./fit";

// The real window sizes host.rs opens (src-tauri/src/host.rs `spec`).
const ISLAND = { w: 420, h: 220 };
const VOICE = { w: 260, h: 260 };

describe("views fit their real windows", () => {
  it("voice: disc ~88% of the window, orb and caption inside the disc", () => {
    const f = voiceFit(VOICE);
    expect(f.disc / 260).toBeCloseTo(0.88, 2);
    expect(f.disc).toBeLessThanOrEqual(260 - 2 * 8); // room for the glow
    // orb (upper part) + gap + caption line stay inside the disc's inscribed column
    expect(f.orb + 6 + f.caption * 1.5).toBeLessThan(f.disc * 0.9);
  });

  it("island: face frame, status and dock fit without clipping", () => {
    const f = islandFit(ISLAND);
    const frame = Math.round(f.face * 1.42);
    const card = 16 + frame + 12 + 1 + 10 + f.dock + 12; // pt + face row + gap + rule + pt + dock + pb
    expect(card + 2 * f.pad).toBeLessThanOrEqual(ISLAND.h);
    // six dock faces with gaps fit the card width
    expect(6 * f.dock + 5 * 12 + 32 + 2 * f.pad).toBeLessThanOrEqual(ISLAND.w);
  });

  it("scales with the window instead of fixed sizes", () => {
    expect(voiceFit({ w: 400, h: 400 }).orb).toBeGreaterThan(voiceFit(VOICE).orb);
    expect(islandFit({ w: 300, h: 160 }).face).toBeLessThan(islandFit(ISLAND).face);
  });
});
