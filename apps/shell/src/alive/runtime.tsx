/**
 * assistant-ui on Merope's own backend: an external-store runtime over the `chat.message` stream.
 * New messages from the composer go out as `ask.send`; replies come back as notifications.
 */
import type { ReactNode } from "react";
import { AssistantRuntimeProvider, useExternalStoreRuntime } from "@assistant-ui/react";
import type { EChatMessage } from "@/rpc/types";
import type { AliveState, AliveStore } from "./store";
import { appendText, isBusy, toThreadMessage } from "./thread";

export function MeropeRuntime({ s, store, children }: { s: AliveState; store: AliveStore; children: ReactNode }) {
  const runtime = useExternalStoreRuntime<EChatMessage>({
    messages: s.messages,
    isRunning: isBusy(s),
    convertMessage: toThreadMessage,
    onNew: async (msg) => {
      await store.send(appendText(msg));
    },
  });
  return <AssistantRuntimeProvider runtime={runtime}>{children}</AssistantRuntimeProvider>;
}
