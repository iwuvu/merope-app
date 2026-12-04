import { motion } from "motion/react";
import type { CSSProperties } from "react";
import type { HaloState } from "@/rpc/types";
import { haloCssVars, haloVisual } from "./haloStyle";

/** The glowing perimeter. Fills its positioned parent, inset by `pad` CSS px (room for the outer glow). */
export function HaloFrame({ state, reducedMotion, pad = 0 }: { state: HaloState; reducedMotion: boolean; pad?: number }) {
  const v = haloVisual(state, reducedMotion);
  const vars = haloCssVars(v) as CSSProperties;
  return (
    <motion.div
      aria-hidden
      data-halo-state={state}
      className="pointer-events-none absolute"
      style={{ inset: pad, willChange: "opacity" }}
      initial={{ opacity: 0 }}
      animate={{ opacity: v.opacity }}
      transition={{ duration: reducedMotion ? 0 : 0.35, ease: "easeOut" }}
    >
      {/* key: restart the CSS animation when the state changes */}
      <div key={state} className="halo-frame" style={{ ...vars, inset: 0, animation: v.animation }}>
        <div className="halo-glow" />
        <div className="halo-ring">
          <div className="halo-ring-fill" style={{ opacity: v.sweep ? 0.45 : 1 }} />
          {v.sweep && <div className="halo-sweep" />}
        </div>
      </div>
    </motion.div>
  );
}
