import { statusWords } from "@/face/faceMachine";
import { resolveSister } from "@/face/sisters";
import { FaceSlot } from "./FaceSlot";
import { SisterDock } from "./SisterDock";
import { useAlive, useAliveDemo } from "./react";
import { islandFit, useViewport } from "./fit";

/** Island: Merope's face, one status line in human words, and the sister dock. */
export function IslandView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const who = resolveSister(s.sister);
  const job = s.jobs.find((j) => resolveSister(j.sister).key === who.key && j.status === "working") ?? s.jobs.find((j) => j.status === "working");
  // The name is already above the line, so the line itself never repeats it.
  const working = s.state === "working" && job;
  const words = working ? job.title : statusWords(s.state);
  const fit = islandFit(useViewport());
  // No live words of hers here: the owner doesn't want what she says written out while she talks.
  const sub = working ? "Working on it" : s.state === "waiting_for_you" ? "Open the chat to answer" : null;

  return (
    <div className="flex h-full items-center justify-center" style={{ padding: fit.pad }}>
      <div className="alive-card w-full cursor-pointer px-4 pt-4 pb-3" role="button" tabIndex={0} title="Open the chat"
        onClick={() => void store.show("chat")} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && void store.show("chat")}>
        <div className="flex items-center gap-3.5">
          <div className="merope-orb-frame grid shrink-0 place-items-center" style={{ width: Math.round(fit.face * 1.42), height: Math.round(fit.face * 1.42) }}>
            <FaceSlot box={fit.face} state={s.state} sister={s.sister} signals={store.signals} beat={s.word} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[12px] font-semibold tracking-wide" style={{ color: who.color }}>
              {who.name}
            </div>
            <div className="line-clamp-2 leading-[1.4] text-core" style={{ fontSize: fit.title }} aria-live="polite" title={words}>
              {words}
            </div>
            <div className="h-5 truncate text-[12px] leading-5 text-mist/60">{sub}</div>
          </div>
        </div>
        <div className="mt-3 flex items-center justify-center border-t border-white/[0.06] pt-2.5">
          <SisterDock jobs={s.jobs} box={fit.dock} onPick={() => void store.show("chat")} />
        </div>
      </div>
    </div>
  );
}
