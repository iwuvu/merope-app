/**
 * App-level RPC types. Wire types come from ./gen.ts (generated from protocol/merope-rpc.schema.json).
 * Everything marked PENDING is used by the shell but is not in the schema yet; the lead adds it to
 * protocol/merope-rpc.schema.json and these hand-written shapes are then replaced by generated ones.
 */
import type {
  EApprovalClosed,
  EApprovalRequest,
  EChatMessage,
  EFaceState,
  EGateConfirmReply,
  EHaloGeometry,
  EMutexPreempted,
  ETaskFinished,
  ETierEscalated,
  ETierStep,
  FaceJob,
  FaceState,
  Id,
  Meta,
  PApprovalAnswer,
  PAskSend,
  PFaceHello,
  PGateConfirmRequest,
  PPaletteRun,
  Rect,
  Tier,
  WindowRef,
} from "./gen";

export type {
  EGateConfirmReply,
  EHaloGeometry,
  EMutexPreempted,
  ETaskFinished,
  ETierEscalated,
  ETierStep,
  Id,
  Meta,
  PGateConfirmRequest,
  PPaletteRun,
  Rect,
  Tier,
  WindowRef,
};
export { PROTOCOL_VERSION } from "./gen";

/** Halo visual state. PENDING event `halo.state{state, reason?}`; until then it is derived from other events. */
export type HaloState = "idle" | "observing" | "executing" | "verifying" | "paused" | "error";
export interface EHaloState {
  state: HaloState;
  reason?: string;
}

/** PENDING event `tier.verified{step, ok, how?, ratio?}`: the O-H-V-A-C confirm result (ROI diff etc.). */
export interface ETierVerified {
  step: number;
  ok: boolean;
  how?: string;
  ratio?: number;
}


/**
 * Result item of `palette.list_actions` (Orchestrator: {action_id, verb, label, shortcut, tier_badge, group, params?}).
 * PENDING: not a $def in the schema yet. `group` arrives as "Skills" / "Merope"; normalise with `paletteGroup()`.
 */
export type PaletteGroup = "skills" | "merope" | "recent";
export interface PaletteAction {
  action_id: string;
  verb: string;
  label: string;
  shortcut?: string | null;
  tier_badge?: Tier | null;
  group?: string;
  params?: Record<string, unknown>;
  /** Shell-only extra search words (mock). */
  keywords?: string[];
  /** v1.6.x feature actions (merope/palette_features.py): the feature key and the release that added it. */
  feature?: string;
  since?: string;
  /** Human step words the halo pill shows while it runs (merope/step_words.py FEATURE_STEPS). */
  step?: string;
  /** Words sent to Merope when it runs (shown in the details drawer only). */
  prompt?: string;
  /** Needs the user's words: open the Ask bar with this text typed. */
  prefill?: string;
  /** The shell answers it itself (the Mac permission check). */
  local?: boolean;
}

/** Result item of `preflight.run`. PENDING: not a $def in the schema yet. */
export interface PreflightCheck {
  check: string;
  ok: boolean;
  fix_hint?: string | null;
  deeplink?: string | null;
  group?: "os" | "toolchain" | "merope" | string;
  optional?: boolean;
  /** Shell-only friendly name (mock); real checks get one from `checkLabel()`. */
  label?: string;
}

/* --- Alive UI contract (protocol 1.1.0, ADR-004; generated in ./gen.ts) --- */

/** Merope's one state machine (CLAUDE.md section 7). Every alive surface shows the same states. */
export type FaceStateName = FaceState;
export const FACE_STATES: readonly FaceStateName[] = ["idle", "listening", "thinking", "speaking", "working", "waiting_for_you", "done", "error", "sleeping"];
export type ApprovalVerdict = PApprovalAnswer["verdict"];
export type { EApprovalClosed, EApprovalRequest, EChatMessage, EFaceState, FaceJob, PApprovalAnswer, PAskSend, PFaceHello };
/** Agent computers (merope/boxes): the box view and the dock badge. */
export type { BoxInfo, EBoxState } from "./gen";

/** Action id the shell uses to send free text to Merope (PENDING well-known palette action). */
export const PROMPT_SEND = "prompt.send";

/** Every method name the shell sends or handles. */
export type ShellMethod =
  | "sys.hello"
  | "sys.ping"
  | "palette.list_actions"
  | "palette.run"
  | "preflight.run"
  | "task.abort"
  | "ask.send"
  | "view.show"
  | "approval.answer"
  | "face.hello";

export interface JsonRpcRequest {
  jsonrpc: "2.0";
  id: Id;
  method: string;
  params?: Record<string, unknown>;
  meta: Meta;
}
export interface JsonRpcNotification {
  jsonrpc: "2.0";
  method: string;
  params?: Record<string, unknown>;
  meta: Meta;
}
export interface JsonRpcResponse {
  jsonrpc: "2.0";
  id: Id;
  result: unknown;
}
export interface JsonRpcErrorResponse {
  jsonrpc: "2.0";
  id: Id | null;
  error: { code: number; message: string; data?: Record<string, unknown> };
}
export type JsonRpcMessage = JsonRpcRequest | JsonRpcNotification | JsonRpcResponse | JsonRpcErrorResponse;

export const RpcCodes = {
  ParseError: -32700,
  InvalidRequest: -32600,
  MethodNotFound: -32601,
  InvalidParams: -32602,
  Internal: -32603,
  MutexPreempted: -32010,
  GateMismatch: -32011,
  PermissionMissing: -32012,
  DiffUnconfirmed: -32013,
  ProtocolVersionMismatch: -32014,
  Killed: -32015,
  /** Shell-local: request timed out. */
  Timeout: -32098,
  /** Shell-local: transport closed. */
  Closed: -32099,
} as const;
