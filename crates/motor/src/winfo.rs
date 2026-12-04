//! Top-level window facts (title, process, rect, dpi) for the Halo poller, the recorder and window targeting.
//! Windows: Win32 (DWM extended frame bounds, physical px). macOS: xcap's window list (CGWindowList).

use crate::proto::{Point, Rect, WindowRef};
use serde::Serialize;

#[derive(Debug, Clone, Serialize, PartialEq, Default)]
pub struct WindowInfo {
    pub window: WindowRef,
    pub title: String,
    pub process: String,
    pub rect: Rect,
    /// Scale factor (1.0 = 96 dpi on Windows, non-retina on macOS).
    pub dpi: f64,
}

#[cfg(windows)]
mod imp {
    use super::*;
    use std::ffi::c_void;
    use windows::core::{BOOL, PWSTR};
    use windows::Win32::Foundation::{CloseHandle, HWND, LPARAM, POINT, RECT};
    use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
    use windows::Win32::System::Threading::{OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION};
    use windows::Win32::UI::HiDpi::GetDpiForWindow;
    use windows::Win32::UI::WindowsAndMessaging::{
        EnumWindows, GetAncestor, GetForegroundWindow, GetWindowRect, GetWindowTextW, GetWindowThreadProcessId, IsWindow,
        IsWindowVisible, WindowFromPoint, GA_ROOT,
    };

    pub fn hwnd_of(v: i64) -> HWND {
        HWND(v as isize as *mut c_void)
    }

    fn num(h: HWND) -> i64 {
        h.0 as isize as i64
    }

    pub fn process_name(pid: u32) -> String {
        unsafe {
            let Ok(h) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid) else { return String::new() };
            let mut buf = [0u16; 1024];
            let mut size = buf.len() as u32;
            let ok = QueryFullProcessImageNameW(h, PROCESS_NAME_WIN32, PWSTR(buf.as_mut_ptr()), &mut size).is_ok();
            let _ = CloseHandle(h);
            if !ok {
                return String::new();
            }
            let full = String::from_utf16_lossy(&buf[..size as usize]);
            full.rsplit(['\\', '/']).next().unwrap_or("").to_string()
        }
    }

    pub fn info_hwnd(h: HWND) -> Option<WindowInfo> {
        unsafe {
            if h.0.is_null() || !IsWindow(Some(h)).as_bool() {
                return None;
            }
            let mut buf = [0u16; 512];
            let n = GetWindowTextW(h, &mut buf);
            let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
            let mut pid = 0u32;
            GetWindowThreadProcessId(h, Some(&mut pid));
            let mut r = RECT::default();
            let dwm = DwmGetWindowAttribute(h, DWMWA_EXTENDED_FRAME_BOUNDS, &mut r as *mut RECT as *mut c_void, std::mem::size_of::<RECT>() as u32);
            if dwm.is_err() {
                let _ = GetWindowRect(h, &mut r);
            }
            let dpi = GetDpiForWindow(h);
            Some(WindowInfo {
                window: WindowRef { hwnd: Some(num(h)), pid: Some(pid as i64), window_number: None, title: None },
                title,
                process: process_name(pid),
                rect: Rect::new(r.left as f64, r.top as f64, (r.right - r.left) as f64, (r.bottom - r.top) as f64),
                dpi: if dpi == 0 { 1.0 } else { dpi as f64 / 96.0 },
            })
        }
    }

    pub fn foreground_hwnd() -> Option<HWND> {
        let h = unsafe { GetForegroundWindow() };
        (!h.0.is_null()).then_some(h)
    }

    struct Search {
        pid: u32,
        title: Option<String>,
        found: Option<HWND>,
    }

    unsafe extern "system" fn enum_cb(h: HWND, lp: LPARAM) -> BOOL {
        let s = &mut *(lp.0 as *mut Search);
        if !IsWindowVisible(h).as_bool() {
            return BOOL(1);
        }
        let mut pid = 0u32;
        GetWindowThreadProcessId(h, Some(&mut pid));
        if s.pid != 0 && pid != s.pid {
            return BOOL(1);
        }
        if let Some(t) = &s.title {
            let mut buf = [0u16; 512];
            let n = GetWindowTextW(h, &mut buf);
            let title = String::from_utf16_lossy(&buf[..n.max(0) as usize]);
            if !title.to_lowercase().contains(&t.to_lowercase()) {
                return BOOL(1);
            }
        }
        s.found = Some(h);
        BOOL(0)
    }

    /// First visible top-level window matching pid and/or a title substring (z-order: topmost first).
    pub fn find_window(pid: u32, title: Option<String>) -> Option<HWND> {
        let mut s = Search { pid, title, found: None };
        unsafe {
            let _ = EnumWindows(Some(enum_cb), LPARAM(&mut s as *mut Search as isize));
        }
        s.found
    }

    pub fn resolve(w: Option<&WindowRef>) -> Option<HWND> {
        match w {
            None => foreground_hwnd(),
            Some(w) => {
                if let Some(h) = w.hwnd {
                    let h = hwnd_of(h);
                    return unsafe { IsWindow(Some(h)) }.as_bool().then_some(h);
                }
                if w.pid.is_none() && w.title.is_none() {
                    return foreground_hwnd();
                }
                find_window(w.pid.unwrap_or(0) as u32, w.title.clone())
            }
        }
    }

    pub fn window_at(p: Point) -> Option<WindowInfo> {
        unsafe {
            let h = WindowFromPoint(POINT { x: p.x.round() as i32, y: p.y.round() as i32 });
            if h.0.is_null() {
                return None;
            }
            let root = GetAncestor(h, GA_ROOT);
            info_hwnd(if root.0.is_null() { h } else { root })
        }
    }
}

