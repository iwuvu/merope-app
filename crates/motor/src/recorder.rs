//! Demonstration recorder (`record.start` / `record.stop`), the raw input for REA (CLAUDE.md §0.7).
//!
//! The hook thread only forwards events into a channel; a writer thread per recording enriches and writes JSONL
//! (`<dir>/events.jsonl`), one object per line:
//! `{t, kind, x, y, button, key, text, mods, dx, dy, synthetic, window{title,process,rect},
//!   element{role,name,automation_id,rect,accelerator?}, keyframe, secret}` (fields that don't apply are omitted).
//! - mouse moves are sampled at ≤ 60 Hz;
//! - each mouse_down gets the AX element under the point and (with keyframes) a 256×256 crop saved as
//!   `<dir>/kf_<n>.png`;
//! - printable key presses also produce a `text` event; keys typed into password fields (UIA IsPassword /
//!   AXSecureTextField) or during a `secret` motor.type/paste are recorded as "•" with `secret: true`.

use crate::ax::AxService;
use crate::input::{classify, InputEvent, InputKind, Origin};
use crate::proto::{Mod, Point, Rect, RpcError, RpcResult};
use serde_json::{json, Map, Value};
use std::collections::HashMap;
use std::io::Write;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

pub const MASK: &str = "•";
pub const MOVE_MIN_INTERVAL: Duration = Duration::from_micros(16_667);
pub const KEYFRAME_SIZE: f64 = 256.0;

/// Set while Merope itself types or pastes a `secret: true` text; recordings mask what is typed meanwhile.
pub static SECRET_ACTIVE: AtomicBool = AtomicBool::new(false);

// ------------------------------------------------------------------ pure key helpers

const KEY_NAMES: &[&str] = &[
    "backspace", "tab", "enter", "esc", "space", "pageup", "pagedown", "end", "home", "left", "up", "right", "down",
    "printscreen", "insert", "delete", "capslock", "apps", "numlock", "scrolllock", "volumemute", "volumedown",
    "volumeup", "medianext", "mediaprev", "mediastop", "mediaplaypause", "pause",
];

/// Modifier for a key code (left/right variants included).
pub fn modifier_of(code: u32, mac: bool) -> Option<Mod> {
    if mac {
        match code {
            56 | 60 => Some(Mod::Shift),
            59 | 62 => Some(Mod::Ctrl),
            58 | 61 => Some(Mod::Alt),
            54 | 55 => Some(Mod::Meta),
            _ => None,
        }
    } else {
        match code {
            0x10 | 0xA0 | 0xA1 => Some(Mod::Shift),
            0x11 | 0xA2 | 0xA3 => Some(Mod::Ctrl),
            0x12 | 0xA4 | 0xA5 => Some(Mod::Alt),
            0x5B | 0x5C => Some(Mod::Meta),
            _ => None,
        }
    }
}

/// Key name for a code (VK on Windows, Carbon keycode on macOS), the inverse of the synth tables.
pub fn key_name(code: u32, mac: bool) -> String {
    if let Some(m) = modifier_of(code, mac) {
        return match m {
            Mod::Shift => "shift",
            Mod::Ctrl => "ctrl",
            Mod::Alt => "alt",
            Mod::Meta => "meta",
        }
        .into();
    }
    let lookup = |n: &str| if mac { crate::synth::mac_keycode(n) } else { crate::synth::win_vk(n) };
    let singles = ('a'..='z').chain('0'..='9').map(|c| c.to_string());
    let fkeys = (1..=24).map(|i| format!("f{i}"));
    let punct = ["-", "=", "[", "]", ";", "'", ",", ".", "/", "\\", "`"].iter().map(|s| s.to_string());
    for n in singles.chain(fkeys).chain(KEY_NAMES.iter().map(|s| s.to_string())).chain(punct) {
        if lookup(&n) == Some(code as u16) {
            return n;
        }
    }
    if !mac {
        // OEM punctuation VKs (US layout names)
        let oem = match code {
            0xBA => Some(";"),
            0xBB => Some("="),
            0xBC => Some(","),
            0xBD => Some("-"),
            0xBE => Some("."),
            0xBF => Some("/"),
            0xC0 => Some("`"),
            0xDB => Some("["),
            0xDC => Some("\\"),
            0xDD => Some("]"),
            0xDE => Some("'"),
            _ => None,
        };
        if let Some(o) = oem {
            return o.into();
        }
    }
    format!("key_{code:#x}")
}

