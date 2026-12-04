//! CGEventTap hooks (port of `plat/mac.py` MacBlocker). Session-level tap on its own run-loop thread; listen-only
//! unless the handler may need to swallow events (focus lock, Esc). Our events carry MEROPE_SIGNATURE in
//! kCGEventSourceUserData. Needs Accessibility (active tap) or Input Monitoring (listen-only).
//!
//! Not compiled on the Windows dev box: written against core-graphics 0.25 / core-foundation 0.10.

use crate::input::{InputEvent, InputKind, Verdict};
use crate::proto::Button;
use core_foundation::base::TCFType;
use core_foundation::runloop::{kCFRunLoopCommonModes, kCFRunLoopDefaultMode, CFRunLoop, CFRunLoopRunInMode};
use core_graphics::event::{
    CGEvent, CGEventTap, CGEventTapLocation, CGEventTapOptions, CGEventTapPlacement, CGEventTapProxy, CGEventType,
    CallbackResult, EventField,
};
use std::ffi::c_void;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{mpsc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

const ESC_KEYCODE: u32 = 53;

#[link(name = "CoreGraphics", kind = "framework")]
extern "C" {
    fn CGEventTapEnable(tap: *mut c_void, enable: bool);
}

struct Running {
    swallow: bool,
    join: JoinHandle<()>,
}

static RUNNING: Mutex<Option<Running>> = Mutex::new(None);
static STOP: AtomicBool = AtomicBool::new(false);
static TAP_PORT: AtomicUsize = AtomicUsize::new(0);

fn interest() -> Vec<CGEventType> {
    vec![
        CGEventType::KeyDown,
        CGEventType::KeyUp,
        CGEventType::FlagsChanged,
        CGEventType::LeftMouseDown,
        CGEventType::LeftMouseUp,
        CGEventType::RightMouseDown,
        CGEventType::RightMouseUp,
        CGEventType::OtherMouseDown,
        CGEventType::OtherMouseUp,
        CGEventType::MouseMoved,
        CGEventType::LeftMouseDragged,
        CGEventType::RightMouseDragged,
        CGEventType::OtherMouseDragged,
        CGEventType::ScrollWheel,
    ]
}

/// CGEventFlags bit of a modifier keycode (to tell press from release in FlagsChanged).
fn modifier_flag(keycode: u32) -> u64 {
    match keycode {
        54 | 55 => 1 << 20, // command
        56 | 60 => 1 << 17, // shift
        58 | 61 => 1 << 19, // option
        59 | 62 => 1 << 18, // control
        57 => 1 << 16,      // caps lock
        63 => 1 << 23,      // fn
        _ => 0,
    }
}

fn convert(etype: CGEventType, ev: &CGEvent) -> Option<InputEvent> {
    let loc = ev.location();
    let key = |down: bool| {
        let code = ev.get_integer_value_field(EventField::KEYBOARD_EVENT_KEYCODE) as u32;
        let is_escape = code == ESC_KEYCODE;
        if down {
            InputKind::KeyDown { code, is_escape, unicode: None }
        } else {
            InputKind::KeyUp { code, is_escape, unicode: None }
        }
    };
    let kind = match etype {
        CGEventType::MouseMoved
        | CGEventType::LeftMouseDragged
        | CGEventType::RightMouseDragged
        | CGEventType::OtherMouseDragged => InputKind::MouseMove,
        CGEventType::LeftMouseDown => InputKind::MouseDown(Button::Left),
        CGEventType::LeftMouseUp => InputKind::MouseUp(Button::Left),
        CGEventType::RightMouseDown => InputKind::MouseDown(Button::Right),
        CGEventType::RightMouseUp => InputKind::MouseUp(Button::Right),
        CGEventType::OtherMouseDown => InputKind::MouseDown(Button::Middle),
        CGEventType::OtherMouseUp => InputKind::MouseUp(Button::Middle),
        CGEventType::ScrollWheel => {
            let a1 = ev.get_integer_value_field(EventField::SCROLL_WHEEL_EVENT_DELTA_AXIS_1) as i32;
            let a2 = ev.get_integer_value_field(EventField::SCROLL_WHEEL_EVENT_DELTA_AXIS_2) as i32;
            InputKind::Wheel { dx: -a2 * 120, dy: -a1 * 120 }
        }
        CGEventType::KeyDown => key(true),
        CGEventType::KeyUp => key(false),
        CGEventType::FlagsChanged => {
            let code = ev.get_integer_value_field(EventField::KEYBOARD_EVENT_KEYCODE) as u32;
            let down = ev.get_flags().bits() & modifier_flag(code) != 0;
            key(down)
        }
        _ => return None,
    };
    let extra = ev.get_integer_value_field(EventField::EVENT_SOURCE_USER_DATA) as u64;
    // 1 = kCGEventSourceStateHIDSystemState: hardware. Anything else was posted by software.
    let injected = ev.get_integer_value_field(EventField::EVENT_SOURCE_STATE_ID) != 1;
    Some(InputEvent::new(kind, loc.x, loc.y, extra, injected))
}

fn callback(_proxy: CGEventTapProxy, etype: CGEventType, ev: &CGEvent) -> CallbackResult {
    match etype {
        CGEventType::TapDisabledByTimeout | CGEventType::TapDisabledByUserInput => {
            let port = TAP_PORT.load(Ordering::SeqCst);
            if port != 0 {
                unsafe { CGEventTapEnable(port as *mut c_void, true) };
            }
            return CallbackResult::Keep;
        }
        _ => {}
    }
    match convert(etype, ev) {
        Some(e) if super::dispatch(&e) == Verdict::Swallow => CallbackResult::Drop,
        _ => CallbackResult::Keep,
    }
}

fn options(swallow: bool) -> CGEventTapOptions {
    if swallow {
        CGEventTapOptions::Default
    } else {
        CGEventTapOptions::ListenOnly
    }
}

pub fn start(swallow: bool) -> Result<(), String> {
    let mut g = RUNNING.lock().unwrap_or_else(|e| e.into_inner());
    if let Some(r) = g.as_ref() {
        if !r.join.is_finished() && (r.swallow || !swallow) {
            return Ok(());
        }
    }
    // restart (listen-only → active, or a dead thread)
    if let Some(r) = g.take() {
        STOP.store(true, Ordering::SeqCst);
        let _ = r.join.join();
    }
    STOP.store(false, Ordering::SeqCst);
    let (tx, rx) = mpsc::channel::<Result<(), String>>();
    let join = std::thread::Builder::new()
        .name("merope-event-tap".into())
        .spawn(move || {
            let tap = match CGEventTap::new(
                CGEventTapLocation::Session,
                CGEventTapPlacement::HeadInsertEventTap,
                options(swallow),
                interest(),
                callback,
            ) {
                Ok(t) => t,
                Err(()) => {
                    let _ = tx.send(Err(
                        "CGEventTapCreate failed (Accessibility / Input Monitoring not granted?)".into(),
                    ));
                    return;
                }
            };
            let src = match tap.mach_port().create_runloop_source(0) {
                Ok(s) => s,
                Err(()) => {
                    let _ = tx.send(Err("run loop source creation failed".into()));
                    return;
                }
            };
            let rl = CFRunLoop::get_current();
            unsafe { rl.add_source(&src, kCFRunLoopCommonModes) };
            tap.enable();
            TAP_PORT.store(tap.mach_port().as_concrete_TypeRef() as usize, Ordering::SeqCst);
            let _ = tx.send(Ok(()));
            while !STOP.load(Ordering::SeqCst) {
                unsafe {
                    CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.2, 0);
                }
            }
            TAP_PORT.store(0, Ordering::SeqCst);
            drop(tap);
        })
        .map_err(|e| e.to_string())?;
    rx.recv_timeout(Duration::from_secs(2)).map_err(|_| "event tap thread did not start".to_string())??;
    *g = Some(Running { swallow, join });
    Ok(())
}

pub fn stop() {
    let r = RUNNING.lock().unwrap_or_else(|e| e.into_inner()).take();
    if let Some(r) = r {
        STOP.store(true, Ordering::SeqCst);
        let _ = r.join.join();
    }
}

pub fn running() -> bool {
    RUNNING.lock().unwrap_or_else(|e| e.into_inner()).as_ref().is_some_and(|r| !r.join.is_finished())
}

pub fn probe() -> Result<(), String> {
    let tap = CGEventTap::new(
        CGEventTapLocation::Session,
        CGEventTapPlacement::HeadInsertEventTap,
        CGEventTapOptions::ListenOnly,
        vec![CGEventType::KeyDown],
        |_p: CGEventTapProxy, _t: CGEventType, _e: &CGEvent| CallbackResult::Keep,
    )
    .map_err(|_| "CGEventTapCreate failed (Input Monitoring not granted?)".to_string())?;
    drop(tap);
    Ok(())
}
