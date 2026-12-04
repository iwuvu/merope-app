//! Hosted mode: Merope (the Python app, `merope/web_shell.py`) starts this shell as a child and owns it.
//!
//! Merope sets:
//! - `MEROPE_SHELL_VIEWS=island,ask,chat,voice`: one window per view, url `index.html?view=<view>`, created
//!   hidden. The frontend reads `?view=` (src/lib/tauri.ts `currentView`).
//! - `MEROPE_ORCH_PORT` + `MEROPE_RPC_TOKEN`: Merope's in-process Orchestrator (face.state, chat.message,
//!   approval.request ...); the supervisor then spawns nothing (see supervisor.rs).
//!
//! Control channel: Merope writes one JSON object per line to our stdin:
//!   {"cmd":"show","view":"chat"}  {"cmd":"hide","view":"ask"}  {"cmd":"toggle","view":"island"}  {"cmd":"quit"}
//! and reads our stdout lines:
//!   `MEROPE_SHELL_READY views=island,ask,chat,voice` once the windows exist;
//!   `MEROPE_SHELL_VISIBLE view=<v> on=<0|1>` whenever a view window is shown or hidden (by Merope, by the
//!   frontend's show_window/hide_window, by a close or a blur). Merope streams the cursor only while one is shown.
//! stdin EOF (Merope quit or crashed) exits the shell.
//!
//! Parked-window rule (HANDOVER v1.5.2, `ui/shell.py::_park`): on Windows a hidden window can leave a black or
//! white box on the desktop, so a hidden view window waits off-screen and every show positions it first.

use std::io::{BufRead, Write};

use tauri::{AppHandle, Manager, PhysicalPosition, WebviewUrl, WebviewWindow, WebviewWindowBuilder};

use crate::log;

pub const VIEWS_ENV: &str = "MEROPE_SHELL_VIEWS";
pub const KNOWN_VIEWS: [&str; 5] = ["island", "ask", "chat", "voice", "box"];
/// Off-screen spot for a hidden window (same as ui/shell.py PARK_XY).
pub const PARK: (i32, i32) = (-32000, -32000);

/// How each view's window looks and where it opens.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ViewSpec {
    pub width: f64,
    pub height: f64,
    pub on_top: bool,
    /// Take keyboard focus when shown (the Ask bar and chat type; the voice orb never steals focus).
    pub focus: bool,
    pub resizable: bool,
    /// Hide when it loses focus (like the QML Ask bar and island).
    pub hide_on_blur: bool,
    pub place: Place,
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Place {
    TopCenter,
    UpperThird,
    Right,
    BottomCenter,
}

pub fn spec(view: &str) -> Option<ViewSpec> {
    Some(match view {
        "island" => ViewSpec { width: 420.0, height: 220.0, on_top: true, focus: true, resizable: false,
                               hide_on_blur: true, place: Place::TopCenter },
        "ask" => ViewSpec { width: 640.0, height: 168.0, on_top: true, focus: true, resizable: false,
                            hide_on_blur: true, place: Place::UpperThird },
        "chat" => ViewSpec { width: 440.0, height: 660.0, on_top: false, focus: true, resizable: true,
                             hide_on_blur: false, place: Place::Right },
        "voice" => ViewSpec { width: 260.0, height: 260.0, on_top: true, focus: false, resizable: false,
                              hide_on_blur: false, place: Place::BottomCenter },
        // The agent computer's screen (merope/boxes): a normal window the user can resize and work in.
        "box" => ViewSpec { width: 960.0, height: 660.0, on_top: false, focus: true, resizable: true,
                            hide_on_blur: false, place: Place::Right },
        _ => return None,
    })
}

/// Views Merope asked for (unknown names dropped, order kept, no duplicates). Empty = not hosted.
pub fn parse_views(s: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for v in s.split(',').map(|v| v.trim().to_ascii_lowercase()) {
        if KNOWN_VIEWS.contains(&v.as_str()) && !out.contains(&v) {
            out.push(v);
        }
    }
    out
}

pub fn views() -> Vec<String> {
    std::env::var(VIEWS_ENV).map(|s| parse_views(&s)).unwrap_or_default()
}

pub fn hosted() -> bool {
    !views().is_empty()
}

pub fn is_view(label: &str) -> bool {
    KNOWN_VIEWS.contains(&label)
}

