import { useState } from "react";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { statusWords } from "@/face/faceMachine";
import { FaceSlot } from "./FaceSlot";
import { Composer } from "./Composer";
import { MeropeRuntime } from "./runtime";
import { useAlive, useAliveDemo } from "./react";

/** Ask bar: a narrow composer with a small face that watches you type and reacts when you send. */
export function AskView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const [draft, setDraft] = useState("");
  const last = [...s.messages].reverse().find((m) => m.role !== "user");
  const thinking = s.state === "thinking";
  const line = thinking ? null : s.state === "speaking" || s.state === "done" ? last?.text : null;

  return (
    <MeropeRuntime s={s} store={store}>
      <div className="flex h-full items-start justify-center p-2.5">
        <div className="w-[620px] rounded-[18px] bg-[#111113] p-2 shadow-[0_16px_48px_#000a] ring-1 ring-white/[0.08]">
          <Composer
            autoFocus
            onTyping={setDraft}
            className="border-transparent bg-transparent"
            leading={
              <div className="self-center">
                <FaceSlot box={30} state={s.state} sister={s.sister} signals={store.signals} typing={draft.length > 0} beat={draft.length || s.word} />
              </div>
            }
          />
          {(thinking || line) && (
            <div className="border-t border-white/[0.06] px-3 pt-2 pb-1.5 text-[13px] leading-5">
              {thinking ? <Shimmer duration={1.6}>{statusWords("thinking")}</Shimmer> : <p className="line-clamp-2 text-mist/85">{line}</p>}
            </div>
          )}
        </div>
      </div>
    </MeropeRuntime>
  );
}
