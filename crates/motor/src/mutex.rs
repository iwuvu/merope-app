//! Input Control Mutex (CLAUDE.md §5). While Merope holds it, the low-level hooks feed every input event here.
//!
//! - Events with the Merope marker are ours and pass.
//! - `yield` mode (default): a physical mouse move of more than 4 px, a click, a wheel turn or a key press pauses
//!   the mutex and emits `mutex.preempted{task_id, cause}`; the physical input passes. Motor calls then fail with
//!   -32010 until the Orchestrator re-acquires.
//! - `focus_lock` mode: physical input is swallowed (port of `inputblock.py`).
//! - Esc (key down) always kills: `mutex.killed`, the in-flight motion aborts at its next path point, motor calls
//!   fail with -32015 until re-acquired. The Esc key-down is swallowed, its key-up passes.
//! - TTL: the mutex releases itself when `ttl_ms` runs out (fail-open), and the hooks come off.
//!
//! `Core` is the pure state machine (unit-tested); `InputMutex` wraps it for the daemon.

use crate::input::{classify, InputEvent, InputKind, Origin, Verdict};
use crate::proto::{codes, MutexMode, Point, RpcError, RpcResult};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, Instant};

/// Physical mouse travel tolerated before yielding (desk vibration, sensor jitter).
pub const MOVE_TOLERANCE_PX: f64 = 4.0;
pub const DEFAULT_TTL_MS: u64 = 60_000;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Cause {
    PhysicalMouse,
    PhysicalKey,
    Esc,
}

