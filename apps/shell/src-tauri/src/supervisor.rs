//! Supervisor: starts the Orchestrator (`python -m merope.orchestrator`) and the Motor daemon
//! (`merope-motor`) as children, learns the Orchestrator's port from its `MEROPE_ORCH_READY port=<n>`
//! stdout line, and kills both on exit. A missing piece is logged and the shell falls back to mock mode;
//! it never crashes the app.
//!
//! Env:
//! - `MEROPE_ORCH_PORT` (non-zero) + `MEROPE_RPC_TOKEN`: connect to an Orchestrator you started yourself; spawn nothing.
//! - `MEROPE_MOCK=1`: spawn nothing, use the frontend's mock Orchestrator.
//! - `MEROPE_ROOT`: the `merope/` folder (default in dev: three levels above this crate).
//! - `MEROPE_PYTHON`: interpreter (default `<root>/.venv/Scripts/python.exe` or `<root>/.venv/bin/python`).
//! - `MEROPE_SPAWN_MOTOR=0`: don't start Motor here (the Orchestrator spawns it over stdio).
//! - `MEROPE_MOTOR`: Motor binary (default `<root>/target/{debug,release}/merope-motor`, then next to this exe).
//!
//! Cleanup: children are killed on `RunEvent::Exit`. On Windows each child is also put in a Job Object with
//! KILL_ON_JOB_CLOSE, so they die even if the shell crashes. (Grandchildren spawned before the child joins
//! the job, e.g. by a venv launcher in its first instants, can escape it; the explicit kill still runs.)

use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

use tauri::{AppHandle, Emitter};
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

use crate::log;

const READY_PREFIX: &str = "MEROPE_ORCH_READY port=";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Status {
    /// Nothing to connect to: mock mode.
    Absent,
    /// Not decided yet (setup hasn't run) or Orchestrator spawned and waiting for its READY line.
    Starting,
    Ready,
}

struct EndpointState {
    status: Status,
    port: Option<u16>,
    token: Option<String>,
}

