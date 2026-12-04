//! Screen capture (xcap, Apache-2.0), baselines and the post-action ROI diff.
//! FinOps cap (CLAUDE.md §5): images leave Motor at most 1024 px on the long side.

pub mod diff;

use crate::proto::{Rect, RpcError, RpcResult, WindowRef};
use base64::Engine;
use image::RgbaImage;
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::sync::Mutex;
use std::time::{Duration, Instant};

pub const MAX_SIDE: u32 = 1024;
pub const BASELINE_CAP: usize = 16;
/// Default changed-pixel ratio above which an ROI counts as changed.
pub const DEFAULT_MIN_RATIO: f64 = 0.005;

/// A captured image and the screen rectangle it shows (physical px on Windows, points on macOS).
pub struct Shot {
    pub img: RgbaImage,
    pub rect: Rect,
}

#[cfg(any(windows, target_os = "macos"))]
mod imp {
    use super::*;
    use xcap::Monitor;

    fn monitor_rect(m: &Monitor) -> Option<Rect> {
        Some(Rect::new(m.x().ok()? as f64, m.y().ok()? as f64, m.width().ok()? as f64, m.height().ok()? as f64))
    }

    fn primary() -> RpcResult<Monitor> {
        let all = Monitor::all().map_err(|e| RpcError::permission("screen_recording", format!("screen capture: {e}")))?;
        let i = all.iter().position(|m| m.is_primary().unwrap_or(false)).unwrap_or(0);
        all.into_iter().nth(i).ok_or_else(|| RpcError::internal("no monitor"))
    }

    pub fn capture_primary() -> RpcResult<Shot> {
        let m = primary()?;
        let rect = monitor_rect(&m).ok_or_else(|| RpcError::internal("monitor geometry unavailable"))?;
        let img = m.capture_image().map_err(|e| RpcError::permission("screen_recording", format!("screen capture: {e}")))?;
        Ok(Shot { img, rect })
    }

    /// Capture a screen rectangle (clipped to the monitor containing its centre).
    pub fn capture_rect(r: &Rect) -> RpcResult<Shot> {
        let c = r.center();
        let m = Monitor::from_point(c.x.round() as i32, c.y.round() as i32)
            .or_else(|_| primary())
            .map_err(|e| RpcError::invalid_params(format!("no monitor at the ROI: {e}")))?;
        let mr = monitor_rect(&m).ok_or_else(|| RpcError::internal("monitor geometry unavailable"))?;
        let clip = mr.intersection(r).ok_or_else(|| RpcError::invalid_params("ROI is off-screen"))?;
        let (x, y) = ((clip.x - mr.x).floor().max(0.0) as u32, (clip.y - mr.y).floor().max(0.0) as u32);
        let (mw, mh) = (mr.w as u32, mr.h as u32);
        let (x, y) = (x.min(mw.saturating_sub(1)), y.min(mh.saturating_sub(1)));
        let w = (clip.w.round() as u32).min(mw - x).max(1);
        let h = (clip.h.round() as u32).min(mh - y).max(1);
        let img = m
            .capture_region(x, y, w, h)
            .map_err(|e| RpcError::permission("screen_recording", format!("screen capture: {e}")))?;
        Ok(Shot { img, rect: Rect::new(mr.x + x as f64, mr.y + y as f64, w as f64, h as f64) })
    }
}

#[cfg(not(any(windows, target_os = "macos")))]
mod imp {
    use super::*;
    pub fn capture_primary() -> RpcResult<Shot> {
        Err(RpcError::unsupported("screen capture"))
    }
    pub fn capture_rect(_: &Rect) -> RpcResult<Shot> {
        Err(RpcError::unsupported("screen capture"))
    }
}

pub use imp::{capture_primary, capture_rect};

/// Capture by ROI, window or (neither) the primary monitor. Full resolution.
pub fn capture(roi: Option<Rect>, window: Option<&WindowRef>) -> RpcResult<Shot> {
    if let Some(r) = roi {
        return capture_rect(&r);
    }
    if let Some(w) = window {
        let info = crate::winfo::info(w).ok_or_else(|| RpcError::not_found("no such window"))?;
        return capture_rect(&info.rect);
    }
    capture_primary()
}

pub fn png_b64(img: &RgbaImage) -> RpcResult<String> {
    let mut buf = std::io::Cursor::new(Vec::new());
    img.write_to(&mut buf, image::ImageFormat::Png).map_err(|e| RpcError::internal(format!("png encode: {e}")))?;
    Ok(base64::engine::general_purpose::STANDARD.encode(buf.into_inner()))
}

struct Baseline {
    id: String,
    shot: Shot,
}

/// Baselines for roi_diff, newest last, at most BASELINE_CAP (oldest evicted).
#[derive(Default)]
pub struct Baselines {
    items: Mutex<VecDeque<Baseline>>,
    seq: Mutex<u64>,
}

impl Baselines {
    pub fn put(&self, shot: Shot) -> String {
        let id = {
            let mut s = self.seq.lock().unwrap_or_else(|e| e.into_inner());
            *s += 1;
            format!("b{}", *s)
        };
        let mut q = self.items.lock().unwrap_or_else(|e| e.into_inner());
        q.push_back(Baseline { id: id.clone(), shot });
        while q.len() > BASELINE_CAP {
            q.pop_front();
        }
        id
    }