/// The character a key press most likely typed (US layout), None for non-printing keys or shortcuts.
pub fn printable(name: &str, mods: &[Mod]) -> Option<String> {
    if mods.iter().any(|m| matches!(m, Mod::Ctrl | Mod::Alt | Mod::Meta)) {
        return None;
    }
    let shift = mods.contains(&Mod::Shift);
    if name == "space" {
        return Some(" ".into());
    }
    let mut it = name.chars();
    let (c, rest) = (it.next()?, it.next());
    if rest.is_some() {
        return None;
    }
    let shifted = |c: char| match c {
        '1' => '!', '2' => '@', '3' => '#', '4' => '$', '5' => '%', '6' => '^', '7' => '&', '8' => '*', '9' => '(',
        '0' => ')', '-' => '_', '=' => '+', '[' => '{', ']' => '}', ';' => ':', '\'' => '"', ',' => '<', '.' => '>',
        '/' => '?', '\\' => '|', '`' => '~', c => c.to_ascii_uppercase(),
    };
    Some(if shift { shifted(c) } else { c }.to_string())
}

fn mods_json(mods: &[Mod]) -> Value {
    json!(mods)
}

fn rect_json(r: &Rect) -> Value {
    json!({"x": r.x, "y": r.y, "w": r.w, "h": r.h})
}

// ------------------------------------------------------------------ runtime

enum Msg {
    Ev(InputEvent, Instant),
    Stop,
}

struct Active {
    tx: mpsc::Sender<Msg>,
    join: JoinHandle<Value>,
}

#[derive(Default)]
pub struct Recorders {
    active: Mutex<HashMap<String, Active>>,
}

impl Recorders {
    pub fn any(&self) -> bool {
        !self.active.lock().unwrap_or_else(|e| e.into_inner()).is_empty()
    }

    /// Hook thread: forward only.
    pub fn push(&self, ev: &InputEvent) {
        let now = Instant::now();
        let g = self.active.lock().unwrap_or_else(|e| e.into_inner());
        for a in g.values() {
            let _ = a.tx.send(Msg::Ev(*ev, now));
        }
    }

    pub fn start(&self, id: &str, dir: &str, keyframes: bool, ax: Arc<AxService>) -> RpcResult<Value> {
        let mut g = self.active.lock().unwrap_or_else(|e| e.into_inner());
        if g.contains_key(id) {
            return Err(RpcError::invalid_params(format!("recording {id:?} is already running")));
        }
        let dir = PathBuf::from(dir);
        std::fs::create_dir_all(&dir).map_err(|e| RpcError::invalid_params(format!("cannot create {}: {e}", dir.display())))?;
        let path = dir.join("events.jsonl");
        let file = std::fs::File::create(&path).map_err(|e| RpcError::internal(format!("cannot write {}: {e}", path.display())))?;
        let (tx, rx) = mpsc::channel();
        let rid = id.to_string();
        let join = std::thread::Builder::new()
            .name(format!("record-{id}"))
            .spawn(move || Writer::new(rid, dir, file, keyframes, ax).run(rx))
            .map_err(|e| RpcError::internal(e.to_string()))?;
        g.insert(id.to_string(), Active { tx, join });
        Ok(json!({"ok": true, "recording_id": id, "path": path}))
    }

    pub fn stop(&self, id: &str) -> RpcResult<Value> {
        let a = self
            .active
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .remove(id)
            .ok_or_else(|| RpcError::invalid_params(format!("no recording {id:?}")))?;
        let _ = a.tx.send(Msg::Stop);
        a.join.join().map_err(|_| RpcError::internal("recorder thread panicked"))
    }
}

struct Writer {
    id: String,
    dir: PathBuf,
    out: std::io::BufWriter<std::fs::File>,
    keyframes: bool,
    ax: Arc<AxService>,
    start: Instant,
    last_move: Option<Instant>,
    mods: Vec<Mod>,
    events: u64,
    kf: u64,
    password: (Option<Instant>, bool),
    mac: bool,
}

impl Writer {
    fn new(id: String, dir: PathBuf, file: std::fs::File, keyframes: bool, ax: Arc<AxService>) -> Self {
        Writer {
            id,
            dir,
            out: std::io::BufWriter::new(file),
            keyframes,
            ax,
            start: Instant::now(),
            last_move: None,
            mods: vec![],
            events: 0,
            kf: 0,
            password: (None, false),
            mac: cfg!(target_os = "macos"),
        }
    }