struct Inner {
    ep: Mutex<EndpointState>,
    app: Mutex<Option<AppHandle>>,
    cv: Condvar,
    children: Mutex<Vec<(&'static str, CommandChild)>>,
    #[cfg(windows)]
    job: Option<job::Job>,
}

#[derive(Clone)]
pub struct Supervisor(Arc<Inner>);

impl Default for Supervisor {
    fn default() -> Self {
        Self(Arc::new(Inner {
            // Webviews may ask before Tauri's setup hook starts us, so begin "undecided" and wait.
            ep: Mutex::new(EndpointState { status: Status::Starting, port: None, token: None }),
            app: Mutex::new(None),
            cv: Condvar::new(),
            children: Mutex::new(Vec::new()),
            #[cfg(windows)]
            job: job::Job::kill_on_close().map_err(|e| log!("job object unavailable: {e}")).ok(),
        }))
    }
}

/// Parse `MEROPE_ORCH_READY port=<n>` (anywhere in the line).
pub fn parse_ready(line: &str) -> Option<u16> {
    let rest = &line[line.find(READY_PREFIX)? + READY_PREFIX.len()..];
    let digits: String = rest.chars().take_while(|c| c.is_ascii_digit()).collect();
    digits.parse().ok().filter(|p| *p != 0)
}

fn random_token() -> String {
    let mut b = [0u8; 32];
    if getrandom::fill(&mut b).is_err() {
        // Extremely unlikely; fall back to time-based entropy rather than failing to start.
        let n = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_nanos();
        b[..16].copy_from_slice(&n.to_le_bytes());
    }
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn exe_name(base: &str) -> String {
    if cfg!(windows) { format!("{base}.exe") } else { base.to_string() }
}

fn merope_root() -> Option<PathBuf> {
    if let Ok(r) = std::env::var("MEROPE_ROOT") {
        return Some(PathBuf::from(r));
    }
    // Dev: apps/shell/src-tauri → merope/
    let dev = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../..");
    if dev.join("merope").is_dir() {
        return dev.canonicalize().ok().map(strip_verbatim);
    }
    None
}

/// `canonicalize` on Windows yields `\\?\C:\…`, which Python's `-m` and cwd handling dislike.
fn strip_verbatim(p: PathBuf) -> PathBuf {
    let s = p.to_string_lossy();
    match s.strip_prefix(r"\\?\") {
        Some(rest) => PathBuf::from(rest),
        None => p,
    }
}

fn find_python(root: &Path) -> Option<PathBuf> {
    if let Ok(p) = std::env::var("MEROPE_PYTHON") {
        return Some(PathBuf::from(p));
    }
    let p = if cfg!(windows) { root.join(".venv/Scripts/python.exe") } else { root.join(".venv/bin/python") };
    p.exists().then_some(p)
}

fn find_motor(root: Option<&Path>) -> Option<PathBuf> {
    if let Ok(p) = std::env::var("MEROPE_MOTOR") {
        return Some(PathBuf::from(p)).filter(|p| p.exists());
    }
    let exe = exe_name("merope-motor");
    if let Some(root) = root {
        for prof in ["debug", "release"] {
            let p = root.join("target").join(prof).join(&exe);
            if p.exists() {
                return Some(p);
            }
        }
    }
    // Packaged: the sidecar sits next to the shell executable.
    let beside = std::env::current_exe().ok()?.parent()?.join(&exe);
    beside.exists().then_some(beside)
}

impl Supervisor {
    pub fn start(&self, app: &AppHandle) {
        *self.0.app.lock().unwrap() = Some(app.clone());
        if !self.start_children(app) {
            self.set(Status::Absent, None, None);
        }
    }

    /// Returns true when an Orchestrator endpoint is (or will be) available.
    fn start_children(&self, app: &AppHandle) -> bool {
        if std::env::var("MEROPE_MOCK").as_deref() == Ok("1") {
            log!("MEROPE_MOCK=1: not starting children; mock mode");
            return false;
        }
        let token = std::env::var("MEROPE_RPC_TOKEN").ok().filter(|t| !t.is_empty()).unwrap_or_else(random_token);

        // An Orchestrator the developer started: just point the frontend at it.
        if let Some(port) = std::env::var("MEROPE_ORCH_PORT").ok().and_then(|p| p.parse::<u16>().ok()).filter(|p| *p != 0) {
            log!("using external Orchestrator on port {port}");
            self.set(Status::Ready, Some(port), Some(token));
            return true;
        }

        let root = merope_root();
        if root.is_none() {
            log!("merope root not found (set MEROPE_ROOT); mock mode");
        }

        // Motor first, so the Orchestrator finds its pipe. MEROPE_SPAWN_MOTOR=0 leaves it to the Orchestrator
        // (it then starts Motor over stdio itself).
        if std::env::var("MEROPE_SPAWN_MOTOR").as_deref() == Ok("0") {
            log!("MEROPE_SPAWN_MOTOR=0: not starting Motor");
        } else {
            match find_motor(root.as_deref()) {
                Some(motor) => self.spawn_motor(app, &motor, &token),
                None => log!("merope-motor not built (cargo build -p merope-motor); the Orchestrator falls back to its Python OS layer"),
            }
        }

        let Some(root) = root else { return false };
        let Some(python) = find_python(&root) else {
            log!("no Python at {}/.venv (set MEROPE_PYTHON); mock mode", root.display());
            return false;
        };
        if !root.join("merope").join("orchestrator.py").exists() && !root.join("merope").join("orchestrator").is_dir() {
            log!("merope/orchestrator.py missing; mock mode");
            return false;
        }
        self.spawn_orchestrator(app, &python, &root, &token)
    }

    fn spawn_motor(&self, app: &AppHandle, motor: &Path, token: &str) {
        let cmd = app.shell().command(motor.to_string_lossy().to_string()).env("MEROPE_RPC_TOKEN", token);
        match cmd.spawn() {
            Ok((mut rx, child)) => {
                log!("motor started: {} (pid {})", motor.display(), child.pid());
                self.adopt("motor", child);
                tauri::async_runtime::spawn(async move {
                    while let Some(ev) = rx.recv().await {
                        match ev {
                            CommandEvent::Stderr(l) => log!("[motor] {}", String::from_utf8_lossy(&l).trim_end()),
                            CommandEvent::Terminated(p) => {
                                log!("[motor] exited ({:?})", p.code);
                                break;
                            }
                            CommandEvent::Error(e) => log!("[motor] {e}"),
                            _ => {}
                        }
                    }
                });
            }
            Err(e) => log!("could not start motor {}: {e}", motor.display()),
        }
    }

    fn spawn_orchestrator(&self, app: &AppHandle, python: &Path, root: &Path, token: &str) -> bool {
        let mut cmd = app
            .shell()
            .command(python.to_string_lossy().to_string())
            .args(["-u", "-m", "merope.orchestrator"])
            .current_dir(root)
            .env("MEROPE_ORCH_PORT", "0")
            .env("MEROPE_RPC_TOKEN", token)
            .env("PYTHONIOENCODING", "utf-8")
            .env("PYTHONUNBUFFERED", "1");
        if let Some(m) = find_motor(Some(root)) {
            cmd = cmd.env("MEROPE_MOTOR", m.to_string_lossy().to_string());
        }
        let (mut rx, child) = match cmd.spawn() {
            Ok(x) => x,
            Err(e) => {
                log!("could not start Orchestrator ({}): {e}; mock mode", python.display());
                return false;
            }
        };
        log!("orchestrator started (pid {}), waiting for MEROPE_ORCH_READY", child.pid());
        self.set(Status::Starting, None, Some(token.to_string()));
        self.adopt("orchestrator", child);
        let me = self.clone();
        tauri::async_runtime::spawn(async move {
            while let Some(ev) = rx.recv().await {
                match ev {
                    CommandEvent::Stdout(l) => {
                        let line = String::from_utf8_lossy(&l);
                        if let Some(port) = parse_ready(&line) {
                            log!("orchestrator ready on 127.0.0.1:{port}");
                            me.set(Status::Ready, Some(port), None);
                        }
                    }
                    CommandEvent::Stderr(l) => log!("[orch] {}", String::from_utf8_lossy(&l).trim_end()),
                    CommandEvent::Terminated(p) => {
                        log!("[orch] exited ({:?}); the shell stays in mock mode", p.code);
                        me.set(Status::Absent, None, None);
                        break;
                    }
                    CommandEvent::Error(e) => log!("[orch] {e}"),
                    _ => {}
                }
            }
        });
        true
    }

    fn adopt(&self, name: &'static str, child: CommandChild) {
        #[cfg(windows)]
        if let Some(job) = &self.0.job {
            if let Err(e) = job.assign(child.pid()) {
                log!("could not add {name} to the job object: {e}");
            }
        }
        self.0.children.lock().unwrap().push((name, child));
    }

    fn set(&self, status: Status, port: Option<u16>, token: Option<String>) {
        let mut ep = self.0.ep.lock().unwrap();
        let was = ep.status;
        ep.status = status;
        ep.port = if status == Status::Absent { None } else { port.or(ep.port) };
        if token.is_some() {
            ep.token = token;
        }
        self.0.cv.notify_all();
        drop(ep);
        // Late start or crash: tell the hub so it can switch between live and mock.
        if was != status && status != Status::Starting {
            if let Some(app) = self.0.app.lock().unwrap().as_ref() {
                let _ = app.emit_to(crate::PILL, "merope:orch-status", status == Status::Ready);
            }
        }
    }

    /// Block until the Orchestrator is ready (or known absent), at most `timeout`. Returns (port, token).
    pub fn wait_endpoint(&self, timeout: Duration) -> (Option<u16>, Option<String>) {
        let deadline = Instant::now() + timeout;
        let mut ep = self.0.ep.lock().unwrap();
        while ep.status == Status::Starting {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                log!("orchestrator not ready after {timeout:?}; mock mode");
                return (None, None);
            }
            ep = self.0.cv.wait_timeout(ep, left).unwrap().0;
        }
        match ep.status {
            Status::Ready => (ep.port, ep.token.clone()),
            _ => (None, None),
        }
    }

    pub fn shutdown(&self) {
        let children: Vec<_> = self.0.children.lock().unwrap().drain(..).collect();
        for (name, child) in children {
            let pid = child.pid();
            match child.kill() {
                Ok(()) => log!("stopped {name} (pid {pid})"),
                Err(e) => log!("could not stop {name} (pid {pid}): {e}"),
            }
        }
    }
}

#[cfg(windows)]
mod job {
    use std::mem::{size_of, zeroed};

    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation, SetInformationJobObject,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };
    use windows_sys::Win32::System::Threading::{OpenProcess, PROCESS_SET_QUOTA, PROCESS_TERMINATE};

