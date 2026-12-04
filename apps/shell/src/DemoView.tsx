import { useEffect, useState } from "react";
import { Command as CommandIcon, Play, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { CommandDialog } from "@/components/ui/command";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { useConnection, usePrefersReducedMotion, useTelemetry } from "@/rpc/react";
import { PROMPT_SEND } from "@/rpc/types";
import { HaloFrame } from "@/halo/HaloFrame";
import { Pill } from "@/pill/Pill";
import { useGate } from "@/pill/useGate";
import { PaletteBody } from "@/palette/PaletteBody";
import { usePalette } from "@/palette/usePalette";
import { OnboardingView } from "@/onboarding/OnboardingView";

/**
 * Browser-only page (vite dev, `?mock=1`): every shell surface on one screen against the mock Orchestrator,
 * with a fake app window standing in for the target. Not used inside Tauri.
 */
export function DemoView() {
  const conn = useConnection();
  const [t, dispatch] = useTelemetry();
  const reduced = usePrefersReducedMotion();
  const onGate = useGate(conn.client, dispatch);
  const palette = usePalette(conn.client);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [onboardingOpen, setOnboardingOpen] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((o) => !o);
      }
      if (e.key === "Escape" && t.active) void conn.client.request("task.abort").catch(() => {});
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [conn.client, t.active]);

  return (
    <div className="relative h-full overflow-hidden bg-[radial-gradient(ellipse_at_top,#151a44_0%,#09090b_60%)]">
      <div className="absolute top-4 left-4 flex items-center gap-2">
        <Sparkles className="size-4 text-starlight" />
        <span className="text-[13px] font-semibold">Merope shell · demo</span>
        <span className="rounded-full border border-white/10 px-2 text-[10.5px] text-mist/60">{conn.mode}</span>
      </div>
      <div className="absolute top-3 right-4 flex gap-2">
        <Button size="sm" variant="secondary" onClick={() => void conn.client.request("palette.run", { action_id: PROMPT_SEND, params: { text: "Send “On my way” to Sam on WhatsApp" } })}>
          <Play /> Run demo task
        </Button>
        <Button size="sm" variant="outline" onClick={() => setPaletteOpen(true)}>
          <CommandIcon /> Palette <kbd className="text-[10px] text-mist/60">Ctrl/⌘K</kbd>
        </Button>
        <Button size="sm" variant="outline" onClick={() => setOnboardingOpen(true)}>
          Onboarding
        </Button>
      </div>

      {/* Fake target window */}
      <div className="absolute inset-x-[12%] top-[14%] bottom-[10%]">
        <div className="absolute inset-0 rounded-[14px] border border-black/40 bg-[#ECE6FF] shadow-2xl">
          <div className="flex h-9 items-center gap-2 rounded-t-[14px] bg-[#dcd4f5] px-3 text-[12px] text-[#1C1E24]">WhatsApp</div>
          <div className="p-6 text-[13px] text-[#1C1E24]/70">Sam · “are you coming?”</div>
        </div>
        <HaloFrame state={t.haloState} reducedMotion={reduced} />
        <div className="absolute top-2.5 left-1/2 -translate-x-1/2">
          <Pill t={t} onStop={() => void conn.client.request("task.abort").catch(() => {})} onGate={(ok) => t.gate && onGate(t.gate.gate_id, ok)} modeLabel={conn.mode} />
        </div>
      </div>

      <CommandDialog open={paletteOpen} onOpenChange={setPaletteOpen} title="Merope" description="Run an action or ask Merope" className="border-white/10 bg-[#111113] sm:max-w-[560px]" showCloseButton={false}>
        <PaletteBody
          {...palette}
          onRun={(a) => {
            setPaletteOpen(false);
            if (a.action_id === "merope.whats_new" || a.action_id === "merope.preflight") setOnboardingOpen(true);
            else void palette.run(a.action_id);
          }}
          onAsk={(text) => {
            setPaletteOpen(false);
            void palette.run(PROMPT_SEND, { text });
          }}
        />
      </CommandDialog>

      <Dialog open={onboardingOpen} onOpenChange={setOnboardingOpen}>
        <DialogContent className="h-[600px] max-w-[820px] border-0 bg-transparent p-0 sm:max-w-[820px]" showCloseButton={false}>
          <DialogTitle className="sr-only">Welcome to Merope</DialogTitle>
          <DialogDescription className="sr-only">Setup and what's new</DialogDescription>
          <OnboardingView onClose={() => setOnboardingOpen(false)} />
        </DialogContent>
      </Dialog>
    </div>
  );
}
