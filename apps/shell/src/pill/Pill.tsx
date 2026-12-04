import { AnimatePresence, motion } from "motion/react";
import { AlertTriangle, Check, ChevronDown, Hand, Octagon, ShieldQuestion, Sparkles, TrendingUp, X } from "lucide-react";
import { forwardRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { tierBadgeClass, TIER_NAMES } from "@/palette/filter";
import type { HaloState } from "@/rpc/types";
import { JsonDrawer } from "./JsonDrawer";
import { stepText, type CardKind, type TelemetryCard, type TelemetryState } from "./telemetry";

export const PILL_WIDTH = 440;

const STATE_DOT: Record<HaloState, string> = {
  idle: "bg-mist/40",
  observing: "bg-starlight",
  executing: "bg-sky-300",
  verifying: "bg-cyan-300",
  paused: "bg-amber-400",
  error: "bg-red-400",
};

const RISK_TEXT = { external: "Leaves your computer", destructive: "Can't be undone", secret: "Uses a secret" } as const;

export interface PillProps {
  t: TelemetryState;
  onStop: () => void;
  onGate: (ok: boolean) => void;
  modeLabel?: string | undefined;
  /** Always show (onboarding tour demo). */
  forceVisible?: boolean;
  idPrefix?: string;
}

/** The floating status pill: tier badge, plain-language step, Esc/Stop, 1-click gate, collapsible step cards. */
export const Pill = forwardRef<HTMLDivElement, PillProps>(function Pill({ t, onStop, onGate, modeLabel, forceVisible, idPrefix = "pill" }, ref) {
  const [open, setOpen] = useState(false);
  const visible = forceVisible || t.active || !!t.summary;
  const text = t.gate ? "Waiting for your OK" : t.active ? stepText(t) || t.reason || "Getting ready" : t.summary ?? "";

  return (
    <AnimatePresence>
      {visible && (
        <motion.div
          ref={ref}
          initial={{ opacity: 0, y: -8, scale: 0.98 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -8, scale: 0.98 }}
          transition={{ type: "spring", stiffness: 420, damping: 32 }}
          className="pointer-events-auto flex w-[440px] flex-col gap-1.5"
        >
          <Collapsible open={open} onOpenChange={setOpen}>
            <div
              className="flex h-10 items-center gap-2 rounded-full border border-white/10 bg-[#111113]/95 py-1 pr-1 pl-3 shadow-[0_8px_30px_rgba(0,0,0,0.55)] backdrop-blur"
              role="status"
              aria-live="polite"
            >
              <span className={cn("size-2 shrink-0 rounded-full", STATE_DOT[t.haloState])} />
              <Tooltip>
                <TooltipTrigger asChild>
                  <Badge id={`${idPrefix}-tier`} variant="outline" className={cn("h-5 rounded-full px-1.5 font-mono text-[10.5px]", tierBadgeClass(t.tier))}>
                    {t.tier ? `T${t.tier}` : "T–"}
                  </Badge>
                </TooltipTrigger>
                <TooltipContent side="bottom">{t.tier ? `Route: ${TIER_NAMES[t.tier]}` : "Route not chosen yet"}</TooltipContent>
              </Tooltip>
              <span id={`${idPrefix}-step`} className="min-w-0 flex-1 truncate text-[12.5px] text-core">
                {text}
              </span>
              {modeLabel && <span className="text-[10px] tracking-wide text-mist/50 uppercase">{modeLabel}</span>}
              <CollapsibleTrigger asChild>
                <Button variant="ghost" size="icon" className="size-7 rounded-full text-mist/70" aria-label={open ? "Hide steps" : "Show steps"}>
                  <ChevronDown className={cn("transition-transform", open && "rotate-180")} />
                </Button>
              </CollapsibleTrigger>
              {t.active && (
                <Tooltip>
                  <TooltipTrigger asChild>
                    <Button id={`${idPrefix}-stop`} size="xs" variant="secondary" className="h-7 rounded-full border border-white/10 px-2.5" onClick={onStop}>
                      <kbd className="font-sans text-[10px] text-mist/60">Esc</kbd>
                      Stop
                    </Button>
                  </TooltipTrigger>
                  <TooltipContent side="bottom">Esc stops Merope at any time</TooltipContent>
                </Tooltip>
              )}
            </div>

            <AnimatePresence>
              {t.gate && (
                <motion.div
                  key={t.gate.gate_id}
                  initial={{ opacity: 0, y: -6 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -6 }}
                  className="mt-1.5 rounded-2xl border border-amber-400/30 bg-[#111113]/95 p-3 shadow-[0_8px_30px_rgba(0,0,0,0.55)]"
                >
                  <div className="flex items-start gap-2">
                    <ShieldQuestion className="mt-0.5 size-4 shrink-0 text-amber-300" />
                    <div className="min-w-0 flex-1">
                      <div className="text-[13px] font-medium text-core">{t.gate.action}</div>
                      <div className="mt-0.5 text-[11px] text-amber-200/80">{RISK_TEXT[t.gate.risk]}. Merope waits for your OK.</div>
                    </div>
                  </div>
                  <div className="mt-2.5 flex items-center gap-2">
                    <JsonDrawer value={t.gate.detail} />
                    <div className="ml-auto flex gap-2">
                      <Button size="sm" variant="outline" onClick={() => onGate(false)}>
                        <X /> Don't
                      </Button>
                      <Button size="sm" variant="gold" autoFocus onClick={() => onGate(true)}>
                        <Check /> Allow
                      </Button>
                    </div>
                  </div>
                </motion.div>
              )}
            </AnimatePresence>

            <CollapsibleContent>
              <div className="mt-1.5 max-h-64 overflow-y-auto rounded-2xl border border-white/10 bg-[#111113]/95 p-1.5 shadow-[0_8px_30px_rgba(0,0,0,0.55)]">
                {t.cards.length === 0 ? (
                  <div className="p-3 text-[12px] text-mist/60">No steps yet.</div>
                ) : (
                  <ul className="flex flex-col gap-1">
                    <AnimatePresence initial={false}>
                      {t.cards.map((c) => (
                        <motion.li key={c.id} layout initial={{ opacity: 0, y: -4 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0 }}>
                          <StepCard card={c} />
                        </motion.li>
                      ))}
                    </AnimatePresence>
                  </ul>
                )}
              </div>
            </CollapsibleContent>
          </Collapsible>
        </motion.div>
      )}
    </AnimatePresence>
  );
});

const CARD_ICON: Record<CardKind, typeof Check> = {
  step: Sparkles,
  verified: Check,
  escalated: TrendingUp,
  yield: Hand,
  gate: ShieldQuestion,
  done: Check,
  error: Octagon,
};

function StepCard({ card }: { card: TelemetryCard }) {
  const Icon = card.kind === "verified" && card.ok === false ? AlertTriangle : CARD_ICON[card.kind];
  const tone =
    card.kind === "error" || card.ok === false
      ? "text-red-300"
      : card.kind === "verified" || card.kind === "done"
        ? "text-emerald-300"
        : card.kind === "escalated" || card.kind === "yield" || card.kind === "gate"
          ? "text-amber-300"
          : "text-starlight";
  return (
    <div className="rounded-xl px-2.5 py-2 hover:bg-white/[0.03]">
      <div className="flex items-start gap-2">
        <Icon className={cn("mt-0.5 size-3.5 shrink-0", tone)} />
        <div className="min-w-0 flex-1 text-[12px] leading-snug text-core/90">{card.title}</div>
        {card.tier && (
          <Badge variant="outline" className={cn("h-4 rounded-full px-1 font-mono text-[9.5px]", tierBadgeClass(card.tier))}>
            T{card.tier}
          </Badge>
        )}
      </div>
      <div className="pl-5.5">
        <JsonDrawer value={card.detail} />
      </div>
    </div>
  );
}
