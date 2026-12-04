import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { jobFaceState, statusWords } from "@/face/faceMachine";
import { SISTERS, resolveSister } from "@/face/sisters";
import type { FaceJob } from "@/rpc/types";
import { cn } from "@/lib/utils";
import { whereBadge } from "@/box/boxStore";
import { FaceSlot } from "./FaceSlot";

/** The job a sister is most busy with: waiting > running > error > done. */
function jobFor(key: string, jobs: FaceJob[]): FaceJob | null {
  const mine = jobs.filter((j) => resolveSister(j.sister).key === key);
  const rank = (j: FaceJob) => ["waiting_for_you", "working", "error", "done", "idle"].indexOf(jobFaceState(j.status));
  return mine.sort((a, b) => rank(a) - rank(b))[0] ?? null;
}

/** Faces only; names and the job on hover. A sister with nothing to do sits still and dim. */
export function SisterDock({ jobs, box = 28, className, onPick }: { jobs: FaceJob[]; box?: number; className?: string; onPick?: (key: string) => void }) {
  return (
    <div className={cn("flex items-center gap-3", className)} role="list" aria-label="Sisters">
      {SISTERS.map((s) => {
        const job = jobFor(s.key, jobs);
        const st = job ? jobFaceState(job.status) : "idle";
        const where = job && st !== "done" && st !== "idle" ? whereBadge(job) : null;
        const tip = job ? `${s.name} · ${job.title} · ${statusWords(st).toLowerCase()}${where ? ` · ${where.long}` : ""}` : `${s.name} · free`;
        return (
          <Tooltip key={s.key}>
            <TooltipTrigger asChild>
              <div role="listitem" tabIndex={0} aria-label={tip}
                onClick={(e) => { e.stopPropagation(); onPick?.(s.key); }}
                onKeyDown={(e) => { if (e.key === "Enter") { e.stopPropagation(); onPick?.(s.key); } }}
                className={cn("relative cursor-pointer rounded-full outline-none transition-opacity hover:opacity-100 focus-visible:ring-2 focus-visible:ring-ring/50", !job && "opacity-45")}>
                <FaceSlot box={box} state={st} sister={s.key} still={!job} />
                {where && (
                  <span
                    data-testid={`where-${s.key}`}
                    className="absolute -right-1.5 -bottom-1 rounded-full border border-white/10 bg-[#18181b] px-1 text-[8px] leading-[12px] font-semibold tracking-wide text-mist/80"
                  >
                    {where.short}
                  </span>
                )}
              </div>
            </TooltipTrigger>
            <TooltipContent side="bottom" sideOffset={8} className="border border-white/10 bg-[#18181b] text-[12px] text-core [&_svg]:bg-[#18181b] [&_svg]:fill-[#18181b]">
              {tip}
            </TooltipContent>
          </Tooltip>
        );
      })}
    </div>
  );
}
