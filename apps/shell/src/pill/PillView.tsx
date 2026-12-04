import { useCallback, useEffect, useRef } from "react";
import { listen } from "@tauri-apps/api/event";
import { getCurrentWindow, PhysicalPosition } from "@tauri-apps/api/window";
import { useConnection, useTelemetry } from "@/rpc/react";
import { inTauri, invokeSafe } from "@/lib/tauri";
import { pillWindowPos } from "@/halo/geometry";
import { Pill, PILL_WIDTH } from "./Pill";
import { useGate } from "./useGate";

/**
 * `pill` window. Also the hub: it owns the Orchestrator link, shows/hides the overlay windows with the task,
 * and handles the Esc kill-switch. Clickable only over the pill itself: Rust polls the cursor every ~100 ms
 * and toggles ignore-cursor-events using the hit rect reported here.
 */
export function PillView() {
  const conn = useConnection();
  const [t, dispatch] = useTelemetry();
  const ref = useRef<HTMLDivElement>(null);
  const onGate = useGate(conn.client, dispatch);

  // `task.abort` (no params): the Orchestrator aborts the router, which kills the Motor mutex.
  const abort = useCallback(() => {
    conn.client.request("task.abort").catch((e) => console.warn("[pill] abort failed", e));
  }, [conn.client]);

  // Overlay visibility + Esc global shortcut follow the task (Rust registers Esc only while active).
  const showing = t.active || !!t.gate;
  useEffect(() => {
    if (showing) {
      void invokeSafe("set_task_active", { active: true });
      return;
    }
    // Leave the summary up briefly, then hide halo + pill.
    const h = setTimeout(() => void invokeSafe("set_task_active", { active: false }), t.summary ? 2600 : 600);
    return () => clearTimeout(h);
  }, [showing, t.summary]);

  useEffect(() => {
    if (!inTauri()) return;
    let un: (() => void) | undefined;
    let disposed = false;
    void listen("merope:abort", () => abort()).then((u) => (disposed ? u() : (un = u)));
    return () => {
      disposed = true;
      un?.();
    };
  }, [abort]);

  // Follow the target window: top-centre, just inside its top edge.
  const geo = t.geometry;
  useEffect(() => {
    if (!inTauri() || !geo) return;
    const p = pillWindowPos(geo.rect, geo.dpi, PILL_WIDTH + 16);
    void getCurrentWindow().setPosition(new PhysicalPosition(p.x, p.y));
  }, [geo]);

  // Report the pill's hit rect (CSS px within the window) for the Rust cursor poll.
  useEffect(() => {
    if (!inTauri()) return;
    let last = "";
    const report = () => {
      const el = ref.current;
      const r = el?.getBoundingClientRect();
      const rect = r && r.width > 0 ? { x: r.x, y: r.y, w: r.width, h: r.height } : { x: 0, y: 0, w: 0, h: 0 };
      const key = JSON.stringify(rect);
      if (key === last) return;
      last = key;
      void invokeSafe("pill_set_hit_rect", { rect });
    };
    const ro = new ResizeObserver(report);
    const id = setInterval(report, 250); // catches motion layout changes ResizeObserver misses
    if (ref.current) ro.observe(ref.current);
    report();
    return () => {
      ro.disconnect();
      clearInterval(id);
    };
  });

  return (
    <div className="flex h-full w-full justify-center p-2">
      <Pill ref={ref} t={t} onStop={abort} onGate={(ok) => t.gate && onGate(t.gate.gate_id, ok)} modeLabel={conn.mode === "mock" ? "demo" : undefined} />
    </div>
  );
}