#[cfg(windows)]
pub fn resolve_hwnd(w: Option<&WindowRef>) -> Option<i64> {
    imp::resolve(w).map(|h| h.0 as isize as i64)
}

#[cfg(windows)]
pub fn process_name(pid: u32) -> String {
    imp::process_name(pid)
}

#[cfg(target_os = "macos")]
mod imp {
    use super::*;

    fn to_info(w: &xcap::Window) -> Option<WindowInfo> {
        let id = w.id().ok()?;
        let pid = w.pid().ok()?;
        let dpi = w.current_monitor().ok().and_then(|m| m.scale_factor().ok()).unwrap_or(1.0) as f64;
        Some(WindowInfo {
            window: WindowRef { hwnd: None, pid: Some(pid as i64), window_number: Some(id as i64), title: None },
            title: w.title().unwrap_or_default(),
            process: w.app_name().unwrap_or_default(),
            rect: Rect::new(
                w.x().ok()? as f64,
                w.y().ok()? as f64,
                w.width().ok()? as f64,
                w.height().ok()? as f64,
            ),
            dpi,
        })
    }

    pub fn foreground() -> Option<WindowInfo> {
        let all = xcap::Window::all().ok()?;
        all.iter().find(|w| w.is_focused().unwrap_or(false) && !w.is_minimized().unwrap_or(false)).and_then(to_info)
    }

    pub fn info(r: &WindowRef) -> Option<WindowInfo> {
        let all = xcap::Window::all().ok()?;
        all.iter()
            .filter(|w| r.window_number.is_none_or(|n| w.id().ok() == Some(n as u32)))
            .filter(|w| r.pid.is_none_or(|p| w.pid().ok() == Some(p as u32)))
            .filter(|w| {
                r.title.as_ref().is_none_or(|t| w.title().unwrap_or_default().to_lowercase().contains(&t.to_lowercase()))
            })
            .find_map(to_info)
    }

    pub fn window_at(p: Point) -> Option<WindowInfo> {
        let all = xcap::Window::all().ok()?; // front to back
        all.iter().filter_map(to_info).find(|i| i.rect.contains(&p))
    }
}

/// The foreground window.
pub fn foreground() -> Option<WindowInfo> {
    #[cfg(windows)]
    {
        imp::foreground_hwnd().and_then(imp::info_hwnd)
    }
    #[cfg(target_os = "macos")]
    {
        imp::foreground()
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        None
    }
}

/// Facts about a window reference (None: gone / not found).
pub fn info(w: &WindowRef) -> Option<WindowInfo> {
    #[cfg(windows)]
    {
        imp::resolve(Some(w)).and_then(imp::info_hwnd)
    }
    #[cfg(target_os = "macos")]
    {
        imp::info(w)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = w;
        None
    }
}

/// The top-level window under a screen point.
pub fn window_at(p: Point) -> Option<WindowInfo> {
    #[cfg(any(windows, target_os = "macos"))]
    {
        imp::window_at(p)
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        let _ = p;
        None
    }
}
