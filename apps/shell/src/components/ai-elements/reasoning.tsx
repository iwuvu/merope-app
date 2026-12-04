/**
 * Reasoning — copied from vercel/ai-elements (packages/elements/src/reasoning.tsx, commit ca8be60).
 * Copyright 2023 Vercel, Inc. Licensed under the Apache License, Version 2.0
 * (http://www.apache.org/licenses/LICENSE-2.0). Modified for Merope: import paths; Radix's
 * useControllableState replaced by plain state (open is uncontrolled here); content is rendered as React
 * children instead of Streamdown markdown (no markdown/math/mermaid plugins in the shell); Merope's words.
 */
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";
import { ChevronDownIcon } from "lucide-react";
import type { ComponentProps, ReactNode } from "react";
import { createContext, memo, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Shimmer } from "./shimmer";

interface ReasoningContextValue {
  isStreaming: boolean;
  isOpen: boolean;
  setIsOpen: (open: boolean) => void;
  duration: number | undefined;
}

const ReasoningContext = createContext<ReasoningContextValue | null>(null);

// eslint-disable-next-line react-refresh/only-export-components -- upstream API
export const useReasoning = () => {
  const context = useContext(ReasoningContext);
  if (!context) throw new Error("Reasoning components must be used within Reasoning");
  return context;
};

export type ReasoningProps = ComponentProps<typeof Collapsible> & {
  isStreaming?: boolean;
  defaultOpen?: boolean;
};

const MS_IN_S = 1000;

export const Reasoning = memo(({ className, isStreaming = false, defaultOpen = false, children, ...props }: ReasoningProps) => {
  const [isOpen, setIsOpen] = useState(defaultOpen);
  const [duration, setDuration] = useState<number | undefined>(undefined);
  const startTimeRef = useRef<number | null>(null);

  // Track when streaming starts and compute duration
  useEffect(() => {
    if (isStreaming) {
      if (startTimeRef.current === null) startTimeRef.current = Date.now();
    } else if (startTimeRef.current !== null) {
      const start = startTimeRef.current;
      startTimeRef.current = null;
      const h = setTimeout(() => setDuration(Math.ceil((Date.now() - start) / MS_IN_S)), 0);
      return () => clearTimeout(h);
    }
  }, [isStreaming]);

  const contextValue = useMemo(() => ({ duration, isOpen, isStreaming, setIsOpen }), [duration, isOpen, isStreaming]);

  return (
    <ReasoningContext.Provider value={contextValue}>
      <Collapsible className={cn("not-prose", className)} onOpenChange={setIsOpen} open={isOpen} {...props}>
        {children}
      </Collapsible>
    </ReasoningContext.Provider>
  );
});

export type ReasoningTriggerProps = ComponentProps<typeof CollapsibleTrigger> & {
  getThinkingMessage?: (isStreaming: boolean, duration?: number) => ReactNode;
};

const defaultGetThinkingMessage = (isStreaming: boolean, duration?: number) => {
  if (isStreaming || duration === 0) return <Shimmer duration={1.6}>Thinking it through</Shimmer>;
  if (duration === undefined) return <p>Thought for a few seconds</p>;
  return <p>Thought for {duration} seconds</p>;
};

export const ReasoningTrigger = memo(({ className, children, getThinkingMessage = defaultGetThinkingMessage, ...props }: ReasoningTriggerProps) => {
  const { isStreaming, isOpen, duration } = useReasoning();
  return (
    <CollapsibleTrigger
      className={cn("flex w-full items-center gap-2 text-[13px] text-muted-foreground transition-colors hover:text-foreground", className)}
      {...props}
    >
      {children ?? (
        <>
          {getThinkingMessage(isStreaming, duration)}
          <ChevronDownIcon className={cn("size-3.5 transition-transform", isOpen ? "rotate-180" : "rotate-0")} />
        </>
      )}
    </CollapsibleTrigger>
  );
});

export type ReasoningContentProps = ComponentProps<typeof CollapsibleContent>;

export const ReasoningContent = memo(({ className, children, ...props }: ReasoningContentProps) => (
  <CollapsibleContent
    className={cn(
      "mt-2 text-[13px]",
      "data-[state=closed]:fade-out-0 data-[state=closed]:slide-out-to-top-2 data-[state=open]:slide-in-from-top-2 text-muted-foreground outline-none data-[state=closed]:animate-out data-[state=open]:animate-in",
      className,
    )}
    {...props}
  >
    {children}
  </CollapsibleContent>
));

Reasoning.displayName = "Reasoning";
ReasoningTrigger.displayName = "ReasoningTrigger";
ReasoningContent.displayName = "ReasoningContent";
