//! macOS AXUIElement backend: `accessibility-sys` FFI behind a thin safe wrapper (`El`: retain/release, typed
//! attribute reads). Port of `plat/mac.py` ax_tree / ax_invoke / ax_set_value. Roles are mapped to UIA ControlType
//! names (`super::ax_to_uia`) so queries are the same on both platforms.
//!
//! Not compiled on the Windows dev box: written against accessibility-sys 0.2 / core-foundation 0.10 /
//! core-graphics 0.25.

use super::{ax_to_uia, AxNode, AxPlatform, MAX_NODES};
use crate::proto::{AxPattern, Point, Rect, RpcError, RpcResult, WindowRef};
use accessibility_sys::{
    kAXErrorSuccess, kAXValueTypeCGPoint, kAXValueTypeCGSize, AXIsProcessTrusted, AXUIElementCopyAttributeValue,
    AXUIElementCopyElementAtPosition, AXUIElementCreateApplication, AXUIElementCreateSystemWide, AXUIElementGetPid,
    AXUIElementPerformAction, AXUIElementRef, AXUIElementSetAttributeValue, AXValueGetTypeID, AXValueGetValue,
    AXValueRef,
};
use core_foundation::array::{CFArrayGetCount, CFArrayGetValueAtIndex, CFArrayRef};
use core_foundation::base::{CFGetTypeID, CFRelease, CFRetain, CFType, CFTypeRef, TCFType};
use core_foundation::boolean::CFBoolean;
use core_foundation::number::CFNumber;
use core_foundation::string::CFString;
use core_graphics::geometry::{CGPoint, CGSize};
use std::collections::HashMap;
use std::ffi::c_void;
use std::time::Instant;

/// An owned AXUIElementRef.
pub struct El(AXUIElementRef);

impl El {
    /// Takes ownership of a +1 reference (Create/Copy rule).
    fn owned(r: AXUIElementRef) -> Option<El> {
        (!r.is_null()).then_some(El(r))
    }

    /// Retains a borrowed reference (Get rule).
    fn retained(r: AXUIElementRef) -> Option<El> {
        if r.is_null() {
            return None;
        }
        unsafe { CFRetain(r as CFTypeRef) };
        Some(El(r))
    }

    fn attr(&self, name: &str) -> Option<CFType> {
        let key = CFString::new(name);
        let mut v: CFTypeRef = std::ptr::null();
        let err = unsafe { AXUIElementCopyAttributeValue(self.0, key.as_concrete_TypeRef(), &mut v) };
        if err != kAXErrorSuccess || v.is_null() {
            return None;
        }
        Some(unsafe { CFType::wrap_under_create_rule(v) })
    }

    fn string(&self, name: &str) -> Option<String> {
        let v = self.attr(name)?;
        if let Some(s) = v.downcast::<CFString>() {
            return Some(s.to_string());
        }
        if let Some(n) = v.downcast::<CFNumber>() {
            return n.to_f64().map(|f| if f.fract() == 0.0 { format!("{}", f as i64) } else { f.to_string() });
        }
        None
    }

    fn bool_attr(&self, name: &str) -> Option<bool> {
        self.attr(name)?.downcast::<CFBoolean>().map(bool::from)
    }

    fn ax_value<T: Default>(&self, name: &str, ty: u32) -> Option<T> {
        let v = self.attr(name)?;
        let raw = v.as_CFTypeRef();
        if unsafe { CFGetTypeID(raw) != AXValueGetTypeID() } {
            return None;
        }
        let mut out = T::default();
        let ok = unsafe { AXValueGetValue(raw as AXValueRef, ty, &mut out as *mut T as *mut c_void) };
        ok.then_some(out)
    }

    fn rect(&self) -> Rect {
        let p: Option<CGPointD> = self.ax_value("AXPosition", kAXValueTypeCGPoint);
        let s: Option<CGSizeD> = self.ax_value("AXSize", kAXValueTypeCGSize);
        match (p, s) {
            (Some(p), Some(s)) => Rect::new(p.0.x, p.0.y, s.0.width, s.0.height),
            _ => Rect::default(),
        }
    }

    fn children(&self) -> Vec<El> {
        let Some(v) = self.attr("AXChildren") else { return vec![] };
        let arr = v.as_CFTypeRef() as CFArrayRef;
        let n = unsafe { CFArrayGetCount(arr) };
        (0..n)
            .filter_map(|i| El::retained(unsafe { CFArrayGetValueAtIndex(arr, i) } as AXUIElementRef))
            .collect()
    }

