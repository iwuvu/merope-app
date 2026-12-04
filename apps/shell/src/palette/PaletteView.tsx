import { useEffect } from "react";
import { Command } from "@/components/ui/command";
import { useConnection } from "@/rpc/react";
import { invokeSafe } from "@/lib/tauri";
import { PROMPT_SEND } from "@/rpc/types";
import { PaletteBody } from "./PaletteBody";
import { usePalette } from "./usePalette";
import { LOCAL_ACTIONS, runLocal } from "./runLocal";
import { openAskPrefilled } from "./prefill";

/** `palette` window: toggled by CommandOrControl+Shift+K (global) or Ctrl/Cmd+K inside Merope windows. */
export function PaletteView() {
  const { client } = useConnection();
  const p = usePalette(client);
  const { refresh } = p;
  const hide = () => void invokeSafe("hide_window", { label: "palette" });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && hide();
    const onFocus = () => refresh();
    window.addEventListener("keydown", onKey);
    window.addEventListener("focus", onFocus);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("focus", onFocus);
    };
  }, [refresh]);

  return (
    <div className="h-full w-full p-2">
      <Command shouldFilter={false} loop className="rounded-2xl border border-white/10 bg-[#111113] shadow-[0_20px_60px_rgba(0,0,0,0.6)]">
        <PaletteBody
          {...p}
          actions={[...p.actions, ...LOCAL_ACTIONS]}
          onRun={(a) => {
            hide();
            void runLocal(a).then((local) => !local && p.run(a.action_id));
          }}
          onPrefill={async (a) => {
            const shown = await openAskPrefilled(a.prefill ?? "");
            if (shown) hide();
            return shown;
          }}
          onAsk={(text) => {
            hide();
            void p.run(PROMPT_SEND, { text });
          }}
        />
      </Command>
    </div>
  );
}
