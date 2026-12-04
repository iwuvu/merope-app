import type { ReactNode } from "react";
import { ComposerPrimitive } from "@assistant-ui/react";
import { ArrowUp } from "lucide-react";
import { cn } from "@/lib/utils";

/** assistant-ui composer in Merope's look: one rounded night field, a round send button. */
export function Composer({
  leading,
  placeholder = "Ask Merope anything",
  onTyping,
  className,
  autoFocus,
}: {
  leading?: ReactNode;
  placeholder?: string;
  /** Called on every keystroke with the current text (the face listens to you typing). */
  onTyping?: (text: string) => void;
  className?: string;
  autoFocus?: boolean;
}) {
  return (
    <ComposerPrimitive.Root
      className={cn(
        "flex w-full items-end gap-3 rounded-[18px] border border-white/[0.08] bg-[#18181b] py-2 pr-2 pl-3 transition-colors focus-within:border-starlight/40",
        className,
      )}
    >
      {leading}
      <ComposerPrimitive.Input
        rows={1}
        autoFocus={autoFocus}
        placeholder={placeholder}
        submitMode="enter"
        onInput={(e) => onTyping?.((e.target as HTMLTextAreaElement).value)}
        onBlur={() => onTyping?.("")}
        className="max-h-32 min-h-8 flex-1 resize-none bg-transparent py-1.5 text-[15px] leading-5 text-core outline-none placeholder:text-mist/45"
      />
      <ComposerPrimitive.Send
        aria-label="Send"
        className="grid size-8 shrink-0 place-items-center rounded-full bg-starlight text-night transition-opacity hover:opacity-90 disabled:bg-white/10 disabled:text-mist/40"
      >
        <ArrowUp className="size-4" strokeWidth={2.5} />
      </ComposerPrimitive.Send>
    </ComposerPrimitive.Root>
  );
}