    fn child_el(&self, name: &str) -> Option<El> {
        let v = self.attr(name)?;
        El::retained(v.as_CFTypeRef() as AXUIElementRef)
    }

    fn perform(&self, action: &str) -> bool {
        let a = CFString::new(action);
        unsafe { AXUIElementPerformAction(self.0, a.as_concrete_TypeRef()) == kAXErrorSuccess }
    }

    fn set(&self, name: &str, value: &CFType) -> bool {
        let key = CFString::new(name);
        unsafe { AXUIElementSetAttributeValue(self.0, key.as_concrete_TypeRef(), value.as_CFTypeRef()) == kAXErrorSuccess }
    }

    fn pid(&self) -> Option<i32> {
        let mut pid = 0;
        (unsafe { AXUIElementGetPid(self.0, &mut pid) } == kAXErrorSuccess).then_some(pid)
    }
}

impl Clone for El {
    fn clone(&self) -> Self {
        unsafe { CFRetain(self.0 as CFTypeRef) };
        El(self.0)
    }
}

impl Drop for El {
    fn drop(&mut self) {
        unsafe { CFRelease(self.0 as CFTypeRef) };
    }
}

// CGPoint / CGSize have no Default; tiny wrappers for AXValueGetValue.
#[repr(transparent)]
struct CGPointD(CGPoint);
impl Default for CGPointD {
    fn default() -> Self {
        CGPointD(CGPoint::new(0.0, 0.0))
    }
}
#[repr(transparent)]
struct CGSizeD(CGSize);
impl Default for CGSizeD {
    fn default() -> Self {
        CGSizeD(CGSize::new(0.0, 0.0))
    }
}

fn node_from(el: &El, r: String) -> AxNode {
    let ax_role = el.string("AXRole").unwrap_or_default();
    let secret = ax_role == "AXSecureTextField" || el.string("AXSubrole").as_deref() == Some("AXSecureTextField");
    let title = el.string("AXTitle").filter(|s| !s.is_empty());
    let desc = el.string("AXDescription").filter(|s| !s.is_empty());
    let value = if secret { None } else { el.string("AXValue").filter(|s| !s.is_empty()) };
    let name = title.or(desc).or_else(|| if ax_role == "AXStaticText" { value.clone() } else { None }).unwrap_or_default();
    AxNode {
        r#ref: r,
        role: ax_to_uia(&ax_role),
        name,
        automation_id: el.string("AXIdentifier").filter(|s| !s.is_empty()),
        rect: el.rect(),
        enabled: el.bool_attr("AXEnabled").unwrap_or(true),
        focused: el.bool_attr("AXFocused").unwrap_or(false),
        value: value.map(|v| v.chars().take(2000).collect()),
        secret,
        accelerator: el.string("AXMenuItemCmdChar").filter(|s| !s.is_empty()),
        children: vec![],
    }
}

pub struct MacAx {
    refs: HashMap<String, El>,
    point_seq: u64,
}

impl Default for MacAx {
    fn default() -> Self {
        Self::new()
    }
}

impl MacAx {
    pub fn new() -> Self {
        MacAx { refs: HashMap::new(), point_seq: 0 }
    }

    fn el(&self, r: &str) -> RpcResult<&El> {
        self.refs
            .get(r)
            .ok_or_else(|| RpcError::not_found(format!("unknown or stale ref {r:?} (take a new ax.snapshot)")))
    }

    fn need_trust() -> RpcResult<()> {
        if unsafe { AXIsProcessTrusted() } {
            Ok(())
        } else {
            Err(RpcError::permission("accessibility", "Accessibility permission is not granted"))
        }
    }

    fn system() -> RpcResult<El> {
        El::owned(unsafe { AXUIElementCreateSystemWide() }).ok_or_else(|| RpcError::internal("AXUIElementCreateSystemWide failed"))
    }

    fn root_for(window: Option<&WindowRef>) -> RpcResult<(El, String)> {
        let pid = match window.and_then(|w| w.pid) {
            Some(p) => p as i32,
            None => {
                let w = match window {
                    Some(w) => crate::winfo::info(w),
                    None => crate::winfo::foreground(),
                };
                match w.and_then(|i| i.window.pid) {
                    Some(p) => p as i32,
                    None => {
                        let sys = Self::system()?;
                        sys.child_el("AXFocusedApplication").and_then(|a| a.pid()).ok_or_else(|| RpcError::not_found("no focused application"))?
                    }
                }
            }
        };
        let app = El::owned(unsafe { AXUIElementCreateApplication(pid) }).ok_or_else(|| RpcError::internal("AXUIElementCreateApplication failed"))?;
        let root = app.child_el("AXFocusedWindow").unwrap_or(app);
        Ok((root, format!("p{pid}")))
    }

