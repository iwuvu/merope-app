/**
 * Merope's face: the "AI Orb Mascot" Rive rig (aln.omrv, CC BY 4.0; see merope/assets/CREDITS.md), wired to the
 * one state machine. Code only sets the rig's view-model inputs and moves its container:
 *  - state → typingBoolean / loadingBoolean / correct / wrong / jump (see faceMachine.ts);
 *  - mic / amp → container scale; cursor → container drifts toward it (≤ 4 px); state change → a short pop;
 *  - sister → the ring is recoloured with an SVG duotone filter (the rig has no colour property);
 *  - hidden document → Rive paused and no rAF (idle CPU ~0%); reduced motion → no drift, no scale.
 */
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Fit, Layout, RuntimeLoader, useRive } from "@rive-app/react-canvas";
import riveWasmUrl from "@rive-app/canvas/rive.wasm?url";
import type { FaceStateName } from "@/rpc/types";
import { usePrefersReducedMotion } from "@/rpc/react";
import { useDocumentVisible } from "@/alive/react";
import type { Signals } from "@/alive/store";
import { cn } from "@/lib/utils";
import { faceMotion, glowFor, riveInputsFor, VM } from "./faceMachine";
import { resolveSister } from "./sisters";
import { duotoneTable } from "./tint";

// Bundle the runtime: the app works offline, never from a CDN.
RuntimeLoader.setWasmUrl(riveWasmUrl);
RuntimeLoader.setWasmFallbackUrl(null);

export const ORB_SRC = `${import.meta.env.BASE_URL}rive/merope-orb.riv`;
const LAYOUT = new Layout({ fit: Fit.Contain });
/** Length of the rig's opening "Reveal" animation. */
const REVEAL_MS = 1200;

export interface MeropeFaceProps {
  /** Canvas size in CSS px. The orb fills about 40% of it; the rest is room for glow and the jump. */
  size: number;
  state: FaceStateName;
  /** Sister key or name; empty = Merope. Sets the ring colour. */
  sister?: string | null;
  /** Live signals (read every frame, never through React). */
  signals?: Signals;
  /** You are typing to her: show the typing dots whatever the state. */
  typing?: boolean;
  /** Any value; each change gives a small bob (a spoken word, a keystroke). */
  beat?: unknown;
  /** Render one frame and stop (idle sisters in the dock). */
  still?: boolean;
  className?: string;
  title?: string;
}

const NO_SIGNALS: Signals = { mic: 0, amp: 0, cursor: null };