/// One stdout line for Merope. Never panics (a GUI-subsystem exe started without pipes has no stdout).
pub fn tell(line: &str) {
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{line}");
    let _ = out.flush();
}

pub fn visible_line(view: &str, on: bool) -> String {
    format!("MEROPE_SHELL_VISIBLE view={view} on={}", u8::from(on))
}

/// A command from Merope's stdin line.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Cmd {
    Show(String),
    Hide(String),
    Toggle(String),
    Quit,
}

pub fn parse_cmd(line: &str) -> Option<Cmd> {
    let v: serde_json::Value = serde_json::from_str(line.trim()).ok()?;
    let view = || v.get("view").and_then(|x| x.as_str()).filter(|x| is_view(x)).map(str::to_string);
    match v.get("cmd")?.as_str()? {
        "show" => view().map(Cmd::Show),
        "hide" => view().map(Cmd::Hide),
        "toggle" => view().map(Cmd::Toggle),
        "quit" => Some(Cmd::Quit),
        _ => None,
    }
}

/// Top-left (physical px) for a window of `size` on a monitor at `mon_pos` / `mon_size` with `scale`.
pub fn placement(place: Place, mon_pos: (i32, i32), mon_size: (u32, u32), size: (u32, u32), scale: f64) -> (i32, i32) {
    let (mx, my) = mon_pos;
    let (mw, mh) = (mon_size.0 as i32, mon_size.1 as i32);
    let (w, h) = (size.0 as i32, size.1 as i32);
    let m = |css: f64| (css * scale).round() as i32;
    let cx = mx + (mw - w) / 2;
    match place {
        Place::TopCenter => (cx, my + m(8.0)),
        Place::UpperThird => (cx, my + (mh as f64 * 0.22) as i32),
        Place::Right => (mx + mw - w - m(24.0), my + m(64.0)),
        Place::BottomCenter => (cx, my + mh - h - m(96.0)),
    }
}

pub fn create_windows(app: &AppHandle) {
    for view in views() {
        let Some(s) = spec(&view) else { continue };
        let url = WebviewUrl::App(format!("index.html?view={view}").into());
        let b = WebviewWindowBuilder::new(app, &view, url)
            .title("Merope")
            .inner_size(s.width, s.height)
            .decorations(false)
            .transparent(true)
            .shadow(false)
            .always_on_top(s.on_top)
            .skip_taskbar(true)
            .resizable(s.resizable)
            .focused(false)
            .visible(false)
            .position(PARK.0 as f64, PARK.1 as f64);
        match b.build() {
            Ok(_) => log!("view window {view} ready"),
            Err(e) => log!("could not create the {view} window: {e}"),
        }
    }
    let made: Vec<String> = views().into_iter().filter(|v| app.get_webview_window(v).is_some()).collect();
    tell(&format!("MEROPE_SHELL_READY views={}", made.join(",")));
}

fn park(w: &WebviewWindow) {
    if cfg!(windows) {
        let _ = w.set_position(PhysicalPosition::new(PARK.0, PARK.1));
    }
}

fn place(w: &WebviewWindow, s: ViewSpec) {
    let cursor = w.app_handle().cursor_position().ok();
    let monitors = w.available_monitors().unwrap_or_default();
    let mon = cursor
        .and_then(|c| {
            monitors.iter().find(|m| {
                let (p, z) = (m.position(), m.size());
                c.x >= p.x as f64 && c.x < (p.x + z.width as i32) as f64 && c.y >= p.y as f64
                    && c.y < (p.y + z.height as i32) as f64
            })
        })
        .cloned()
        .or_else(|| w.primary_monitor().ok().flatten());
    let Some(mon) = mon else { return };
    let size = w.outer_size().map(|z| (z.width, z.height)).unwrap_or((
        (s.width * mon.scale_factor()) as u32,
        (s.height * mon.scale_factor()) as u32,
    ));
    let (x, y) = placement(s.place, (mon.position().x, mon.position().y), (mon.size().width, mon.size().height), size,
                           mon.scale_factor());
    let _ = w.set_position(PhysicalPosition::new(x, y));
}

pub fn show(app: &AppHandle, view: &str) {
    let (Some(w), Some(s)) = (app.get_webview_window(view), spec(view)) else { return };
    if !w.is_visible().unwrap_or(false) {
        place(&w, s);
    }
    let _ = w.show();
    if s.focus {
        let _ = w.set_focus();
    }
    tell(&visible_line(view, true));
}

