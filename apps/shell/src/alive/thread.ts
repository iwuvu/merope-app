/** Pure helpers between Merope's `chat.message` stream and assistant-ui's message shape. */
import type { AppendMessage, ThreadMessageLike } from "@assistant-ui/react";
import type { EChatMessage } from "@/rpc/types";
import type { AliveState } from "./store";

export function toThreadMessage(m: EChatMessage): ThreadMessageLike {
  const custom = { kind: m.role, sister: m.sister ?? null };
  if (m.role === "user") return { id: m.id, role: "user", content: [{ type: "text", text: m.text }], metadata: { custom } };
  return {
    id: m.id,
    role: "assistant",
    content: [{ type: "text", text: m.text }],
    status: m.done ? { type: "complete", reason: "stop" } : { type: "running" },
    metadata: { custom },
  };
}

export function appendText(msg: AppendMessage): string {
  return msg.content
    .map((p) => (p.type === "text" ? p.text : ""))
    .join("\n")
    .trim();
}

export function isBusy(s: AliveState): boolean {
  const last = s.messages[s.messages.length - 1];
  return s.state === "thinking" || (!!last && last.role !== "user" && !last.done);
}
