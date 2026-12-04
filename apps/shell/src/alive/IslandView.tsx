import { statusWords } from "@/face/faceMachine";
import { resolveSister } from "@/face/sisters";
import { FaceSlot } from "./FaceSlot";
import { SisterDock } from "./SisterDock";
import { useAlive, useAliveDemo } from "./react";

/** Island: Merope's face, one status line in human words, and the sister dock. */
export function IslandView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const who = resolveSister(s.sister);
  const job = s.jobs.find((j) => resolveSister(j.sister).key === who.key && j.status === "working") ?? s.jobs.find((j) => j.status === "working");
  // The name is already above the line, so the line itself never repeats it.
  const working = s.state === "working" && job;
  const words = working ? job.title : statusWords(s.state);
  const sub = working ? "Working on it" : s.state === "speaking" && s.word ? s.word : s.state === "waiting_for_you" ? "Open the chat to answer" : null;

  return (
    <div className="flex h-full items-center justify-center p-6">
      <div className="w-[340px] rounded-[18px] border border-white/[0.08] bg-[#111113] px-5 pt-5 pb-4 shadow-[0_16px_48px_#000a]">
        <div className="flex items-center gap-4">
          <div className="merope-orb-frame grid size-[76px] shrink-0 place-items-center">
            <FaceSlot box={52} state={s.state} sister={s.sister} signals={store.signals} beat={s.word} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[12px] font-semibold tracking-wide" style={{ color: who.color }}>
              {who.name}
            </div>
            <div className="line-clamp-2 text-[15px] leading-[22px] text-core" aria-live="polite" title={words}>
              {words}
            </div>
            <div className="h-5 truncate text-[12px] leading-5 text-mist/60">{sub}</div>
          </div>
        </div>
        <div className="mt-4 flex items-center justify-center border-t border-white/[0.06] pt-3">
          <SisterDock jobs={s.jobs} />
        </div>
      </div>
    </div>
  );
}
