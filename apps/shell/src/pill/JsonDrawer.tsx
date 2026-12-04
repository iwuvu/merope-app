import { ChevronRight } from "lucide-react";
import { useState } from "react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

/** Progressive disclosure (CLAUDE.md §3.4): raw specs live only in a collapsed drawer. */
export function JsonDrawer({ value, label = "Details" }: { value: unknown; label?: string }) {
  const [open, setOpen] = useState(false);
  if (value === undefined || value === null) return null;
  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <CollapsibleTrigger className="text-mist/60 hover:text-mist inline-flex items-center gap-1 text-[11px]">
        <ChevronRight className={cn("size-3 transition-transform", open && "rotate-90")} />
        {label}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <pre className="mt-1 max-h-40 overflow-auto rounded-md bg-black/40 p-2 font-mono text-[10.5px] leading-snug text-mist/80">
          {JSON.stringify(value, null, 2)}
        </pre>
      </CollapsibleContent>
    </Collapsible>
  );
}
