//! Windows synthesis via SendInput (port of `merope/winput.py`). Every INPUT carries MEROPE_SIGNATURE in
//! dwExtraInfo. Mouse moves are absolute over the virtual desktop (physical px; the process is per-monitor-v2 DPI
//! aware). Text goes as KEYEVENTF_UNICODE. Paste writes a private clipboard (ExcludeClipboardContentFromMonitor-
//! Processing, CanIncludeInClipboardHistory=0, CanUploadToCloudClipboard=0), presses Ctrl+V and restores the
//! previous clipboard (every HGLOBAL format) when nobody else wrote it in between.

use super::{win_is_extended, win_mod_vk, win_vk, Backend};
use crate::proto::{Button, Mod, Point, MEROPE_SIGNATURE};
use serde_json::{json, Value};
use std::time::Duration;
use windows::core::{w, PCWSTR};
use windows::Win32::Foundation::{HANDLE, HGLOBAL, HWND, POINT};
use windows::Win32::System::DataExchange::{
    CloseClipboard, EmptyClipboard, EnumClipboardFormats, GetClipboardData, GetClipboardSequenceNumber,
    OpenClipboard, RegisterClipboardFormatW, SetClipboardData,
};
use windows::Win32::Foundation::GlobalFree;
use windows::Win32::System::Memory::{GlobalAlloc, GlobalLock, GlobalSize, GlobalUnlock, GMEM_MOVEABLE};
use windows::Win32::UI::Input::KeyboardAndMouse::{
    GetAsyncKeyState, MapVirtualKeyW, SendInput, VkKeyScanW, INPUT, INPUT_0, INPUT_KEYBOARD, INPUT_MOUSE, KEYBDINPUT,
    KEYBD_EVENT_FLAGS, KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE, MAPVK_VK_TO_VSC, MOUSEEVENTF_ABSOLUTE,
    MOUSEEVENTF_HWHEEL, MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP,
    MOUSEEVENTF_MOVE, MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP, MOUSEEVENTF_VIRTUALDESK, MOUSEEVENTF_WHEEL,
    MOUSEINPUT, MOUSE_EVENT_FLAGS, VIRTUAL_KEY,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DestroyWindow, GetCursorPos, GetSystemMetrics, HWND_MESSAGE, SM_CXVIRTUALSCREEN,
    SM_CYVIRTUALSCREEN, SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, WINDOW_EX_STYLE, WINDOW_STYLE,
};

const CF_UNICODETEXT: u32 = 13;
/// Formats whose handle is not an HGLOBAL (GDI objects, owner display, private ranges): never copied.
const SKIP_FORMATS: [u32; 8] = [2, 3, 9, 14, 0x80, 0x82, 0x83, 0x8E];
const SNAPSHOT_CAP: usize = 32 * 1024 * 1024;

pub struct WinBackend;

fn send(inputs: &[INPUT]) -> Result<(), String> {
    if inputs.is_empty() {
        return Ok(());
    }
    let n = unsafe { SendInput(inputs, std::mem::size_of::<INPUT>() as i32) };
    if n as usize != inputs.len() {
        return Err(format!(
            "SendInput injected {n} of {} events (blocked by UIPI: is the target window elevated?)",
            inputs.len()
        ));
    }
    Ok(())
}

fn mouse(flags: MOUSE_EVENT_FLAGS, data: i32, dx: i32, dy: i32) -> INPUT {
    INPUT {
        r#type: INPUT_MOUSE,
        Anonymous: INPUT_0 {
            mi: MOUSEINPUT {
                dx,
                dy,
                mouseData: data as u32,
                dwFlags: flags,
                time: 0,
                dwExtraInfo: MEROPE_SIGNATURE as usize,
            },
        },
    }
}

fn keybd(vk: u16, scan: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT { wVk: VIRTUAL_KEY(vk), wScan: scan, dwFlags: flags, time: 0, dwExtraInfo: MEROPE_SIGNATURE as usize },
        },
    }
}

