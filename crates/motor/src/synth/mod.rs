//! Input synthesis. Platform backends (`win.rs` SendInput, `mac.rs` CGEvent) only know primitive events, each
//! stamped with the Merope marker; this module turns RPC requests into timed sequences of them (human paths,
//! clicks, drags, scrolls, typing, combos), polls the mutex between every step, and builds dry-run previews.

use crate::kinematics::{self, MotionOptions, MotionPlan};
use crate::mutex::InputMutex;
use crate::proto::{Button, DryRunPreview, Mod, Point, Profile, Rect, RpcError, RpcResult};
use serde_json::{json, Value};
use std::time::{Duration, Instant};

#[cfg(target_os = "macos")]
pub mod mac;
#[cfg(windows)]
pub mod win;

/// Primitive, marker-stamped input events. Coordinates: physical px on Windows, points on macOS.
pub trait Backend: Send + Sync {
    fn cursor_pos(&self) -> Option<Point>;
    /// `dragging`: a button is held (macOS needs *Dragged events then).
    fn move_to(&self, p: Point, dragging: Option<Button>) -> Result<(), String>;
    /// `click_state`: 1, 2, 3 for single/double/triple (macOS kCGMouseEventClickState).
    fn button(&self, b: Button, down: bool, at: Point, click_state: u32) -> Result<(), String>;
    /// Wheel units (120 per notch); positive dy = down, positive dx = right.
    fn wheel(&self, dx: i32, dy: i32, at: Point) -> Result<(), String>;
    /// Platform key code for a key name (not a modifier).
    fn resolve_key(&self, name: &str) -> Option<u16>;
    fn mod_code(&self, m: Mod) -> u16;
    /// `held`: modifiers currently down (macOS sets event flags from them).
    fn key(&self, code: u16, down: bool, held: &[Mod]) -> Result<(), String>;
    fn type_char(&self, ch: char) -> Result<(), String>;
    /// Paste through a private clipboard (history/cloud excluded), restoring the old clipboard.
    fn paste(&self, text: &str, private: bool) -> Result<Value, String>;
    fn is_mac(&self) -> bool;
}

