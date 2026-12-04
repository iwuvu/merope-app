/** Window placement maths. Inputs and outputs are PHYSICAL pixels (what Motor reports and Tauri's Physical* take). */
import type { Rect } from "@/rpc/types";

/** Glow room around the target window, in CSS px (scaled by dpi to physical). */
export const HALO_PAD_CSS = 24;

export interface PhysRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** The halo window covers the target rect plus glow padding on every side. */
export function haloWindowRect(target: Rect, dpi: number, padCss = HALO_PAD_CSS): PhysRect {
  const pad = Math.round(padCss * dpi);
  return {
    x: Math.round(target.x) - pad,
    y: Math.round(target.y) - pad,
    w: Math.max(1, Math.round(target.w) + 2 * pad),
    h: Math.max(1, Math.round(target.h) + 2 * pad),
  };
}

/** Pill window: horizontally centred on the target, just inside its top edge. */
export function pillWindowPos(target: Rect, dpi: number, pillWidthCss: number, topCss = 10): { x: number; y: number } {
  return {
    x: Math.round(target.x + target.w / 2 - (pillWidthCss * dpi) / 2),
    y: Math.max(0, Math.round(target.y + topCss * dpi)),
  };
}
