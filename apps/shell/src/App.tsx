import { useEffect, useState } from "react";
import { TooltipProvider } from "@/components/ui/tooltip";
import { connect, type Connection } from "@/rpc/connect";
import { RpcContext } from "@/rpc/react";
import { inTauri, invokeSafe, type ViewName } from "@/lib/tauri";
import { HaloView } from "@/halo/HaloView";
import { PillView } from "@/pill/PillView";
import { PaletteView } from "@/palette/PaletteView";
import { OnboardingView } from "@/onboarding/OnboardingView";
import { maybeShowOnboarding } from "@/onboarding/startup";
import { DemoView } from "@/DemoView";
import { IslandView } from "@/alive/IslandView";
import { AskView } from "@/alive/AskView";
import { ChatView } from "@/alive/ChatView";
import { VoiceView } from "@/alive/VoiceView";
import { BoxView } from "@/box/BoxView";

/**
 * Ctrl/Cmd+K inside any focused Merope window opens the palette. The *global* shortcut is
 * CommandOrControl+Shift+K (registered in Rust), so plain Ctrl+K is never stolen from other apps.
 */
function useLocalPaletteKey(view: ViewName) {
  useEffect(() => {
    if (!inTauri() || view === "halo") return;
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        void invokeSafe("toggle_palette");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [view]);
}

export function App({ view }: { view: ViewName }) {
  const [conn, setConn] = useState<Connection | null>(null);
  useLocalPaletteKey(view);

  useEffect(() => {
    let cancelled = false;
    void connect(view).then((x) => {
      if (cancelled) return;
      setConn(x);
      if (view === "pill") void maybeShowOnboarding();
    });
    return () => {
      cancelled = true;
    };
  }, [view]);

  if (!conn) return null;
  return (
    <RpcContext.Provider value={conn}>
      <TooltipProvider delayDuration={300}>
        {view === "halo" && <HaloView />}
        {view === "pill" && <PillView />}
        {view === "palette" && <PaletteView />}
        {view === "onboarding" && <OnboardingView />}
        {view === "demo" && <DemoView />}
        {view === "island" && <IslandView />}
        {view === "ask" && <AskView />}
        {view === "chat" && <ChatView />}
        {view === "voice" && <VoiceView />}
        {view === "box" && <BoxView />}
      </TooltipProvider>
    </RpcContext.Provider>
  );
}
