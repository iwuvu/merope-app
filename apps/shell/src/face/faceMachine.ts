/**
 * The one face state machine (CLAUDE.md section 7), as pure functions so it is testable without a canvas:
 *  - `riveInputsFor(state)`: what to set on the orb's view model (typingBoolean / loadingBoolean / triggers);
 *  - `faceMotion(...)`: the container's transform per frame (pop on state change, mic/amp scale, cursor drift,
 *    sleeping breathe). Reduced motion keeps the face still: no drift, no scale, no pop.
 * Names of the view-model properties were read from merope-orb.riv with the Rive runtime (ViewModel1).
 */
import type { FaceStateName } from "@/rpc/types";

export const VM = {
  typing: "typingBoolean",
  loading: "loadingBoolean",
  correct: "correct",
  wrong: "wrong",
  jump: "jump",
} as const;

export type OrbTrigger = "correct" | "wrong" | "jump";

export interface RiveInputs {
  /** typingBoolean: three dots (listening, or you typing to her). */
  typing: boolean;
  /** loadingBoolean: the spinning ring (thinking / working). */
  loading: boolean;
  /** Trigger fired once when the state is entered. */
  enter: OrbTrigger | null;
  /** Trigger repeated while the state lasts (waiting_for_you hops for attention). */
  repeat: { trigger: OrbTrigger; everyMs: number } | null;
}

export function riveInputsFor(state: FaceStateName): RiveInputs {
  const r: RiveInputs = { typing: false, loading: false, enter: null, repeat: null };
  switch (state) {
    case "listening":
      return { ...r, typing: true };
    case "thinking":
    case "working":
      return { ...r, loading: true };
    case "done":
      return { ...r, enter: "correct" };
    case "error":
      return { ...r, enter: "wrong" };
    case "waiting_for_you":
      return { ...r, enter: "jump", repeat: { trigger: "jump", everyMs: 2600 } };
    default:
      // idle / speaking / sleeping: the rig's own idle (it blinks and breathes by itself).
      return r;
  }
}

/** Glow behind the face: the accent at rest, gold only when she waits for you (the one gold thing). */
export type Glow = "accent" | "gold" | "dim";
export function glowFor(state: FaceStateName): Glow {
  if (state === "waiting_for_you") return "gold";
  if (state === "sleeping") return "dim";
  return "accent";
}

export const POP_MS = 220;
export const MAX_DRIFT_PX = 4;

export interface MotionInput {
  state: FaceStateName;
  /** 0..1 */
  mic: number;
  /** 0..1 */
  amp: number;
  /** Cursor relative to the face centre in CSS px (null when unknown). */
  cursor: { dx: number; dy: number } | null;
  /** ms since the last state change (pop). */
  sinceChange: number;
  /** ms since the last beat (a spoken word, a keystroke): a small bob. */
  sinceBeat?: number;
  /** ms clock for slow breathing. */
  now: number;
  reduced: boolean;
}

export interface Motion {
  scale: number;
  x: number;
  y: number;
  opacity: number;
}

const clamp01 = (n: number) => (Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0);

/** Short "pop" like Character Poses' Scale_POP: 1 → 1.1 → 1 over POP_MS. */
export function popScale(sinceChange: number): number {
  if (sinceChange < 0 || sinceChange >= POP_MS) return 1;
  return 1 + 0.1 * Math.sin((Math.PI * sinceChange) / POP_MS);
}

export const BEAT_MS = 160;
/** A small bob per beat: 1 → 1.04 → 1 over BEAT_MS. */
export function beatScale(sinceBeat: number): number {
  if (sinceBeat < 0 || sinceBeat >= BEAT_MS) return 1;
  return 1 + 0.04 * Math.sin((Math.PI * sinceBeat) / BEAT_MS);
}

