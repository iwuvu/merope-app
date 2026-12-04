/**
 * Halo state → visual. Only transform/opacity animate (GPU-composited); colours and glow are static per state.
 * observing: calm slow breathe, cool · executing: bright, moving gradient sweep · verifying: pulse
 * paused/yielded: amber, static · error: red · idle: hidden. Reduced motion: everything static.
 */
import type { HaloState } from "@/rpc/types";

export interface HaloVisual {
  /** Ring colour. */
  color: string;
  /** Secondary colour used in the sweep / glow. */
  color2: string;
  /** Bright core of the sweep. */
  core: string;
  /** box-shadow glow colour (with alpha). */
  glow: string;
  /** Ring thickness in CSS px. */
  width: number;
  /** Glow blur radius in CSS px. */
  blur: number;
  /** Resting opacity of the whole frame. */
  opacity: number;
  /** CSS `animation` shorthand on the frame (opacity/transform keyframes only), or "none". */
  animation: string;
  /** Show the rotating conic sweep (executing). */
  sweep: boolean;
  /** Sweep period in seconds. */
  period: number;
}

export const HALO_COLORS = {
  starlight: "#9DB8FF",
  cyan: "#52D6FF",
  violet: "#8B6CFF",
  core: "#F4F8FF",
  amber: "#F5A524",
  red: "#F87171",
} as const;

export function haloVisual(state: HaloState, reducedMotion = false): HaloVisual {
  const v = baseVisual(state);
  if (reducedMotion) return { ...v, animation: "none", sweep: false };
  return v;
}

function baseVisual(state: HaloState): HaloVisual {
  switch (state) {
    case "observing":
      return {
        color: HALO_COLORS.starlight,
        color2: HALO_COLORS.violet,
        core: HALO_COLORS.core,
        glow: "rgba(157,184,255,0.35)",
        width: 2,
        blur: 16,
        opacity: 0.75,
        animation: "halo-breathe 4.2s ease-in-out infinite",
        sweep: false,
        period: 0,
      };
    case "executing":
      return {
        color: "rgba(157,184,255,0.55)",
        color2: HALO_COLORS.cyan,
        core: HALO_COLORS.core,
        glow: "rgba(82,214,255,0.55)",
        width: 3,
        blur: 24,
        opacity: 1,
        animation: "none",
        sweep: true,
        period: 2.4,
      };
    case "verifying":
      return {
        color: HALO_COLORS.cyan,
        color2: HALO_COLORS.starlight,
        core: HALO_COLORS.core,
        glow: "rgba(82,214,255,0.5)",
        width: 3,
        blur: 20,
        opacity: 1,
        animation: "halo-pulse 0.9s ease-in-out infinite",
        sweep: false,
        period: 0,
      };
    case "paused":
      return {
        color: HALO_COLORS.amber,
        color2: HALO_COLORS.amber,
        core: HALO_COLORS.core,
        glow: "rgba(245,165,36,0.4)",
        width: 3,
        blur: 18,
        opacity: 0.95,
        animation: "none",
        sweep: false,
        period: 0,
      };
    case "error":
      return {
        color: HALO_COLORS.red,
        color2: HALO_COLORS.red,
        core: HALO_COLORS.core,
        glow: "rgba(248,113,113,0.5)",
        width: 3,
        blur: 20,
        opacity: 1,
        animation: "halo-flash 0.9s ease-out 2",
        sweep: false,
        period: 0,
      };
    case "idle":
    default:
      return {
        color: HALO_COLORS.starlight,
        color2: HALO_COLORS.violet,
        core: HALO_COLORS.core,
        glow: "rgba(157,184,255,0)",
        width: 2,
        blur: 0,
        opacity: 0,
        animation: "none",
        sweep: false,
        period: 0,
      };
  }
}

/** CSS custom properties consumed by .halo-* rules in index.css. */
export function haloCssVars(v: HaloVisual): Record<string, string> {
  return {
    "--halo-color": v.color,
    "--halo-color-2": v.color2,
    "--halo-core": v.core,
    "--halo-glow": v.glow,
    "--halo-width": `${v.width}px`,
    "--halo-blur": `${v.blur}px`,
    "--halo-period": `${v.period || 2.4}s`,
  };
}
