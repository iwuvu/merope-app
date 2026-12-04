//! Wire types for the Motor side of the Merope RPC.
//!
//! These are hand-written and mirror `protocol/merope-rpc.schema.json` (x-protocol-version 1.0.0). The schema is
//! the source of truth: when it changes, change these and run `cargo test -p merope-motor` (the
//! `schema_coverage` test loads the schema file and checks the dispatcher knows every method in it).
//!
//! Pending schema additions (implemented here, to be added to the schema by the lead):
//! - `motor.paste.dry_run` (boolean, default false), so every `motor.*` method supports dry-run.
//! - error `-32004 ElementNotFound` for `ax.invoke` / `ax.set_value` / `ax.read` whose query matches nothing.
//! - error data `{owner}` on `-32601` for methods that exist in the schema but belong to the Orchestrator or Shell.

use serde::{Deserialize, Serialize};
use serde_json::Value;

pub const PROTOCOL_VERSION: &str = "1.0.0";
pub const PROTOCOL_MAJOR: u64 = 1;

/// "MERO": stamped in `dwExtraInfo` (Windows) and `kCGEventSourceUserData` (macOS) on every event Merope injects.
/// Same value as `merope/winput.py` `MEROPE_SIGNATURE`.
pub const MEROPE_SIGNATURE: u64 = 0x4D45_524F;

/// JSON-RPC 2.0 codes plus the Merope codes from the schema's ErrorResponse description.
pub mod codes {
    pub const PARSE_ERROR: i64 = -32700;
    pub const INVALID_REQUEST: i64 = -32600;
    pub const METHOD_NOT_FOUND: i64 = -32601;
    pub const INVALID_PARAMS: i64 = -32602;
    pub const INTERNAL: i64 = -32603;
    /// Pending schema addition (ax.invoke / ax.set_value / ax.read target not found; ax.find returns null).
    pub const ELEMENT_NOT_FOUND: i64 = -32004;
    pub const MUTEX_PREEMPTED: i64 = -32010;
    pub const GATE_MISMATCH: i64 = -32011;
    pub const PERMISSION_MISSING: i64 = -32012;
    pub const DIFF_UNCONFIRMED: i64 = -32013;
    pub const PROTOCOL_VERSION_MISMATCH: i64 = -32014;
    pub const KILLED: i64 = -32015;
}

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct RpcError {
    pub code: i64,
    pub message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub data: Option<Value>,
}

impl RpcError {
    pub fn new(code: i64, message: impl Into<String>) -> Self {
        RpcError { code, message: message.into(), data: None }
    }
    pub fn with_data(mut self, data: Value) -> Self {
        self.data = Some(data);
        self
    }
    pub fn invalid_params(message: impl Into<String>) -> Self {
        Self::new(codes::INVALID_PARAMS, message)
    }
    pub fn internal(message: impl Into<String>) -> Self {
        Self::new(codes::INTERNAL, message)
    }
    pub fn permission(check: &str, message: impl Into<String>) -> Self {
        Self::new(codes::PERMISSION_MISSING, message).with_data(serde_json::json!({ "check": check }))
    }
    pub fn unsupported(what: &str) -> Self {
        Self::permission("platform", format!("{what} is not supported on this platform"))
    }
    pub fn not_found(message: impl Into<String>) -> Self {
        Self::new(codes::ELEMENT_NOT_FOUND, message)
    }
}

impl std::fmt::Display for RpcError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} ({})", self.message, self.code)
    }
}

impl std::error::Error for RpcError {}

pub type RpcResult<T> = Result<T, RpcError>;

/// Incoming envelope (request or notification). `meta` is required by the schema; Motor tolerates its absence.
#[derive(Debug, Clone, Deserialize)]
pub struct Incoming {
    pub jsonrpc: Option<String>,
    #[serde(default)]
    pub id: Option<Value>,
    pub method: Option<String>,
    #[serde(default)]
    pub params: Option<Value>,
    #[serde(default)]
    pub meta: Option<Value>,
}

// ------------------------------------------------------------------ shared defs

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Default)]
#[serde(deny_unknown_fields)]
pub struct Point {
    pub x: f64,
    pub y: f64,
}

impl Point {
    pub fn new(x: f64, y: f64) -> Self {
        Point { x, y }
    }
    pub fn dist(&self, o: &Point) -> f64 {
        ((self.x - o.x).powi(2) + (self.y - o.y).powi(2)).sqrt()
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Default)]
#[serde(deny_unknown_fields)]
pub struct Rect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