pub fn hide(app: &AppHandle, view: &str) {
    let Some(w) = app.get_webview_window(view) else { return };
    let was = w.is_visible().unwrap_or(false);
    let _ = w.hide();
    park(&w);
    if was {
        tell(&visible_line(view, false));
    }
}

pub fn run_cmd(app: &AppHandle, cmd: Cmd) {
    match cmd {
        Cmd::Show(v) => show(app, &v),
        Cmd::Hide(v) => hide(app, &v),
        Cmd::Toggle(v) => {
            let on = app.get_webview_window(&v).and_then(|w| w.is_visible().ok()).unwrap_or(false);
            if on { hide(app, &v) } else { show(app, &v) }
        }
        Cmd::Quit => app.exit(0),
    }
}

/// Read Merope's commands from stdin until EOF, then exit (Merope is gone: never outlive her).
pub fn start_stdin(app: AppHandle) {
    std::thread::Builder::new()
        .name("merope-host-stdin".into())
        .spawn(move || {
            let stdin = std::io::stdin();
            for line in stdin.lock().lines() {
                let Ok(line) = line else { break };
                match parse_cmd(&line) {
                    Some(cmd) => {
                        let h = app.clone();
                        let _ = app.run_on_main_thread(move || run_cmd(&h, cmd));
                    }
                    None if line.trim().is_empty() => {}
                    None => log!("host: ignored {line:?}"),
                }
            }
            log!("host: Merope closed our stdin; exiting");
            let h = app.clone();
            let _ = app.run_on_main_thread(move || h.exit(0));
        })
        .expect("spawn host stdin reader");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn views_are_filtered_and_unique() {
        assert_eq!(parse_views("island, ask,chat,voice"), vec!["island", "ask", "chat", "voice"]);
        assert_eq!(parse_views("chat,halo,CHAT,,nope"), vec!["chat"]);
        assert!(parse_views("").is_empty());
    }

    #[test]
    fn commands_parse() {
        assert_eq!(parse_cmd(r#"{"cmd":"show","view":"ask"}"#), Some(Cmd::Show("ask".into())));
        assert_eq!(parse_cmd(r#"{"cmd":"hide","view":"chat"}"#), Some(Cmd::Hide("chat".into())));
        assert_eq!(parse_cmd(r#"{"cmd":"toggle","view":"island"}"#), Some(Cmd::Toggle("island".into())));
        assert_eq!(parse_cmd(r#"{"cmd":"quit"}"#), Some(Cmd::Quit));
        assert_eq!(parse_cmd(r#"{"cmd":"show","view":"pill"}"#), None);
        assert_eq!(parse_cmd("not json"), None);
    }

    #[test]
    fn every_view_has_a_spec() {
        for v in KNOWN_VIEWS {
            assert!(spec(v).is_some(), "{v}");
        }
        assert!(!spec("voice").unwrap().focus, "the voice orb never steals focus");
        // Transparent windows catch clicks over their whole area: keep them close to their card (alive/fit.ts).
        let island = spec("island").unwrap();
        assert!(island.width <= 440.0 && island.height <= 240.0, "island hugs its card");
        let voice = spec("voice").unwrap();
        assert_eq!(voice.width, voice.height, "the voice orb window is square");
        assert!(spec("box").unwrap().resizable && !spec("box").unwrap().on_top, "the box screen is an ordinary window");
    }

    #[test]
    fn placement_on_a_scaled_monitor() {
        // 2560x1440 monitor at (1920, 0), 150 %; a 960x252 window
        let (x, y) = placement(Place::TopCenter, (1920, 0), (2560, 1440), (960, 252), 1.5);
        assert_eq!((x, y), (1920 + 800, 12));
        let (_, y) = placement(Place::UpperThird, (0, 0), (1000, 1000), (100, 100), 1.0);
        assert_eq!(y, 220);
        let (x, y) = placement(Place::Right, (0, 0), (1000, 800), (200, 300), 1.0);
        assert_eq!((x, y), (776, 64));
        let (_, y) = placement(Place::BottomCenter, (0, 0), (1000, 800), (200, 200), 1.0);
        assert_eq!(y, 504);
    }

    #[test]
    fn visible_line_format() {
        assert_eq!(visible_line("chat", true), "MEROPE_SHELL_VISIBLE view=chat on=1");
        assert_eq!(visible_line("ask", false), "MEROPE_SHELL_VISIBLE view=ask on=0");
    }
}
