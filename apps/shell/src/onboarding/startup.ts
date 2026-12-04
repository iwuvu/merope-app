import { getVersion } from "@tauri-apps/api/app";
import { inTauri, invokeSafe } from "@/lib/tauri";
import pkg from "../../package.json";
import { onboardingGate, readLastSeen } from "./versionGate";

export async function appVersion(): Promise<string> {
  if (inTauri()) {
    try {
      return await getVersion();
    } catch {
      /* fall through */
    }
  }
  return pkg.version;
}

/** The hub calls this at startup: open onboarding on first run or after a version change. */
export async function maybeShowOnboarding(): Promise<void> {
  const v = await appVersion();
  if (onboardingGate(readLastSeen(localStorage), v).show) await invokeSafe("show_window", { label: "onboarding" });
}
