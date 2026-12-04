import { lazy, Suspense, useEffect, useRef } from "react";
import { orbAgentState, voiceOrbMotion } from "@/face/faceMachine";
import type { FaceStateName } from "@/rpc/types";
import type { Signals } from "./store";

// three.js is heavy: only the voice view loads it.
const Orb = lazy(() => import("@/components/elevenlabs/orb").then((m) => ({ default: m.Orb })));

/** BRAND.md: Indigo 2 → Starlight inside the shader; Night / Indigo glow; Star core at the centre. */
const RAMP: [string, string] = ["#232A66", "#9DB8FF"];

/**
 * Merope's voice orb: the ElevenLabs Orb softened into a glowing sphere. A radial sphere in BRAND colours
 * (Indigo rim, Starlight, Star core) carries the look; the shader is blurred and soft-light blended on top as a
 * slow moving texture, masked to a round falloff, with an outer glow.
 * Mic / voice level moves its scale and brightness by at most 6%; idle is calm.
 */
export function VoiceOrb({ state, signals, size = 248, paused }: { state: FaceStateName; signals: Signals; size?: number; paused: boolean }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const live = useRef(state);
  useEffect(() => {
    live.current = state;
  }, [state]);

  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const paint = (now: number) => {
      const m = voiceOrbMotion({ state: live.current, mic: signals.mic, amp: signals.amp, now, reduced: paused });
      el.style.transform = `scale(${m.scale.toFixed(4)})`;
      el.style.filter = `brightness(${m.brightness.toFixed(3)})`;
    };
    if (paused) {
      paint(0);
      return;
    }
    let raf = 0;
    const loop = (now: number) => {
      paint(now);
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [paused, signals]);

  const quiet = state === "idle" || state === "sleeping";
  return (
    <div className="relative" style={{ width: size, height: size }}>
      {/* outer glow */}
      <div
        className="pointer-events-none absolute -inset-[22%] rounded-full"
        style={{ background: "radial-gradient(circle, rgba(157,184,255,0.30) 0%, rgba(90,111,196,0.18) 40%, rgba(21,26,68,0) 70%)" }}
      />
      <div ref={boxRef} className="absolute inset-0 will-change-transform">
        <div
          className="absolute inset-0 overflow-hidden rounded-full"
          style={{
            // the sphere: Star core → Starlight → Indigo 2 → Indigo at the rim
            background: "radial-gradient(circle at 50% 42%, #F4F8FF 0%, #C9D6F5 14%, #9DB8FF 34%, #5A6FC4 56%, #232A66 76%, #151A44 100%)",
            maskImage: "radial-gradient(circle, #000 62%, transparent 71%)",
            WebkitMaskImage: "radial-gradient(circle, #000 62%, transparent 71%)",
          }}
        >
          {/* the moving texture: ElevenLabs' shader, blurred and blended softly into the sphere */}
          <div className="absolute -inset-[6%]" style={{ filter: "blur(16px)", opacity: 0.55, mixBlendMode: "soft-light" }}>
            <Suspense fallback={null}>
              <Orb
                className="size-full"
                colors={RAMP}
                inverted={false}
                agentState={orbAgentState(state)}
                volumeMode="manual"
                getInputVolume={() => (state === "listening" ? signals.mic * 0.6 : 0)}
                getOutputVolume={() => (state === "speaking" ? 0.2 + signals.amp * 0.5 : quiet ? 0.08 : 0.2)}
                paused={paused}
              />
            </Suspense>
          </div>
          {/* soft blue-white core */}
          <div
            className="pointer-events-none absolute inset-0"
            style={{ background: "radial-gradient(circle at 50% 42%, rgba(244,248,255,0.35) 0%, rgba(201,214,245,0.12) 20%, rgba(157,184,255,0) 42%)" }}
          />
        </div>
      </div>
    </div>
  );
}
