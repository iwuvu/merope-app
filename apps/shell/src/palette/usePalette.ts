import { useCallback, useEffect, useState } from "react";
import type { RpcClient } from "@/rpc/client";
import { PROMPT_SEND, type PaletteAction, type PPaletteRun } from "@/rpc/types";
import { loadRecent, saveRecent } from "./recent";

/** Loads `palette.list_actions` and runs actions through `palette.run`. */
export function usePalette(client: RpcClient) {
  const [actions, setActions] = useState<PaletteAction[]>([]);
  const [recent, setRecent] = useState<string[]>(() => loadRecent());
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // setState only in promise callbacks, so it is safe to call from an effect.
  const refresh = useCallback(() => {
    client
      .request<PaletteAction[]>("palette.list_actions", undefined, 5000)
      .then((list) => {
        setActions(Array.isArray(list) ? list : []);
        setError(null);
      })
      .catch(() => setError("Merope isn't answering yet. Try again in a moment."))
      .finally(() => setLoading(false));
  }, [client]);

  useEffect(refresh, [refresh]);

  const run = useCallback(
    (action_id: string, params?: Record<string, unknown>) => {
      setRecent(action_id === PROMPT_SEND ? loadRecent() : saveRecent(action_id));
      const p: PPaletteRun = params ? { action_id, params } : { action_id };
      return client.request("palette.run", p).catch((e) => console.warn("[palette] run failed", e));
    },
    [client],
  );

  return { actions, recent, loading, error, refresh, run };
}