    /// The part of a baseline covering `roi`.
    pub fn crop(&self, id: &str, roi: &Rect) -> RpcResult<RgbaImage> {
        let q = self.items.lock().unwrap_or_else(|e| e.into_inner());
        let b = q
            .iter()
            .find(|b| b.id == id)
            .ok_or_else(|| RpcError::invalid_params(format!("unknown baseline_id {id:?} (only the last {BASELINE_CAP} are kept)")))?;
        diff::crop_to(&b.shot.img, &b.shot.rect, roi).ok_or_else(|| RpcError::invalid_params("roi lies outside the baseline"))
    }

    pub fn len(&self) -> usize {
        self.items.lock().unwrap_or_else(|e| e.into_inner()).len()
    }

    pub fn is_empty(&self) -> bool {
        self.len() == 0
    }
}

/// screen.capture: PNG (base64) scaled to ≤ max_side, optionally kept as a baseline.
pub fn capture_json(baselines: &Baselines, roi: Option<Rect>, window: Option<&WindowRef>, max_side: Option<u32>, baseline: bool) -> RpcResult<Value> {
    let max_side = max_side.unwrap_or(MAX_SIDE).clamp(64, MAX_SIDE);
    let shot = capture(roi, window)?;
    let small = diff::downscale(&shot.img, max_side);
    let scale = if shot.rect.w > 0.0 { small.width() as f64 / shot.rect.w } else { 1.0 };
    let mut out = json!({
        "png_b64": png_b64(&small)?,
        "width": small.width(),
        "height": small.height(),
        "rect": shot.rect,
        "scale": scale,
    });
    if baseline {
        // Baselines keep the capped image too (memory: 16 × ≤1024²×4 bytes).
        let id = baselines.put(Shot { img: small, rect: shot.rect });
        out["baseline_id"] = json!(id);
    }
    Ok(out)
}

/// screen.roi_diff: wait, recapture the ROI, compare with the baseline crop.
pub fn roi_diff(baselines: &Baselines, roi: Rect, baseline_id: &str, after_ms: Option<u64>, min_ratio: Option<f64>) -> RpcResult<Value> {
    let before = baselines.crop(baseline_id, &roi)?;
    std::thread::sleep(Duration::from_millis(after_ms.unwrap_or(250).clamp(150, 400)));
    let now = capture_rect(&roi)?;
    let now = diff::downscale(&now.img, MAX_SIDE);
    let now = image::imageops::resize(&now, before.width(), before.height(), image::imageops::FilterType::Triangle);
    let ratio = diff::changed_ratio(&before, &now, diff::CHANNEL_THRESHOLD);
    let phash_dist = diff::hamming(diff::dhash(&before), diff::dhash(&now));
    let min = min_ratio.unwrap_or(DEFAULT_MIN_RATIO).clamp(0.0, 1.0);
    Ok(json!({"changed": ratio >= min && ratio > 0.0, "ratio": ratio, "phash_dist": phash_dist}))
}

/// screen.settle: small frames of the foreground window until two consecutive dHashes match, or timeout
/// (at least two frames are compared).
pub fn settle(timeout_ms: Option<u64>) -> RpcResult<Value> {
    let timeout = Duration::from_millis(timeout_ms.unwrap_or(1000).clamp(50, 10_000));
    let start = Instant::now();
    let mut last: Option<u64> = None;
    let mut frames = 0;
    // the foreground window is what changes after an action, and is cheaper to grab than the whole monitor
    let region = crate::winfo::foreground().map(|w| w.rect).filter(|r| r.w >= 8.0 && r.h >= 8.0);
    loop {
        let s = match region {
            Some(r) => capture_rect(&r).or_else(|_| capture_primary())?,
            None => capture_primary()?,
        };
        let h = diff::dhash(&diff::downscale(&s.img, 256));
        frames += 1;
        if last == Some(h) {
            return Ok(json!({"settled": true, "elapsed_ms": start.elapsed().as_millis() as u64, "frames": frames}));
        }
        last = Some(h);
        if start.elapsed() >= timeout && frames >= 2 {
            return Ok(json!({"settled": false, "elapsed_ms": start.elapsed().as_millis() as u64, "frames": frames}));
        }
        std::thread::sleep(Duration::from_millis(60));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgba;

    #[test]
    fn baseline_lru_cap() {
        let b = Baselines::default();
        let mut first = String::new();
        for i in 0..20 {
            let id = b.put(Shot { img: RgbaImage::from_pixel(10, 10, Rgba([i, 0, 0, 255])), rect: Rect::new(0.0, 0.0, 10.0, 10.0) });
            if i == 0 {
                first = id;
            }
        }
        assert_eq!(b.len(), BASELINE_CAP);
        assert!(b.crop(&first, &Rect::new(0.0, 0.0, 5.0, 5.0)).is_err());
        assert!(b.crop("b20", &Rect::new(0.0, 0.0, 5.0, 5.0)).is_ok());
        assert!(b.crop("b20", &Rect::new(50.0, 50.0, 5.0, 5.0)).is_err());
    }

    #[test]
    fn png_roundtrip() {
        let img = RgbaImage::from_pixel(3, 2, Rgba([1, 2, 3, 255]));
        let s = png_b64(&img).unwrap();
        let bytes = base64::engine::general_purpose::STANDARD.decode(s).unwrap();
        let back = image::load_from_memory(&bytes).unwrap().to_rgba8();
        assert_eq!(back, img);
    }
}