impl Cause {
    pub fn as_str(&self) -> &'static str {
        match self {
            Cause::PhysicalMouse => "physical_mouse",
            Cause::PhysicalKey => "physical_key",
            Cause::Esc => "esc",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    Free,
    Held,
    Paused(Cause),
    Killed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Effect {
    None,
    Preempt(Cause),
    Kill,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Decision {
    pub verdict: Verdict,
    pub effect: Effect,
}

impl Decision {
    const PASS: Decision = Decision { verdict: Verdict::Pass, effect: Effect::None };
}

#[derive(Debug, Clone)]
pub struct Core {
    pub phase: Phase,
    pub task_id: Option<String>,
    pub mode: MutexMode,
    pub deadline: Option<Instant>,
    pub generation: u64,
    /// Where the cursor is supposed to be (last synthetic move, or where it was at acquire).
    anchor: Option<Point>,
}

impl Default for Core {
    fn default() -> Self {
        Core { phase: Phase::Free, task_id: None, mode: MutexMode::Yield, deadline: None, generation: 0, anchor: None }
    }
}

impl Core {
    pub fn acquire(&mut self, task_id: &str, mode: MutexMode, ttl_ms: u64, now: Instant, cursor: Option<Point>) -> u64 {
        self.generation += 1;
        self.phase = Phase::Held;
        self.task_id = Some(task_id.to_string());
        self.mode = mode;
        self.deadline = Some(now + Duration::from_millis(ttl_ms.clamp(100, 600_000)));
        self.anchor = cursor;
        self.generation
    }

    pub fn release(&mut self, task_id: &str) -> Result<(), String> {
        match &self.task_id {
            Some(t) if t == task_id => {
                *self = Core { generation: self.generation, ..Core::default() };
                Ok(())
            }
            Some(t) => Err(format!("the mutex is held by task {t:?}, not {task_id:?}")),
            None => Ok(()), // releasing a free mutex is harmless
        }
    }

    /// TTL check; true when it just expired (and the mutex is now free).
    pub fn expire(&mut self, now: Instant) -> bool {
        if self.phase != Phase::Free && self.deadline.is_some_and(|d| now >= d) {
            *self = Core { generation: self.generation, ..Core::default() };
            return true;
        }
        false
    }

    /// Hooks are needed while held, paused (Esc still kills) or killed until released.
    pub fn active(&self) -> bool {
        matches!(self.phase, Phase::Held | Phase::Paused(_))
    }

    /// May a motor action run now?
    pub fn check_motor(&self, now: Instant) -> RpcResult<()> {
        if self.deadline.is_some_and(|d| now >= d) {
            return Err(RpcError::new(codes::MUTEX_PREEMPTED, "input mutex expired (ttl); call mutex.acquire"));
        }
        match self.phase {
            Phase::Held => Ok(()),
            Phase::Free => Err(RpcError::new(codes::MUTEX_PREEMPTED, "input mutex not held; call mutex.acquire first")),
            Phase::Paused(c) => Err(RpcError::new(codes::MUTEX_PREEMPTED, "the user took over; re-acquire the mutex to resume")
                .with_data(json!({"cause": c.as_str(), "task_id": self.task_id}))),
            Phase::Killed => Err(RpcError::new(codes::KILLED, "stopped with Esc")
                .with_data(json!({"task_id": self.task_id}))),
        }
    }

    pub fn note_synthetic(&mut self, p: Point) {
        self.anchor = Some(p);
    }

    /// One hook event: decide pass/swallow and apply the state transition.
    pub fn on_input(&mut self, ev: &InputEvent, now: Instant) -> Decision {
        if !self.active() && self.phase != Phase::Killed {
            return Decision::PASS;
        }
        if self.deadline.is_some_and(|d| now >= d) {
            return Decision::PASS; // fail-open: the watchdog releases shortly
        }
        if classify(ev) == Origin::Ours {
            if ev.kind == InputKind::MouseMove {
                self.anchor = Some(Point::new(ev.x, ev.y));
            }
            return Decision::PASS;
        }
        if self.phase == Phase::Killed {
            return Decision::PASS;
        }
        // Esc always kills, in both modes and while paused.
        match ev.kind {
            InputKind::KeyDown { is_escape: true, .. } => {
                self.phase = Phase::Killed;
                return Decision { verdict: Verdict::Swallow, effect: Effect::Kill };
            }
            InputKind::KeyUp { is_escape: true, .. } => return Decision::PASS,
            _ => {}
        }
        if let Phase::Paused(_) = self.phase {
            return Decision::PASS; // already yielded: the user is driving
        }
        if self.mode == MutexMode::FocusLock {
            // Key-ups pass so nothing stays stuck down (keys held before acquire).
            if matches!(ev.kind, InputKind::KeyUp { .. } | InputKind::MouseUp(_)) {
                return Decision::PASS;
            }
            return Decision { verdict: Verdict::Swallow, effect: Effect::None };
        }
        let cause = match ev.kind {
            InputKind::MouseMove => {
                let p = Point::new(ev.x, ev.y);
                match self.anchor {
                    None => {
                        self.anchor = Some(p);
                        None
                    }
                    Some(a) if a.dist(&p) > MOVE_TOLERANCE_PX => Some(Cause::PhysicalMouse),
                    Some(_) => None,
                }
            }
            InputKind::MouseDown(_) | InputKind::Wheel { .. } => Some(Cause::PhysicalMouse),
            InputKind::MouseUp(_) => None,
            InputKind::KeyDown { .. } => Some(Cause::PhysicalKey),
            // a key let go that was pressed before acquire (e.g. the hotkey that started the task)
            InputKind::KeyUp { .. } => None,
        };
        match cause {
            Some(c) => {
                self.phase = Phase::Paused(c);
                Decision { verdict: Verdict::Pass, effect: Effect::Preempt(c) }
            }
            None => Decision::PASS,
        }
    }
}

pub type Emitter = Arc<dyn Fn(&str, Value) + Send + Sync>;

/// The daemon's mutex: `Core` behind a lock, plus the cancel flag in-flight motions poll between path points.
pub struct InputMutex {
    core: Mutex<Core>,
    cancel: AtomicBool,
    emit: Emitter,
    on_change: OnceLock<Box<dyn Fn() + Send + Sync>>,
}

impl InputMutex {
    pub fn new(emit: Emitter) -> Arc<Self> {
        Arc::new(InputMutex { core: Mutex::new(Core::default()), cancel: AtomicBool::new(false), emit, on_change: OnceLock::new() })
    }

    /// Called after every change of whether hooks are needed (the daemon installs or removes them).
    pub fn set_on_change(&self, f: Box<dyn Fn() + Send + Sync>) {
        let _ = self.on_change.set(f);
    }

    fn changed(&self) {
        if let Some(f) = self.on_change.get() {
            f();
        }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Core> {
        self.core.lock().unwrap_or_else(|e| e.into_inner())
    }

    pub fn acquire(self: &Arc<Self>, task_id: &str, mode: MutexMode, ttl_ms: Option<u64>, cursor: Option<Point>) -> Value {
        let ttl = ttl_ms.unwrap_or(DEFAULT_TTL_MS).clamp(100, 600_000);
        let gen = self.lock().acquire(task_id, mode, ttl, Instant::now(), cursor);
        self.cancel.store(false, Ordering::SeqCst);
        self.changed();
        let me = Arc::downgrade(self);
        std::thread::Builder::new()
            .name("mutex-ttl".into())
            .spawn(move || {
                std::thread::sleep(Duration::from_millis(ttl + 5));
                if let Some(m) = me.upgrade() {
                    let expired = {
                        let mut c = m.lock();
                        c.generation == gen && c.expire(Instant::now())
                    };
                    if expired {
                        m.cancel.store(true, Ordering::SeqCst);
                        (m.emit)("sys.log", json!({"level": "info", "msg": "input mutex ttl expired; released"}));
                        m.changed();
                    }
                }
            })
            .ok();
        json!({"ok": true, "task_id": task_id, "mode": mode, "ttl_ms": ttl})
    }

    pub fn release(&self, task_id: &str) -> RpcResult<Value> {
        self.lock().release(task_id).map_err(RpcError::invalid_params)?;
        self.cancel.store(true, Ordering::SeqCst);
        self.changed();
        Ok(json!({"ok": true}))
    }

    /// Hook thread entry: must stay fast.
    pub fn on_input(&self, ev: &InputEvent) -> Verdict {
        let (d, task) = {
            let mut c = self.lock();
            let d = c.on_input(ev, Instant::now());
            (d, c.task_id.clone())
        };
        match d.effect {
            Effect::None => {}
            Effect::Preempt(cause) => {
                self.cancel.store(true, Ordering::SeqCst);
                (self.emit)("mutex.preempted", json!({"task_id": task, "cause": cause.as_str()}));
            }
            Effect::Kill => {
                self.cancel.store(true, Ordering::SeqCst);
                (self.emit)("mutex.killed", json!({"task_id": task, "cause": "esc"}));
            }
        }
        d.verdict
    }

    pub fn active(&self) -> bool {
        self.lock().active()
    }

    /// Before a motor action.
    pub fn check(&self) -> RpcResult<()> {
        self.lock().check_motor(Instant::now())
    }

    /// Between path points / keystrokes: cheap flag first, then the state for the right error code.
    pub fn checkpoint(&self) -> RpcResult<()> {
        if self.cancel.load(Ordering::Relaxed) {
            let err = self.lock().check_motor(Instant::now());
            return Err(err.err().unwrap_or_else(|| RpcError::new(codes::MUTEX_PREEMPTED, "motion cancelled")));
        }
        Ok(())
    }

    pub fn note_synthetic(&self, p: Point) {
        self.lock().note_synthetic(p);
    }

    pub fn status(&self) -> Value {
        let c = self.lock();
        let phase = match c.phase {
            Phase::Free => "free".to_string(),
            Phase::Held => "held".to_string(),
            Phase::Paused(cause) => format!("paused:{}", cause.as_str()),
            Phase::Killed => "killed".to_string(),
        };
        json!({"phase": phase, "task_id": c.task_id, "mode": c.mode})
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proto::{Button, MEROPE_SIGNATURE};

    fn mv(x: f64, y: f64, ours: bool) -> InputEvent {
        InputEvent::new(InputKind::MouseMove, x, y, if ours { MEROPE_SIGNATURE } else { 0 }, ours)
    }
    fn key(down: bool, esc: bool) -> InputEvent {
        let k = if down {
            InputKind::KeyDown { code: if esc { 0x1B } else { 0x41 }, is_escape: esc, unicode: None }
        } else {
            InputKind::KeyUp { code: if esc { 0x1B } else { 0x41 }, is_escape: esc, unicode: None }
        };
        InputEvent::new(k, 0.0, 0.0, 0, false)
    }

    fn held(mode: MutexMode) -> (Core, Instant) {
        let now = Instant::now();
        let mut c = Core::default();
        c.acquire("t1", mode, 10_000, now, Some(Point::new(100.0, 100.0)));
        (c, now)
    }

    #[test]
    fn free_mutex_passes_everything_and_blocks_motor() {
        let mut c = Core::default();
        let now = Instant::now();
        assert_eq!(c.on_input(&key(true, true), now), Decision::PASS);
        assert_eq!(c.check_motor(now).unwrap_err().code, codes::MUTEX_PREEMPTED);
    }

    #[test]
    fn yield_on_physical_mouse_beyond_tolerance() {
        let (mut c, now) = held(MutexMode::Yield);
        assert!(c.check_motor(now).is_ok());
        // our own moves pass and move the anchor
        assert_eq!(c.on_input(&mv(500.0, 500.0, true), now), Decision::PASS);
        // jitter within 4 px of the anchor is ignored
        assert_eq!(c.on_input(&mv(503.0, 502.0, false), now), Decision::PASS);
        assert_eq!(c.phase, Phase::Held);
        let d = c.on_input(&mv(510.0, 500.0, false), now);
        assert_eq!(d, Decision { verdict: Verdict::Pass, effect: Effect::Preempt(Cause::PhysicalMouse) });
        assert_eq!(c.phase, Phase::Paused(Cause::PhysicalMouse));
        let e = c.check_motor(now).unwrap_err();
        assert_eq!(e.code, codes::MUTEX_PREEMPTED);
        // further physical input passes without new events
        assert_eq!(c.on_input(&mv(900.0, 900.0, false), now), Decision::PASS);
        // re-acquire resumes
        c.acquire("t1", MutexMode::Yield, 10_000, now, None);
        assert!(c.check_motor(now).is_ok());
    }

    #[test]
    fn yield_on_physical_key_and_click() {
        let (mut c, now) = held(MutexMode::Yield);
        // a key-up of a key pressed before acquire does not preempt
        assert_eq!(c.on_input(&key(false, false), now), Decision::PASS);
        assert_eq!(c.phase, Phase::Held);
        let d = c.on_input(&key(true, false), now);
        assert_eq!(d.effect, Effect::Preempt(Cause::PhysicalKey));
        assert_eq!(d.verdict, Verdict::Pass);

        let (mut c, now) = held(MutexMode::Yield);
        let click = InputEvent::new(InputKind::MouseDown(Button::Left), 100.0, 100.0, 0, false);
        assert_eq!(c.on_input(&click, now).effect, Effect::Preempt(Cause::PhysicalMouse));
        // our own click does not
        let (mut c, now) = held(MutexMode::Yield);
        let ours = InputEvent::new(InputKind::MouseDown(Button::Left), 1.0, 1.0, MEROPE_SIGNATURE, true);
        assert_eq!(c.on_input(&ours, now), Decision::PASS);
        assert_eq!(c.phase, Phase::Held);
    }

    #[test]
    fn foreign_injected_input_counts_as_physical() {
        let (mut c, now) = held(MutexMode::Yield);
        let ev = InputEvent::new(InputKind::KeyDown { code: 0x41, is_escape: false, unicode: None }, 0.0, 0.0, 100, true);
        assert_eq!(c.on_input(&ev, now).effect, Effect::Preempt(Cause::PhysicalKey));
    }

    #[test]
    fn focus_lock_swallows_physical_input() {
        let (mut c, now) = held(MutexMode::FocusLock);
        assert_eq!(c.on_input(&mv(400.0, 400.0, false), now), Decision { verdict: Verdict::Swallow, effect: Effect::None });
        assert_eq!(c.on_input(&key(true, false), now).verdict, Verdict::Swallow);
        assert_eq!(c.on_input(&key(false, false), now).verdict, Verdict::Pass);
        assert_eq!(c.on_input(&mv(400.0, 400.0, true), now).verdict, Verdict::Pass);
        assert_eq!(c.phase, Phase::Held);
        assert!(c.check_motor(now).is_ok());
    }

    #[test]
    fn esc_kills_in_every_mode() {
        for mode in [MutexMode::Yield, MutexMode::FocusLock] {
            let (mut c, now) = held(mode);
            let d = c.on_input(&key(true, true), now);
            assert_eq!(d, Decision { verdict: Verdict::Swallow, effect: Effect::Kill });
            assert_eq!(c.phase, Phase::Killed);
            assert_eq!(c.check_motor(now).unwrap_err().code, codes::KILLED);
            assert_eq!(c.on_input(&key(false, true), now).verdict, Verdict::Pass);
            // a second Esc does not emit again
            assert_eq!(c.on_input(&key(true, true), now), Decision::PASS);
        }
        // Esc while paused also kills
        let (mut c, now) = held(MutexMode::Yield);
        c.on_input(&key(true, false), now);
        assert_eq!(c.on_input(&key(true, true), now).effect, Effect::Kill);
    }

    #[test]
    fn ttl_fails_open() {
        let now = Instant::now();
        let mut c = Core::default();
        c.acquire("t", MutexMode::FocusLock, 100, now, None);
        let later = now + Duration::from_millis(150);
        assert_eq!(c.on_input(&key(true, false), later), Decision::PASS);
        assert!(c.check_motor(later).is_err());
        assert!(c.expire(later));
        assert_eq!(c.phase, Phase::Free);
        assert!(!c.expire(later));
    }

    #[test]
    fn release_checks_task() {
        let (mut c, _) = held(MutexMode::Yield);
        assert!(c.release("other").is_err());
        assert!(c.release("t1").is_ok());
        assert_eq!(c.phase, Phase::Free);
        assert!(c.release("t1").is_ok());
    }

    #[test]
    fn runtime_emits_and_cancels() {
        let log: Arc<Mutex<Vec<(String, Value)>>> = Arc::default();
        let l2 = log.clone();
        let m = InputMutex::new(Arc::new(move |m: &str, v: Value| l2.lock().unwrap().push((m.to_string(), v))));
        assert!(m.check().is_err());
        m.acquire("job", MutexMode::Yield, Some(5000), Some(Point::new(0.0, 0.0)));
        assert!(m.check().is_ok() && m.checkpoint().is_ok());
        assert_eq!(m.on_input(&mv(50.0, 0.0, false)), Verdict::Pass);
        assert_eq!(m.checkpoint().unwrap_err().code, codes::MUTEX_PREEMPTED);
        m.acquire("job", MutexMode::Yield, Some(5000), None);
        assert!(m.checkpoint().is_ok());
        assert_eq!(m.on_input(&key(true, true)), Verdict::Swallow);
        assert_eq!(m.checkpoint().unwrap_err().code, codes::KILLED);
        let l = log.lock().unwrap();
        assert_eq!(l[0].0, "mutex.preempted");
        assert_eq!(l[0].1["cause"], "physical_mouse");
        assert_eq!(l[0].1["task_id"], "job");
        assert_eq!(l[1].0, "mutex.killed");
        drop(l);
        m.release("job").unwrap();
        assert!(!m.active());
    }

    #[test]
    fn runtime_ttl_watchdog_releases() {
        let m = InputMutex::new(Arc::new(|_: &str, _: Value| {}));
        m.acquire("job", MutexMode::FocusLock, Some(100), None);
        assert!(m.active());
        std::thread::sleep(Duration::from_millis(250));
        assert!(!m.active());
    }
}
