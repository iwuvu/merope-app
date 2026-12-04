//! Global shortcuts.
//! - `CommandOrControl+Shift+K` (always): toggle the palette. A *global* plain Ctrl/Cmd+K would steal the
//!   key from every app (browsers, Slack, VS Code), so plain Ctrl/Cmd+K is handled by the frontend only while
//!   a Merope window has focus.
//! - `Escape` (only while a task runs): the kill-switch; the pill sends `task.abort`. The Motor daemon also
//!   watches Esc at the hook level, so this is the second, UI-side line.

use tauri::{AppHandle, Emitter, Manager, Runtime};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

use crate::{log, PALETTE, PILL};

fn palette_shortcut() -> Shortcut {
    #[cfg(target_os = "macos")]
    let m = Modifiers::SUPER | Modifiers::SHIFT;
    #[cfg(not(target_os = "macos"))]
    let m = Modifiers::CONTROL | Modifiers::SHIFT;
    Shortcut::new(Some(m), Code::KeyK)
}

fn esc_shortcut() -> Shortcut {
    Shortcut::new(None, Code::Escape)
}

pub fn plugin<R: Runtime>() -> tauri::plugin::TauriPlugin<R> {
    tauri_plugin_global_shortcut::Builder::new()
        .with_handler(|app, shortcut, event| {
            if event.state() != ShortcutState::Pressed {
                return;
            }
            if shortcut == &palette_shortcut() {
                toggle_palette(app);
            } else if shortcut == &esc_shortcut() {
                log!("Esc: aborting the task");
                let _ = app.emit_to(PILL, "merope:abort", ());
            }
        })
        .build()
}

pub fn register_palette<R: Runtime>(app: &AppHandle<R>) {
    if let Err(e) = app.global_shortcut().register(palette_shortcut()) {
        log!("could not register CommandOrControl+Shift+K (another app owns it?): {e}");
    }
}

pub fn set_esc<R: Runtime>(app: &AppHandle<R>, on: bool) {
    let gs = app.global_shortcut();
    let esc = esc_shortcut();
    let res = if on {
        if gs.is_registered(esc) { Ok(()) } else { gs.register(esc) }
    } else if gs.is_registered(esc) {
        gs.unregister(esc)
    } else {
        Ok(())
    };
    if let Err(e) = res {
        log!("Esc shortcut {}: {e}", if on { "register" } else { "unregister" });
    }
}

pub fn toggle_palette<R: Runtime>(app: &AppHandle<R>) {
    let Some(w) = app.get_webview_window(PALETTE) else { return };
    if w.is_visible().unwrap_or(false) {
        let _ = w.hide();
    } else {
        let _ = w.center();
        let _ = w.show();
        let _ = w.set_focus();
    }
}