fn key_input(vk: u16, up: bool) -> INPUT {
    let scan = (unsafe { MapVirtualKeyW(vk as u32, MAPVK_VK_TO_VSC) } & 0xFF) as u16;
    let mut flags = KEYBD_EVENT_FLAGS(0);
    if up {
        flags |= KEYEVENTF_KEYUP;
    }
    if win_is_extended(vk) {
        flags |= KEYEVENTF_EXTENDEDKEY;
    }
    keybd(vk, scan, flags)
}

fn virtual_screen() -> (i32, i32, i32, i32) {
    unsafe {
        (
            GetSystemMetrics(SM_XVIRTUALSCREEN),
            GetSystemMetrics(SM_YVIRTUALSCREEN),
            GetSystemMetrics(SM_CXVIRTUALSCREEN),
            GetSystemMetrics(SM_CYVIRTUALSCREEN),
        )
    }
}

/// Physical point → 0..65535 over the virtual desktop (MOUSEEVENTF_VIRTUALDESK).
pub fn normalise(p: Point, vs: (i32, i32, i32, i32)) -> (i32, i32) {
    let (vl, vt, vw, vh) = vs;
    let nx = ((p.x - vl as f64) * 65535.0 / ((vw - 1).max(1) as f64)).round() as i32;
    let ny = ((p.y - vt as f64) * 65535.0 / ((vh - 1).max(1) as f64)).round() as i32;
    (nx.clamp(0, 65535), ny.clamp(0, 65535))
}

