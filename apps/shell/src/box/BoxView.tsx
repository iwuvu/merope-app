import { useEffect, useSyncExternalStore } from "react";
import { Hand, MonitorSmartphone, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { FaceSlot } from "@/alive/FaceSlot";
import { useDocumentVisible } from "@/alive/react";
import { resolveSister } from "@/face/sisters";
import { query } from "@/lib/tauri";
import { cn } from "@/lib/utils";
import { useConnection } from "@/rpc/react";
import { boxFaceState, boxScreenUrl, boxStoreFor, boxWords, type BoxStore, type BoxViewState } from "./boxStore";

function useBoxView(): [BoxViewState, BoxStore] {
  const store = boxStoreFor(useConnection().client);
  const s = useSyncExternalStore(store.subscribe, store.get, store.get);
  return [s, store];
}

/**
 * The box view (`?view=box`): a sister's own computer, live. Her circular face shows what she is doing there;
 * the screen is the box's noVNC page through Merope's 127.0.0.1 relay, view-only until the user presses
 * Take over (she pauses, input goes to the box) and Done (she carries on). A hand-off card asks for the
 * user's hands: "Sign in here, then say done".
 */
export function BoxView() {
  const [s, store] = useBoxView();
  const visible = useDocumentVisible();
  useEffect(() => {
    const want = query("box");
    if (want) store.select(want);
  }, [store]);
  const box = s.boxes.find((b) => b.name === s.selected) ?? null;
  const who = resolveSister(box?.job?.sister);
  const face = boxFaceState(box);
  const url = visible ? boxScreenUrl(s.screen, !s.takenOver) : null;

  return (
    <div className="flex h-full flex-col bg-[#09090b] text-core">
      <header className="flex items-center gap-3 border-b border-white/[0.06] px-4 py-3">
        <div className="merope-orb-frame grid size-[52px] shrink-0 place-items-center">
          <FaceSlot box={34} state={face} sister={box?.job?.sister ?? null} still={!box?.job} />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-[12px] font-semibold tracking-wide" style={{ color: who.color }}>
            <span>{box?.job ? who.name : "Agent computer"}</span>
            {box && <span className="rounded-full border border-white/10 px-2 py-px text-[11px] font-medium text-mist/70">Linux · {box.name}</span>}
          </div>
          <div className="truncate text-[14px] leading-5" aria-live="polite" data-testid="box-words">
            {boxWords(box, who.name)}
          </div>
        </div>
        {s.boxes.length > 1 && (
          <div className="flex gap-1" role="tablist" aria-label="Boxes">
            {s.boxes.map((b) => (
              <button
                key={b.name}
                role="tab"
                aria-selected={b.name === s.selected}
                onClick={() => store.select(b.name)}
                className={cn("rounded-full px-3 py-1 text-[12px] text-mist/70", b.name === s.selected && "bg-white/[0.08] text-core")}
              >
                {b.name}
              </button>
            ))}
          </div>
        )}
        {box?.ready &&
          (s.takenOver ? (
            <Button variant="gold" className="h-8 rounded-[10px] px-3 text-[13px]" onClick={() => void store.done()}>
              <Undo2 /> Done
            </Button>
          ) : (
            <Button variant="outline" className="h-8 rounded-[10px] px-3 text-[13px]" onClick={() => void store.takeOver(true)}>
              <Hand /> Take over
            </Button>
          ))}
      </header>

      {box?.handoff && (
        <div className="mx-4 mt-3 flex items-center gap-3 rounded-[14px] border border-gold/35 bg-[#16140f] px-4 py-3" role="alert">
          <MonitorSmartphone className="size-4 shrink-0 text-gold" />
          <div className="min-w-0 flex-1">
            <div className="text-[14px] leading-5 font-medium">Sign in here, then say done</div>
            <div className="truncate text-[12px] leading-[18px] text-mist/70">{box.handoff.reason}</div>
          </div>
          {!s.takenOver && (
            <Button variant="outline" className="h-8 rounded-[10px] px-3 text-[13px]" onClick={() => void store.takeOver(true)}>
              Take over
            </Button>
          )}
          <Button variant="gold" className="h-8 rounded-[10px] px-3 text-[13px]" onClick={() => void store.done()}>
            Done
          </Button>
        </div>
      )}

      <main className="relative m-4 flex-1 overflow-hidden rounded-[14px] border border-white/[0.08] bg-[#111113]">
        {url ? (
          <iframe
            key={url}
            title={box ? `${box.name} screen` : "Box screen"}
            src={url}
            className={cn("absolute inset-0 size-full border-0", s.takenOver && "outline outline-2 outline-gold/60")}
            allow="clipboard-read; clipboard-write"
          />
        ) : (
          <div className="grid size-full place-items-center px-8 text-center text-[13px] text-mist/60">
            {!box
              ? "Pair a Linux box in Settings › Helpers & routines › Where agents work, and your sisters' web jobs run there instead of on your screen."
              : s.error ?? (box.ready ? "Connecting to the screen…" : box.detail)}
          </div>
        )}
      </main>
    </div>
  );
}
