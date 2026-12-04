/** Thin, browser-safe wrappers: everything degrades to no-ops when the page runs outside Tauri (vite dev / tests). */
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWindow } from "@tauri-apps/api/window";
import { openUrl } from "@tauri-apps/plugin-opener";

/** `island` / `ask` / `chat` / `voice` are the alive views (one Tauri window each, or `?view=` in a browser). */
export type ViewName = "halo" | "pill" | "palette" | "onboarding" | "demo" | "island" | "ask" | "chat" | "voice" | "box";
const VIEWS: ViewName[] = ["halo", "pill", "palette", "onboarding", "demo", "island", "ask", "chat", "voice", "box"];

/** The window that owns the Orchestrator connection and relays it to the others. */
export const HUB_LABEL = "pill";

export function inTauri(): boolean {
  return typeof window !== "undefined" && "__TAURI_INTERNALS__" in window;
}

export function query(name: string): string | null {
  if (typeof window === "undefined") return null;
  return new URLSearchParams(window.location.search).get(name);
}

/** Window label in Tauri; `?view=` in a browser; otherwise the all-in-one demo page. */
export function currentView(): ViewName {
  const q = query("view") as ViewName | null;
  if (q && VIEWS.includes(q)) return q;
  if (inTauri()) {
    const label = getCurrentWindow().label as ViewName;
    if (VIEWS.includes(label)) return label;
  }
  return "demo";
}

export async function invokeSafe<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!inTauri()) return null;
  try {
    return await invoke<T>(cmd, args);
  } catch (e) {
    console.warn(`[tauri] ${cmd} failed:`, e);
    return null;
  }
}

export async function openExternal(url: string): Promise<void> {
  if (inTauri()) {
    try {
      await openUrl(url);
      return;
    } catch (e) {
      console.warn("[opener] failed:", e);
    }
  }
  window.open(url, "_blank", "noopener");
}

export function isMac(): boolean {
  return typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.userAgent);
}
