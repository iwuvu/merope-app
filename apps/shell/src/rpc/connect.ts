/**
 * Pick the Orchestrator link for this window:
 *  - hub window (pill) or browser: real WebSocket (`ws://127.0.0.1:<port>`, token from the Rust side) or the mock;
 *  - other Tauri windows: a port relayed through the hub via Tauri events, so every window shares one connection.
 */
import { emit, emitTo, listen } from "@tauri-apps/api/event";
import { getCurrentWebviewWindow } from "@tauri-apps/api/webviewWindow";
import { currentMonitor } from "@tauri-apps/api/window";
import { RpcClient, type Transport } from "./client";
import { MockOrchestrator, type MockPlatform } from "./mock";
import { Multiplexer, PortTransport } from "./mux";
import { WebSocketTransport } from "./ws";
import { PROTOCOL_VERSION } from "./types";
import { HUB_LABEL, inTauri, invokeSafe, isMac, query } from "@/lib/tauri";

export type LinkMode = "live" | "mock" | "relay";

export interface Connection {
  client: RpcClient;
  mode: LinkMode;
  mock?: MockOrchestrator;
}

export interface Endpoint {
  port: number | null;
  token: string | null;
  mock: boolean;
}

/** Endpoint from Rust (`orch_endpoint`: env MEROPE_ORCH_PORT / MEROPE_RPC_TOKEN or the supervised child), or URL params. */
export async function getEndpoint(): Promise<Endpoint> {
  if (query("mock") === "1") return { port: null, token: null, mock: true };
  const fromRust = await invokeSafe<Endpoint>("orch_endpoint");
  if (fromRust) return fromRust;
  const port = Number(query("port"));
  return { port: Number.isFinite(port) && port > 0 ? port : null, token: query("token"), mock: !(port > 0) };
}

async function openLive(ep: Endpoint): Promise<Transport | null> {
  if (ep.mock || !ep.port) return null;
  const t = new WebSocketTransport(`ws://127.0.0.1:${ep.port}`);
  try {
    await t.opened;
    const probe = new RpcClient(t, { timeoutMs: 2000 });
    // The first message must be sys.hello with the per-launch token.
    await probe.request("sys.hello", { protocol_version: PROTOCOL_VERSION, role: "shell", caps: ["halo", "pill", "palette", "onboarding", "face", "chat", "approval"], ...(ep.token ? { token: ep.token } : {}) });
    probe.dispose();
    return t;
  } catch (e) {
    console.warn("[rpc] Orchestrator not reachable, using mock mode:", e);
    t.close();
    return null;
  }
}

async function mockTarget(): Promise<{ rect: { x: number; y: number; w: number; h: number }; dpi: number } | null> {
  if (!inTauri()) return null;
  const m = await currentMonitor();
  if (!m) return null;
  const { width, height } = m.size;
  const rect = { x: m.position.x + Math.round(width * 0.18), y: m.position.y + Math.round(height * 0.16), w: Math.round(width * 0.64), h: Math.round(height * 0.64) };
  return { rect, dpi: m.scaleFactor };
}

async function upstream(): Promise<{ transport: Transport; mode: "live" | "mock"; mock?: MockOrchestrator }> {
  const ep = await getEndpoint();
  const live = await openLive(ep);
  if (live) return { transport: live, mode: "live" };
  const target = await mockTarget();
  const platform: MockPlatform = isMac() ? "macos" : "windows";
  const mock = new MockOrchestrator({ platform, ...(target ? { targetRect: target.rect, dpi: target.dpi } : {}) });
  return { transport: mock, mode: "mock", mock };
}

/** Hub (pill window in Tauri): own the upstream and relay it to every other window. */
async function connectHub(): Promise<Connection> {
  const up = await upstream();
  let local: PortTransport | null = null;
  const mux = new Multiplexer(up.transport, (data) => {
    local?.push(data);
    void emit("merope:broadcast", data);
  });
  const remotes = new Set<string>();
  await listen<{ from: string; data: string }>("merope:up", ({ payload }) => {
    if (!remotes.has(payload.from)) {
      remotes.add(payload.from);
      mux.port(payload.from, (d) => void emitTo(payload.from, "merope:down", d));
    }
    mux.fromPort(payload.from, payload.data);
  });
  const hubPort = mux.port(HUB_LABEL, (d) => local?.push(d));
  local = new PortTransport((d) => hubPort.send(d));
  void invokeSafe("set_link_mode", { mode: up.mode });
  // The Orchestrator became ready late (or died): reload the hub so it reconnects in the right mode.
  // Other windows talk to the hub through events, so they keep working across the reload.
  await listen<boolean>("merope:orch-status", ({ payload: ready }) => {
    if (ready !== (up.mode === "live")) window.location.reload();
  });
  up.transport.onClose?.(() => window.location.reload());
  return { client: new RpcClient(local), mode: up.mode, ...(up.mock ? { mock: up.mock } : {}) };
}

/** Non-hub Tauri window: talk to the hub through Tauri events. */
async function connectRelay(label: string): Promise<Connection> {
  const me = getCurrentWebviewWindow();
  const t = new PortTransport((data) => void emitTo(HUB_LABEL, "merope:up", { from: label, data }));
  await me.listen<string>("merope:down", ({ payload }) => t.push(payload));
  await me.listen<string>("merope:broadcast", ({ payload }) => t.push(payload));
  return { client: new RpcClient(t), mode: "relay" };
}

let shared: { label: string; conn: Promise<Connection> } | null = null;

/** One connection per page for its whole life (StrictMode re-mounts must not open a second hub link). */
export function connect(label: string): Promise<Connection> {
  if (shared?.label !== label) shared = { label, conn: openConnection(label) };
  return shared.conn;
}

async function openConnection(label: string): Promise<Connection> {
  if (inTauri() && query("mock") !== "1") {
    return label === HUB_LABEL ? connectHub() : connectRelay(label);
  }
  // Browser / forced mock: a direct link in this page.
  const up = await upstream();
  return { client: new RpcClient(up.transport), mode: up.mode, ...(up.mock ? { mock: up.mock } : {}) };
}
