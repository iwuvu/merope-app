import { useEffect } from "react";
import { getCurrentWindow, PhysicalPosition, PhysicalSize } from "@tauri-apps/api/window";
import { useTelemetry, usePrefersReducedMotion } from "@/rpc/react";
import { inTauri } from "@/lib/tauri";
import { HaloFrame } from "./HaloFrame";
import { HALO_PAD_CSS, haloWindowRect } from "./geometry";

/**
 * `halo` window: transparent, undecorated, always-on-top, skip-taskbar, never focused and fully click-through.
 * Follows `halo.geometry` (physical px) so it frames the target window on any monitor / DPI.
 */
export function HaloView() {
  const [t] = useTelemetry();
  const reduced = usePrefersReducedMotion();

  useEffect(() => {
    if (!inTauri()) return;
    void getCurrentWindow().setIgnoreCursorEvents(true);
  }, []);

  const geo = t.geometry;
  useEffect(() => {
    if (!inTauri() || !geo) return;
    const r = haloWindowRect(geo.rect, geo.dpi);
    const w = getCurrentWindow();
    void (async () => {
      await w.setPosition(new PhysicalPosition(r.x, r.y));
      await w.setSize(new PhysicalSize(r.w, r.h));
    })();
  }, [geo]);

  return (
    <div className="fixed inset-0">
      <HaloFrame state={t.haloState} reducedMotion={reduced} pad={HALO_PAD_CSS} />
    </div>
  );
}
