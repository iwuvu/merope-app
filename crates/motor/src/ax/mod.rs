//! Accessibility (Tier 3). Windows: UI Automation through `uiautomation` (uiautomation-rs); macOS: AXUIElement
//! through `accessibility-sys` with a thin safe wrapper. Both produce the same JSON tree
//! `{ref, role, name, automation_id?, rect, enabled, focused, value?, children}` with UIA ControlType names as roles
//! (macOS maps AXRole through `ROLE_MAP`).
//!
//! Platform handles are not `Send` (COM objects, CF refs), so every call runs on one dedicated AX worker thread
//! that owns the platform object and its ref registry. Query matching (`find_in`) is pure and unit-tested.

use crate::proto::{AxPattern, AxQuery, Point, Rect, RpcError, RpcResult, WindowRef};
use regex::Regex;
use serde::Serialize;
use std::sync::mpsc;
use std::sync::Mutex;
use std::time::{Duration, Instant};

#[cfg(target_os = "macos")]
pub mod mac;
#[cfg(windows)]
pub mod uia;

/// Hard cap on nodes per snapshot (keeps a snapshot of a huge web page bounded).
pub const MAX_NODES: usize = 4000;

#[derive(Debug, Clone, Serialize, PartialEq, Default)]
pub struct AxNode {
    #[serde(rename = "ref")]
    pub r#ref: String,
    pub role: String,
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub automation_id: Option<String>,
    pub rect: Rect,
    pub enabled: bool,
    pub focused: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub value: Option<String>,
    /// Password / secure text field: values are never reported, recordings mask keystrokes.
    #[serde(skip_serializing_if = "std::ops::Not::not")]
    pub secret: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub accelerator: Option<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub children: Vec<AxNode>,
}

impl AxNode {
    /// The node without its subtree (ax.find results, recorder elements).
    pub fn shallow(&self) -> AxNode {
        AxNode { children: vec![], ..self.clone() }
    }

    pub fn count(&self) -> usize {
        1 + self.children.iter().map(|c| c.count()).sum::<usize>()
    }
}

// ------------------------------------------------------------------ role mapping

/// AXRole ↔ UIA ControlType name (port of plat/mac.py AX_ROLES). The first AXRole listed for a ControlType is
/// the canonical one when mapping back.
pub const ROLE_MAP: &[(&str, &str)] = &[
    ("AXButton", "Button"),
    ("AXMenuButton", "Button"),
    ("AXDisclosureTriangle", "Button"),
    ("AXTextField", "Edit"),
    ("AXTextArea", "Edit"),
    ("AXSearchField", "Edit"),
    ("AXSecureTextField", "Edit"),
    ("AXStaticText", "Text"),
    ("AXHeading", "Text"),
    ("AXCheckBox", "CheckBox"),
    ("AXRadioButton", "RadioButton"),
    ("AXPopUpButton", "ComboBox"),
    ("AXComboBox", "ComboBox"),
    ("AXMenuItem", "MenuItem"),
    ("AXMenuBarItem", "MenuItem"),
    ("AXMenu", "Menu"),
    ("AXMenuBar", "MenuBar"),
    ("AXLink", "Hyperlink"),
    ("AXImage", "Image"),
    ("AXList", "List"),
    ("AXTable", "Table"),
    ("AXOutline", "Tree"),
    ("AXBrowser", "Tree"),
    ("AXRow", "ListItem"),
    ("AXCell", "DataItem"),
    ("AXTabGroup", "Tab"),
    ("AXRadioGroup", "Group"),
    ("AXGroup", "Group"),
    ("AXScrollArea", "Pane"),
    ("AXSplitGroup", "Pane"),
    ("AXLayoutArea", "Pane"),
    ("AXWindow", "Window"),
    ("AXSheet", "Window"),
    ("AXApplication", "Window"),
    ("AXToolbar", "ToolBar"),
    ("AXSlider", "Slider"),
    ("AXWebArea", "Document"),
    ("AXScrollBar", "ScrollBar"),
    ("AXProgressIndicator", "ProgressBar"),
    ("AXIncrementor", "Spinner"),
    ("AXSplitter", "Separator"),
    ("AXColumn", "HeaderItem"),
    ("AXValueIndicator", "Thumb"),
];

/// 'AXButton' → 'Button'; unknown roles lose the AX prefix.
pub fn ax_to_uia(ax_role: &str) -> String {
    ROLE_MAP
        .iter()
        .find(|(a, _)| *a == ax_role)
        .map(|(_, u)| u.to_string())
        .unwrap_or_else(|| ax_role.strip_prefix("AX").unwrap_or(ax_role).to_string())
}

