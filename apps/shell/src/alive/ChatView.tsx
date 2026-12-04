import { ThreadPrimitive } from "@assistant-ui/react";
import { Shimmer } from "@/components/ai-elements/shimmer";
import { Reasoning, ReasoningContent, ReasoningTrigger } from "@/components/ai-elements/reasoning";
import { jobFaceState, statusWords } from "@/face/faceMachine";
import { MEROPE, resolveSister } from "@/face/sisters";
import { cn } from "@/lib/utils";
import { FaceSlot } from "./FaceSlot";
import { Composer } from "./Composer";
import { ApprovalCard } from "./ApprovalCard";
import { MeropeRuntime } from "./runtime";
import { useAlive, useAliveDemo } from "./react";
import type { AliveState } from "./store";

type Part = { type: string; text?: string };
interface MsgLike {
  id: string;
  role: string;
  content: readonly Part[];
  status?: { type: string } | undefined;
  metadata?: { custom?: Record<string, unknown> } | undefined;
}

function textOf(m: MsgLike): string {
  return m.content.map((p) => (p.type === "text" ? (p.text ?? "") : "")).join("");
}

function Bubble({ m }: { m: MsgLike }) {
  const text = textOf(m);
  // assistant-ui adds an empty placeholder reply while running; the Thinking row stands in for it.
  if (!text.trim()) return null;
  const kind = m.metadata?.custom?.kind;
  if (m.role === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[85%] rounded-[18px] rounded-br-[6px] bg-[#1d2140] px-3.5 py-2 text-[15px] leading-[22px] whitespace-pre-wrap text-core">{text}</div>
      </div>
    );
  }
  const sister = kind === "sister" ? resolveSister(m.metadata?.custom?.sister as string | undefined) : null;
  const streaming = m.status?.type === "running";
  return (
    <div className="flex gap-2.5">
      <div className="pt-0.5">
        <FaceSlot box={22} state={streaming ? "speaking" : "idle"} sister={sister?.key ?? MEROPE.key} still={!streaming} />
      </div>
      <div className="min-w-0 flex-1">
        {sister && (
          <div className="mb-0.5 text-[12px] font-semibold" style={{ color: sister.color }}>
            {sister.name}
          </div>
        )}
        <p className={cn("text-[15px] leading-[22px] whitespace-pre-wrap text-core/95", streaming && "after:ml-0.5 after:inline-block after:h-4 after:w-1.5 after:translate-y-0.5 after:animate-pulse after:rounded-sm after:bg-starlight/70")}>{text}</p>
      </div>
    </div>
  );
}

/** While Merope thinks or her sisters work: a shimmer, with the jobs behind a fold (progressive disclosure). */
function Thinking({ s }: { s: AliveState }) {
  const show = s.state === "thinking" || s.state === "working";
  if (!show) return null;
  return (
    <div className="flex gap-2.5">
      <FaceSlot box={22} state={s.state} sister={s.sister} />
      <Reasoning isStreaming className="min-w-0 flex-1 pt-0.5">
        <ReasoningTrigger getThinkingMessage={() => <ShimmerLine s={s} />} />
        <ReasoningContent>
          {s.jobs.length ? (
            <ul className="space-y-1">
              {s.jobs.map((j) => {
                const who = resolveSister(j.sister);
                return (
                  <li key={j.id} className="flex items-center gap-2">
                    <span className="size-1.5 shrink-0 rounded-full" style={{ background: who.color }} />
                    <span className="text-core/85">{who.name}</span>
                    <span className="truncate">{j.title}</span>
                    <span className="ml-auto shrink-0 text-[11px] text-mist/50">{statusWords(jobFaceState(j.status)).toLowerCase()}</span>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p>Reading what you asked and planning the steps.</p>
          )}
        </ReasoningContent>
      </Reasoning>
    </div>
  );
}

function ShimmerLine({ s }: { s: AliveState }) {
  const who = resolveSister(s.sister);
  const job = s.jobs.find((j) => j.status === "working");
  return <Shimmer duration={1.6}>{statusWords(s.state, { name: who.name, ...(job ? { jobTitle: job.title } : {}) })}</Shimmer>;
}

/** Chat: a narrow (≤ 512 px) thread like Grok's, sister messages with their tinted face, approvals inline. */
export function ChatView() {
  useAliveDemo();
  const [s, store] = useAlive();
  const who = resolveSister(s.sister);
  return (
    <MeropeRuntime s={s} store={store}>
      {/* The window is frameless and transparent: the card is the window. */}
      <div className="alive-card flex h-full justify-center overflow-hidden rounded-[16px] bg-[#09090B]">
        <ThreadPrimitive.Root className="flex h-full w-full max-w-[512px] flex-col">
          <header className="flex h-14 shrink-0 items-center gap-3 border-b border-white/[0.06] px-4">
            <FaceSlot box={28} state={s.state} sister={s.sister} signals={store.signals} beat={s.word} />
            <div className="min-w-0">
              <div className="text-[14px] leading-5 font-semibold text-core">Merope</div>
              <div className="truncate text-[12px] leading-4 text-mist/60" aria-live="polite">
                {statusWords(s.state, { name: who.name })}
              </div>
            </div>
          </header>
          <ThreadPrimitive.Viewport className="thin-scroll flex min-h-0 flex-1 flex-col gap-5 overflow-y-auto px-4 pt-5 pb-4">
            <ThreadPrimitive.Empty>
              <div className="m-auto text-center text-[13px] text-mist/50">Ask anything, or drop a file</div>
            </ThreadPrimitive.Empty>
            <ThreadPrimitive.Messages>{({ message }) => <Bubble m={message as unknown as MsgLike} />}</ThreadPrimitive.Messages>
            <Thinking s={s} />
          </ThreadPrimitive.Viewport>
          <div className="shrink-0 space-y-2 px-3 pb-3">
            {s.approvals.map((a) => (
              <ApprovalCard key={a.id} req={a} onAnswer={(v) => void store.answer(a.id, v)} />
            ))}
            <Composer placeholder={s.approvals.length ? "Type your answer, or ask something else" : "Ask Merope anything"} />
          </div>
        </ThreadPrimitive.Root>
      </div>
    </MeropeRuntime>
  );
}
