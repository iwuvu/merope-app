import { useCallback } from "react";
import type { RpcClient } from "@/rpc/client";
import type { EGateConfirmReply } from "@/rpc/types";

type Dispatch = (a: { method: string; params: Record<string, unknown> }) => void;

/**
 * The 1-click gate. `gate.confirm_request{gate_id, action, risk, detail?}` arrives as a notification
 * (Orch→Shell); the answer is the notification `gate.confirm_reply{gate_id, ok}`. No answer = no.
 */
export function useGate(client: RpcClient, dispatch: Dispatch) {
  return useCallback(
    (gate_id: string, ok: boolean) => {
      const reply: EGateConfirmReply = { gate_id, ok };
      client.notify("gate.confirm_reply", reply);
      dispatch({ method: "gate.confirm_reply", params: { ...reply } });
    },
    [client, dispatch],
  );
}
