//! Method routing and the daemon state. Transport-agnostic: `rpc.rs` feeds it requests from the named pipe /
//! Unix socket / stdio and writes back what it returns.

use crate::ax::AxService;
use crate::hooks;
use crate::mutex::{Emitter, InputMutex};
use crate::proto::{self, codes, Point, Rect, RpcError, RpcResult, PROTOCOL_MAJOR, PROTOCOL_VERSION};
use crate::recorder::{Recorders, SECRET_ACTIVE};
use crate::screen::Baselines;
use crate::synth::{self, Backend, Runner};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, Weak};
use tokio::sync::mpsc::UnboundedSender;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Route {
    /// Implemented here.
    Motor,
    /// In the schema, owned by another process: -32601 with `data.owner`.
    Elsewhere(&'static str),
}

/// Every method Motor implements.
pub const MOTOR_METHODS: &[&str] = &[
    "sys.hello",
    "sys.ping",
    "sys.shutdown",
    "mutex.acquire",
    "mutex.release",
    "motor.move",
    "motor.click",
    "motor.drag",
    "motor.scroll",
    "motor.type",
    "motor.key",
    "motor.paste",
    "ax.snapshot",
    "ax.find",
    "ax.invoke",
    "ax.set_value",
    "ax.read",
    "screen.capture",
    "screen.roi_diff",
    "screen.settle",
    "preflight.run",
    "record.start",
    "record.stop",
    "halo.attach",
    "halo.detach",
];

pub fn route(method: &str) -> Option<Route> {
    if MOTOR_METHODS.contains(&method) {
        return Some(Route::Motor);
    }
    let ns = method.split('.').next().unwrap_or("");
    match ns {
        "palette" | "skill" | "task" | "gate" | "tier" => Some(Route::Elsewhere("orchestrator")),
        _ => None,
    }
}

// ------------------------------------------------------------------ events

/// Notifications to every connection that completed sys.hello.
#[derive(Default)]
pub struct EventBus {
    sinks: Mutex<Vec<UnboundedSender<String>>>,
    seq: AtomicU64,
}

impl EventBus {
    pub fn subscribe(&self, tx: UnboundedSender<String>) {
        self.sinks.lock().unwrap_or_else(|e| e.into_inner()).push(tx);
    }

    pub fn emit(&self, method: &str, params: Value) {
        let n = self.seq.fetch_add(1, Ordering::Relaxed);
        let ts = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_secs_f64();
        let msg = json!({
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
            "meta": {"trace_id": format!("motor-ev-{n:08}"), "ts": ts},
        })
        .to_string();
        self.sinks.lock().unwrap_or_else(|e| e.into_inner()).retain(|tx| tx.send(msg.clone()).is_ok());
    }
}

// ------------------------------------------------------------------ daemon

/// Per-connection state.
pub struct Session {
    pub hello: AtomicBool,
    pub tx: Option<UnboundedSender<String>>,
}

impl Session {
    pub fn new(tx: Option<UnboundedSender<String>>) -> Self {
        Session { hello: AtomicBool::new(false), tx }
    }
}

pub struct Daemon {
    pub events: Arc<EventBus>,
    pub mutex: Arc<InputMutex>,
    pub ax: Arc<AxService>,
    pub baselines: Baselines,
    pub recorders: Arc<Recorders>,
    pub halo: crate::halo::Halo,
    backend: Box<dyn Backend>,
    motor_lock: Mutex<()>,
    token: Option<String>,
    emitter: Emitter,
}

fn parse<T: serde::de::DeserializeOwned>(p: Option<Value>) -> RpcResult<T> {
    proto::parse(p)
}

impl Daemon {
    /// `token`: when set, sys.hello must carry it (MEROPE_RPC_TOKEN).
    pub fn new(token: Option<String>) -> Arc<Self> {
        let events = Arc::new(EventBus::default());
        let ev2 = events.clone();
        let emitter: Emitter = Arc::new(move |m: &str, p: Value| ev2.emit(m, p));
        let mutex = InputMutex::new(emitter.clone());
        let d = Arc::new(Daemon {
            events,
            mutex,
            ax: Arc::new(AxService::start()),
            baselines: Baselines::default(),
            recorders: Arc::new(Recorders::default()),
            halo: crate::halo::Halo::default(),
            backend: synth::backend(),
            motor_lock: Mutex::new(()),
            token: token.filter(|t| !t.is_empty()),
            emitter,
        });
        let weak: Weak<Daemon> = Arc::downgrade(&d);
        let w2 = weak.clone();
        d.mutex.set_on_change(Box::new(move || {
            if let Some(d) = w2.upgrade() {
                d.refresh_hooks();
            }
        }));
        hooks::set_handler(Arc::new(move |ev| match weak.upgrade() {
            Some(d) => {
                d.recorders.push(ev);
                d.mutex.on_input(ev)
            }
            None => crate::input::Verdict::Pass,
        }));
        d
    }

    /// Hooks run while the mutex is active or a recording is running.
    fn refresh_hooks(&self) {
        let active = self.mutex.active();
        if active || self.recorders.any() {
            if let Err(e) = hooks::start(active) {
                self.events.emit("sys.log", json!({"level": "warn", "msg": format!("input hooks unavailable: {e}")}));
            }
        } else {
            hooks::stop();
        }
    }

    fn runner(&self) -> Runner<'_> {
        Runner { backend: self.backend.as_ref(), mutex: &self.mutex, seed: synth::runtime_seed() }
    }

    fn cursor(&self) -> Point {
        self.backend.cursor_pos().unwrap_or_default()
    }

    /// Run a real (non-dry-run) motor action: mutex held, one action at a time.
    fn act<T>(&self, f: impl FnOnce(&Runner) -> RpcResult<T>) -> RpcResult<T> {
        self.mutex.check()?;
        let _g = self.motor_lock.lock().unwrap_or_else(|e| e.into_inner());
        self.mutex.check()?;
        f(&self.runner())
    }

    /// Where typing would land: the focused element's rect, else a box at the cursor.
    fn focus_box(&self) -> Rect {
        self.ax
            .focused()
            .ok()
            .map(|n| n.rect)
            .filter(|r| r.w > 0.0 && r.h > 0.0)
            .unwrap_or_else(|| synth::target_box(self.cursor(), 8.0))
    }

    pub fn handle(&self, sess: &Session, method: &str, params: Option<Value>) -> RpcResult<Value> {
        match route(method) {
            None => return Err(RpcError::new(codes::METHOD_NOT_FOUND, format!("method not found: {method}"))),
            Some(Route::Elsewhere(owner)) => {
                return Err(RpcError::new(codes::METHOD_NOT_FOUND, format!("{method} is served by the {owner}, not Motor"))
                    .with_data(json!({"owner": owner})))
            }
            Some(Route::Motor) => {}
        }
        if method != "sys.hello" && !sess.hello.load(Ordering::SeqCst) {
            return Err(RpcError::new(codes::INVALID_REQUEST, "call sys.hello first"));
        }
        match method {
            "sys.hello" => self.hello(sess, parse(params)?),
            "sys.ping" => Ok(json!({"pong": true, "mutex": self.mutex.status()})),
            "sys.shutdown" => {
                std::thread::spawn(|| {
                    std::thread::sleep(std::time::Duration::from_millis(150));
                    hooks::stop();
                    std::process::exit(0);
                });
                Ok(json!({"ok": true}))
            }
            "mutex.acquire" => {
                let p: proto::MutexAcquireParams = parse(params)?;
                let mut r = self.mutex.acquire(&p.task_id, p.mode, p.ttl_ms, self.backend.cursor_pos());
                r["hooks"] = json!(hooks::running());
                Ok(r)
            }
            "mutex.release" => {
                let p: proto::MutexReleaseParams = parse(params)?;
                self.mutex.release(&p.task_id)
            }
            "motor.move" => {
                let p: proto::MoveParams = parse(params)?;
                if p.dry_run {
                    let (plan, prev) = synth::preview_move(self.cursor(), p.to, p.profile, synth::runtime_seed());
                    return Ok(synth::preview_json(&prev, json!({"duration_ms": plan.duration_ms, "overshoot": plan.overshoot})));
                }
                self.act(|r| {
                    let plan = r.move_to(p.to, p.profile, None)?;
                    if let Some(d) = p.hover_dwell_ms {
                        r.sleep(d.min(5000))?;
                    }
                    Ok(json!({"ok": true, "to": p.to, "duration_ms": plan.duration_ms, "points": plan.points.len(), "overshoot": plan.overshoot}))
                })
            }
            "motor.click" => {
                let p: proto::ClickParams = parse(params)?;
                if p.dry_run {
                    let from = self.cursor();
                    let at = p.at.unwrap_or(from);
                    let path = match p.at {
                        Some(to) => synth::preview_move(from, to, proto::Profile::Human, synth::runtime_seed()).1.path,
                        None => vec![from],
                    };
                    let prev = proto::DryRunPreview { bbox_preview: synth::target_box(at, 12.0), path };
                    return Ok(synth::preview_json(&prev, json!({"button": p.button, "count": p.count, "mods": p.mods})));
                }
                self.act(|r| r.click(p.at, p.button, p.count, &p.mods, proto::Profile::Human, None))
            }
            "motor.drag" => {
                let p: proto::DragParams = parse(params)?;
                if p.dry_run {
                    let mut path = synth::preview_move(self.cursor(), p.from, proto::Profile::Human, synth::runtime_seed()).1.path;
                    path.extend(synth::preview_move(p.from, p.to, proto::Profile::Human, synth::runtime_seed() ^ 1).1.path);
                    let prev = proto::DryRunPreview { bbox_preview: Rect::bounding(&[p.from, p.to], 12.0), path };
                    return Ok(synth::preview_json(&prev, json!({"button": p.button})));
                }
                self.act(|r| r.drag(p.from, p.to, p.button, &p.mods))
            }
            "motor.scroll" => {
                let p: proto::ScrollParams = parse(params)?;
                if p.dry_run {
                    let at = p.at.unwrap_or_else(|| self.cursor());
                    let prev = proto::DryRunPreview { bbox_preview: synth::target_box(at, 50.0), path: vec![at] };
                    return Ok(synth::preview_json(&prev, json!({"dx": p.dx, "dy": p.dy, "inertial": p.inertial})));
                }
                self.act(|r| r.scroll(p.at, p.dx, p.dy, p.inertial))
            }
            "motor.type" => {
                let p: proto::TypeParams = parse(params)?;
                if p.dry_run {
                    let prev = proto::DryRunPreview { bbox_preview: self.focus_box(), path: vec![] };
                    return Ok(synth::preview_json(&prev, json!({"chars": p.text.chars().count(), "secret": p.secret})));
                }
                self.act(|r| {
                    SECRET_ACTIVE.store(p.secret, Ordering::SeqCst);
                    let res = r.type_text(&p.text, p.cadence);
                    SECRET_ACTIVE.store(false, Ordering::SeqCst);
                    res
                })
            }
            "motor.key" => {
                let p: proto::KeyParams = parse(params)?;
                synth::parse_combo(&p.combo).map_err(RpcError::invalid_params)?;
                if p.dry_run {
                    let prev = proto::DryRunPreview { bbox_preview: self.focus_box(), path: vec![] };
                    return Ok(synth::preview_json(&prev, json!({"combo": p.combo})));
                }
                self.act(|r| r.key_combo(&p.combo))
            }
            "motor.paste" => {
                let p: proto::PasteParams = parse(params)?;
                if p.dry_run {
                    let prev = proto::DryRunPreview { bbox_preview: self.focus_box(), path: vec![] };
                    return Ok(synth::preview_json(&prev, json!({"chars": p.text.chars().count(), "secret": p.secret})));
                }
                self.act(|r| {
                    SECRET_ACTIVE.store(p.secret, Ordering::SeqCst);
                    let res = r.paste(&p.text, p.private_clipboard);
                    SECRET_ACTIVE.store(false, Ordering::SeqCst);
                    res
                })
            }
            "ax.snapshot" => {
                let p: proto::AxSnapshotParams = parse(params)?;
                let tree = self.ax.snapshot(p.window, p.depth.unwrap_or(12), p.deadline_ms.unwrap_or(400), p.roi)?;
                Ok(serde_json::to_value(tree).unwrap_or(Value::Null))
            }
            "ax.find" => {
                let p: proto::AxFindParams = parse(params)?;
                let found = self.ax.find(p.query, p.window)?;
                Ok(found.map(|n| serde_json::to_value(n).unwrap_or(Value::Null)).unwrap_or(Value::Null))
            }
            "ax.invoke" => {
                let p: proto::AxInvokeParams = parse(params)?;
                let r = self.ax.resolve(proto::target(p.r#ref, p.query)?)?;
                if p.dry_run {
                    let rect = self.ax.rect_of(r.clone())?;
                    let prev = proto::DryRunPreview { bbox_preview: rect, path: vec![rect.center()] };
                    return Ok(synth::preview_json(&prev, json!({"ref": r, "pattern": p.pattern})));
                }
                self.ax.invoke(r.clone(), p.pattern)?;
                Ok(json!({"ok": true, "ref": r}))
            }
            "ax.set_value" => {
                let p: proto::AxSetValueParams = parse(params)?;
                let r = self.ax.resolve(proto::target(p.r#ref, p.query)?)?;
                if p.dry_run {
                    let rect = self.ax.rect_of(r.clone())?;
                    let prev = proto::DryRunPreview { bbox_preview: rect, path: vec![rect.center()] };
                    return Ok(synth::preview_json(&prev, json!({"ref": r, "chars": p.value.chars().count()})));
                }
                self.ax.set_value(r.clone(), p.value)?;
                Ok(json!({"ok": true, "ref": r}))
            }
            "ax.read" => {
                let p: proto::AxReadParams = parse(params)?;
                let r = self.ax.resolve(proto::target(p.r#ref, p.query)?)?;
                Ok(json!({"value": self.ax.read(r)?}))
            }
            "screen.capture" => {
                let p: proto::ScreenCaptureParams = parse(params)?;
                crate::screen::capture_json(&self.baselines, p.roi, p.window.as_ref(), p.max_side, p.baseline)
            }
            "screen.roi_diff" => {
                let p: proto::RoiDiffParams = parse(params)?;
                crate::screen::roi_diff(&self.baselines, p.roi, &p.baseline_id, p.after_ms, p.min_ratio)
            }
            "screen.settle" => {
                let p: proto::SettleParams = parse(params)?;
                crate::screen::settle(p.timeout_ms)
            }
            "preflight.run" => Ok(serde_json::to_value(crate::preflight::run()).unwrap_or(Value::Null)),
            "record.start" => {
                let p: proto::RecordStartParams = parse(params)?;
                let r = self.recorders.start(&p.recording_id, &p.dir, p.keyframes, self.ax.clone())?;
                self.refresh_hooks();
                Ok(r)
            }
            "record.stop" => {
                let p: proto::RecordStopParams = parse(params)?;
                let r = self.recorders.stop(&p.recording_id);
                self.refresh_hooks();
                r
            }
            "halo.attach" => {
                let p: proto::HaloAttachParams = parse(params)?;
                Ok(self.halo.attach(p.target, self.emitter.clone()))
            }
            "halo.detach" => Ok(self.halo.detach()),
            _ => Err(RpcError::new(codes::METHOD_NOT_FOUND, format!("method not found: {method}"))),
        }
    }

    fn hello(&self, sess: &Session, p: proto::HelloParams) -> RpcResult<Value> {
        let major = p.protocol_version.split('.').next().and_then(|m| m.parse::<u64>().ok());
        if major != Some(PROTOCOL_MAJOR) {
            return Err(RpcError::new(codes::PROTOCOL_VERSION_MISMATCH, format!(
                "protocol {} is not compatible with Motor {PROTOCOL_VERSION}",
                p.protocol_version
            ))
            .with_data(json!({"motor": PROTOCOL_VERSION})));
        }
        if let Some(t) = &self.token {
            if p.token.as_deref() != Some(t.as_str()) {
                return Err(RpcError::new(codes::PROTOCOL_VERSION_MISMATCH, "bad or missing token"));
            }
        }
        if !sess.hello.swap(true, Ordering::SeqCst) {
            if let Some(tx) = &sess.tx {
                self.events.subscribe(tx.clone());
            }
        }
        Ok(json!({
            "protocol_version": PROTOCOL_VERSION,
            "role": "motor",
            "pid": std::process::id(),
            "platform": std::env::consts::OS,
            "caps": ["motor", "mutex", "ax", "screen", "preflight", "record", "halo", "dry_run"],
        }))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn schema_methods() -> Vec<String> {
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../protocol/merope-rpc.schema.json");
        let s: Value = serde_json::from_str(&std::fs::read_to_string(&path).expect("schema file")).expect("schema json");
        s["$defs"]["MethodParams"]["properties"]["method"]["enum"]
            .as_array()
            .expect("method enum")
            .iter()
            .map(|v| v.as_str().unwrap().to_string())
            .collect()
    }

    const MOTOR_NAMESPACES: &[&str] = &["sys", "mutex", "motor", "ax", "screen", "preflight", "record"];

    #[test]
    fn schema_coverage() {
        let methods = schema_methods();
        assert!(methods.len() > 20);
        for m in &methods {
            let ns = m.split('.').next().unwrap();
            if MOTOR_NAMESPACES.contains(&ns) {
                assert_eq!(route(m), Some(Route::Motor), "schema method {m} is not handled by Motor");
            }
        }
        // everything Motor serves exists in the schema
        for m in MOTOR_METHODS {
            assert!(methods.iter().any(|s| s == m), "{m} is not in the schema");
        }
        assert_eq!(route("nope.nothing"), None);
        assert_eq!(route("palette.run"), Some(Route::Elsewhere("orchestrator")));
    }

    fn hello(d: &Daemon, s: &Session) {
        d.handle(s, "sys.hello", Some(json!({"protocol_version": "1.0.0", "role": "orchestrator"}))).unwrap();
    }

    #[test]
    fn hello_gate_version_and_token() {
        let d = Daemon::new(Some("sekrit".into()));
        let s = Session::new(None);
        assert_eq!(d.handle(&s, "sys.ping", None).unwrap_err().code, codes::INVALID_REQUEST);
        let e = d.handle(&s, "sys.hello", Some(json!({"protocol_version": "2.0.0", "role": "orchestrator", "token": "sekrit"}))).unwrap_err();
        assert_eq!(e.code, codes::PROTOCOL_VERSION_MISMATCH);
        let e = d.handle(&s, "sys.hello", Some(json!({"protocol_version": "1.0.0", "role": "orchestrator", "token": "wrong"}))).unwrap_err();
        assert_eq!(e.code, codes::PROTOCOL_VERSION_MISMATCH);
        let ok = d.handle(&s, "sys.hello", Some(json!({"protocol_version": "1.4.2", "role": "orchestrator", "token": "sekrit"}))).unwrap();
        assert_eq!(ok["role"], "motor");
        assert_eq!(d.handle(&s, "sys.ping", None).unwrap()["pong"], true);
    }

    #[test]
    fn unknown_and_foreign_methods() {
        let d = Daemon::new(None);
        let s = Session::new(None);
        hello(&d, &s);
        assert_eq!(d.handle(&s, "nope.x", None).unwrap_err().code, codes::METHOD_NOT_FOUND);
        let e = d.handle(&s, "skill.list", None).unwrap_err();
        assert_eq!(e.code, codes::METHOD_NOT_FOUND);
        assert_eq!(e.data.unwrap()["owner"], "orchestrator");
        assert_eq!(d.handle(&s, "motor.move", Some(json!({"bogus": 1}))).unwrap_err().code, codes::INVALID_PARAMS);
    }

    #[test]
    fn dry_runs_return_previews_without_mutex() {
        let d = Daemon::new(None);
        let s = Session::new(None);
        hello(&d, &s);
        let v = d.handle(&s, "motor.move", Some(json!({"to": {"x": 400, "y": 300}, "dry_run": true}))).unwrap();
        assert!(v["bbox_preview"]["w"].is_number());
        let path = v["path"].as_array().unwrap();
        assert!(path.len() > 2);
        assert_eq!(path.last().unwrap(), &json!({"x": 400.0, "y": 300.0}));
        let v = d.handle(&s, "motor.click", Some(json!({"at": {"x": 10, "y": 20}, "count": 2, "dry_run": true}))).unwrap();
        assert_eq!(v["bbox_preview"], json!({"x": -2.0, "y": 8.0, "w": 24.0, "h": 24.0}));
        let v = d.handle(&s, "motor.drag", Some(json!({"from": {"x": 0, "y": 0}, "to": {"x": 50, "y": 60}, "dry_run": true}))).unwrap();
        assert!(v["path"].as_array().unwrap().len() > 4);
        let v = d.handle(&s, "motor.scroll", Some(json!({"at": {"x": 5, "y": 5}, "dy": 3, "dry_run": true}))).unwrap();
        assert_eq!(v["path"], json!([{"x": 5.0, "y": 5.0}]));
        let v = d.handle(&s, "motor.key", Some(json!({"combo": "ctrl+s", "dry_run": true}))).unwrap();
        assert_eq!(v["combo"], "ctrl+s");
        assert!(d.handle(&s, "motor.key", Some(json!({"combo": "", "dry_run": true}))).is_err());
        let v = d.handle(&s, "motor.type", Some(json!({"text": "hunter2", "secret": true, "dry_run": true}))).unwrap();
        assert_eq!(v["chars"], 7);
        assert!(!v.to_string().contains("hunter2"));
    }

    #[test]
    fn real_motor_calls_need_the_mutex() {
        // These fail at the mutex check, before any input is injected.
        let d = Daemon::new(None);
        let s = Session::new(None);
        hello(&d, &s);
        for (m, p) in [
            ("motor.move", json!({"to": {"x": 1, "y": 1}})),
            ("motor.click", json!({})),
            ("motor.type", json!({"text": "x"})),
            ("motor.key", json!({"combo": "enter"})),
            ("motor.paste", json!({"text": "x"})),
            ("motor.scroll", json!({"dy": 1})),
            ("motor.drag", json!({"from": {"x": 1, "y": 1}, "to": {"x": 2, "y": 2}})),
        ] {
            assert_eq!(d.handle(&s, m, Some(p)).unwrap_err().code, codes::MUTEX_PREEMPTED, "{m}");
        }
        assert!(d.handle(&s, "mutex.release", Some(json!({"task_id": "none"}))).is_ok());
    }
}
