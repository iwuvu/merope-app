//! Preflight checks (`preflight.run`, `merope-motor preflight --json`): each `{check, ok, fix_hint, deeplink}`.
//! Windows: per-monitor-v2 DPI context, UIA root reachable, low-level hooks installable, integrity level / UIPI,
//! secure desktop. macOS: Accessibility, Screen Recording, Input Monitoring, Automation (System Events).

use serde::Serialize;

#[derive(Debug, Clone, Serialize, PartialEq)]
pub struct Check {
    pub check: String,
    pub ok: bool,
    pub fix_hint: Option<String>,
    pub deeplink: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub detail: Option<String>,
}

impl Check {
    fn new(check: &str, ok: bool, fix_hint: Option<&str>, deeplink: Option<&str>) -> Self {
        Check {
            check: check.into(),
            ok,
            fix_hint: if ok { None } else { fix_hint.map(String::from) },
            deeplink: if ok { None } else { deeplink.map(String::from) },
            detail: None,
        }
    }
    pub fn detail(mut self, d: impl Into<String>) -> Self {
        let d = d.into();
        self.detail = (!d.is_empty()).then_some(d);
        self
    }
}

/// Make the process per-monitor-v2 DPI aware (the manifest normally already did; then this is a no-op).
pub fn init_dpi_awareness() {
    #[cfg(windows)]
    unsafe {
        use windows::Win32::UI::HiDpi::{SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    }
}

#[cfg(windows)]
pub mod win {
    use super::Check;
    use std::ffi::c_void;
    use windows::core::PWSTR;
    use windows::Win32::Foundation::{CloseHandle, HANDLE, HLOCAL, LocalFree};
    use windows::Win32::Security::Authorization::ConvertSidToStringSidW;
    use windows::Win32::Security::{
        GetSidSubAuthority, GetSidSubAuthorityCount, GetTokenInformation, TokenIntegrityLevel, TokenUser, TOKEN_MANDATORY_LABEL,
        TOKEN_QUERY, TOKEN_USER,
    };
    use windows::Win32::System::StationsAndDesktops::{CloseDesktop, OpenInputDesktop, DESKTOP_ACCESS_FLAGS, DESKTOP_CONTROL_FLAGS};
    use windows::Win32::System::Threading::{GetCurrentProcess, OpenProcessToken};
    use windows::Win32::UI::HiDpi::{AreDpiAwarenessContextsEqual, GetThreadDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};

    fn token_info(class: windows::Win32::Security::TOKEN_INFORMATION_CLASS) -> Option<Vec<u8>> {
        unsafe {
            let mut tok = HANDLE::default();
            OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut tok).ok()?;
            let mut len = 0u32;
            let _ = GetTokenInformation(tok, class, None, 0, &mut len);
            let mut buf = vec![0u8; len as usize];
            let r = GetTokenInformation(tok, class, Some(buf.as_mut_ptr() as *mut c_void), len, &mut len);
            let _ = CloseHandle(tok);
            r.ok()?;
            Some(buf)
        }
    }

    /// Mandatory integrity RID: 0x2000 medium, 0x3000 high, 0x4000 system.
    pub fn integrity_rid() -> Option<u32> {
        let buf = token_info(TokenIntegrityLevel)?;
        unsafe {
            let label = &*(buf.as_ptr() as *const TOKEN_MANDATORY_LABEL);
            let sid = label.Label.Sid;
            let n = *GetSidSubAuthorityCount(sid);
            Some(*GetSidSubAuthority(sid, (n as u32).saturating_sub(1)))
        }
    }

    /// The current user's SID as a string (for the pipe DACL).
    pub fn user_sid() -> Option<String> {
        let buf = token_info(TokenUser)?;
        unsafe {
            let user = &*(buf.as_ptr() as *const TOKEN_USER);
            let mut s = PWSTR::null();
            ConvertSidToStringSidW(user.User.Sid, &mut s).ok()?;
            let out = s.to_string().ok();
            let _ = LocalFree(Some(HLOCAL(s.0 as *mut c_void)));
            out
        }
    }

    pub fn checks() -> Vec<Check> {
        let mut out = vec![];
        let pmv2 = unsafe { AreDpiAwarenessContextsEqual(GetThreadDpiAwarenessContext(), DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) }.as_bool();
        out.push(Check::new(
            "dpi_per_monitor_v2",
            pmv2,
            Some("Motor is not per-monitor-v2 DPI aware: coordinates will be scaled. Rebuild with assets/merope-motor.manifest embedded."),
            Some("ms-settings:display"),
        ));
        let uia = crate::ax::uia::Uia::probe();
        out.push(
            Check::new("uia_root", uia.is_ok(), Some("UI Automation is unavailable; Tier 3 (AX) routes will be skipped."), None)
                .detail(uia.err().unwrap_or_default()),
        );
        let hooks = crate::hooks::probe();
        out.push(
            Check::new(
                "ll_hooks",
                hooks.is_ok(),
                Some("Low-level input hooks could not be installed: physical input can't pause Merope and Esc won't stop it. Security software may block SetWindowsHookEx."),
                None,
            )
            .detail(hooks.err().unwrap_or_default()),
        );
        let rid = integrity_rid();
        let level = match rid {
            Some(r) if r >= 0x4000 => "system",
            Some(r) if r >= 0x3000 => "high",
            Some(r) if r >= 0x2000 => "medium",
            Some(_) => "low",
            None => "unknown",
        };
        let mut c = Check::new("integrity_level", rid.is_some_and(|r| r >= 0x2000), Some("Motor runs at low integrity and can't drive normal windows."), None)
            .detail(format!("{level}. UIPI: a process can't send input to windows of a higher integrity level, so Merope (asInvoker) can't drive apps started with \"Run as administrator\"; run the target non-elevated."));
        if c.ok {
            c.fix_hint = Some("Run target apps non-elevated: elevated (admin) windows ignore Merope's input (UIPI).".into());
        }
        out.push(c);
        let desk = unsafe { OpenInputDesktop(DESKTOP_CONTROL_FLAGS(0), false, DESKTOP_ACCESS_FLAGS(0x0100)) }; // DESKTOP_SWITCHDESKTOP
        let normal = match desk {
            Ok(d) => {
                let _ = unsafe { CloseDesktop(d) };
                true
            }
            Err(_) => false,
        };
        out.push(Check::new(
            "input_desktop",
            normal,
            Some("The secure desktop (UAC prompt, lock screen or Ctrl+Alt+Del) is active; no app can send input there."),
            None,
        ));
        out
    }
}