/// The backend for this OS (a stub that refuses everything elsewhere).
pub fn backend() -> Box<dyn Backend> {
    #[cfg(windows)]
    {
        Box::new(win::WinBackend)
    }
    #[cfg(target_os = "macos")]
    {
        Box::new(mac::MacBackend)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Box::new(Unsupported)
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
pub struct Unsupported;

#[cfg(not(any(windows, target_os = "macos")))]
impl Backend for Unsupported {
    fn cursor_pos(&self) -> Option<Point> {
        None
    }
    fn move_to(&self, _: Point, _: Option<Button>) -> Result<(), String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn button(&self, _: Button, _: bool, _: Point, _: u32) -> Result<(), String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn wheel(&self, _: i32, _: i32, _: Point) -> Result<(), String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn resolve_key(&self, name: &str) -> Option<u16> {
        win_vk(name)
    }
    fn mod_code(&self, m: Mod) -> u16 {
        win_mod_vk(m)
    }
    fn key(&self, _: u16, _: bool, _: &[Mod]) -> Result<(), String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn type_char(&self, _: char) -> Result<(), String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn paste(&self, _: &str, _: bool) -> Result<Value, String> {
        Err("input synthesis is not supported on this platform".into())
    }
    fn is_mac(&self) -> bool {
        false
    }
}

// ------------------------------------------------------------------ key names (pure)

/// "ctrl+shift+t" → mods [ctrl, shift], keys ["t"]. Names are case-insensitive; "+" alone or "plus" is the + key.
#[derive(Debug, Clone, PartialEq)]
pub struct Combo {
    pub mods: Vec<Mod>,
    pub keys: Vec<String>,
}

pub fn parse_mod(name: &str) -> Option<Mod> {
    match name {
        "ctrl" | "control" => Some(Mod::Ctrl),
        "alt" | "option" | "opt" => Some(Mod::Alt),
        "shift" => Some(Mod::Shift),
        "meta" | "cmd" | "command" | "win" | "windows" | "super" => Some(Mod::Meta),
        _ => None,
    }
}

pub fn parse_combo(combo: &str) -> Result<Combo, String> {
    let s = combo.trim();
    if s.is_empty() {
        return Err("empty key combination".into());
    }
    let parts: Vec<String> = if s == "+" {
        vec!["+".into()]
    } else {
        s.replace("++", "+plus")
            .split('+')
            .filter(|p| !p.trim().is_empty())
            .map(|p| p.trim().to_lowercase())
            .map(|p| if p == "plus" { "+".to_string() } else { p })
            .collect()
    };
    if parts.is_empty() || parts.len() > 6 {
        return Err(format!("bad key combination {combo:?}"));
    }
    let mut c = Combo { mods: vec![], keys: vec![] };
    for p in parts {
        match parse_mod(&p) {
            Some(m) if !c.mods.contains(&m) => c.mods.push(m),
            Some(_) => {}
            None => c.keys.push(p),
        }
    }
    Ok(c)
}

/// Windows virtual-key code for a key name (port of winput.VK). Single printable characters other than letters
/// and digits are resolved at runtime with VkKeyScanW by the Windows backend.
pub fn win_vk(name: &str) -> Option<u16> {
    let n = name.trim().to_lowercase().replace(' ', "");
    let v = match n.as_str() {
        "backspace" => 0x08,
        "tab" => 0x09,
        "enter" | "return" => 0x0D,
        "shift" => 0x10,
        "ctrl" | "control" => 0x11,
        "alt" => 0x12,
        "pause" => 0x13,
        "capslock" => 0x14,
        "esc" | "escape" => 0x1B,
        "space" => 0x20,
        "pageup" | "pgup" => 0x21,
        "pagedown" | "pgdn" => 0x22,
        "end" => 0x23,
        "home" => 0x24,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "printscreen" => 0x2C,
        "insert" => 0x2D,
        "delete" | "del" => 0x2E,
        "win" | "windows" | "cmd" | "meta" | "super" => 0x5B,
        "apps" | "menu" => 0x5D,
        "numlock" => 0x90,
        "scrolllock" => 0x91,
        "volumemute" => 0xAD,
        "volumedown" => 0xAE,
        "volumeup" => 0xAF,
        "medianext" => 0xB0,
        "mediaprev" => 0xB1,
        "mediastop" => 0xB2,
        "mediaplaypause" | "playpause" => 0xB3,
        _ => {
            if let Some(f) = n.strip_prefix('f').and_then(|d| d.parse::<u16>().ok()) {
                if (1..=24).contains(&f) {
                    return Some(0x6F + f);
                }
            }
            let mut ch = n.chars();
            match (ch.next(), ch.next()) {
                (Some(c), None) if c.is_ascii_lowercase() => c.to_ascii_uppercase() as u16,
                (Some(c), None) if c.is_ascii_digit() => c as u16,
                _ => return None,
            }
        }
    };
    Some(v)
}

pub fn win_mod_vk(m: Mod) -> u16 {
    match m {
        Mod::Shift => 0x10,
        Mod::Ctrl => 0x11,
        Mod::Alt => 0x12,
        Mod::Meta => 0x5B,
    }
}

/// Extended keys need KEYEVENTF_EXTENDEDKEY.
pub fn win_is_extended(vk: u16) -> bool {
    matches!(vk, 0x21..=0x28 | 0x2C | 0x2D | 0x2E | 0x5B | 0x5C | 0x5D | 0x6F | 0x90)
}

/// macOS Carbon kVK_* keycode for a key name (port of plat/mac.py KEYCODES).
pub fn mac_keycode(name: &str) -> Option<u16> {
    let n = name.trim().to_lowercase().replace(' ', "");
    let v = match n.as_str() {
        "a" => 0, "s" => 1, "d" => 2, "f" => 3, "h" => 4, "g" => 5, "z" => 6, "x" => 7, "c" => 8, "v" => 9,
        "b" => 11, "q" => 12, "w" => 13, "e" => 14, "r" => 15, "y" => 16, "t" => 17, "1" => 18, "2" => 19,
        "3" => 20, "4" => 21, "6" => 22, "5" => 23, "=" | "+" => 24, "9" => 25, "7" => 26, "-" => 27, "8" => 28,
        "0" => 29, "]" => 30, "o" => 31, "u" => 32, "[" => 33, "i" => 34, "p" => 35, "enter" | "return" => 36,
        "l" => 37, "j" => 38, "'" => 39, "k" => 40, ";" => 41, "\\" => 42, "," => 43, "/" => 44, "n" => 45,
        "m" => 46, "." => 47, "tab" => 48, "space" => 49, "`" => 50, "backspace" => 51, "esc" | "escape" => 53,
        "cmd" | "meta" => 55, "shift" => 56, "capslock" => 57, "option" | "alt" => 58, "control" | "ctrl" => 59,
        "fn" => 63, "volumeup" => 72, "volumedown" => 73, "volumemute" => 74, "f5" => 96, "f6" => 97,
        "f7" => 98, "f3" => 99, "f8" => 100, "f9" => 101, "f11" => 103, "f13" => 105, "f16" => 106,
        "f14" => 107, "f10" => 109, "f12" => 111, "f15" => 113, "help" | "insert" => 114, "home" => 115,
        "pageup" | "pgup" => 116, "delete" | "del" => 117, "f4" => 118, "end" => 119, "f2" => 120,
        "pagedown" | "pgdn" => 121, "f1" => 122, "left" => 123, "right" => 124, "down" => 125, "up" => 126,
        _ => return None,
    };
    Some(v)
}

pub fn mac_mod_keycode(m: Mod) -> u16 {
    match m {
        Mod::Meta => 55,
        Mod::Shift => 56,
        Mod::Alt => 58,
        Mod::Ctrl => 59,
    }
}

/// CGEventFlags mask for a modifier.
pub fn mac_mod_flag(m: Mod) -> u64 {
    match m {
        Mod::Shift => 1 << 17,
        Mod::Ctrl => 1 << 18,
        Mod::Alt => 1 << 19,
        Mod::Meta => 1 << 20,
    }
}

// ------------------------------------------------------------------ dry-run previews (pure)

pub fn preview_move(from: Point, to: Point, profile: Profile, seed: u64) -> (MotionPlan, DryRunPreview) {
    let plan = kinematics::plan_move(from, to, &MotionOptions { profile, seed, ..Default::default() });
    let path = plan.path();
    let bbox = Rect::bounding(&path, 4.0);
    (plan, DryRunPreview { bbox_preview: bbox, path })
}

/// A small box centred on a point: where a click / scroll lands.
pub fn target_box(p: Point, half: f64) -> Rect {
    Rect::new(p.x - half, p.y - half, half * 2.0, half * 2.0)
}

pub fn preview_json(p: &DryRunPreview, extra: Value) -> Value {
    let mut v = serde_json::to_value(p).unwrap_or(Value::Null);
    if let (Some(o), Value::Object(e)) = (v.as_object_mut(), extra) {
        o.insert("dry_run".into(), Value::Bool(true));
        for (k, val) in e {
            o.insert(k, val);
        }
    }
    v
}

// ------------------------------------------------------------------ execution

pub struct Runner<'a> {
    pub backend: &'a dyn Backend,
    pub mutex: &'a InputMutex,
    pub seed: u64,
}

fn internal(e: String) -> RpcError {
    RpcError::internal(e)
}

impl Runner<'_> {
    /// Sleep in short slices, aborting as soon as the mutex is preempted or killed.
    pub fn sleep(&self, ms: u64) -> RpcResult<()> {
        let end = Instant::now() + Duration::from_millis(ms);
        loop {
            self.mutex.checkpoint()?;
            let now = Instant::now();
            if now >= end {
                return Ok(());
            }
            std::thread::sleep((end - now).min(Duration::from_millis(10)));
        }
    }

    pub fn here(&self) -> Point {
        self.backend.cursor_pos().unwrap_or_default()
    }

    /// Follow a planned path in real time, checking the mutex at every point.
    pub fn follow(&self, plan: &MotionPlan, dragging: Option<Button>) -> RpcResult<()> {
        let start = Instant::now();
        for p in &plan.points {
            let due = start + Duration::from_secs_f64(p.t_ms.max(0.0) / 1000.0);
            let now = Instant::now();
            if due > now {
                std::thread::sleep(due - now);
            }
            self.mutex.checkpoint()?;
            self.backend.move_to(p.point(), dragging).map_err(internal)?;
            self.mutex.note_synthetic(p.point());
        }
        Ok(())
    }

    pub fn move_to(&self, to: Point, profile: Profile, dragging: Option<Button>) -> RpcResult<MotionPlan> {
        let plan = kinematics::plan_move(self.here(), to, &MotionOptions { profile, seed: self.seed, ..Default::default() });
        self.follow(&plan, dragging)?;
        Ok(plan)
    }

    fn mods(&self, mods: &[Mod], down: bool) -> RpcResult<()> {
        let mut held: Vec<Mod> = if down { vec![] } else { mods.to_vec() };
        let order: Vec<Mod> = if down { mods.to_vec() } else { mods.iter().rev().copied().collect() };
        for m in order {
            if down {
                held.push(m);
            } else {
                held.retain(|h| *h != m);
            }
            self.backend.key(self.backend.mod_code(m), down, &held).map_err(internal)?;
        }
        Ok(())
    }

    /// Release modifiers no matter what (after an error mid-sequence nothing may stay stuck down).
    fn release_all(&self, mods: &[Mod]) {
        for m in mods.iter().rev() {
            let _ = self.backend.key(self.backend.mod_code(*m), false, &[]);
        }
    }

    pub fn click(&self, at: Option<Point>, button: Button, count: u8, mods: &[Mod], profile: Profile, dwell: Option<u64>) -> RpcResult<Value> {
        let mut path_len = 0;
        if let Some(p) = at {
            path_len = self.move_to(p, profile, None)?.points.len();
        }
        self.sleep(kinematics::hover_dwell_ms(dwell, profile, self.seed))?;
        let pos = self.here();
        self.mods(mods, true)?;
        let res = (|| {
            for k in 1..=count.clamp(1, 3) as u64 {
                if k > 1 {
                    self.sleep(kinematics::multi_click_gap_ms(self.seed, k))?;
                }
                self.mutex.checkpoint()?;
                self.backend.button(button, true, pos, k as u32).map_err(internal)?;
                // once down, always up, even if Esc arrives during the hold
                std::thread::sleep(Duration::from_millis(kinematics::press_hold_ms(self.seed, k)));
                self.backend.button(button, false, pos, k as u32).map_err(internal)?;
            }
            Ok(())
        })();
        if mods.is_empty() {
            res?;
        } else {
            self.release_all(mods);
            res?;
        }
        Ok(json!({"ok": true, "at": pos, "button": button.as_str(), "count": count, "path_points": path_len}))
    }

    pub fn drag(&self, from: Point, to: Point, button: Button, mods: &[Mod]) -> RpcResult<Value> {
        self.move_to(from, Profile::Human, None)?;
        self.sleep(kinematics::hover_dwell_ms(None, Profile::Human, self.seed))?;
        self.mods(mods, true)?;
        let res = (|| {
            self.backend.button(button, true, from, 1).map_err(internal)?;
            let r = (|| {
                self.sleep(90)?; // apps need a beat to register the press before motion starts a drag
                let plan = kinematics::plan_move(from, to, &MotionOptions {
                    profile: Profile::Human,
                    seed: self.seed ^ 0xD4A6,
                    overshoot: false,
                    ..Default::default()
                });
                self.follow(&plan, Some(button))?;
                self.sleep(70)
            })();
            let up = self.backend.button(button, false, self.here(), 1).map_err(internal);
            r.and(up)
        })();
        self.release_all(mods);
        res?;
        Ok(json!({"ok": true, "from": from, "to": to}))
    }

    pub fn scroll(&self, at: Option<Point>, dx: f64, dy: f64, inertial: bool) -> RpcResult<Value> {
        if let Some(p) = at {
            self.move_to(p, Profile::Human, None)?;
        }
        let pos = self.here();
        let mut ticks = 0;
        for (axis, v) in [(0, dy), (1, dx)] {
            for t in kinematics::scroll_ticks(v, inertial, self.seed ^ axis) {
                self.sleep(t.delay_ms)?;
                let (x, y) = if axis == 0 { (0, t.delta) } else { (t.delta, 0) };
                self.backend.wheel(x, y, pos).map_err(internal)?;
                ticks += 1;
            }
        }
        Ok(json!({"ok": true, "ticks": ticks}))
    }

    pub fn type_text(&self, text: &str, cadence: Profile) -> RpcResult<Value> {
        let schedule = kinematics::typing_schedule(text, cadence, self.seed);
        let mut n = 0usize;
        for k in &schedule {
            self.sleep(k.delay_ms)?;
            match k.ch {
                '\r' => continue,
                '\n' => self.tap(self.backend.resolve_key("enter").unwrap_or(0x0D))?,
                '\t' => self.tap(self.backend.resolve_key("tab").unwrap_or(0x09))?,
                c => self.backend.type_char(c).map_err(internal)?,
            }
            n += 1;
        }
        Ok(json!({"ok": true, "chars": n}))
    }

    fn tap(&self, code: u16) -> RpcResult<()> {
        self.backend.key(code, true, &[]).map_err(internal)?;
        self.backend.key(code, false, &[]).map_err(internal)
    }

    pub fn key_combo(&self, combo: &str) -> RpcResult<Value> {
        let c = parse_combo(combo).map_err(RpcError::invalid_params)?;
        let mut codes = vec![];
        for k in &c.keys {
            codes.push(self.backend.resolve_key(k).ok_or_else(|| RpcError::invalid_params(format!("unknown key {k:?}")))?);
        }
        self.mutex.checkpoint()?;
        self.mods(&c.mods, true)?;
        let res = (|| {
            for code in &codes {
                self.backend.key(*code, true, &c.mods)?;
            }
            for code in codes.iter().rev() {
                self.backend.key(*code, false, &c.mods)?;
            }
            Ok::<(), String>(())
        })();
        self.release_all(&c.mods);
        res.map_err(internal)?;
        Ok(json!({"ok": true, "combo": combo}))
    }

    /// Select all, then delete (Ctrl+A / Cmd+A, Backspace).
    pub fn clear_field(&self) -> RpcResult<()> {
        for c in kinematics::clear_field_combos(self.backend.is_mac()) {
            self.key_combo(c)?;
            self.sleep(40)?;
        }
        Ok(())
    }

    pub fn paste(&self, text: &str, private: bool) -> RpcResult<Value> {
        self.mutex.checkpoint()?;
        self.backend.paste(text, private).map_err(internal)
    }
}

