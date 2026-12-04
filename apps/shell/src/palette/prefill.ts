/** Actions that need the user's words ("Make a team for…") open the Ask bar with the start already typed. */
import { invoke } from "@tauri-apps/api/core";
import { emitTo } from "@tauri-apps/api/event";
import { inTauri } from "@/lib/tauri";
import type { PaletteAction } from "@/rpc/types";

/** Tauri event the `ask` window listens to (src/alive/AskView.tsx). Payload: the text to put in the composer. */
export const ASK_PREFILL_EVENT = "merope:ask-prefill";

/**
 * Show the Ask bar and type `text` into it. False when there is no Ask bar window (the standalone shell, a browser):
 * the palette then keeps the text in its own input, where Enter asks Merope.
 */
export async function openAskPrefilled(text: string): Promise<boolean> {
  if (!inTauri()) return false;
  try {
    await invoke("show_window", { label: "ask" });
    await emitTo("ask", ASK_PREFILL_EVENT, text);
    return true;
  } catch {
    return false;
  }
}

/** The prefill action whose start the query is (the palette then offers only "Ask"). */
export function prefillOf(actions: PaletteAction[], query: string): PaletteAction | undefined {
  const q = query.trimStart().toLowerCase();
  return actions.find((a) => a.prefill && q.startsWith(a.prefill.trim().toLowerCase()));
}

/** What the details drawer shows for an action: its spec, never in the main row (CLAUDE.md §3.4). */
export function actionSpec(a: PaletteAction): Record<string, unknown> {
  const { action_id, feature, since, tier_badge, shortcut, step, prompt, prefill, params } = a;
  return Object.fromEntries(Object.entries({ action_id, feature, since, tier_badge, shortcut, step, prompt, prefill, params }).filter(([, v]) => v !== undefined && v !== null));
}
