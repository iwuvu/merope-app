import { useEffect, useState } from "react";
import { listen } from "@tauri-apps/api/event";
import { inTauri } from "@/lib/tauri";
import { ASK_PREFILL_EVENT } from "@/palette/prefill";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { statusWords } from "@/face/faceMachine";
import { FaceSlot } from "./FaceSlot";
import { Composer } from "./Composer";
import { MeropeRuntime } from "./runtime";
import { useAlive, useAliveDemo } from "./react";
import { edge, useViewport } from "./fit";

/** Ask bar: a narrow composer with a small face that watches you type and reacts when you send. */
export function AskView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const [draft, setDraft] = useState("");
  const [prefill, setPrefill] = useState<{ text: string } | null>(null);
  useEffect(() => {
    if (!inTauri()) return;
    const off = listen<string>(ASK_PREFILL_EVENT, (e) => {
      const text = typeof e.payload === "string" ? e.payload : "";
      setPrefill({ text });
      setDraft(text);
    });
    return () => void off.then((f) => f());
  }, []);
  const pad = edge(useViewport());
  const last = [...s.messages].reverse().find((m) => m.role !== "user");
  const thinking = s.state === "thinking";
  const line = thinking ? null : s.state === "speaking" || s.state === "done" ? last?.text : null;

  return (
    <MeropeRuntime s={s} store={store} prefill={prefill}>
      <div className="flex h-full items-start justify-center" style={{ padding: pad }}>
        <div className="alive-card w-full p-1.5">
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