/** Drift toward the cursor: at most MAX_DRIFT_PX, growing with distance (full at ~200 px). */
export function drift(cursor: { dx: number; dy: number } | null): { x: number; y: number } {
  if (!cursor) return { x: 0, y: 0 };
  const d = Math.hypot(cursor.dx, cursor.dy);
  if (d < 1) return { x: 0, y: 0 };
  const k = (MAX_DRIFT_PX * Math.min(1, d / 200)) / d;
  return { x: cursor.dx * k, y: cursor.dy * k };
}

export function faceMotion(m: MotionInput): Motion {
  const opacity = m.state === "sleeping" ? 0.55 : 1;
  if (m.reduced) return { scale: 1, x: 0, y: 0, opacity };
  let scale = popScale(m.sinceChange) * beatScale(m.sinceBeat ?? Infinity);
  if (m.state === "listening") scale *= 1 + 0.12 * clamp01(m.mic);
  else if (m.state === "speaking") scale *= 1 + 0.1 * clamp01(m.amp);
  else if (m.state === "sleeping") scale *= 1 + 0.015 * (1 - Math.cos((2 * Math.PI * m.now) / 6000));
  const d = m.state === "sleeping" ? { x: 0, y: 0 } : drift(m.cursor);
  return { scale, x: d.x, y: d.y, opacity };
}

/** Human status words (Grok-style: short, plain, no exclamation marks). */
export function statusWords(state: FaceStateName, opts: { name?: string; jobTitle?: string } = {}): string {
  const who = opts.name && opts.name !== "Merope" ? `${opts.name} is ` : "";
  switch (state) {
    case "idle":
      return "Here if you need me";
    case "listening":
      return "Listening";
    case "thinking":
      return who ? `${who}thinking it through` : "Thinking it through";
    case "speaking":
      return "Talking";
    case "working":
      if (!opts.jobTitle) return "Getting it done";
      return who ? `${who}on it: ${opts.jobTitle}` : `Working on ${opts.jobTitle}`;
    case "waiting_for_you":
      return "Needs your OK";
    case "done":
      return "Done";
    case "error":
      return "That didn't work";
    case "sleeping":
      return "Resting for quiet hours";
  }
}

/** A sister's dock state from her job status. */
export function jobFaceState(status: string | undefined): FaceStateName {
  switch ((status ?? "").toLowerCase()) {
    case "running":
    case "working":
      return "working";
    case "waiting":
    case "waiting_for_you":
    case "needs_you":
      return "waiting_for_you";
    case "done":
    case "finished":
      return "done";
    case "error":
    case "failed":
      return "error";
    default:
      return "idle";
  }
}

/** ElevenLabs orb `agentState` for a face state (voice view). */
export function orbAgentState(state: FaceStateName): null | "thinking" | "listening" | "talking" {
  if (state === "listening") return "listening";
  if (state === "speaking") return "talking";
  if (state === "thinking" || state === "working") return "thinking";
  return null;
}

export const VOICE_MAX = 0.06;
/**
 * The voice orb's breathing: scale and brightness follow the mic (listening) or her voice (speaking) by at
 * most VOICE_MAX (6%); idle and sleeping breathe very slowly; reduced motion holds it still.
 */
export function voiceOrbMotion(m: { state: FaceStateName; mic: number; amp: number; now: number; reduced: boolean }): { scale: number; brightness: number } {
  if (m.reduced) return { scale: 1, brightness: m.state === "sleeping" ? 0.8 : 1 };
  const c = (n: number) => (Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 0);
  const level = m.state === "listening" ? c(m.mic) : m.state === "speaking" ? c(m.amp) : 0;
  const calm = 0.5 - 0.5 * Math.cos((2 * Math.PI * m.now) / 5000); // 0..1 over 5 s
  const lift = level > 0 ? level : (m.state === "idle" || m.state === "sleeping" ? 0.15 : 0.3) * calm;
  const base = m.state === "sleeping" ? 0.8 : 0.94;
  return { scale: 1 + VOICE_MAX * lift, brightness: Math.min(base + VOICE_MAX * lift, base + VOICE_MAX) };
}
