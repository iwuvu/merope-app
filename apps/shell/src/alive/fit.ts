/**
 * Every alive view is sized from its window (host.rs opens island / ask / chat / voice as small frameless,
 * transparent windows), never from fixed page sizes. Pure functions here; `useViewport` feeds them.
 */
import { useEffect, useState } from "react";

export interface Viewport {
  w: number;
  h: number;
}

const clamp = (n: number, lo: number, hi: number) => Math.round(Math.min(hi, Math.max(lo, n)));

/** Margin between the window edge and the card: room for the card's soft glow. */
export function edge(v: Viewport): number {
  return clamp(Math.min(v.w, v.h) * 0.05, 6, 16);
}

export interface IslandFit {
  pad: number;
  face: number;
  dock: number;
  title: number;
}
/** Island: face box, dock face size and title size so face + status + dock fit the window. */
export function islandFit(v: Viewport): IslandFit {
  const e = edge(v);
  const inner = v.h - 2 * e;
  const face = clamp(Math.min(v.w * 0.12, inner * 0.26), 30, 56);
  return { pad: e, face, dock: clamp(face * 0.52, 18, 28), title: clamp(inner / 13, 13, 15) };
}

export interface VoiceFit {
  disc: number;
  orb: number;
  caption: number;
}
/** Voice: a dark disc ~88% of the window; the orb sits in its upper part, one caption line in its lower part. */
export function voiceFit(v: Viewport): VoiceFit {
  const m = Math.min(v.w, v.h);
  const disc = clamp(m * 0.88, 60, 360);
  return { disc, orb: clamp(disc * 0.6, 40, 220), caption: clamp(disc * 0.05, 10, 14) };
}

export function useViewport(): Viewport {
  const read = (): Viewport => (typeof window === "undefined" ? { w: 800, h: 600 } : { w: window.innerWidth, h: window.innerHeight });
  const [v, setV] = useState(read);
  useEffect(() => {
    const on = () => setV(read());
    window.addEventListener("resize", on);
    return () => window.removeEventListener("resize", on);
  }, []);
  return v;
}
