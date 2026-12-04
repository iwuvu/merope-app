//! Platform-neutral low-level input events, as the hooks (`hooks/win.rs` WH_*_LL, `hooks/mac.rs` CGEventTap) see
//! them, and the pure "ours or physical" classification.

use crate::proto::{Button, MEROPE_SIGNATURE};

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum InputKind {
    MouseMove,
    MouseDown(Button),
    MouseUp(Button),
    /// Wheel delta in units of 120 per notch; positive dy = down, as `kinematics::ScrollTick`.
    Wheel { dx: i32, dy: i32 },
    /// `code`: VK code on Windows, Carbon keycode on macOS. `unicode`: the character when the event carries one
    /// (Windows VK_PACKET / KEYEVENTF_UNICODE events).
    KeyDown { code: u32, is_escape: bool, unicode: Option<char> },
    KeyUp { code: u32, is_escape: bool, unicode: Option<char> },
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct InputEvent {
    pub kind: InputKind,
    /// Cursor position (physical px on Windows, points on macOS); 0 for keys.
    pub x: f64,
    pub y: f64,
    /// dwExtraInfo (Windows) / kCGEventSourceUserData (macOS).
    pub extra: u64,
    /// LLMHF_INJECTED / LLKHF_INJECTED on Windows; on macOS, whether the event has a non-HID source.
    pub injected: bool,
}

impl InputEvent {
    pub fn new(kind: InputKind, x: f64, y: f64, extra: u64, injected: bool) -> Self {
        InputEvent { kind, x, y, extra, injected }
    }
    pub fn is_key(&self) -> bool {
        matches!(self.kind, InputKind::KeyDown { .. } | InputKind::KeyUp { .. })
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Origin {
    /// Injected by Merope (carries the marker).
    Ours,
    /// Anything else: the user's hands, or another tool's injected input (treated as the user).
    Physical,
}

/// The Merope marker decides. An injected event without our marker comes from some other tool and counts as
/// foreign input (it is not ours to ignore).
pub fn classify(ev: &InputEvent) -> Origin {
    if ev.extra == MEROPE_SIGNATURE {
        Origin::Ours
    } else {
        Origin::Physical
    }
}

/// Pass the event on, or swallow it (focus lock / the Esc kill-switch).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Verdict {
    Pass,
    Swallow,
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ours_vs_physical() {
        let mk = |extra, injected| InputEvent::new(InputKind::MouseMove, 1.0, 2.0, extra, injected);
        assert_eq!(classify(&mk(MEROPE_SIGNATURE, true)), Origin::Ours);
        assert_eq!(classify(&mk(0, false)), Origin::Physical);
        // another automation tool's injected events are not ours
        assert_eq!(classify(&mk(100, true)), Origin::Physical);
        assert_eq!(classify(&mk(0x4D45_5240, true)), Origin::Physical);
        let key = InputEvent::new(InputKind::KeyDown { code: 0x41, is_escape: false, unicode: None }, 0.0, 0.0, MEROPE_SIGNATURE, true);
        assert!(key.is_key());
        assert_eq!(classify(&key), Origin::Ours);
    }
}