export function MeropeFace({ size, state, sister, signals = NO_SIGNALS, typing = false, beat, still = false, className, title }: MeropeFaceProps) {
  const reduced = usePrefersReducedMotion();
  const visible = useDocumentVisible();
  const filterId = `tint-${useId().replace(/[^a-zA-Z0-9_-]/g, "")}`;
  const color = resolveSister(sister).color;
  const table = useMemo(() => duotoneTable(color), [color]);
  const glow = glowFor(state);

  const { rive: riveLoaded, RiveComponent } = useRive({ src: ORB_SRC, stateMachine: "State Machine 1", autoplay: true, autoBind: true, layout: LAYOUT });
  // The rig opens with a short reveal; inputs set during it leave the orb off-centre, so wire them after it.
  const [rive, setRive] = useState<typeof riveLoaded>(null);
  useEffect(() => {
    if (!riveLoaded) return;
    const h = window.setTimeout(() => setRive(riveLoaded), REVEAL_MS);
    return () => window.clearTimeout(h);
  }, [riveLoaded]);

  // ── state → view-model inputs (set directly, within a frame of the event) ──
  const inputs = riveInputsFor(state);
  useEffect(() => {
    const vm = rive?.viewModelInstance;
    if (!vm) return;
    const b = (name: string, v: boolean) => {
      const p = vm.boolean(name);
      if (p && p.value !== v) p.value = v;
    };
    b(VM.typing, inputs.typing || typing);
    b(VM.loading, inputs.loading);
  }, [rive, inputs.typing, inputs.loading, typing]);

  useEffect(() => {
    const vm = rive?.viewModelInstance;
    if (!vm) return;
    const fire = (name: string) => vm.trigger(name)?.trigger();
    if (inputs.enter) fire(VM[inputs.enter]);
    if (!inputs.repeat || reduced || !visible) return;
    const { trigger, everyMs } = inputs.repeat;
    const h = window.setInterval(() => fire(VM[trigger]), everyMs);
    return () => window.clearInterval(h);
    // inputs.* derive from state; re-run on state change only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rive, state, reduced, visible]);

  // ── pause when hidden / still ──
  useEffect(() => {
    if (!rive) return;
    if (!visible) rive.pause();
    else if (still) {
      // Let the rig settle into its idle pose, then stop repainting.
      rive.play();
      const h = window.setTimeout(() => rive.pause(), 900);
      return () => window.clearTimeout(h);
    } else rive.play();
  }, [rive, visible, still]);

  // ── one rAF loop: pop, mic/amp scale, cursor drift, sleeping breathe ──
  const boxRef = useRef<HTMLDivElement>(null);
  const changedAt = useRef(-Infinity);
  const beatAt = useRef(-Infinity);
  const live = useRef({ state, reduced });
  useLayoutEffect(() => {
    live.current = { state, reduced };
  }, [state, reduced]);
  useEffect(() => {
    changedAt.current = performance.now();
  }, [state, sister]);
  useEffect(() => {
    if (beat !== undefined) beatAt.current = performance.now();
  }, [beat]);

  const pointer = useRef<{ x: number; y: number } | null>(null);
  useEffect(() => {
    const on = (e: PointerEvent) => (pointer.current = { x: e.clientX, y: e.clientY });
    window.addEventListener("pointermove", on, { passive: true });
    return () => window.removeEventListener("pointermove", on);
  }, []);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const paint = (now: number) => {
      const { state: st, reduced: rd } = live.current;
      const r = el.getBoundingClientRect();
      const cx = r.left + r.width / 2;
      const cy = r.top + r.height / 2;
      let cursor: { dx: number; dy: number } | null = null;
      if (signals.cursor && typeof screen !== "undefined") {
        cursor = { dx: signals.cursor.x * screen.width - (window.screenX + cx), dy: signals.cursor.y * screen.height - (window.screenY + cy) };
      } else if (pointer.current) {
        cursor = { dx: pointer.current.x - cx, dy: pointer.current.y - cy };
      }
      const m = faceMotion({ state: st, mic: signals.mic, amp: signals.amp, cursor, sinceChange: now - changedAt.current, sinceBeat: now - beatAt.current, now, reduced: rd });
      el.style.transform = `translate3d(${m.x.toFixed(2)}px, ${m.y.toFixed(2)}px, 0) scale(${m.scale.toFixed(4)})`;
      el.style.opacity = String(m.opacity);
    };
    if (!visible || reduced || still) {
      paint(performance.now());
      return;
    }
    let raf = 0;
    const loop = (now: number) => {
      paint(now);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [visible, reduced, still, signals]);

  return (
    <div
      className={cn("merope-face relative shrink-0", className)}
      style={{ width: size, height: size }}
      data-state={state}
      data-glow={glow}
      data-sister={resolveSister(sister).key}
      role="img"
      aria-label={title ?? `${resolveSister(sister).name}: ${state.replace(/_/g, " ")}`}
    >
      <svg width="0" height="0" className="absolute" aria-hidden focusable="false">
        <filter id={filterId} colorInterpolationFilters="sRGB">
          <feColorMatrix type="saturate" values="0" />
          <feComponentTransfer>
            <feFuncR type="table" tableValues={table.r} />
            <feFuncG type="table" tableValues={table.g} />
            <feFuncB type="table" tableValues={table.b} />
          </feComponentTransfer>
        </filter>
      </svg>
      <div className="merope-face-glow" style={{ ["--face-color" as string]: color }} />
      <div ref={boxRef} className="absolute inset-0 will-change-transform">
        {/* The tint goes on the wrapper: RiveComponent does not forward `style` to its canvas. */}
        <div className="size-full" style={{ filter: `url(#${filterId})` }}>
          <RiveComponent className="size-full" />
        </div>
      </div>
    </div>
  );
}
