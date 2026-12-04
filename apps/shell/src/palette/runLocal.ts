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
  const checks = a.action_id === "merope.preflight" || a.action_id === "merope.mac_permissions";
  if (a.action_id !== "merope.whats_new" && !checks) return false;
  await invokeSafe("show_window", { label: "onboarding" });
  if (inTauri()) {
    await emitTo("onboarding", "merope:onboarding-goto", checks ? 1 : 2);
  }
  // The Mac check still goes to the Orchestrator too: the halo pill shows its step and it re-runs the checks.
  return a.action_id !== "merope.mac_permissions";
}
