//! Low-level input hooks: one process-wide hook set feeding a single handler (the mutex and the recorder).
//! Windows: WH_MOUSE_LL + WH_KEYBOARD_LL on a dedicated thread with a message loop (`win.rs`).
//! macOS: a CGEventTap on a dedicated run-loop thread (`mac.rs`), listen-only unless swallowing is needed.
//! Elsewhere: unsupported (start returns an error, the mutex still works without physical-input detection).

use crate::input::{InputEvent, Verdict};
use std::sync::{Arc, OnceLock};

#[cfg(target_os = "macos")]
mod mac;
#[cfg(windows)]
mod win;

pub type Handler = Arc<dyn Fn(&InputEvent) -> Verdict + Send + Sync>;

static HANDLER: OnceLock<Handler> = OnceLock::new();

/// Install the process-wide handler (once, at daemon start).
pub fn set_handler(h: Handler) {
    let _ = HANDLER.set(h);
}

/// Called by the platform hook callbacks. Never panics across the FFI boundary; fails open.
#[allow(dead_code)]
pub(crate) fn dispatch(ev: &InputEvent) -> Verdict {
    match HANDLER.get() {
        Some(h) => std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| h(ev))).unwrap_or(Verdict::Pass),
        None => Verdict::Pass,
    }
}

/// Start the hooks. `swallow`: the handler may need to drop events (focus lock / Esc); on macOS that needs an
/// active tap instead of a listen-only one. Idempotent.
pub fn start(swallow: bool) -> Result<(), String> {
    #[cfg(windows)]
    {
        let _ = swallow;
        win::start()
    }
    #[cfg(target_os = "macos")]
    {
        mac::start(swallow)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = swallow;
        Err("low-level input hooks are not supported on this platform".into())
    }
}

pub fn stop() {
    #[cfg(windows)]
    win::stop();
    #[cfg(target_os = "macos")]
    mac::stop();
}

pub fn running() -> bool {
    #[cfg(windows)]
    {
        win::running()
    }
    #[cfg(target_os = "macos")]
    {
        mac::running()
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        false
    }
}

/// Preflight: can hooks be installed at all? Installs and removes them at once (no events handled).
pub fn probe() -> Result<(), String> {
    #[cfg(windows)]
    {
        win::probe()
    }
    #[cfg(target_os = "macos")]
    {
        mac::probe()
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Err("unsupported platform".into())
    }
}
