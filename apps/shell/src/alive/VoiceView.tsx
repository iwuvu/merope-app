import { statusWords } from "@/face/faceMachine";
import { resolveSister } from "@/face/sisters";
import { hexToRgb } from "@/face/tint";
import { usePrefersReducedMotion } from "@/rpc/react";
import { VoiceOrb } from "./VoiceOrb";
import { useAlive, useAliveDemo, useDocumentVisible } from "./react";
import { useViewport, voiceFit } from "./fit";

/**
 * Voice (section 7): a dark disc (~88% of the small transparent window) with a 1 px inner border and a soft
 * glow in her accent. The orb sits in the disc's upper part; one caption line in its lower part, never on
 * the orb. Sized from the window, never from fixed px.
 */
export function VoiceView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const reduced = usePrefersReducedMotion();
  const visible = useDocumentVisible();
  const fit = voiceFit(useViewport());
  const [r, g, b] = hexToRgb(resolveSister(s.sister).color).map((c) => Math.round(c * 255));
  const caption = statusWords(s.state);
  return (
    <div className="grid h-full place-items-center">
      <div
        className="relative flex flex-col items-center rounded-full"
        style={{
          width: fit.disc,
          height: fit.disc,
          paddingTop: Math.round(fit.disc * 0.1),
          background: "rgba(9, 9, 11, 0.92)",
          boxShadow: `inset 0 0 0 1px rgba(255,255,255,0.08), 0 0 ${Math.round(fit.disc * 0.05)}px rgba(${r},${g},${b},0.28)`,
        }}
      >
        <VoiceOrb state={s.state} signals={store.signals} size={fit.orb} paused={!visible || reduced} />
        <div
          className="mt-auto max-w-[62%] truncate text-center leading-[1.5] text-mist/80"
          style={{ fontSize: fit.caption, marginBottom: Math.round(fit.disc * 0.1) }}
          aria-live="polite"
        >
          {caption}
        </div>
      </div>
    </div>
  );
}