impl Rect {
    pub fn new(x: f64, y: f64, w: f64, h: f64) -> Self {
        Rect { x, y, w: w.max(0.0), h: h.max(0.0) }
    }
    pub fn center(&self) -> Point {
        Point::new(self.x + self.w / 2.0, self.y + self.h / 2.0)
    }
    pub fn right(&self) -> f64 {
        self.x + self.w
    }
    pub fn bottom(&self) -> f64 {
        self.y + self.h
    }
    pub fn contains(&self, p: &Point) -> bool {
        p.x >= self.x && p.y >= self.y && p.x < self.right() && p.y < self.bottom()
    }
    pub fn intersection(&self, o: &Rect) -> Option<Rect> {
        let x = self.x.max(o.x);
        let y = self.y.max(o.y);
        let r = self.right().min(o.right());
        let b = self.bottom().min(o.bottom());
        (r > x && b > y).then(|| Rect::new(x, y, r - x, b - y))
    }
    pub fn intersects(&self, o: &Rect) -> bool {
        self.intersection(o).is_some()
    }
    /// Bounding box of points, padded by `pad` on each side.
    pub fn bounding(points: &[Point], pad: f64) -> Rect {
        if points.is_empty() {
            return Rect::default();
        }
        let (mut x0, mut y0, mut x1, mut y1) = (f64::MAX, f64::MAX, f64::MIN, f64::MIN);
        for p in points {
            x0 = x0.min(p.x);
            y0 = y0.min(p.y);
            x1 = x1.max(p.x);
            y1 = y1.max(p.y);
        }
        Rect::new(x0 - pad, y0 - pad, x1 - x0 + 2.0 * pad, y1 - y0 + 2.0 * pad)
    }
}

/// A top-level window: hwnd on Windows, pid + window_number on macOS.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Default)]
#[serde(deny_unknown_fields)]
pub struct WindowRef {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub hwnd: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub pid: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub window_number: Option<i64>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub title: Option<String>,
}

/// Accessibility query. `role` uses UIA ControlType names; macOS maps them through `ax::roles`.
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Default)]
#[serde(deny_unknown_fields)]
pub struct AxQuery {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub role: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub name_re: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub automation_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ancestor: Option<Box<AxQuery>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub index: Option<usize>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Hash)]
#[serde(rename_all = "lowercase")]
pub enum Mod {
    Ctrl,
    Alt,
    Shift,
    Meta,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default, Hash)]
#[serde(rename_all = "lowercase")]
pub enum Button {
    #[default]
    Left,
    Right,
    Middle,
}

impl Button {
    pub fn as_str(&self) -> &'static str {
        match self {
            Button::Left => "left",
            Button::Right => "right",
            Button::Middle => "middle",
        }
    }
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "lowercase")]
pub enum Profile {
    #[default]
    Human,
    Fast,
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct DryRunPreview {
    pub bbox_preview: Rect,
    pub path: Vec<Point>,
}

fn default_true() -> bool {
    true
}
fn default_count() -> u8 {
    1
}

// ------------------------------------------------------------------ method params (p.*)

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HelloParams {
    pub protocol_version: String,
    pub role: String,
    #[serde(default)]
    pub caps: Option<Vec<String>>,
    #[serde(default)]
    pub token: Option<String>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "snake_case")]