fn button_flags(b: Button) -> (MOUSE_EVENT_FLAGS, MOUSE_EVENT_FLAGS) {
    match b {
        Button::Left => (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
        Button::Right => (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
        Button::Middle => (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
    }
}

fn modifiers_held() -> bool {
    [0x10, 0x11, 0x12, 0x5B, 0x5C].iter().any(|v| unsafe { GetAsyncKeyState(*v) } as u16 & 0x8000 != 0)
}

impl Backend for WinBackend {
    fn cursor_pos(&self) -> Option<Point> {
        let mut p = POINT::default();
        unsafe { GetCursorPos(&mut p) }.ok()?;
        Some(Point::new(p.x as f64, p.y as f64))
    }

    fn move_to(&self, p: Point, _dragging: Option<Button>) -> Result<(), String> {
        let (nx, ny) = normalise(p, virtual_screen());
        send(&[mouse(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, nx, ny)])
    }

    fn button(&self, b: Button, down: bool, _at: Point, _click_state: u32) -> Result<(), String> {
        let (d, u) = button_flags(b);
        send(&[mouse(if down { d } else { u }, 0, 0, 0)])
    }

    fn wheel(&self, dx: i32, dy: i32, _at: Point) -> Result<(), String> {
        let mut v = vec![];
        if dy != 0 {
            v.push(mouse(MOUSEEVENTF_WHEEL, -dy, 0, 0)); // WHEEL > 0 scrolls up
        }
        if dx != 0 {
            v.push(mouse(MOUSEEVENTF_HWHEEL, dx, 0, 0));
        }
        send(&v)
    }

    fn resolve_key(&self, name: &str) -> Option<u16> {
        if let Some(v) = win_vk(name) {
            return Some(v);
        }
        let mut chars = name.trim().chars();
        match (chars.next(), chars.next()) {
            (Some(c), None) if (c as u32) < 0x10000 => {
                let r = unsafe { VkKeyScanW(c as u16) };
                (r != -1 && (r & 0xFF) != 0xFF).then_some((r & 0xFF) as u16)
            }
            _ => None,
        }
    }

    fn mod_code(&self, m: Mod) -> u16 {
        win_mod_vk(m)
    }

    fn key(&self, code: u16, down: bool, _held: &[Mod]) -> Result<(), String> {
        send(&[key_input(code, !down)])
    }

    fn type_char(&self, ch: char) -> Result<(), String> {
        let mut buf = [0u16; 2];
        let units = ch.encode_utf16(&mut buf);
        let mut v = vec![];
        for u in units.iter() {
            v.push(keybd(0, *u, KEYEVENTF_UNICODE));
            v.push(keybd(0, *u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP));
        }
        send(&v)
    }

    fn paste(&self, text: &str, private: bool) -> Result<Value, String> {
        paste_text(text, private)
    }

    fn is_mac(&self) -> bool {
        false
    }
}

// ------------------------------------------------------------------ clipboard

struct Clipboard {
    hwnd: Option<HWND>,
}

impl Clipboard {
    /// Open with a message-only owner window, retrying while another app holds it.
    fn open() -> Result<Self, String> {
        let hwnd = unsafe {
            CreateWindowExW(WINDOW_EX_STYLE(0), w!("STATIC"), PCWSTR::null(), WINDOW_STYLE(0), 0, 0, 0, 0, Some(HWND_MESSAGE), None, None, None)
        }
        .ok();
        for _ in 0..25 {
            if unsafe { OpenClipboard(hwnd) }.is_ok() {
                return Ok(Clipboard { hwnd });
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        if let Some(h) = hwnd {
            let _ = unsafe { DestroyWindow(h) };
        }
        Err("the clipboard is busy (another app has it open)".into())
    }
}

impl Drop for Clipboard {
    fn drop(&mut self) {
        unsafe {
            let _ = CloseClipboard();
            if let Some(h) = self.hwnd {
                let _ = DestroyWindow(h);
            }
        }
    }
}

fn put(fmt: u32, data: &[u8]) -> bool {
    unsafe {
        let Ok(h) = GlobalAlloc(GMEM_MOVEABLE, data.len().max(1)) else { return false };
        let p = GlobalLock(h);
        if p.is_null() {
            let _ = GlobalFree(Some(h));
            return false;
        }
        std::ptr::copy_nonoverlapping(data.as_ptr(), p as *mut u8, data.len());
        let _ = GlobalUnlock(h);
        if SetClipboardData(fmt, Some(HANDLE(h.0))).is_err() {
            let _ = GlobalFree(Some(h)); // ownership only passes to the system on success
            return false;
        }
        true
    }
}

fn get(fmt: u32) -> Option<Vec<u8>> {
    unsafe {
        let h = GetClipboardData(fmt).ok()?;
        let g = HGLOBAL(h.0);
        let size = GlobalSize(g);
        let p = GlobalLock(g);
        if p.is_null() {
            return None;
        }
        let v = std::slice::from_raw_parts(p as *const u8, size).to_vec();
        let _ = GlobalUnlock(g);
        Some(v)
    }
}

fn private_formats() -> Vec<(u32, [u8; 4])> {
    [w!("ExcludeClipboardContentFromMonitorProcessing"), w!("CanIncludeInClipboardHistory"), w!("CanUploadToCloudClipboard")]
        .into_iter()
        .filter_map(|n| {
            let f = unsafe { RegisterClipboardFormatW(n) };
            (f != 0).then_some((f, [0u8; 4]))
        })
        .collect()
}

fn text_bytes(text: &str) -> Vec<u8> {
    let mut v: Vec<u8> = text.encode_utf16().flat_map(|u| u.to_le_bytes()).collect();
    v.extend_from_slice(&[0, 0]);
    v
}

fn write(items: &[(u32, Vec<u8>)], private: bool) -> Result<(), String> {
    let _c = Clipboard::open()?;
    unsafe { EmptyClipboard() }.map_err(|e| e.to_string())?;
    let ok = items.iter().all(|(f, d)| put(*f, d));
    if private {
        for (f, d) in private_formats() {
            put(f, &d);
        }
    }
    if ok {
        Ok(())
    } else {
        Err("could not write the clipboard".into())
    }
}

/// Every HGLOBAL-backed format on the clipboard (text, HTML, DIB, file lists...).
fn snapshot() -> Result<Vec<(u32, Vec<u8>)>, String> {
    let _c = Clipboard::open()?;
    let mut out = vec![];
    let mut total = 0usize;
    let mut fmt = unsafe { EnumClipboardFormats(0) };
    while fmt != 0 {
        if !SKIP_FORMATS.contains(&fmt) && !(0x200..=0x3FF).contains(&fmt) {
            if let Some(d) = get(fmt) {
                total += d.len();
                if total > SNAPSHOT_CAP {
                    out.retain(|(f, _)| *f == CF_UNICODETEXT);
                    if let Some(t) = get(CF_UNICODETEXT) {
                        out.push((CF_UNICODETEXT, t));
                    }
                    break;
                }
                out.push((fmt, d));
            }
        }
        fmt = unsafe { EnumClipboardFormats(fmt) };
    }
    Ok(out)
}

fn read_text() -> Option<String> {
    let _c = Clipboard::open().ok()?;
    let raw = get(CF_UNICODETEXT)?;
    let units: Vec<u16> = raw.as_chunks::<2>().0.iter().map(|c| u16::from_le_bytes(*c)).take_while(|u| *u != 0).collect();
    Some(String::from_utf16_lossy(&units))
}

pub fn paste_text(text: &str, private: bool) -> Result<Value, String> {
    if text.is_empty() {
        return Err("empty text".into());
    }
    let start = std::time::Instant::now();
    while modifiers_held() {
        if start.elapsed() > Duration::from_millis(1500) {
            return Err("a modifier key (Ctrl/Alt/Shift/Win) is still held down".into());
        }
        std::thread::sleep(Duration::from_millis(30));
    }
    let old = snapshot().ok();
    write(&[(CF_UNICODETEXT, text_bytes(text))], private)?;
    let mut mine = unsafe { GetClipboardSequenceNumber() };
    if read_text().as_deref() != Some(text) {
        // a clipboard manager got in between: write ours again
        write(&[(CF_UNICODETEXT, text_bytes(text))], private)?;
        mine = unsafe { GetClipboardSequenceNumber() };
    }
    let r = send(&[key_input(0x11, false), key_input(0x56, false), key_input(0x56, true), key_input(0x11, true)]);
    if r.is_err() {
        let _ = send(&[key_input(0x11, true)]);
    }
    std::thread::sleep(Duration::from_millis(450)); // let the target read the clipboard before restoring
    let mut restored = false;
    if let Some(old) = old {
        if unsafe { GetClipboardSequenceNumber() } == mine {
            restored = if old.is_empty() {
                Clipboard::open().is_ok_and(|_c| unsafe { EmptyClipboard() }.is_ok())
            } else {
                write(&old, true).is_ok() // private too, so it doesn't show up twice in the history
            };
        }
    }
    r?;
    Ok(json!({"ok": true, "restored": restored, "private": private}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalise_virtual_desktop() {
        let vs = (-1920, 0, 3840, 1080);
        assert_eq!(normalise(Point::new(-1920.0, 0.0), vs), (0, 0));
        assert_eq!(normalise(Point::new(1919.0, 1079.0), vs), (65535, 65535));
        let (x, _) = normalise(Point::new(0.0, 0.0), vs);
        assert!((x - 32776).abs() <= 2);
    }

    #[test]
    fn resolve_keys_with_vkkeyscan() {
        let b = WinBackend;
        assert_eq!(b.resolve_key("a"), Some(0x41));
        assert!(b.resolve_key("/").is_some());
        assert_eq!(b.resolve_key("nosuchkey"), None);
    }

    #[test]
    fn inputs_carry_the_marker() {
        let i = key_input(0x41, true);
        unsafe {
            assert_eq!(i.Anonymous.ki.dwExtraInfo, MEROPE_SIGNATURE as usize);
            assert!(i.Anonymous.ki.dwFlags.contains(KEYEVENTF_KEYUP));
        }
        let m = mouse(MOUSEEVENTF_WHEEL, -120, 0, 0);
        unsafe {
            assert_eq!(m.Anonymous.mi.dwExtraInfo, MEROPE_SIGNATURE as usize);
            assert_eq!(m.Anonymous.mi.mouseData, (-120i32) as u32);
        }
    }
}