    fn run(mut self, rx: mpsc::Receiver<Msg>) -> Value {
        while let Ok(m) = rx.recv() {
            match m {
                Msg::Ev(ev, at) => self.handle(&ev, at),
                Msg::Stop => break,
            }
        }
        let _ = self.out.flush();
        json!({
            "ok": true,
            "recording_id": self.id,
            "path": self.dir.join("events.jsonl"),
            "events": self.events,
            "keyframes": self.kf,
            "duration_s": self.start.elapsed().as_secs_f64(),
        })
    }

    fn write(&mut self, v: Map<String, Value>) {
        if serde_json::to_writer(&mut self.out, &Value::Object(v)).is_ok() {
            let _ = self.out.write_all(b"\n");
            self.events += 1;
        }
    }

    fn base(&self, kind: &str, ev: &InputEvent, at: Instant) -> Map<String, Value> {
        let mut m = Map::new();
        m.insert("t".into(), json!(at.saturating_duration_since(self.start).as_secs_f64()));
        m.insert("kind".into(), json!(kind));
        m.insert("synthetic".into(), json!(classify(ev) == Origin::Ours));
        m
    }

    fn window_json(info: &crate::winfo::WindowInfo) -> Value {
        json!({"title": info.title, "process": info.process, "rect": rect_json(&info.rect)})
    }

    /// Is the focused element a password field? Cached for 300 ms (one AX round trip per burst of typing).
    fn in_password(&mut self) -> bool {
        if SECRET_ACTIVE.load(Ordering::Relaxed) {
            return true;
        }
        let fresh = self.password.0.is_some_and(|t| t.elapsed() < Duration::from_millis(300));
        if !fresh {
            let secret = self.ax.focused().map(|n| n.secret).unwrap_or(false);
            self.password = (Some(Instant::now()), secret);
        }
        self.password.1
    }

    fn keyframe(&mut self, p: Point) -> Option<String> {
        let half = KEYFRAME_SIZE / 2.0;
        let shot = crate::screen::capture_rect(&Rect::new(p.x - half, p.y - half, KEYFRAME_SIZE, KEYFRAME_SIZE)).ok()?;
        self.kf += 1;
        let name = format!("kf_{}.png", self.kf);
        shot.img.save(self.dir.join(&name)).ok()?;
        Some(name)
    }

