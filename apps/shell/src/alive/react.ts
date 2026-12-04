import { useEffect, useState, useSyncExternalStore } from "react";
import { useConnection } from "@/rpc/react";
import { query } from "@/lib/tauri";
import { FACE_STATES, type FaceStateName } from "@/rpc/types";
import { aliveStoreFor, type AliveState, type AliveStore } from "./store";

export function useAliveStore(): AliveStore {
  return aliveStoreFor(useConnection().client);
}

export function useAlive(): [AliveState, AliveStore] {
  const store = useAliveStore();
  const s = useSyncExternalStore(store.subscribe, store.get, store.get);
  return [s, store];
}

/**
 * Without Python (browser or `?mock=1`) the mock plays the alive demo, cycling every state.
 * `?state=<name>` pins one state (screenshots); `?demo=0` keeps the mock quiet.
 */
export function useAliveDemo() {
  const conn = useConnection();
  useEffect(() => {
    const mock = conn.mock;
    if (!mock || query("demo") === "0") return;
    const pin = query("state");
    mock.startAliveDemo(pin && (FACE_STATES as readonly string[]).includes(pin) ? { pin: pin as FaceStateName } : {});
    return () => mock.stopAliveDemo();
  }, [conn.mock]);
}

/** True while the document is visible (animations pause when it is hidden). */
export function useDocumentVisible(): boolean {
  const [v, setV] = useState(() => typeof document === "undefined" || document.visibilityState !== "hidden");
  useEffect(() => {
    const on = () => setV(document.visibilityState !== "hidden");
    document.addEventListener("visibilitychange", on);
    return () => document.removeEventListener("visibilitychange", on);
  }, []);
  return v;
}
