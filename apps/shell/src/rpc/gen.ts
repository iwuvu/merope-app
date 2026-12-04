/* eslint-disable */
/**
 * GENERATED from protocol/merope-rpc.schema.json (x-protocol-version 1.1.0).
 * Do not edit by hand. Regenerate with: corepack pnpm --filter @merope/shell proto
 */

export type Tier = 1 | 2 | 3 | 4;
export type Id = string | number;
/**
 * Opaque element handle from ax.snapshot/ax.find, valid until the next snapshot of that window.
 */
export type AxRef = string;
export type Mods = ("ctrl" | "alt" | "shift" | "meta")[];
export type Request = MethodParams & {
  jsonrpc: "2.0";
  id: Id;
  method: string;
  params?: {};
  meta: Meta;
};
/**
 * Per-method params. A request whose method is not listed here is invalid.
 */
export type MethodParams = {
  method?:
    | "sys.hello"
    | "sys.ping"
    | "sys.shutdown"
    | "mutex.acquire"
    | "mutex.release"
    | "motor.move"
    | "motor.click"
    | "motor.drag"
    | "motor.scroll"
    | "motor.type"
    | "motor.key"
    | "motor.paste"
    | "ax.snapshot"
    | "ax.find"
    | "ax.invoke"
    | "ax.set_value"
    | "ax.read"
    | "screen.capture"
    | "screen.roi_diff"
    | "screen.settle"
    | "halo.attach"
    | "halo.detach"
    | "palette.list_actions"
    | "palette.run"
    | "skill.list"
    | "skill.run"
    | "skill.record_start"
    | "skill.record_stop"
    | "skill.rea_propose"
    | "skill.promote"
    | "preflight.run"
    | "task.abort"
    | "record.start"
    | "record.stop"
    | "approval.answer"
    | "ask.send"
    | "view.show"
    | "face.hello"
    | "box.list"
    | "box.screen"
    | "box.takeover"
    | "box.handoff_done";
};
export type Notification = EventParams & {
  jsonrpc: "2.0";
  method: string;
  params?: {};
  meta: Meta;
};
export type EventParams = {
  method?:
    | "sys.log"
    | "mutex.preempted"
    | "mutex.killed"
    | "ax.focus_changed"
    | "ax.window_moved"
    | "tier.step"
    | "tier.escalated"
    | "halo.geometry"
    | "gate.confirm_reply"
    | "task.finished"
    | "gate.confirm_request"
    | "tier.verified"
    | "halo.state"
    | "face.state"
    | "chat.message"
    | "approval.request"
    | "approval.closed"
    | "box.state";
};
export type PAxInvoke = {
  ref?: AxRef;
  query?: AxQuery;
  pattern?: "invoke" | "toggle" | "select" | "expand" | "collapse" | "focus";
  dry_run?: boolean;
} & PAxInvoke1;
export type PAxInvoke1 = {
  [k: string]: unknown;
};
export type PAxSetValue = {
  ref?: AxRef;
  query?: AxQuery;
  value: string;
  secret?: boolean;
  dry_run?: boolean;
} & PAxSetValue1;
export type PAxSetValue1 = {
  [k: string]: unknown;
};
export type PAxRead = {
  ref?: AxRef;
  query?: AxQuery;
} & PAxRead1;
export type PAxRead1 = {
  [k: string]: unknown;
};
/**
 * Merope's one state machine (CLAUDE.md §7, ADR-004). Every surface renders the same value.
 */
export type FaceState =
  "idle" | "listening" | "thinking" | "speaking" | "working" | "waiting_for_you" | "done" | "error" | "sleeping";

/**
 * Every $def of the protocol, keyed by its schema name.
 */