/// Every AXRole that maps to a UIA ControlType name (empty for unknown names).
pub fn uia_to_ax(uia_role: &str) -> Vec<&'static str> {
    ROLE_MAP.iter().filter(|(_, u)| u.eq_ignore_ascii_case(uia_role)).map(|(a, _)| *a).collect()
}

// ------------------------------------------------------------------ query matching (pure)

struct Compiled<'q> {
    q: &'q AxQuery,
    re: Option<Regex>,
    ancestor: Option<Box<Compiled<'q>>>,
}

fn compile(q: &AxQuery) -> RpcResult<Compiled<'_>> {
    let re = match &q.name_re {
        Some(s) => Some(Regex::new(s).map_err(|e| RpcError::invalid_params(format!("bad name_re: {e}")))?),
        None => None,
    };
    let ancestor = match &q.ancestor {
        Some(a) => Some(Box::new(compile(a)?)),
        None => None,
    };
    Ok(Compiled { q, re, ancestor })
}

fn node_matches(n: &AxNode, c: &Compiled) -> bool {
    let q = c.q;
    if let Some(r) = &q.role {
        if !n.role.eq_ignore_ascii_case(r) {
            return false;
        }
    }
    if let Some(name) = &q.name {
        if n.name.trim() != name.trim() {
            return false;
        }
    }
    if let Some(re) = &c.re {
        if !re.is_match(&n.name) {
            return false;
        }
    }
    if let Some(id) = &q.automation_id {
        if n.automation_id.as_deref() != Some(id.as_str()) {
            return false;
        }
    }
    true
}

fn collect<'a>(n: &'a AxNode, c: &Compiled, out: &mut Vec<&'a AxNode>) {
    if node_matches(n, c) {
        out.push(n);
    }
    for ch in &n.children {
        collect(ch, c, out);
    }
}

fn find_compiled<'a>(root: &'a AxNode, c: &Compiled) -> Vec<&'a AxNode> {
    let mut out = vec![];
    match &c.ancestor {
        None => collect(root, c, &mut out),
        Some(anc) => {
            for a in find_compiled(root, anc) {
                for ch in &a.children {
                    collect(ch, c, &mut out);
                }
            }
            // de-duplicate (nested ancestors) keeping document order
            let mut seen = std::collections::HashSet::new();
            out.retain(|n| seen.insert(n.r#ref.clone()));
        }
    }
    out
}

/// All nodes matching a query (document order), and the `index`-th one.
pub fn find_in<'a>(root: &'a AxNode, q: &AxQuery) -> RpcResult<(Vec<&'a AxNode>, Option<&'a AxNode>)> {
    let c = compile(q)?;
    let all = find_compiled(root, &c);
    let pick = all.get(q.index.unwrap_or(0)).copied();
    Ok((all, pick))
}

// ------------------------------------------------------------------ platform + worker

/// Runs on the AX worker thread only.
pub trait AxPlatform {
    /// Tree of a window (or the foreground window). Registers refs for every node, replacing earlier refs of
    /// that window.
    fn snapshot(&mut self, window: Option<&WindowRef>, depth: u32, deadline: Instant, roi: Option<Rect>) -> RpcResult<AxNode>;
    fn invoke(&mut self, r: &str, pattern: AxPattern) -> RpcResult<()>;
    fn set_value(&mut self, r: &str, value: &str) -> RpcResult<()>;
    /// Value (ValuePattern / AXValue), else the name.
    fn read(&mut self, r: &str) -> RpcResult<String>;
    fn rect_of(&mut self, r: &str) -> RpcResult<Rect>;
    /// The element under a screen point (shallow, with a ref).
    fn element_at(&mut self, p: Point) -> RpcResult<AxNode>;
    /// The focused element (shallow, with a ref).
    fn focused(&mut self) -> RpcResult<AxNode>;
}

type Job = Box<dyn FnOnce(&mut dyn AxPlatform) + Send>;

#[cfg(not(target_os = "macos"))]
struct Unavailable(String);