/// A fresh seed per call (MEROPE_MOTOR_SEED pins it for reproducible runs).
pub fn runtime_seed() -> u64 {
    if let Some(s) = std::env::var("MEROPE_MOTOR_SEED").ok().and_then(|v| v.parse().ok()) {
        return s;
    }
    let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default();
    t.as_nanos() as u64 ^ 0x9E37_79B9_7F4A_7C15
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn combo_parsing() {
        assert_eq!(parse_combo("ctrl+shift+T").unwrap(), Combo { mods: vec![Mod::Ctrl, Mod::Shift], keys: vec!["t".into()] });
        assert_eq!(parse_combo("Enter").unwrap(), Combo { mods: vec![], keys: vec!["enter".into()] });
        assert_eq!(parse_combo("ctrl++").unwrap(), Combo { mods: vec![Mod::Ctrl], keys: vec!["+".into()] });
        assert_eq!(parse_combo("+").unwrap().keys, vec!["+".to_string()]);
        assert_eq!(parse_combo("cmd+a").unwrap().mods, vec![Mod::Meta]);
        assert_eq!(parse_combo("shift").unwrap(), Combo { mods: vec![Mod::Shift], keys: vec![] });
        assert!(parse_combo("  ").is_err());
    }

    #[test]
    fn key_tables() {
        assert_eq!(win_vk("A"), Some(0x41));
        assert_eq!(win_vk("f5"), Some(0x74));
        assert_eq!(win_vk("f24"), Some(0x87));
        assert_eq!(win_vk("f25"), None);
        assert_eq!(win_vk("enter"), Some(0x0D));
        assert_eq!(win_vk("7"), Some(0x37));
        assert_eq!(win_vk("/"), None); // resolved by VkKeyScanW at runtime
        assert!(win_is_extended(0x25) && !win_is_extended(0x41));
        assert_eq!(mac_keycode("a"), Some(0));
        assert_eq!(mac_keycode("Escape"), Some(53));
        assert_eq!(mac_keycode("backspace"), Some(51));
        assert_eq!(mac_mod_flag(Mod::Meta), 0x10_0000);
    }

    #[test]
    fn move_preview_box_contains_path() {
        let (plan, p) = preview_move(Point::new(10.0, 20.0), Point::new(700.0, 400.0), Profile::Human, 7);
        assert_eq!(p.path.len(), plan.points.len());
        assert!(p.path.iter().all(|q| p.bbox_preview.contains(q)));
        let v = preview_json(&p, json!({"op": "move"}));
        assert_eq!(v["dry_run"], true);
        assert_eq!(v["op"], "move");
        assert!(v["bbox_preview"]["w"].as_f64().unwrap() > 600.0);
    }
}