export interface MeropeProtocolDefs {
  Meta?: Meta;
  Id?: Id;
  Tier?: Tier;
  Point?: Point;
  Rect?: Rect;
  WindowRef?: WindowRef;
  AxQuery?: AxQuery;
  AxRef?: AxRef;
  Mods?: Mods;
  DryRunPreview?: DryRunPreview;
  Request?: Request;
  Notification?: Notification;
  Response?: Response;
  ErrorResponse?: ErrorResponse;
  MethodParams?: MethodParams;
  EventParams?: EventParams;
  "p.sys.hello"?: PSysHello;
  "p.mutex.acquire"?: PMutexAcquire;
  "p.mutex.release"?: PMutexRelease;
  "p.motor.move"?: PMotorMove;
  "p.motor.click"?: PMotorClick;
  "p.motor.drag"?: PMotorDrag;
  "p.motor.scroll"?: PMotorScroll;
  "p.motor.type"?: PMotorType;
  "p.motor.key"?: PMotorKey;
  "p.motor.paste"?: PMotorPaste;
  "p.ax.snapshot"?: PAxSnapshot;
  "p.ax.find"?: PAxFind;
  "p.ax.invoke"?: PAxInvoke;
  "p.ax.set_value"?: PAxSetValue;
  "p.ax.read"?: PAxRead;
  "p.screen.capture"?: PScreenCapture;
  "p.screen.roi_diff"?: PScreenRoiDiff;
  "p.screen.settle"?: PScreenSettle;
  "p.halo.attach"?: PHaloAttach;
  "p.gate.confirm_request"?: PGateConfirmRequest;
  "p.palette.run"?: PPaletteRun;
  "p.skill.run"?: PSkillRun;
  "p.skill.id"?: PSkillId;
  "p.skill.rea_propose"?: PSkillReaPropose;
  "e.mutex.preempted"?: EMutexPreempted;
  "e.ax.window_moved"?: EAxWindowMoved;
  "e.tier.step"?: ETierStep;
  "e.tier.escalated"?: ETierEscalated;
  "e.halo.geometry"?: EHaloGeometry;
  "e.gate.confirm_reply"?: EGateConfirmReply;
  "p.record.start"?: PRecordStart;
  "p.record.stop"?: PRecordStop;
  "e.task.finished"?: ETaskFinished;
  "e.tier.verified"?: ETierVerified;
  "e.halo.state"?: EHaloState;
  FaceState?: FaceState;
  FaceJob?: FaceJob;
  "e.face.state"?: EFaceState;
  "e.chat.message"?: EChatMessage;
  "e.approval.request"?: EApprovalRequest;
  "e.approval.closed"?: EApprovalClosed;
  "p.approval.answer"?: PApprovalAnswer;
  "p.ask.send"?: PAskSend;
  "p.face.hello"?: PFaceHello;
  BoxInfo?: BoxInfo;
  "e.box.state"?: EBoxState;
  "p.box.list"?: PBoxList;
  "p.box.screen"?: PBoxScreen;
  "p.box.takeover"?: PBoxTakeover;
  "p.box.handoff_done"?: PBoxHandoffDone;
}
export interface Meta {
  trace_id: string;
  step_id?: string;
  tier?: Tier;
  /**
   * Unix epoch seconds, float.
   */
  ts: number;
}
export interface Point {
  x: number;
  y: number;
}
export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}
/**
 * A top-level window. hwnd on Windows, pid+window_number on macOS.
 */
export interface WindowRef {
  hwnd?: number;
  pid?: number;
  window_number?: number;
  title?: string;
}
/**
 * Find an accessibility element. role uses UIA ControlType names; Motor maps them to AXRole on macOS.
 */
