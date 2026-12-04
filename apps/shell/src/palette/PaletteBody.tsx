import { MessageSquareText } from "lucide-react";
import { useMemo, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { CommandEmpty, CommandGroup, CommandInput, CommandItem, CommandList, CommandShortcut } from "@/components/ui/command";
import { cn } from "@/lib/utils";
import type { PaletteAction } from "@/rpc/types";
import { filterActions, tierBadgeClass } from "./filter";

export interface PaletteBodyProps {
  actions: PaletteAction[];
  recent: string[];
  loading?: boolean;
  error?: string | null;
  onRun: (a: PaletteAction) => void;
  onAsk: (text: string) => void;
}

/**
 * Verb-first actions with [T1–T4] badges and shortcut hints (CLAUDE.md §3.1). Fuzzy filtering is ours
 * (src/palette/filter.ts, unit-tested); cmdk only handles keyboard navigation (shouldFilter=false).
 * Must be rendered inside a shadcn <Command shouldFilter={false}>.
 */
export function PaletteBody({ actions, recent, loading, error, onRun, onAsk }: PaletteBodyProps) {
  const [q, setQ] = useState("");
  const sections = useMemo(() => filterActions(actions, q, recent), [actions, q, recent]);
  const trimmed = q.trim();

  return (
    <>
      <CommandInput value={q} onValueChange={setQ} placeholder="Type a command or ask Merope…" autoFocus className="text-[14px]" />
      <CommandList className="max-h-[360px]">
        <CommandEmpty>{loading ? "Loading actions…" : error ? error : "Nothing matches."}</CommandEmpty>
        {sections.map((sec) => (
          <CommandGroup key={sec.group} heading={sec.heading}>
            {sec.items.map((a) => (
              <CommandItem key={a.action_id} value={`${sec.group}:${a.action_id}`} onSelect={() => onRun(a)} className="gap-2.5 py-2">
                <span className="min-w-0 flex-1 truncate">
                  <span className="font-semibold text-core">{a.verb}</span> <span className="text-mist/80">{a.label}</span>
                </span>
                {a.tier_badge ? (
                  <Badge variant="outline" className={cn("h-5 rounded-full px-1.5 font-mono text-[10px]", tierBadgeClass(a.tier_badge))}>
                    T{a.tier_badge}
                  </Badge>
                ) : null}
                {a.shortcut ? <CommandShortcut>{a.shortcut}</CommandShortcut> : null}
              </CommandItem>
            ))}
          </CommandGroup>
        ))}
        {trimmed && (
          <CommandGroup heading="Ask">
            <CommandItem value={`ask:${trimmed}`} onSelect={() => onAsk(trimmed)} className="gap-2.5 py-2">
              <MessageSquareText />
              <span className="min-w-0 flex-1 truncate">
                <span className="font-semibold text-core">Ask</span> <span className="text-mist/80">Merope: “{trimmed}”</span>
              </span>
              <CommandShortcut>↵</CommandShortcut>
            </CommandItem>
          </CommandGroup>
        )}
      </CommandList>
    </>
  );
}