pub enum MutexMode {
    #[default]
    Yield,
    FocusLock,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MutexAcquireParams {
    pub task_id: String,
    #[serde(default)]
    pub mode: MutexMode,
    #[serde(default)]
    pub ttl_ms: Option<u64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MutexReleaseParams {
    pub task_id: String,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MoveParams {
    pub to: Point,
    #[serde(default)]
    pub profile: Profile,
    #[serde(default)]
    pub hover_dwell_ms: Option<u64>,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ClickParams {
    #[serde(default)]
    pub at: Option<Point>,
    #[serde(default)]
    pub button: Button,
    #[serde(default = "default_count")]
    pub count: u8,
    #[serde(default)]
    pub mods: Vec<Mod>,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DragParams {
    pub from: Point,
    pub to: Point,
    #[serde(default)]
    pub button: Button,
    #[serde(default)]
    pub mods: Vec<Mod>,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ScrollParams {
    #[serde(default)]
    pub at: Option<Point>,
    #[serde(default)]
    pub dx: f64,
    #[serde(default)]
    pub dy: f64,
    #[serde(default = "default_true")]
    pub inertial: bool,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TypeParams {
    pub text: String,
    #[serde(default)]
    pub cadence: Profile,
    #[serde(default)]
    pub secret: bool,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct KeyParams {
    pub combo: String,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PasteParams {
    pub text: String,
    #[serde(default)]
    pub secret: bool,
    #[serde(default = "default_true")]
    pub private_clipboard: bool,
    /// Pending schema addition.
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct AxSnapshotParams {
    #[serde(default)]
    pub window: Option<WindowRef>,
    #[serde(default)]
    pub depth: Option<u32>,
    #[serde(default)]
    pub roi: Option<Rect>,
    #[serde(default)]
    pub deadline_ms: Option<u64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxFindParams {
    pub query: AxQuery,
    #[serde(default)]
    pub window: Option<WindowRef>,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "lowercase")]
pub enum AxPattern {
    #[default]
    Invoke,
    Toggle,
    Select,
    Expand,
    Collapse,
    Focus,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxInvokeParams {
    #[serde(default, rename = "ref")]
    pub r#ref: Option<String>,
    #[serde(default)]
    pub query: Option<AxQuery>,
    #[serde(default)]
    pub pattern: AxPattern,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxSetValueParams {
    #[serde(default, rename = "ref")]
    pub r#ref: Option<String>,
    #[serde(default)]
    pub query: Option<AxQuery>,
    pub value: String,
    #[serde(default)]
    pub secret: bool,
    #[serde(default)]
    pub dry_run: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AxReadParams {
    #[serde(default, rename = "ref")]
    pub r#ref: Option<String>,
    #[serde(default)]
    pub query: Option<AxQuery>,
}

/// `ref` xor `query`, as the schema's oneOf requires.
pub enum Target {
    Ref(String),
    Query(AxQuery),
}

pub fn target(r: Option<String>, q: Option<AxQuery>) -> RpcResult<Target> {
    match (r, q) {
        (Some(r), None) => Ok(Target::Ref(r)),
        (None, Some(q)) => Ok(Target::Query(q)),
        _ => Err(RpcError::invalid_params("give exactly one of `ref` or `query`")),
    }
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct ScreenCaptureParams {
    #[serde(default)]
    pub roi: Option<Rect>,
    #[serde(default)]
    pub window: Option<WindowRef>,
    #[serde(default)]
    pub max_side: Option<u32>,
    #[serde(default)]
    pub baseline: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RoiDiffParams {
    pub roi: Rect,
    pub baseline_id: String,
    #[serde(default)]
    pub after_ms: Option<u64>,
    #[serde(default)]
    pub min_ratio: Option<f64>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(deny_unknown_fields)]
pub struct SettleParams {
    #[serde(default)]
    pub timeout_ms: Option<u64>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct HaloAttachParams {
    pub target: WindowRef,
    #[serde(default)]
    pub color: Option<String>,
    #[serde(default)]
    pub label: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecordStartParams {
    pub recording_id: String,
    pub dir: String,
    #[serde(default = "default_true")]
    pub keyframes: bool,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecordStopParams {
    pub recording_id: String,
}

/// Parse params into `T`, mapping serde errors to -32602.
pub fn parse<T: serde::de::DeserializeOwned>(params: Option<Value>) -> RpcResult<T> {
    let v = match params {
        None | Some(Value::Null) => Value::Object(Default::default()),
        Some(v) => v,
    };
    serde_json::from_value(v).map_err(|e| RpcError::invalid_params(format!("bad params: {e}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rect_helpers() {
        let r = Rect::new(10.0, 10.0, 20.0, 10.0);
        assert_eq!(r.center(), Point::new(20.0, 15.0));
        assert!(r.contains(&Point::new(10.0, 10.0)));
        assert!(!r.contains(&Point::new(30.0, 10.0)));
        assert_eq!(r.intersection(&Rect::new(25.0, 0.0, 100.0, 12.0)), Some(Rect::new(25.0, 10.0, 5.0, 2.0)));
        assert!(r.intersection(&Rect::new(100.0, 100.0, 1.0, 1.0)).is_none());
        let b = Rect::bounding(&[Point::new(1.0, 2.0), Point::new(5.0, -1.0)], 1.0);
        assert_eq!(b, Rect::new(0.0, -2.0, 6.0, 5.0));
    }

    #[test]
    fn params_parse_and_reject_unknown() {
        let p: ClickParams = parse(Some(serde_json::json!({"at": {"x": 1, "y": 2}, "mods": ["ctrl"]}))).unwrap();
        assert_eq!(p.count, 1);
        assert_eq!(p.button, Button::Left);
        assert_eq!(p.mods, vec![Mod::Ctrl]);
        let e = parse::<ClickParams>(Some(serde_json::json!({"bogus": 1}))).unwrap_err();
        assert_eq!(e.code, codes::INVALID_PARAMS);
        let s: ScrollParams = parse(None).unwrap();
        assert!(s.inertial);
        let m: MutexAcquireParams =
            parse(Some(serde_json::json!({"task_id": "t", "mode": "focus_lock"}))).unwrap();
        assert_eq!(m.mode, MutexMode::FocusLock);
        let i: AxInvokeParams = parse(Some(serde_json::json!({"ref": "w1:3"}))).unwrap();
        assert_eq!(i.r#ref.as_deref(), Some("w1:3"));
        assert!(target(None, None).is_err());
    }
}