    fn handle(&mut self, ev: &InputEvent, at: Instant) {
        let p = Point::new(ev.x, ev.y);
        match ev.kind {
            InputKind::MouseMove => {
                if self.last_move.is_some_and(|t| at.saturating_duration_since(t) < MOVE_MIN_INTERVAL) {
                    return;
                }
                self.last_move = Some(at);
                let mut m = self.base("mouse_move", ev, at);
                m.insert("x".into(), json!(ev.x));
                m.insert("y".into(), json!(ev.y));
                self.write(m);
            }
            InputKind::MouseDown(b) | InputKind::MouseUp(b) => {
                let down = matches!(ev.kind, InputKind::MouseDown(_));
                let mut m = self.base(if down { "mouse_down" } else { "mouse_up" }, ev, at);
                m.insert("x".into(), json!(ev.x));
                m.insert("y".into(), json!(ev.y));
                m.insert("button".into(), json!(b.as_str()));
                m.insert("mods".into(), mods_json(&self.mods));
                if down {
                    if let Some(w) = crate::winfo::window_at(p) {
                        m.insert("window".into(), Self::window_json(&w));
                    }
                    if let Ok(el) = self.ax.element_at(p) {
                        let mut e = json!({"role": el.role, "name": if el.secret { MASK.to_string() } else { el.name.clone() },
                            "automation_id": el.automation_id, "rect": rect_json(&el.rect)});
                        if let Some(a) = el.accelerator {
                            e["accelerator"] = json!(a);
                        }
                        m.insert("element".into(), e);
                    }
                    if self.keyframes {
                        if let Some(k) = self.keyframe(p) {
                            m.insert("keyframe".into(), json!(k));
                        }
                    }
                }
                self.write(m);
            }
            InputKind::Wheel { dx, dy } => {
                let mut m = self.base("wheel", ev, at);
                m.insert("x".into(), json!(ev.x));
                m.insert("y".into(), json!(ev.y));
                m.insert("dx".into(), json!(dx));
                m.insert("dy".into(), json!(dy));
                self.write(m);
            }
            InputKind::KeyDown { code, unicode, .. } | InputKind::KeyUp { code, unicode, .. } => {
                let down = matches!(ev.kind, InputKind::KeyDown { .. });
                if let Some(md) = modifier_of(code, self.mac) {
                    if down {
                        if !self.mods.contains(&md) {
                            self.mods.push(md);
                        }
                    } else {
                        self.mods.retain(|x| *x != md);
                    }
                }
                let name = match unicode {
                    Some(c) => c.to_string(),
                    None => key_name(code, self.mac),
                };
                let typed = match unicode {
                    Some(c) => Some(c.to_string()),
                    None if modifier_of(code, self.mac).is_none() => printable(&name, &self.mods),
                    None => None,
                };
                let secret = typed.is_some() && self.in_password();
                let mut m = self.base(if down { "key_down" } else { "key_up" }, ev, at);
                m.insert("key".into(), json!(if secret { MASK.to_string() } else { name }));
                m.insert("mods".into(), mods_json(&self.mods));
                if secret {
                    m.insert("secret".into(), json!(true));
                }
                if down {
                    if let Some(w) = crate::winfo::foreground() {
                        m.insert("window".into(), Self::window_json(&w));
                    }
                }
                self.write(m);
                if down {
                    if let Some(t) = typed {
                        let mut m = self.base("text", ev, at);
                        m.insert("text".into(), json!(if secret { MASK.to_string() } else { t }));
                        if secret {
                            m.insert("secret".into(), json!(true));
                        }
                        self.write(m);
                    }
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::proto::{Button, MEROPE_SIGNATURE};

    #[test]
    fn key_names_roundtrip() {
        assert_eq!(key_name(0x41, false), "a");
        assert_eq!(key_name(0x0D, false), "enter");
        assert_eq!(key_name(0x74, false), "f5");
        assert_eq!(key_name(0xA0, false), "shift");
        assert_eq!(key_name(0xBE, false), ".");
        assert_eq!(key_name(0, true), "a");
        assert_eq!(key_name(36, true), "enter");
        assert_eq!(key_name(55, true), "meta");
        assert!(key_name(0xFF, false).starts_with("key_"));
    }

    #[test]
    fn printable_chars() {
        assert_eq!(printable("a", &[]), Some("a".into()));
        assert_eq!(printable("a", &[Mod::Shift]), Some("A".into()));
        assert_eq!(printable("1", &[Mod::Shift]), Some("!".into()));
        assert_eq!(printable("space", &[]), Some(" ".into()));
        assert_eq!(printable("a", &[Mod::Ctrl]), None);
        assert_eq!(printable("enter", &[]), None);
    }

    #[test]
    fn records_jsonl_with_sampling_and_masking() {
        let dir = std::env::temp_dir().join(format!("merope-rec-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let ax = Arc::new(AxService::start());
        let r = Recorders::default();
        r.start("r1", dir.to_str().unwrap(), false, ax.clone()).unwrap();
        assert!(r.any());
        assert!(r.start("r1", dir.to_str().unwrap(), false, ax).is_err());
        // 10 moves in a burst: sampled down to 1
        for i in 0..10 {
            r.push(&InputEvent::new(InputKind::MouseMove, i as f64, 0.0, 0, false));
        }
        r.push(&InputEvent::new(InputKind::Wheel { dx: 0, dy: 120 }, 5.0, 5.0, MEROPE_SIGNATURE, true));
        r.push(&InputEvent::new(InputKind::MouseUp(Button::Left), 5.0, 5.0, 0, false));
        // secret typing by Merope is masked
        SECRET_ACTIVE.store(true, Ordering::SeqCst);
        r.push(&InputEvent::new(InputKind::KeyDown { code: 0xE7, is_escape: false, unicode: Some('p') }, 0.0, 0.0, MEROPE_SIGNATURE, true));
        std::thread::sleep(Duration::from_millis(200));
        SECRET_ACTIVE.store(false, Ordering::SeqCst);
        let res = r.stop("r1").unwrap();
        assert!(!r.any());
        let text = std::fs::read_to_string(dir.join("events.jsonl")).unwrap();
        let lines: Vec<Value> = text.lines().map(|l| serde_json::from_str(l).unwrap()).collect();
        assert_eq!(res["events"].as_u64().unwrap() as usize, lines.len());
        let kinds: Vec<&str> = lines.iter().map(|l| l["kind"].as_str().unwrap()).collect();
        assert_eq!(kinds, ["mouse_move", "wheel", "mouse_up", "key_down", "text"]);
        assert_eq!(lines[1]["synthetic"], true);
        assert_eq!(lines[1]["dy"], 120);
        assert_eq!(lines[2]["button"], "left");
        assert_eq!(lines[3]["key"], MASK);
        assert_eq!(lines[4]["text"], MASK);
        assert_eq!(lines[4]["secret"], true);
        assert!(lines.windows(2).all(|w| w[1]["t"].as_f64() >= w[0]["t"].as_f64()));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
