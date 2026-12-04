import { emitTo } from "@tauri-apps/api/event";
import { inTauri, invokeSafe } from "@/lib/tauri";
import type { PaletteAction } from "@/rpc/types";

/** Shell-only actions appended to the Orchestrator's list. */
export const LOCAL_ACTIONS: PaletteAction[] = [{ action_id: "shell.quit", verb: "Quit", label: "Merope", shortcut: null, tier_badge: null, group: "Merope" }];

/** Actions the shell answers itself (opening its own windows, quitting). */
export async function runLocal(a: PaletteAction): Promise<boolean> {
  if (a.action_id === "shell.quit") {
    await invokeSafe("quit");
    return true;
  }
  if (a.action_id !== "merope.whats_new" && a.action_id !== "merope.preflight") return false;
  await invokeSafe("show_window", { label: "onboarding" });
  if (inTauri()) {
    await emitTo("onboarding", "merope:onboarding-goto", a.action_id === "merope.preflight" ? 1 : 2);
  }
  return true;
}
