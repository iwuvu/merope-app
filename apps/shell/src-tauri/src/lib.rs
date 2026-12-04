//! Merope Shell (Tauri v2): the Halo overlay, status pill, command palette and onboarding windows,
//! plus the supervisor for the Orchestrator (Python) and Motor (Rust) child processes.
//! See docs/adr/0001-architecture-and-oss-map.md and docs/architecture/phase1-blueprint.md §2–§4.

mod host;
mod pill;
mod shortcuts;
mod supervisor;

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};
use tauri::{Manager, RunEvent, WindowEvent};

pub(crate) const HALO: &str = "halo";
pub(crate) const PILL: &str = "pill";
pub(crate) const PALETTE: &str = "palette";

macro_rules! log {
    ($($t:tt)*) => { eprintln!("[merope-shell] {}", format!($($t)*)) };
}
pub(crate) use log;

/// Hit rect of the pill content in CSS px, relative to the pill window (reported by the frontend).
#[derive(Debug, Clone, Copy, Default, Deserialize, Serialize, PartialEq)]
pub struct CssRect {
    pub x: f64,
    pub y: f64,
    pub w: f64,
    pub h: f64,
}

#[derive(Default)]
pub struct ShellState {
    pub pill_hit: Mutex<CssRect>,
    pub task_active: AtomicBool,
    pub link_mode: Mutex<String>,
}

#[derive(Serialize)]
struct Endpoint {
    port: Option<u16>,
    token: Option<String>,
    mock: bool,
}

/// Where the frontend hub should connect. Waits (off the main thread) up to ~8 s for the supervised
/// Orchestrator to print `MEROPE_ORCH_READY port=<n>`; otherwise reports mock mode.
#[tauri::command]
async fn orch_endpoint(sup: tauri::State<'_, supervisor::Supervisor>) -> Result<Endpoint, String> {
    let sup = sup.inner().clone();
    let (port, token) = tauri::async_runtime::spawn_blocking(move || sup.wait_endpoint(std::time::Duration::from_secs(8)))
        .await
        .map_err(|e| e.to_string())?;
    log!("orch_endpoint -> {}", port.map_or("mock".to_string(), |p| format!("port {p}")));
    Ok(Endpoint { mock: port.is_none(), port, token })
}

#[tauri::command]
fn set_link_mode(mode: String, state: tauri::State<'_, ShellState>) {
    log!("orchestrator link: {mode}");
    *state.link_mode.lock().unwrap() = mode;
}

#[tauri::command]
fn pill_set_hit_rect(rect: CssRect, state: tauri::State<'_, ShellState>) {
    *state.pill_hit.lock().unwrap() = rect;
}

/// Show/hide the overlays with the task, and hold the global Esc kill-switch only while a task runs.
#[tauri::command]
fn set_task_active(active: bool, app: tauri::AppHandle, state: tauri::State<'_, ShellState>) {
    let was = state.task_active.swap(active, Ordering::SeqCst);
    if was == active {
        return;
    }
    for label in [HALO, PILL] {
        if let Some(w) = app.get_webview_window(label) {
            let _ = if active { w.show() } else { w.hide() };
        }
    }
    if let Some(h) = app.get_webview_window(HALO) {
        let _ = h.set_ignore_cursor_events(true);
    }
    shortcuts::set_esc(&app, active);
}

#[tauri::command]
fn toggle_palette(app: tauri::AppHandle) {
    shortcuts::toggle_palette(&app);
}

#[tauri::command]
fn show_window(label: String, app: tauri::AppHandle) -> Result<(), String> {
    if host::hosted() {
        // Merope's own welcome tour (QML) runs when the shell is hosted; the view windows are placed by host.rs.
        if label == "onboarding" {
            return Ok(());
        }
        if host::is_view(&label) {
            host::show(&app, &label);
            return Ok(());
        }
    }
    let w = app.get_webview_window(&label).ok_or_else(|| format!("no window {label}"))?;
    w.show().map_err(|e| e.to_string())?;
    if label != HALO && label != PILL {
        let _ = w.set_focus();
    }
    Ok(())
}

#[tauri::command]
fn hide_window(label: String, app: tauri::AppHandle) -> Result<(), String> {
    if host::hosted() && host::is_view(&label) {
        host::hide(&app, &label);
        return Ok(());
    }
    let w = app.get_webview_window(&label).ok_or_else(|| format!("no window {label}"))?;
    w.hide().map_err(|e| e.to_string())
}

#[tauri::command]
fn quit(app: tauri::AppHandle) {
    app.exit(0);
}

pub fn run() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(shortcuts::plugin())
        .manage(ShellState::default())
        .manage(supervisor::Supervisor::default())
        .invoke_handler(tauri::generate_handler![
            orch_endpoint,
            set_link_mode,
            pill_set_hit_rect,
            set_task_active,
            toggle_palette,
            show_window,
            hide_window,
            quit
        ])
        .setup(|app| {
            #[cfg(target_os = "macos")]
            app.set_activation_policy(tauri::ActivationPolicy::Accessory);

            if let Some(h) = app.get_webview_window(HALO) {
                let _ = h.set_ignore_cursor_events(true);
            }
            shortcuts::register_palette(app.handle());
            pill::start_cursor_poll(app.handle().clone());
            app.state::<supervisor::Supervisor>().start(app.handle());
            if host::hosted() {
                // Started by Merope (merope/web_shell.py): one window per view, commands on stdin.
                host::create_windows(app.handle());
                host::start_stdin(app.handle().clone());
            }
            Ok(())
        })
        .on_window_event(|window, event| match event {
            // Merope's windows are long-lived: closing one hides it (quit from the palette).
            WindowEvent::CloseRequested { api, .. } => {
                api.prevent_close();
                if host::is_view(window.label()) {
                    host::hide(window.app_handle(), window.label());
                } else {
                    let _ = window.hide();
                }
            }
            WindowEvent::Focused(false)
                if host::is_view(window.label())
                    && host::spec(window.label()).is_some_and(|s| s.hide_on_blur) =>
            {
                host::hide(window.app_handle(), window.label());
            }
            WindowEvent::Focused(false) if window.label() == PALETTE => {
                let _ = window.hide();
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("error while building the Merope shell");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            app.state::<supervisor::Supervisor>().shutdown();
        }
    });
}