#[cfg(target_os = "macos")]
mod mac {
    use super::Check;
    use std::ffi::c_void;

    #[repr(C)]
    struct AEDesc {
        descriptor_type: u32,
        data_handle: *mut c_void,
    }

    #[link(name = "CoreGraphics", kind = "framework")]
    extern "C" {
        fn CGPreflightScreenCaptureAccess() -> bool;
        fn CGPreflightListenEventAccess() -> bool;
    }

    #[link(name = "CoreServices", kind = "framework")]
    extern "C" {
        fn AECreateDesc(type_code: u32, data: *const c_void, size: isize, result: *mut AEDesc) -> i16;
        fn AEDisposeDesc(desc: *mut AEDesc) -> i16;
        fn AEDeterminePermissionToAutomateTarget(target: *const AEDesc, event_class: u32, event_id: u32, ask: u8) -> i32;
    }

    const fn fourcc(s: &[u8; 4]) -> u32 {
        ((s[0] as u32) << 24) | ((s[1] as u32) << 16) | ((s[2] as u32) << 8) | s[3] as u32
    }

    /// Non-prompting AppleEvents permission for a bundle id: Some(true) granted, Some(false) denied / not yet
    /// asked, None when the target isn't running (can't tell).
    fn automation(bundle: &str) -> (Option<bool>, i32) {
        unsafe {
            let mut desc = AEDesc { descriptor_type: 0, data_handle: std::ptr::null_mut() };
            if AECreateDesc(fourcc(b"bund"), bundle.as_ptr() as *const c_void, bundle.len() as isize, &mut desc) != 0 {
                return (None, -1);
            }
            let st = AEDeterminePermissionToAutomateTarget(&desc, fourcc(b"****"), fourcc(b"****"), 0);
            AEDisposeDesc(&mut desc);
            match st {
                0 => (Some(true), st),
                -1743 | -1744 => (Some(false), st), // denied / would need consent
                _ => (None, st),                    // -600 procNotFound: System Events not running
            }
        }
    }

    pub fn checks() -> Vec<Check> {
        let ax = unsafe { accessibility_sys::AXIsProcessTrusted() };
        let scr = unsafe { CGPreflightScreenCaptureAccess() };
        let listen = unsafe { CGPreflightListenEventAccess() };
        let (ae, st) = automation("com.apple.systemevents");
        vec![
            Check::new(
                "accessibility",
                ax,
                Some("Allow Merope in System Settings > Privacy & Security > Accessibility (input, AX tree, focus lock)."),
                Some("x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"),
            ),
            Check::new(
                "screen_recording",
                scr,
                Some("Allow Merope in Privacy & Security > Screen & System Audio Recording (ROI diff, vision)."),
                Some("x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"),
            ),
            Check::new(
                "input_monitoring",
                listen,
                Some("Allow Merope in Privacy & Security > Input Monitoring (detect when you take over; Esc kill-switch)."),
                Some("x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent"),
            ),
            Check::new(
                "automation_system_events",
                ae == Some(true),
                Some(if ae.is_none() {
                    "System Events is not running, so Automation permission can't be checked yet; it is asked on first use."
                } else {
                    "Allow Merope to control System Events in Privacy & Security > Automation."
                }),
                Some("x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"),
            )
            .detail(format!("AEDeterminePermissionToAutomateTarget status {st}")),
        ]
    }
}

pub fn run() -> Vec<Check> {
    #[cfg(windows)]
    {
        win::checks()
    }
    #[cfg(target_os = "macos")]
    {
        mac::checks()
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        vec![Check::new("platform", false, Some("Merope Motor supports Windows and macOS only."), None)]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn check_shape() {
        let c = Check::new("x", true, Some("fix"), Some("link"));
        assert!(c.fix_hint.is_none() && c.deeplink.is_none());
        let v = serde_json::to_value(Check::new("x", false, Some("fix"), Some("link"))).unwrap();
        assert_eq!(v["check"], "x");
        assert_eq!(v["ok"], false);
        assert_eq!(v["fix_hint"], "fix");
        assert_eq!(v["deeplink"], "link");
    }

    #[cfg(windows)]
    #[test]
    fn windows_checks_run() {
        init_dpi_awareness();
        let checks = run();
        let names: Vec<_> = checks.iter().map(|c| c.check.as_str()).collect();
        assert_eq!(names, ["dpi_per_monitor_v2", "uia_root", "ll_hooks", "integrity_level", "input_desktop"]);
        assert!(win::user_sid().is_some_and(|s| s.starts_with("S-1-")));
        assert!(win::integrity_rid().is_some());
    }
}
