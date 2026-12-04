//! WH_MOUSE_LL / WH_KEYBOARD_LL hooks (port of `merope/inputblock.py`). The callbacks build an `InputEvent`
//! (marker from dwExtraInfo, LLMHF_INJECTED / LLKHF_INJECTED) and ask `hooks::dispatch` whether to swallow it.
//! Callbacks stay tiny: Windows silently removes a low-level hook whose callback is slow (LowLevelHooksTimeout).

use crate::input::{InputEvent, InputKind, Verdict};
use crate::proto::Button;
use std::sync::mpsc;
use std::sync::Mutex;
use std::thread::JoinHandle;
use std::time::Duration;
use windows::Win32::Foundation::{HINSTANCE, LPARAM, LRESULT, WPARAM};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::System::Threading::GetCurrentThreadId;
use windows::Win32::UI::WindowsAndMessaging::{
    CallNextHookEx, GetMessageW, PostThreadMessageW, SetWindowsHookExW, UnhookWindowsHookEx, HHOOK,
    KBDLLHOOKSTRUCT, LLKHF_INJECTED, LLMHF_INJECTED, MSG, MSLLHOOKSTRUCT, WH_KEYBOARD_LL, WH_MOUSE_LL, WM_QUIT,
};

const WM_MOUSEMOVE: u32 = 0x0200;
const WM_LBUTTONDOWN: u32 = 0x0201;
const WM_LBUTTONUP: u32 = 0x0202;
const WM_RBUTTONDOWN: u32 = 0x0204;
const WM_RBUTTONUP: u32 = 0x0205;
const WM_MBUTTONDOWN: u32 = 0x0207;
const WM_MBUTTONUP: u32 = 0x0208;
const WM_MOUSEWHEEL: u32 = 0x020A;
const WM_XBUTTONDOWN: u32 = 0x020B;
const WM_XBUTTONUP: u32 = 0x020C;
const WM_MOUSEHWHEEL: u32 = 0x020E;
const WM_KEYDOWN: u32 = 0x0100;
const WM_SYSKEYDOWN: u32 = 0x0104;
const VK_ESCAPE: u32 = 0x1B;
const VK_PACKET: u32 = 0xE7;

struct Running {
    tid: u32,
    join: JoinHandle<()>,
}

static RUNNING: Mutex<Option<Running>> = Mutex::new(None);

unsafe extern "system" fn mouse_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 && lparam.0 != 0 {
        let m = &*(lparam.0 as *const MSLLHOOKSTRUCT);
        let wheel = ((m.mouseData >> 16) & 0xFFFF) as u16 as i16 as i32;
        let kind = match wparam.0 as u32 {
            WM_MOUSEMOVE => Some(InputKind::MouseMove),
            WM_LBUTTONDOWN => Some(InputKind::MouseDown(Button::Left)),
            WM_LBUTTONUP => Some(InputKind::MouseUp(Button::Left)),
            WM_RBUTTONDOWN => Some(InputKind::MouseDown(Button::Right)),
            WM_RBUTTONUP => Some(InputKind::MouseUp(Button::Right)),
            WM_MBUTTONDOWN | WM_XBUTTONDOWN => Some(InputKind::MouseDown(Button::Middle)),
            WM_MBUTTONUP | WM_XBUTTONUP => Some(InputKind::MouseUp(Button::Middle)),
            WM_MOUSEWHEEL => Some(InputKind::Wheel { dx: 0, dy: -wheel }),
            WM_MOUSEHWHEEL => Some(InputKind::Wheel { dx: wheel, dy: 0 }),
            _ => None,
        };
        if let Some(kind) = kind {
            let ev = InputEvent::new(
                kind,
                m.pt.x as f64,
                m.pt.y as f64,
                m.dwExtraInfo as u64,
                m.flags & LLMHF_INJECTED != 0,
            );
            if super::dispatch(&ev) == Verdict::Swallow {
                return LRESULT(1);
            }
        }
    }
    CallNextHookEx(None, code, wparam, lparam)
}

unsafe extern "system" fn kb_proc(code: i32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    if code >= 0 && lparam.0 != 0 {
        let k = &*(lparam.0 as *const KBDLLHOOKSTRUCT);
        let down = matches!(wparam.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN);
        let is_escape = k.vkCode == VK_ESCAPE;
        let unicode = if k.vkCode == VK_PACKET { char::from_u32(k.scanCode) } else { None };
        let kind = if down {
            InputKind::KeyDown { code: k.vkCode, is_escape, unicode }
        } else {
            InputKind::KeyUp { code: k.vkCode, is_escape, unicode }
        };
        let ev = InputEvent::new(kind, 0.0, 0.0, k.dwExtraInfo as u64, k.flags.0 & LLKHF_INJECTED.0 != 0);
        if super::dispatch(&ev) == Verdict::Swallow {
            return LRESULT(1);
        }
    }
    CallNextHookEx(None, code, wparam, lparam)
}

fn install() -> Result<(HHOOK, HHOOK), String> {
    unsafe {
        let hmod = GetModuleHandleW(None).ok().map(|h| HINSTANCE(h.0));
        let hm = SetWindowsHookExW(WH_MOUSE_LL, Some(mouse_proc), hmod, 0).map_err(|e| format!("WH_MOUSE_LL: {e}"))?;
        match SetWindowsHookExW(WH_KEYBOARD_LL, Some(kb_proc), hmod, 0) {
            Ok(hk) => Ok((hm, hk)),
            Err(e) => {
                let _ = UnhookWindowsHookEx(hm);
                Err(format!("WH_KEYBOARD_LL: {e}"))
            }
        }
    }
}

pub fn start() -> Result<(), String> {
    let mut g = RUNNING.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(r) = g.as_ref() {
        if !r.join.is_finished() {
            return Ok(());
        }
    }
    let (tx, rx) = mpsc::channel::<Result<u32, String>>();
    let join = std::thread::Builder::new()
        .name("merope-ll-hooks".into())
        .spawn(move || {
            let tid = unsafe { GetCurrentThreadId() };
            match install() {
                Ok((hm, hk)) => {
                    let _ = tx.send(Ok(tid));
                    let mut msg = MSG::default();
                    unsafe {
                        while GetMessageW(&mut msg, None, 0, 0).0 > 0 {}
                        let _ = UnhookWindowsHookEx(hm);
                        let _ = UnhookWindowsHookEx(hk);
                    }
                }
                Err(e) => {
                    let _ = tx.send(Err(e));
                }
            }
        })
        .map_err(|e| e.to_string())?;
    let tid = rx.recv_timeout(Duration::from_secs(2)).map_err(|_| "hook thread did not start".to_string())??;
    *g = Some(Running { tid, join });
    Ok(())
}

pub fn stop() {
    let r = RUNNING.lock().unwrap_or_else(|e| e.into_inner()).take();
    if let Some(r) = r {
        unsafe {
            let _ = PostThreadMessageW(r.tid, WM_QUIT, WPARAM(0), LPARAM(0));
        }
        let _ = r.join.join();
    }
}

pub fn running() -> bool {
    RUNNING.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_some_and(|r| !r.join.is_finished())
}

pub fn probe() -> Result<(), String> {
    let (hm, hk) = install()?;
    unsafe {
        let _ = UnhookWindowsHookEx(hm);
        let _ = UnhookWindowsHookEx(hk);
    }
    Ok(())
}
