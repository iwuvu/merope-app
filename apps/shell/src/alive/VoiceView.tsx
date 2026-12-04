import { statusWords } from "@/face/faceMachine";
import { resolveSister } from "@/face/sisters";
import { usePrefersReducedMotion } from "@/rpc/react";
import { FaceSlot } from "./FaceSlot";
import { VoiceOrb } from "./VoiceOrb";
import { useAlive, useAliveDemo, useDocumentVisible } from "./react";

/** Voice: the ElevenLabs orb breathes with your mic and her voice; Merope's face sits small on top. */
export function VoiceView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const reduced = usePrefersReducedMotion();
  const visible = useDocumentVisible();
  const who = resolveSister(s.sister);
  return (
    <div className="flex h-full flex-col items-center bg-[radial-gradient(ellipse_at_50%_30%,#151a44_0%,#09090b_65%)] px-6 pt-8 pb-10">
      <div className="flex items-center gap-3">
        <FaceSlot box={30} state={s.state} sister={s.sister} signals={store.signals} beat={s.word} />
        <div>
          <div className="text-[14px] leading-5 font-semibold text-core">{who.name}</div>
          <div className="text-[12px] leading-4 text-mist/60" aria-live="polite">
            {statusWords(s.state, { name: who.name })}
          </div>
        </div>
      </div>
      <div className="my-auto">
        <VoiceOrb state={s.state} signals={store.signals} size={248} paused={!visible || reduced} />
      </div>
      <div className="h-6 text-center text-[15px] text-mist/80">{s.state === "speaking" && s.word ? s.word : ""}</div>
    </div>
  );
}
