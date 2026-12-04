import { driver, type DriveStep } from "driver.js";
import "driver.js/dist/driver.css";

/** Step 4: driver.js spotlight over the demo pill and palette rendered in the onboarding window. */
export const TOUR_STEPS: DriveStep[] = [
  {
    element: "#tour-pill",
    popover: { title: "The status pill", description: "When Merope works in a window, this pill sits at its top and the window gets a soft halo." },
  },
  {
    element: "#tour-pill-tier",
    popover: { title: "The route", description: "T1 is an app API or CLI, T2 an MCP server, T3 the accessibility tree, T4 vision. Merope always tries the surest route first." },
  },
  {
    element: "#tour-pill-step",
    popover: { title: "What she is doing", description: "One plain sentence per step. Open the arrow for the step list; raw details stay folded away." },
  },
  {
    element: "#tour-pill-stop",
    popover: { title: "Esc stops everything", description: "Press Esc or Stop at any time. If you move the mouse or type, she pauses on her own." },
  },
  {
    element: "#tour-palette",
    popover: { title: "The command palette", description: "Press Ctrl+Shift+K (Cmd+Shift+K on a Mac) anywhere, or Ctrl/Cmd+K in a Merope window. Type a verb: Send, Write, Record…" },
  },
];

export function startTour(onDone: () => void) {
  const d = driver({
    showProgress: true,
    animate: !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches,
    popoverClass: "merope-tour",
    overlayColor: "#000",
    overlayOpacity: 0.6,
    stagePadding: 6,
    stageRadius: 12,
    nextBtnText: "Next",
    prevBtnText: "Back",
    doneBtnText: "Got it",
    steps: TOUR_STEPS,
    onDestroyed: onDone,
  });
  d.drive();
  return d;
}
