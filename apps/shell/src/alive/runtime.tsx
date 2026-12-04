/**
 * assistant-ui on Merope's own backend: an external-store runtime over the `chat.message` stream.
 * New messages from the composer go out as `ask.send`; replies come back as notifications.
 */
import { useEffect, type ReactNode } from "react";
import { AssistantRuntimeProvider, useExternalStoreRuntime } from "@assistant-ui/react";
import type { EChatMessage } from "@/rpc/types";
import type { AliveState, AliveStore } from "./store";
import { appendText, isBusy, toThreadMessage } from "./thread";

/** `prefill`: text to put in the composer (the palette's "Make a team for…"); a new object types it again. */
export function MeropeRuntime({ s, store, prefill, children }: { s: AliveState; store: AliveStore; prefill?: { text: string } | null; children: ReactNode }) {
  const runtime = useExternalStoreRuntime<EChatMessage>({
    messages: s.messages,
    isRunning: isBusy(s),
    convertMessage: toThreadMessage,
    onNew: async (msg) => {
      await store.send(appendText(msg));
    },
  });
  useEffect(() => {
    if (prefill) runtime.thread.composer.setText(prefill.text);
  }, [prefill, runtime]);
  return <AssistantRuntimeProvider runtime={runtime}>{children}</AssistantRuntimeProvider>;
}
