import { createContext, useContext, useEffect, useReducer, useState } from "react";
import type { Connection } from "./connect";
import { initialTelemetry, reduceTelemetry, type TelemetryState } from "@/pill/telemetry";

export const RpcContext = createContext<Connection | null>(null);

export function useConnection(): Connection {
  const c = useContext(RpcContext);
  if (!c) throw new Error("useConnection outside RpcContext");
  return c;
}

type Action = { method: string; params: Record<string, unknown> };

/** Live telemetry for this window, built from every notification and server request it receives. */
export function useTelemetry(): [TelemetryState, (a: Action) => void] {
  const { client } = useConnection();
  const [state, dispatch] = useReducer((s: TelemetryState, a: Action) => reduceTelemetry(s, a.method, a.params), initialTelemetry);
  useEffect(() => client.onAny((params, msg) => dispatch({ method: msg.method, params })), [client]);
  return [state, dispatch];
}

export function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    const on = () => setReduced(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return reduced;
}
