//! Windows UI Automation backend (uiautomation-rs, Apache-2.0). Port of `plat/win.py` ax_tree: a control-view walk
//! with one CacheRequest per element (all properties in one cross-process round trip), bounded by depth, a
//! deadline and MAX_NODES.

use super::{AxNode, AxPlatform, MAX_NODES};
use crate::proto::{codes, AxPattern, Point, Rect, RpcError, RpcResult, WindowRef};
use crate::winfo;
use std::collections::HashMap;
use std::time::Instant;
use uiautomation::core::UICacheRequest;
use uiautomation::patterns::{
    UIExpandCollapsePattern, UIInvokePattern, UISelectionItemPattern, UITogglePattern, UIValuePattern,
};
use uiautomation::types::{Handle, UIProperty};
use uiautomation::{UIAutomation, UIElement, UITreeWalker};

pub struct Uia {
    auto: UIAutomation,
    walker: UITreeWalker,
    cache: UICacheRequest,
    refs: HashMap<String, UIElement>,
    point_seq: u64,
}

fn uerr(e: uiautomation::Error) -> RpcError {
    RpcError::internal(format!("UI Automation: {e}"))
}

fn to_rect(r: uiautomation::types::Rect) -> Rect {
    let (l, t) = (r.get_left() as f64, r.get_top() as f64);
    Rect::new(l, t, r.get_right() as f64 - l, r.get_bottom() as f64 - t)
}

fn non_empty(s: Result<String, uiautomation::Error>) -> Option<String> {
    s.ok().map(|s| s.trim().to_string()).filter(|s| !s.is_empty())
}

fn truncate(s: String, n: usize) -> String {
    if s.chars().count() > n {
        s.chars().take(n).collect()
    } else {
        s
    }
}

fn node_from(el: &UIElement, r: String) -> AxNode {
    let secret = el.is_cached_password().unwrap_or(false);
    let value = if secret {
        None
    } else {
        el.get_cached_property_value(UIProperty::ValueValue)
            .ok()
            .and_then(|v| v.get_string().ok())
            .filter(|s| !s.is_empty())
            .map(|s| truncate(s, 2000))
    };
    AxNode {
        r#ref: r,
        role: el.get_cached_control_type().map(|c| format!("{c:?}")).unwrap_or_else(|_| "Custom".into()),
        name: el.get_cached_name().unwrap_or_default(),
        automation_id: non_empty(el.get_cached_automation_id()),
        rect: el.get_cached_bounding_rectangle().map(to_rect).unwrap_or_default(),
        enabled: el.is_cached_enabled().unwrap_or(true),
        focused: el.has_cached_keyboard_focus().unwrap_or(false),
        value,
        secret,
        accelerator: non_empty(el.get_cached_accelerator_key()),
        children: vec![],
    }
}

impl Uia {
    pub fn new() -> Result<Self, String> {
        let auto = UIAutomation::new().map_err(|e| e.to_string())?;
        let walker = auto.get_control_view_walker().map_err(|e| e.to_string())?;
        let cache = auto.create_cache_request().map_err(|e| e.to_string())?;
        for p in [
            UIProperty::Name,
            UIProperty::AutomationId,
            UIProperty::ControlType,
            UIProperty::BoundingRectangle,
            UIProperty::IsEnabled,
            UIProperty::HasKeyboardFocus,
            UIProperty::IsPassword,
            UIProperty::AcceleratorKey,
            UIProperty::ValueValue,
        ] {
            cache.add_property(p).map_err(|e| e.to_string())?;
        }
        Ok(Uia { auto, walker, cache, refs: HashMap::new(), point_seq: 0 })
    }

    /// Root UI Automation element is reachable (preflight).
    pub fn probe() -> Result<(), String> {
        let a = UIAutomation::new().map_err(|e| e.to_string())?;
        a.get_root_element().map(|_| ()).map_err(|e| e.to_string())
    }

    fn el(&self, r: &str) -> RpcResult<&UIElement> {
        self.refs
            .get(r)
            .ok_or_else(|| RpcError::not_found(format!("unknown or stale ref {r:?} (take a new ax.snapshot)")))
    }

