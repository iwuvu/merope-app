//! The pill window is transparent and larger than the pill (room for step cards). Tauri can't make only
//! part of a window click-through and has no forward-mouse, so every ~100 ms we compare the cursor with
//! the pill's hit rect and toggle ignore-cursor-events: interactive over the pill, click-through elsewhere.

use std::time::Duration;

use tauri::{AppHandle, Manager};

use crate::{CssRect, ShellState, PILL};

/// Is the physical cursor inside the CSS-px hit rect of a window at `origin` (physical) with `scale`?
pub fn cursor_inside(cursor: (f64, f64), origin: (f64, f64), scale: f64, hit: CssRect) -> bool {
    if hit.w <= 0.0 || hit.h <= 0.0 {
        return false;
    }
    let (cx, cy) = ((cursor.0 - origin.0) / scale, (cursor.1 - origin.1) / scale);
    cx >= hit.x && cx <= hit.x + hit.w && cy >= hit.y && cy <= hit.y + hit.h
}

pub fn start_cursor_poll(app: AppHandle) {
    std::thread::Builder::new()
        .name("pill-cursor-poll".into())
        .spawn(move || {
            let mut ignoring: Option<bool> = None;
            loop {
                std::thread::sleep(Duration::from_millis(100));
                let Some(w) = app.get_webview_window(PILL) else { continue };
                if !w.is_visible().unwrap_or(false) {
                    ignoring = None;
                    continue;
                }
                let hit = *app.state::<ShellState>().pill_hit.lock().unwrap();
                let (Ok(cursor), Ok(pos), Ok(scale)) = (app.cursor_position(), w.inner_position(), w.scale_factor()) else {
                    continue;
                };
                let inside = cursor_inside((cursor.x, cursor.y), (pos.x as f64, pos.y as f64), scale, hit);
                let want_ignore = !inside;
                if ignoring != Some(want_ignore) {
                    let _ = w.set_ignore_cursor_events(want_ignore);
                    ignoring = Some(want_ignore);
                }
            }
        })
        .expect("spawn pill cursor poll");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hit_test_scales_physical_to_css() {
        let hit = CssRect { x: 10.0, y: 8.0, w: 440.0, h: 40.0 };
        // window at (1000, 200), 150 % scale: CSS (20, 20) = physical (1030, 230)
        assert!(cursor_inside((1030.0, 230.0), (1000.0, 200.0), 1.5, hit));
        assert!(!cursor_inside((1030.0, 300.0), (1000.0, 200.0), 1.5, hit));
        assert!(!cursor_inside((1000.0, 200.0), (1000.0, 200.0), 1.0, CssRect::default()));
    }
}