export interface AxQuery {
  role?: string;
  name?: string;
  name_re?: string;
  automation_id?: string;
  ancestor?: AxQuery;
  index?: number;
}
export interface DryRunPreview {
  bbox_preview: Rect;
  path?: Point[];
}
export interface Response {
  jsonrpc: "2.0";
  id: Id;
  result: unknown;
}
export interface ErrorResponse {
  jsonrpc: "2.0";
  id: Id | null;
  error: {
    /**
     * JSON-RPC standard codes plus Merope codes: -32004 TargetNotFound (ax.invoke/set_value/read), -32010 MutexPreempted, -32011 GateMismatch (optical and logical state disagree), -32012 PermissionMissing, -32013 DiffUnconfirmed, -32014 ProtocolVersionMismatch, -32015 Killed (Esc).
     */
    code: number;
    message: string;
    data?: {};
  };
}
export interface PSysHello {
  protocol_version: string;
  role: "shell" | "orchestrator" | "motor";
  caps?: string[];
  /**
   * Per-launch secret passed by environment variable from the Shell.
   */
  token?: string;
}
export interface PMutexAcquire {
  task_id: string;
  /**
   * yield (default): physical input pauses Merope. focus_lock: physical input is swallowed; Esc still kills.
   */
  mode: "yield" | "focus_lock";
  ttl_ms?: number;
}
export interface PMutexRelease {
  task_id: string;
}
export interface PMotorMove {
  to: Point;
  profile?: "human" | "fast";
  hover_dwell_ms?: number;
  dry_run?: boolean;
}
export interface PMotorClick {
  at?: Point;
  button?: "left" | "right" | "middle";
  count?: number;
  mods?: Mods;
  dry_run?: boolean;
}
export interface PMotorDrag {
  from: Point;
  to: Point;
  button?: "left" | "right" | "middle";
  mods?: Mods;
  dry_run?: boolean;
}
export interface PMotorScroll {
  at?: Point;
  dx?: number;
  dy?: number;
  inertial?: boolean;
  dry_run?: boolean;
}
export interface PMotorType {
  text: string;
  cadence?: "human" | "fast";
  /**
   * Mask in logs, Halo and recordings.
   */
  secret?: boolean;
  dry_run?: boolean;
}
export interface PMotorKey {
  /**
   * e.g. "ctrl+shift+t", "Enter"; meta = Win/Cmd.
   */
  combo: string;
  dry_run?: boolean;
}
export interface PMotorPaste {
  text: string;
  secret?: boolean;
  /**
   * Skip clipboard history and cloud sync (as winput.paste_text does today).
   */
  private_clipboard?: boolean;
  dry_run?: boolean;
}
export interface PAxSnapshot {
  window?: WindowRef;
  depth?: number;
  roi?: Rect;
  deadline_ms?: number;
}
export interface PAxFind {
  query: AxQuery;
  window?: WindowRef;
}
export interface PScreenCapture {
  roi?: Rect;
  window?: WindowRef;
  /**
   * FinOps cap (CLAUDE.md §5): never above 1024.
   */
  max_side?: number;
  /**
   * Keep as a baseline for a later roi_diff; returns baseline_id.
   */
  baseline?: boolean;
}
export interface PScreenRoiDiff {
  roi: Rect;
  baseline_id: string;
  after_ms?: number;
  min_ratio?: number;
}
export interface PScreenSettle {
  timeout_ms?: number;
}
export interface PHaloAttach {
  target: WindowRef;
  color?: string;
  label?: string;
}
export interface PGateConfirmRequest {
  gate_id: string;
  /**
   * Plain-language action shown in the Halo pill.
   */
  action: string;
  risk: "external" | "destructive" | "secret";
  /**
   * Raw spec, shown only in a collapsed drawer.
   */
  detail?: {};
}
export interface PPaletteRun {
  action_id: string;
  params?: {};
}
export interface PSkillRun {
  id: string;
  params?: {};
  dry_run?: boolean;
  max_tier?: Tier;
}
export interface PSkillId {
  id: string;
}
export interface PSkillReaPropose {
  recording_id: string;
}
export interface EMutexPreempted {
  task_id: string;
  cause: "physical_mouse" | "physical_key" | "esc";
}
export interface EAxWindowMoved {
  window: WindowRef;
  rect: Rect;
}
export interface ETierStep {
  tier: Tier;
  step: number;
  of: number;
  /**
   * Human-readable, no raw logs (CLAUDE.md §3.2).
   */
  label: string;
}
export interface ETierEscalated {
  from: Tier;
  to: Tier;
  reason: string;
}
export interface EHaloGeometry {
  window: WindowRef;
  rect: Rect;
  dpi: number;
}
export interface EGateConfirmReply {
  gate_id: string;
  ok: boolean;
}
export interface PRecordStart {
  recording_id: string;
  dir: string;
  keyframes?: boolean;
}
export interface PRecordStop {
  recording_id: string;
}
export interface ETaskFinished {
  task_id: string;
  ok: boolean;
  tier?: Tier | null;
  paused?: boolean;
  error?: string | null;
  escalations?: unknown[];
}
/**
 * A step was confirmed (Halo card [Verified ✓]).
 */