    fn walk(&mut self, el: &UIElement, depth: u32, deadline: Instant, prefix: &str, count: &mut usize, roi: Option<Rect>) -> AxNode {
        let r = format!("{prefix}:{count}");
        *count += 1;
        let mut node = node_from(el, r.clone());
        self.refs.insert(r, el.clone());
        if depth <= 1 {
            return node;
        }
        let mut child = self.walker.get_first_child_build_cache(el, &self.cache).ok();
        while let Some(c) = child {
            if Instant::now() >= deadline || *count >= MAX_NODES {
                break;
            }
            let next = self.walker.get_next_sibling_build_cache(&c, &self.cache).ok();
            let keep = match roi {
                None => true,
                Some(roi) => {
                    let rc = c.get_cached_bounding_rectangle().map(to_rect).unwrap_or_default();
                    rc.w == 0.0 || rc.h == 0.0 || rc.intersects(&roi)
                }
            };
            if keep {
                let n = self.walk(&c, depth - 1, deadline, prefix, count, roi);
                node.children.push(n);
            }
            child = next;
        }
        node
    }

    fn register_point(&mut self, el: UIElement) -> AxNode {
        if self.point_seq.is_multiple_of(256) {
            self.refs.retain(|k, _| !k.starts_with("pt:"));
        }
        self.point_seq += 1;
        let r = format!("pt:{}", self.point_seq);
        self.refs.insert(r.clone(), el.clone());
        node_from(&el, r)
    }
}

impl AxPlatform for Uia {
    fn snapshot(&mut self, window: Option<&WindowRef>, depth: u32, deadline: Instant, roi: Option<Rect>) -> RpcResult<AxNode> {
        let hwnd = winfo::resolve_hwnd(window).ok_or_else(|| RpcError::not_found("no such window"))?;
        let prefix = format!("w{hwnd:x}");
        let root = self.auto.element_from_handle_build_cache(Handle::from(hwnd as isize), &self.cache).map_err(uerr)?;
        let pre = format!("{prefix}:");
        self.refs.retain(|k, _| !k.starts_with(&pre));
        let mut count = 0usize;
        Ok(self.walk(&root, depth, deadline, &prefix, &mut count, roi))
    }

    fn invoke(&mut self, r: &str, pattern: AxPattern) -> RpcResult<()> {
        let el = self.el(r)?.clone();
        let res = match pattern {
            AxPattern::Invoke => {
                if let Ok(p) = el.get_pattern::<UIInvokePattern>() {
                    p.invoke()
                } else if let Ok(p) = el.get_pattern::<UITogglePattern>() {
                    p.toggle()
                } else if let Ok(p) = el.get_pattern::<UISelectionItemPattern>() {
                    p.select()
                } else if let Ok(p) = el.get_pattern::<UIExpandCollapsePattern>() {
                    p.expand()
                } else {
                    return Err(RpcError::new(codes::INTERNAL, "the element supports no Invoke/Toggle/SelectionItem/ExpandCollapse pattern")
                        .with_data(serde_json::json!({"ref": r})));
                }
            }
            AxPattern::Toggle => el.get_pattern::<UITogglePattern>().and_then(|p| p.toggle()),
            AxPattern::Select => el.get_pattern::<UISelectionItemPattern>().and_then(|p| p.select()),
            AxPattern::Expand => el.get_pattern::<UIExpandCollapsePattern>().and_then(|p| p.expand()),
            AxPattern::Collapse => el.get_pattern::<UIExpandCollapsePattern>().and_then(|p| p.collapse()),
            AxPattern::Focus => el.set_focus(),
        };
        res.map_err(uerr)
    }

    fn set_value(&mut self, r: &str, value: &str) -> RpcResult<()> {
        let el = self.el(r)?;
        let p = el.get_pattern::<UIValuePattern>().map_err(|_| RpcError::internal("the element has no ValuePattern"))?;
        if p.is_readonly().unwrap_or(false) {
            return Err(RpcError::internal("the element is read-only"));
        }
        p.set_value(value).map_err(uerr)
    }

    fn read(&mut self, r: &str) -> RpcResult<String> {
        let el = self.el(r)?;
        if el.is_password().unwrap_or(false) {
            return Err(RpcError::permission("secret", "password fields are never read"));
        }
        if let Ok(p) = el.get_pattern::<UIValuePattern>() {
            if let Ok(v) = p.get_value() {
                return Ok(v);
            }
        }
        el.get_name().map_err(uerr)
    }

    fn rect_of(&mut self, r: &str) -> RpcResult<Rect> {
        self.el(r)?.get_bounding_rectangle().map(to_rect).map_err(uerr)
    }

    fn element_at(&mut self, p: Point) -> RpcResult<AxNode> {
        let el = self
            .auto
            .element_from_point_build_cache(uiautomation::types::Point::new(p.x.round() as i32, p.y.round() as i32), &self.cache)
            .map_err(uerr)?;
        Ok(self.register_point(el))
    }

    fn focused(&mut self) -> RpcResult<AxNode> {
        let el = self.auto.get_focused_element_build_cache(&self.cache).map_err(uerr)?;
        Ok(self.register_point(el))
    }
}
