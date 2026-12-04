//! macOS synthesis via CGEvent (port of `plat/mac.py` MacPlatform input). Every event gets MEROPE_SIGNATURE in
//! kCGEventSourceUserData before it is posted at the HID tap. Coordinates are points (top-left origin).
//! Paste uses arboard with the concealed/transient pasteboard type so clipboard managers skip it.
//!
//! Not compiled on the Windows dev box: written against core-graphics 0.25 (feature "highsierra") and arboard 3.

use super::{mac_keycode, mac_mod_flag, mac_mod_keycode, Backend};
use crate::proto::{Button, Mod, Point, MEROPE_SIGNATURE};
use core_graphics::event::{CGEvent, CGEventFlags, CGEventTapLocation, CGEventType, CGMouseButton, EventField, ScrollEventUnit};
use core_graphics::event_source::{CGEventSource, CGEventSourceStateID};
use core_graphics::geometry::CGPoint;
use serde_json::{json, Value};
use std::time::Duration;

pub struct MacBackend;

fn source() -> Result<CGEventSource, String> {
    CGEventSource::new(CGEventSourceStateID::HIDSystemState).map_err(|_| "CGEventSourceCreate failed".to_string())
}

fn post(ev: CGEvent) {
    ev.set_integer_value_field(EventField::EVENT_SOURCE_USER_DATA, MEROPE_SIGNATURE as i64);
    ev.post(CGEventTapLocation::HID);
}

fn flags_of(held: &[Mod]) -> CGEventFlags {
    CGEventFlags::from_bits_truncate(held.iter().fold(0u64, |a, m| a | mac_mod_flag(*m)))
}

fn cg_button(b: Button) -> (CGMouseButton, CGEventType, CGEventType, CGEventType) {
    match b {
        Button::Left => (CGMouseButton::Left, CGEventType::LeftMouseDown, CGEventType::LeftMouseUp, CGEventType::LeftMouseDragged),
        Button::Right => (CGMouseButton::Right, CGEventType::RightMouseDown, CGEventType::RightMouseUp, CGEventType::RightMouseDragged),
        Button::Middle => (CGMouseButton::Center, CGEventType::OtherMouseDown, CGEventType::OtherMouseUp, CGEventType::OtherMouseDragged),
    }
}

impl Backend for MacBackend {
    fn cursor_pos(&self) -> Option<Point> {
        let ev = CGEvent::new(source().ok()?).ok()?;
        let p = ev.location();
        Some(Point::new(p.x, p.y))
    }

    fn move_to(&self, p: Point, dragging: Option<Button>) -> Result<(), String> {
        let (btn, etype) = match dragging {
            Some(b) => {
                let (cb, _, _, drag) = cg_button(b);
                (cb, drag)
            }
            None => (CGMouseButton::Left, CGEventType::MouseMoved),
        };
        let ev = CGEvent::new_mouse_event(source()?, etype, CGPoint::new(p.x, p.y), btn)
            .map_err(|_| "CGEventCreateMouseEvent failed".to_string())?;
        post(ev);
        Ok(())
    }

    fn button(&self, b: Button, down: bool, at: Point, click_state: u32) -> Result<(), String> {
        let (cb, d, u, _) = cg_button(b);
        let ev = CGEvent::new_mouse_event(source()?, if down { d } else { u }, CGPoint::new(at.x, at.y), cb)
            .map_err(|_| "CGEventCreateMouseEvent failed".to_string())?;
        ev.set_integer_value_field(EventField::MOUSE_EVENT_CLICK_STATE, click_state.max(1) as i64);
        post(ev);
        Ok(())
    }

    fn wheel(&self, dx: i32, dy: i32, _at: Point) -> Result<(), String> {
        // 120 units (one notch) ≈ 30 px; positive wheel1 scrolls up, so negate (positive dy = down).
        let ev = CGEvent::new_scroll_event(source()?, ScrollEventUnit::PIXEL, 2, -dy / 4, -dx / 4, 0)
            .map_err(|_| "CGEventCreateScrollWheelEvent failed".to_string())?;
        post(ev);
        Ok(())
    }

    fn resolve_key(&self, name: &str) -> Option<u16> {
        mac_keycode(name)
    }

    fn mod_code(&self, m: Mod) -> u16 {
        mac_mod_keycode(m)
    }

    fn key(&self, code: u16, down: bool, held: &[Mod]) -> Result<(), String> {
        let ev = CGEvent::new_keyboard_event(source()?, code, down).map_err(|_| "CGEventCreateKeyboardEvent failed".to_string())?;
        ev.set_flags(flags_of(held));
        post(ev);
        Ok(())
    }

    fn type_char(&self, ch: char) -> Result<(), String> {
        let mut buf = [0u16; 2];
        let units = ch.encode_utf16(&mut buf);
        for down in [true, false] {
            let ev = CGEvent::new_keyboard_event(source()?, 0, down).map_err(|_| "CGEventCreateKeyboardEvent failed".to_string())?;
            ev.set_string_from_utf16_unchecked(units);
            ev.set_flags(CGEventFlags::empty());
            post(ev);
        }
        Ok(())
    }

    fn paste(&self, text: &str, private: bool) -> Result<Value, String> {
        use arboard::SetExtApple;
        if text.is_empty() {
            return Err("empty text".into());
        }
        let mut cb = arboard::Clipboard::new().map_err(|e| e.to_string())?;
        let old = cb.get_text().ok();
        let set = cb.set();
        let set = if private { set.exclude_from_history() } else { set };
        set.text(text.to_string()).map_err(|e| e.to_string())?;
        self.key(mac_mod_keycode(Mod::Meta), true, &[Mod::Meta])?;
        let r = self.key(9, true, &[Mod::Meta]).and_then(|_| self.key(9, false, &[Mod::Meta]));
        let _ = self.key(mac_mod_keycode(Mod::Meta), false, &[]);
        std::thread::sleep(Duration::from_millis(450));
        let mut restored = false;
        if let Some(old) = old {
            let set = cb.set();
            let set = if private { set.exclude_from_history() } else { set };
            restored = set.text(old).is_ok();
        }
        r?;
        Ok(json!({"ok": true, "restored": restored, "private": private}))
    }

    fn is_mac(&self) -> bool {
        true
    }
}