export interface ETierVerified {
  step: number;
  ok: boolean;
  /**
   * Plain words: what confirmed it.
   */
  how?: string;
  ratio?: number;
}
export interface EHaloState {
  state: "idle" | "looking" | "acting" | "waiting" | "stopped";
  reason?: string;
}
export interface FaceJob {
  id: string;
  sister: string;
  title: string;
  status: "queued" | "working" | "needs_you" | "done" | "failed" | "stopped";
  /**
   * Which computer the sister works on: this PC or a paired Linux box (merope/boxes); absent = this PC.
   */
  where?: "pc" | "linux";
  /**
   * The Linux box's name when where = linux.
   */
  box?: string;
}
/**
 * Orch -> shell, at most 30 Hz and only on change (merope/face_bus.py). Sent once on connect, then deltas are never partial: every message is the whole current face.
 */
export interface EFaceState {
  state: FaceState;
  /**
   * The sister (companion or job agent key) the state is about; absent = Merope.
   */
  sister?: string;
  /**
   * Microphone level while listening (RMS, 0..1).
   */
  mic?: number;
  /**
   * Speaker output level while speaking (RMS, 0..1).
   */
  amp?: number;
  /**
   * Pointer position as 0..1 of the screen it is on; sent only while a shell view window is visible.
   */
  cursor?: {
    x: number;
    y: number;
  };
  /**
   * The word being spoken now (TTS word timings).
   */
  word?: string;
  /**
   * Merope's small mood (merope/mood.py), from real events: success streaks, failures, corrections, the hour and quiet hours. The face may add a subtle variation; absent = the mood is switched off.
   */
  mood?: "calm" | "focused" | "pleased" | "apologetic" | "tired";
  /**
   * Background jobs not yet finished (plus ones finished in the last minute).
   */
  jobs?: FaceJob[];
}
/**
 * Orch -> shell: a chat line. Streaming: the same id is sent again with the grown text; done=true closes it.
 */
export interface EChatMessage {
  id: string;
  role: "user" | "assistant" | "sister";
  sister?: string;
  text: string;
  done: boolean;
}
/**
 * Orch -> shell: a consent card is open (the same card as the QML Consent window and Telegram). Answer with approval.answer.
 */
export interface EApprovalRequest {
  id: string;
  title: string;
  /**
   * Exactly what will run or be sent, shown verbatim.
   */
  exact: string;
  can_always: boolean;
}
/**
 * Orch -> shell: the card was answered (anywhere: shell, QML, phone, timeout); remove it.
 */
export interface EApprovalClosed {
  id: string;
  verdict?: string;
}
/**
 * Shell -> orch. First answer wins; result {ok:false} when the card was already answered.
 */
export interface PApprovalAnswer {
  id: string;
  verdict: "allow_once" | "always" | "deny";
}
/**
 * Shell -> orch: the same path as the chat composer and the Ask bar (app.ask).
 */
export interface PAskSend {
  text: string;
}
/**
 * Shell -> orch: send the current face.state (and open approval cards) now.
 */
export interface PFaceHello {}
/**
 * One paired Linux box (merope/boxes/registry.py status_all).
 */
export interface BoxInfo {
  name: string;
  kind: "linux";
  ready: boolean;
  /**
   * One plain sentence: Ready, busy, or what is missing.
   */
  detail: string;
  parts?: {};
  busy?: number;
  /**
   * Agents may work on this box (Settings > Where agents work).
   */
  use?: boolean;
  address?: string;
  /**
   * The run the user would take over.
   */
  job?: {
    id?: string;
    title?: string;
    sister?: string;
  } | null;
  /**
   * A sister asked the user to step in (guided.py card).
   */
  handoff?: {
    reason?: string;
  } | null;
  /**
   * The user took over: the sister is paused.
   */
  paused?: boolean;
}
/**
 * Orch -> shell: the paired boxes, on every change (the box view).
 */
export interface EBoxState {
  where: "auto" | "pc";
  boxes: BoxInfo[];
}
/**
 * Shell -> orch: the same payload as box.state, now.
 */
export interface PBoxList {}
/**
 * Shell -> orch: open the box screen relay (127.0.0.1) -> {box, port, password, path}; port 0 = not available.
 */
export interface PBoxScreen {
  box: string;
}
/**
 * Shell -> orch: Take over (on: the sister pauses, input goes to the box) or Done (off).
 */
export interface PBoxTakeover {
  box: string;
  on: boolean;
}
/**
 * Shell -> orch: the user finished what the sister asked on the box (the hand-off card's Done).
 */
export interface PBoxHandoffDone {
  box?: string;
  note?: string;
}

export const PROTOCOL_VERSION = "1.1.0";