    /// A Job Object that kills its processes when the last handle (ours) closes, i.e. when the shell exits or crashes.
    pub struct Job(HANDLE);
    // SAFETY: a job handle is a kernel handle usable from any thread.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn kill_on_close() -> Result<Self, String> {
            unsafe {
                let h = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if h.is_null() {
                    return Err(std::io::Error::last_os_error().to_string());
                }
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    h,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const _,
                    size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if ok == 0 {
                    let e = std::io::Error::last_os_error().to_string();
                    CloseHandle(h);
                    return Err(e);
                }
                Ok(Job(h))
            }
        }

        pub fn assign(&self, pid: u32) -> Result<(), String> {
            unsafe {
                let p = OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, 0, pid);
                if p.is_null() {
                    return Err(std::io::Error::last_os_error().to_string());
                }
                let ok = AssignProcessToJobObject(self.0, p);
                let err = std::io::Error::last_os_error();
                CloseHandle(p);
                if ok == 0 { Err(err.to_string()) } else { Ok(()) }
            }
        }
    }

    impl Drop for Job {
        fn drop(&mut self) {
            unsafe { CloseHandle(self.0) };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_ready_line() {
        assert_eq!(parse_ready("MEROPE_ORCH_READY port=53122"), Some(53122));
        assert_eq!(parse_ready("noise MEROPE_ORCH_READY port=8080\r\n"), Some(8080));
        assert_eq!(parse_ready("MEROPE_ORCH_READY port=0"), None);
        assert_eq!(parse_ready("starting up"), None);
    }

    #[test]
    fn undecided_endpoint_waits_for_setup() {
        let s = Supervisor::default();
        let s2 = s.clone();
        let h = std::thread::spawn(move || s2.wait_endpoint(Duration::from_secs(5)));
        std::thread::sleep(Duration::from_millis(50));
        s.set(Status::Ready, Some(7), Some("k".into()));
        assert_eq!(h.join().unwrap(), (Some(7), Some("k".into())));
    }

    #[test]
    fn token_is_256_bit_hex() {
        let t = random_token();
        assert_eq!(t.len(), 64);
        assert!(t.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(t, random_token());
    }

    #[test]
    fn absent_endpoint_does_not_wait() {
        let s = Supervisor::default();
        s.set(Status::Absent, None, None);
        let t = Instant::now();
        assert_eq!(s.wait_endpoint(Duration::from_secs(5)), (None, None));
        assert!(t.elapsed() < Duration::from_secs(1));
        s.set(Status::Ready, Some(4242), Some("tok".into()));
        assert_eq!(s.wait_endpoint(Duration::from_secs(1)), (Some(4242), Some("tok".into())));
    }
}