    fn walk(&mut self, el: &El, depth: u32, deadline: Instant, prefix: &str, count: &mut usize, roi: Option<Rect>) -> AxNode {
        let r = format!("{prefix}:{count}");
        *count += 1;
        let mut node = node_from(el, r.clone());
        self.refs.insert(r, el.clone());
        if depth <= 1 {
            return node;
        }
        for c in el.children() {
            if Instant::now() >= deadline || *count >= MAX_NODES {
                break;
            }
            if let Some(roi) = roi {
                let rc = c.rect();
                if rc.w > 0.0 && rc.h > 0.0 && !rc.intersects(&roi) {
                    continue;
                }
            }
            let n = self.walk(&c, depth - 1, deadline, prefix, count, roi);
            node.children.push(n);
        }
        node
    }

    fn register_point(&mut self, el: El) -> AxNode {
        if self.point_seq.is_multiple_of(256) {
            self.refs.retain(|k, _| !k.starts_with("pt:"));
        }
        self.point_seq += 1;
        let r = format!("pt:{}", self.point_seq);
        let n = node_from(&el, r.clone());
        self.refs.insert(r, el);
        n
    }
}

impl AxPlatform for MacAx {
    fn snapshot(&mut self, window: Option<&WindowRef>, depth: u32, deadline: Instant, roi: Option<Rect>) -> RpcResult<AxNode> {
        Self::need_trust()?;
        let (root, prefix) = Self::root_for(window)?;
        let pre = format!("{prefix}:");
        self.refs.retain(|k, _| !k.starts_with(&pre));
        let mut count = 0usize;
        Ok(self.walk(&root, depth, deadline, &prefix, &mut count, roi))
    }

    fn invoke(&mut self, r: &str, pattern: AxPattern) -> RpcResult<()> {
        Self::need_trust()?;
        let el = self.el(r)?.clone();
        let ok = match pattern {
            AxPattern::Invoke | AxPattern::Toggle => {
                el.perform("AXPress") || el.perform("AXConfirm") || el.perform("AXPick") || el.perform("AXOpen")
            }
            AxPattern::Select => el.set("AXSelected", &CFBoolean::true_value().as_CFType()) || el.perform("AXPick"),
            AxPattern::Expand => el.set("AXExpanded", &CFBoolean::true_value().as_CFType()) || el.perform("AXShowMenu"),
            AxPattern::Collapse => el.set("AXExpanded", &CFBoolean::false_value().as_CFType()) || el.perform("AXCancel"),
            AxPattern::Focus => el.set("AXFocused", &CFBoolean::true_value().as_CFType()) || el.perform("AXRaise"),
        };
        if ok {
            Ok(())
        } else {
            Err(RpcError::internal(format!("the element did not accept {pattern:?}")))
        }
    }

    fn set_value(&mut self, r: &str, value: &str) -> RpcResult<()> {
        Self::need_trust()?;
        let el = self.el(r)?;
        if el.set("AXValue", &CFString::new(value).as_CFType()) {
            Ok(())
        } else {
            Err(RpcError::internal("AXValue is not settable on this element"))
        }
    }

    fn read(&mut self, r: &str) -> RpcResult<String> {
        let el = self.el(r)?;
        let n = node_from(el, String::new());
        if n.secret {
            return Err(RpcError::permission("secret", "password fields are never read"));
        }
        Ok(el.string("AXValue").unwrap_or(n.name))
    }

    fn rect_of(&mut self, r: &str) -> RpcResult<Rect> {
        Ok(self.el(r)?.rect())
    }

    fn element_at(&mut self, p: Point) -> RpcResult<AxNode> {
        Self::need_trust()?;
        let sys = Self::system()?;
        let mut out: AXUIElementRef = std::ptr::null_mut();
        let err = unsafe { AXUIElementCopyElementAtPosition(sys.0, p.x as f32, p.y as f32, &mut out) };
        if err != kAXErrorSuccess {
            return Err(RpcError::not_found(format!("no element at ({}, {}) (AXError {err})", p.x, p.y)));
        }
        let el = El::owned(out).ok_or_else(|| RpcError::not_found("no element at point"))?;
        Ok(self.register_point(el))
    }

    fn focused(&mut self) -> RpcResult<AxNode> {
        Self::need_trust()?;
        let el = Self::system()?.child_el("AXFocusedUIElement").ok_or_else(|| RpcError::not_found("no focused element"))?;
        Ok(self.register_point(el))
    }
}