#[cfg(not(target_os = "macos"))]
impl AxPlatform for Unavailable {
    fn snapshot(&mut self, _: Option<&WindowRef>, _: u32, _: Instant, _: Option<Rect>) -> RpcResult<AxNode> {
        Err(self.err())
    }
    fn invoke(&mut self, _: &str, _: AxPattern) -> RpcResult<()> {
        Err(self.err())
    }
    fn set_value(&mut self, _: &str, _: &str) -> RpcResult<()> {
        Err(self.err())
    }
    fn read(&mut self, _: &str) -> RpcResult<String> {
        Err(self.err())
    }
    fn rect_of(&mut self, _: &str) -> RpcResult<Rect> {
        Err(self.err())
    }
    fn element_at(&mut self, _: Point) -> RpcResult<AxNode> {
        Err(self.err())
    }
    fn focused(&mut self) -> RpcResult<AxNode> {
        Err(self.err())
    }
}

#[cfg(not(target_os = "macos"))]
impl Unavailable {
    fn err(&self) -> RpcError {
        RpcError::permission("accessibility", self.0.clone())
    }
}

fn make_platform() -> Box<dyn AxPlatform> {
    #[cfg(windows)]
    {
        match uia::Uia::new() {
            Ok(u) => Box::new(u),
            Err(e) => Box::new(Unavailable(format!("UI Automation unavailable: {e}"))),
        }
    }
    #[cfg(target_os = "macos")]
    {
        Box::new(mac::MacAx::new())
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        Box::new(Unavailable("accessibility is not supported on this platform".into()))
    }
}

pub struct AxService {
    tx: Mutex<mpsc::Sender<Job>>,
}

impl Default for AxService {
    fn default() -> Self {
        Self::start()
    }
}

