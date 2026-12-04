/**
 * Recolour for the orb (it has no colour property): grey the canvas, then map brightness through a ramp
 * black → dim accent → accent → pale accent → white (an SVG feComponentTransfer table per channel).
 * The dark body stays dark, the ring takes the accent, the white eyes stay white.
 */
export function hexToRgb(hex: string): [number, number, number] {
  const h = hex.replace("#", "");
  const full = h.length === 3 ? h.split("").map((c) => c + c).join("") : h.slice(0, 6);
  const n = parseInt(full, 16);
  if (!Number.isFinite(n)) return [1, 1, 1];
  return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

const f = (n: number) => Math.min(1, Math.max(0, n)).toFixed(3);

export function duotoneTable(hex: string): { r: string; g: string; b: string } {
  const c = hexToRgb(hex);
  const stops = (i: 0 | 1 | 2) => [0, c[i] * 0.32, c[i] * 0.92, c[i] + (1 - c[i]) * 0.45, 1].map(f).join(" ");
  return { r: stops(0), g: stops(1), b: stops(2) };
}
