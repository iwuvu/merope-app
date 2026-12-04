import type { PreflightCheck } from "@/rpc/types";

/** Friendly names for preflight check ids (merope/preflight.py + Motor). Unknown ids are prettified. */
const LABELS: Record<string, string> = {
  "motor.daemon": "Merope's input helper is running",
  "os.supported": "Supported system",
  "os.microphone": "Microphone",
  "windows.dpi_per_monitor_v2": "Sharp on every monitor (per-monitor DPI)",
  "windows.uia": "Read app controls (UI Automation)",
  "windows.integrity": "Work with apps run as administrator",
  "macos.accessibility": "Accessibility (read and press controls)",
  "macos.screen_recording": "Screen Recording (see what's on screen)",
  "macos.input_monitoring": "Input Monitoring (notice your mouse and keys)",
  "macos.apple_events": "Automation (talk to other apps)",
  "tool.node": "Node.js 22.13 or newer (for app connectors)",
  "tool.uv": "uv (Python tools)",
  "tool.claude_cli": "Claude Code, signed in",
  "tool.gh": "GitHub CLI",
};

export function checkLabel(c: Pick<PreflightCheck, "check" | "label">): string {
  if (c.label) return c.label;
  if (LABELS[c.check]) return LABELS[c.check]!;
  const tail = c.check.split(".").slice(1).join(" ") || c.check;
  const words = tail.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** Checks for this OS: the platform's own ids plus cross-platform ones (motor/os/tool). */
export function platformPermission(id: string, mac: boolean): boolean {
  if (id.startsWith("windows.")) return !mac;
  if (id.startsWith("macos.")) return mac;
  return true;
}

export const GROUP_TITLES: Record<string, string> = { os: "This computer", merope: "Merope", toolchain: "Tools" };