impl AxService {
    pub fn start() -> Self {
        let (tx, rx) = mpsc::channel::<Job>();
        std::thread::Builder::new()
            .name("merope-ax".into())
            .spawn(move || {
                let mut p = make_platform();
                while let Ok(job) = rx.recv() {
                    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| job(p.as_mut())));
                }
            })
            .expect("spawn AX worker");
        AxService { tx: Mutex::new(tx) }
    }

    /// Run `f` on the AX thread and wait (bounded) for its result.
    pub fn call<R: Send + 'static>(
        &self,
        timeout: Duration,
        f: impl FnOnce(&mut dyn AxPlatform) -> RpcResult<R> + Send + 'static,
    ) -> RpcResult<R> {
        let (rtx, rrx) = mpsc::channel();
        let job: Job = Box::new(move |p| {
            let _ = rtx.send(f(p));
        });
        self.tx
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .send(job)
            .map_err(|_| RpcError::internal("AX worker is gone"))?;
        rrx.recv_timeout(timeout).map_err(|_| RpcError::internal("accessibility call timed out"))?
    }

    pub fn snapshot(&self, window: Option<WindowRef>, depth: u32, deadline_ms: u64, roi: Option<Rect>) -> RpcResult<AxNode> {
        let depth = depth.clamp(1, 64);
        let deadline_ms = deadline_ms.clamp(50, 10_000);
        self.call(Duration::from_millis(deadline_ms + 3000), move |p| {
            p.snapshot(window.as_ref(), depth, Instant::now() + Duration::from_millis(deadline_ms), roi)
        })
    }

    /// Search the window's tree (deep, 1.5 s budget) for a query. The returned node (shallow) has a fresh ref.
    pub fn find(&self, q: AxQuery, window: Option<WindowRef>) -> RpcResult<Option<AxNode>> {
        let tree = self.snapshot(window, 48, 1500, None)?;
        let (_, pick) = find_in(&tree, &q)?;
        Ok(pick.map(|n| n.shallow()))
    }

    /// A ref, from a ref or a query.
    pub fn resolve(&self, target: crate::proto::Target) -> RpcResult<String> {
        match target {
            crate::proto::Target::Ref(r) => Ok(r),
            crate::proto::Target::Query(q) => self
                .find(q.clone(), None)?
                .map(|n| n.r#ref)
                .ok_or_else(|| RpcError::not_found(format!("no element matches {}", serde_json::to_string(&q).unwrap_or_default()))),
        }
    }

    pub fn rect_of(&self, r: String) -> RpcResult<Rect> {
        self.call(Duration::from_secs(3), move |p| p.rect_of(&r))
    }

    pub fn invoke(&self, r: String, pattern: AxPattern) -> RpcResult<()> {
        self.call(Duration::from_secs(5), move |p| p.invoke(&r, pattern))
    }

    pub fn set_value(&self, r: String, value: String) -> RpcResult<()> {
        self.call(Duration::from_secs(5), move |p| p.set_value(&r, &value))
    }

    pub fn read(&self, r: String) -> RpcResult<String> {
        self.call(Duration::from_secs(3), move |p| p.read(&r))
    }

    pub fn element_at(&self, pt: Point) -> RpcResult<AxNode> {
        self.call(Duration::from_millis(800), move |p| p.element_at(pt))
    }

    pub fn focused(&self) -> RpcResult<AxNode> {
        self.call(Duration::from_millis(800), |p| p.focused())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn n(r: &str, role: &str, name: &str, aid: Option<&str>, children: Vec<AxNode>) -> AxNode {
        AxNode {
            r#ref: r.into(),
            role: role.into(),
            name: name.into(),
            automation_id: aid.map(String::from),
            enabled: true,
            children,
            ..Default::default()
        }
    }

    fn tree() -> AxNode {
        n("w:0", "Window", "WhatsApp", None, vec![
            n("w:1", "Pane", "Chats", None, vec![
                n("w:2", "Edit", "Search", Some("search"), vec![]),
                n("w:3", "Button", "Send", None, vec![]),
            ]),
            n("w:4", "Pane", "Composer", None, vec![
                n("w:5", "Edit", "Type a message", Some("compose"), vec![]),
                n("w:6", "Button", "Voice message", None, vec![]),
                n("w:7", "Button", "Send", Some("send"), vec![]),
            ]),
        ])
    }

    fn q() -> AxQuery {
        AxQuery::default()
    }

    #[test]
    fn find_by_role_name_regex_id_index() {
        let t = tree();
        let (all, pick) = find_in(&t, &AxQuery { role: Some("button".into()), name: Some("Send".into()), ..q() }).unwrap();
        assert_eq!(all.len(), 2);
        assert_eq!(pick.unwrap().r#ref, "w:3");
        let (_, pick) = find_in(&t, &AxQuery { role: Some("Button".into()), name: Some("Send".into()), index: Some(1), ..q() }).unwrap();
        assert_eq!(pick.unwrap().r#ref, "w:7");
        let (all, _) = find_in(&t, &AxQuery { name_re: Some("(?i)^type a".into()), ..q() }).unwrap();
        assert_eq!(all.len(), 1);
        let (_, pick) = find_in(&t, &AxQuery { automation_id: Some("send".into()), ..q() }).unwrap();
        assert_eq!(pick.unwrap().r#ref, "w:7");
        let (all, pick) = find_in(&t, &AxQuery { role: Some("Slider".into()), ..q() }).unwrap();
        assert!(all.is_empty() && pick.is_none());
        let (_, pick) = find_in(&t, &AxQuery { role: Some("Button".into()), index: Some(9), ..q() }).unwrap();
        assert!(pick.is_none());
        assert!(find_in(&t, &AxQuery { name_re: Some("(".into()), ..q() }).is_err());
    }

    #[test]
    fn find_within_ancestor() {
        let t = tree();
        let anc = AxQuery { role: Some("Pane".into()), name: Some("Composer".into()), ..q() };
        let (all, pick) = find_in(&t, &AxQuery { role: Some("Button".into()), ancestor: Some(Box::new(anc)), ..q() }).unwrap();
        assert_eq!(all.iter().map(|n| n.r#ref.as_str()).collect::<Vec<_>>(), vec!["w:6", "w:7"]);
        assert_eq!(pick.unwrap().r#ref, "w:6");
        // the ancestor itself is not a match
        let (all, _) = find_in(&t, &AxQuery {
            role: Some("Window".into()),
            ancestor: Some(Box::new(AxQuery { role: Some("Window".into()), ..q() })),
            ..q()
        })
        .unwrap();
        assert!(all.is_empty());
    }

    #[test]
    fn role_mapping_table() {
        assert_eq!(ax_to_uia("AXButton"), "Button");
        assert_eq!(ax_to_uia("AXSecureTextField"), "Edit");
        assert_eq!(ax_to_uia("AXSomethingNew"), "SomethingNew");
        assert_eq!(uia_to_ax("Edit"), vec!["AXTextField", "AXTextArea", "AXSearchField", "AXSecureTextField"]);
        assert!(uia_to_ax("Nope").is_empty());
        // every AX role maps to a name that maps back to it
        for (ax, uia) in ROLE_MAP {
            assert!(uia_to_ax(uia).contains(ax));
        }
    }

    #[test]
    fn node_json_shape() {
        let t = tree();
        let v = serde_json::to_value(t.children[1].children[0].shallow()).unwrap();
        assert_eq!(v["ref"], "w:5");
        assert_eq!(v["automation_id"], "compose");
        assert!(v.get("children").is_none());
        assert!(v.get("value").is_none());
        assert_eq!(v["rect"]["w"], 0.0);
        assert_eq!(t.count(), 8);
    }
}
