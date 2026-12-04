/**
 * Turns orchestrator events into what the pill and Halo show. Pure: (state, method, params) → state.
 * Cards are the human-readable telemetry (CLAUDE.md §3.2); raw params ride along for the collapsed drawer (§3.4).
 */
import type { EHaloGeometry, HaloState, Tier } from "@/rpc/types";

export type CardKind = "step" | "verified" | "escalated" | "yield" | "gate" | "done" | "error";

export interface TelemetryCard {
  id: number;
  kind: CardKind;
  title: string;
  tier?: Tier;
  ok?: boolean;
  detail?: unknown;
}

export interface GateRequest {
  gate_id: string;
  action: string;
  risk: "external" | "destructive" | "secret";
  detail?: unknown;
}

export interface TelemetryState {
  active: boolean;
  haloState: HaloState;
  reason?: string;
  tier?: Tier;
  step?: number;
  of?: number;
  label?: string;
  gate: GateRequest | null;
  geometry: EHaloGeometry | null;
  summary?: string;
  cards: TelemetryCard[];
  seq: number;
}

export const MAX_CARDS = 30;

export const initialTelemetry: TelemetryState = {
  active: false,
  haloState: "idle",
  gate: null,
  geometry: null,
  cards: [],
  seq: 0,
};

const HALO_STATES: readonly HaloState[] = ["idle", "observing", "executing", "verifying", "paused", "error"];
const isTier = (v: unknown): v is Tier => v === 1 || v === 2 || v === 3 || v === 4;
const str = (v: unknown): string | undefined => (typeof v === "string" ? v : undefined);
const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);

function addCard(s: TelemetryState, card: Omit<TelemetryCard, "id">): TelemetryState {
  const seq = s.seq + 1;
  const cards = [{ ...card, id: seq }, ...s.cards].slice(0, MAX_CARDS);
  return { ...s, seq, cards };
}

/** Plain-language line for `task.finished{ok, tier, error, paused}`. */
export function finishedSummary(ok: boolean, tier: unknown, error: string | undefined, paused: boolean): string {
  if (ok) return isTier(tier) ? `Done · finished at T${tier}.` : "Done.";
  if (error) return `Stopped: ${error}`;
  if (paused) return "Paused. Merope is waiting for you.";
  return "Stopped.";
}

/** "Step 3/5 · Writing the message" */
export function stepText(s: Pick<TelemetryState, "step" | "of" | "label">): string {
  if (s.step && s.of && s.label) return `Step ${s.step}/${s.of} · ${s.label}`;
  return s.label ?? "";
}

export function reduceTelemetry(s: TelemetryState, method: string, p: Record<string, unknown>): TelemetryState {
  switch (method) {
    case "halo.state": {
      const st = p.state as HaloState;
      if (!HALO_STATES.includes(st)) return s;
      // A fresh task starts: drop the previous run's cards and summary.
      const fresh = !s.active && st !== "idle";
      const base: TelemetryState = fresh ? { ...s, cards: [], summary: undefined, step: undefined, of: undefined, label: undefined, tier: undefined } : s;
      return { ...base, haloState: st, reason: str(p.reason), active: st === "idle" ? false : true };
    }
    case "halo.geometry": {
      const rect = p.rect as EHaloGeometry["rect"] | undefined;
      if (!rect || num(rect.w) === undefined) return s;
      return { ...s, geometry: { window: (p.window ?? {}) as EHaloGeometry["window"], rect, dpi: num(p.dpi) ?? 1 } };
    }
    case "tier.step": {
      if (!isTier(p.tier)) return s;
      const step = num(p.step);
      const of = num(p.of);
      const label = str(p.label) ?? "";
      const next: TelemetryState = {
        ...s,
        active: true,
        tier: p.tier,
        step,
        of,
        label,
        haloState: s.haloState === "idle" || s.haloState === "observing" ? "executing" : s.haloState,
      };
      return addCard(next, { kind: "step", tier: p.tier, title: stepText({ step, of, label }), detail: p });
    }
    case "tier.escalated": {
      if (!isTier(p.from) || !isTier(p.to)) return s;
      return addCard({ ...s, tier: p.to }, { kind: "escalated", tier: p.to, title: `Escalated T${p.from}→T${p.to}: ${str(p.reason) ?? "no reason given"}`, detail: p });
    }
    case "tier.verified": {
      const ok = p.ok === true;
      const how = str(p.how);
      const title = ok ? `Verified ✓${how ? ` · ${how}` : ""}` : `Not confirmed ✗${how ? ` · ${how}` : ""}`;
      return addCard(s, { kind: "verified", ok, title, detail: p });
    }
    case "gate.confirm_request": {
      const gate_id = str(p.gate_id);
      const action = str(p.action);
      const risk = p.risk;
      if (!gate_id || !action || (risk !== "external" && risk !== "destructive" && risk !== "secret")) return s;
      const next: TelemetryState = { ...s, active: true, gate: { gate_id, action, risk, detail: p.detail }, haloState: "paused", reason: "Waiting for your OK" };
      return addCard(next, { kind: "gate", title: `Waiting for your OK: ${action}`, detail: p });
    }
    case "gate.confirm_reply": {
      if (!s.gate || p.gate_id !== s.gate.gate_id) return s;
      const ok = p.ok === true;
      return addCard({ ...s, gate: null, haloState: ok ? "executing" : s.haloState }, { kind: "gate", ok, title: ok ? "You allowed it" : "You said no", detail: p });
    }
    case "mutex.preempted": {
      const cause = str(p.cause);
      const title = cause === "esc" ? "Stopped with Esc" : "You took over · Merope paused";
      return addCard({ ...s, haloState: "paused", reason: title }, { kind: "yield", title, detail: p });
    }
    case "mutex.killed":
      return addCard({ ...s, haloState: "error", gate: null }, { kind: "error", title: "Stopped. Merope let go of the mouse and keys.", detail: p });
    case "task.finished": {
      const ok = p.ok === true;
      const summary = finishedSummary(ok, p.tier, str(p.error), p.paused === true);
      return addCard(
        { ...s, active: false, gate: null, summary, haloState: ok ? "idle" : "error" },
        { kind: ok ? "done" : "error", ok, title: summary, detail: p },
      );
    }
    default:
      return s;
  }
}
