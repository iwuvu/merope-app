//! Pure image comparison for the post-action ROI check (CLAUDE.md §2): changed-pixel ratio with a per-channel
//! threshold, and a 64-bit difference hash (dHash) compared by Hamming distance.

use crate::proto::Rect;
use image::imageops::{self, FilterType};
use image::{GrayImage, RgbaImage};

/// Per-channel difference above which a pixel counts as changed (absorbs JPEG-ish noise, cursor blink AA).
pub const CHANNEL_THRESHOLD: u8 = 24;

/// Shrink so the longer side is at most `max_side` (never enlarges).
pub fn downscale(img: &RgbaImage, max_side: u32) -> RgbaImage {
    let (w, h) = img.dimensions();
    let m = w.max(h);
    if m <= max_side || m == 0 {
        return img.clone();
    }
    let s = max_side as f64 / m as f64;
    let nw = ((w as f64 * s).round() as u32).max(1);
    let nh = ((h as f64 * s).round() as u32).max(1);
    imageops::resize(img, nw, nh, FilterType::Triangle)
}

/// dHash: grayscale, 9×8, one bit per horizontally adjacent pair (left brighter than right).
pub fn dhash(img: &RgbaImage) -> u64 {
    let gray: GrayImage = imageops::grayscale(img);
    let small = imageops::resize(&gray, 9, 8, FilterType::Triangle);
    let mut h = 0u64;
    for y in 0..8 {
        for x in 0..8 {
            let l = small.get_pixel(x, y)[0];
            let r = small.get_pixel(x + 1, y)[0];
            h = (h << 1) | u64::from(l > r);
        }
    }
    h
}

pub fn hamming(a: u64, b: u64) -> u32 {
    (a ^ b).count_ones()
}

/// Fraction of pixels where any RGB channel differs by more than `threshold`. `b` is resized to `a` first when
/// the sizes differ.
pub fn changed_ratio(a: &RgbaImage, b: &RgbaImage, threshold: u8) -> f64 {
    let (w, h) = a.dimensions();
    if w == 0 || h == 0 {
        return 0.0;
    }
    let resized;
    let b = if b.dimensions() != (w, h) {
        resized = imageops::resize(b, w, h, FilterType::Triangle);
        &resized
    } else {
        b
    };
    let mut changed = 0u64;
    for (pa, pb) in a.pixels().zip(b.pixels()) {
        if (0..3).any(|c| pa[c].abs_diff(pb[c]) > threshold) {
            changed += 1;
        }
    }
    changed as f64 / (w as u64 * h as u64) as f64
}

/// Crop `roi` (screen coordinates) out of an image that shows `img_rect` (screen coordinates, any scale).
pub fn crop_to(img: &RgbaImage, img_rect: &Rect, roi: &Rect) -> Option<RgbaImage> {
    let inter = img_rect.intersection(roi)?;
    if img_rect.w <= 0.0 || img_rect.h <= 0.0 {
        return None;
    }
    let sx = img.width() as f64 / img_rect.w;
    let sy = img.height() as f64 / img_rect.h;
    let x = ((inter.x - img_rect.x) * sx).floor().max(0.0) as u32;
    let y = ((inter.y - img_rect.y) * sy).floor().max(0.0) as u32;
    let w = ((inter.w * sx).round() as u32).clamp(1, img.width().saturating_sub(x).max(1));
    let h = ((inter.h * sy).round() as u32).clamp(1, img.height().saturating_sub(y).max(1));
    Some(imageops::crop_imm(img, x, y, w, h).to_image())
}

#[cfg(test)]
mod tests {
    use super::*;
    use image::Rgba;

    fn solid(w: u32, h: u32, c: [u8; 4]) -> RgbaImage {
        RgbaImage::from_pixel(w, h, Rgba(c))
    }

    fn gradient(w: u32, h: u32) -> RgbaImage {
        RgbaImage::from_fn(w, h, |x, y| Rgba([(x * 255 / w) as u8, (y * 255 / h) as u8, 128, 255]))
    }

    #[test]
    fn identical_images_do_not_differ() {
        let a = gradient(64, 48);
        assert_eq!(changed_ratio(&a, &a, CHANNEL_THRESHOLD), 0.0);
        assert_eq!(hamming(dhash(&a), dhash(&a)), 0);
    }

    #[test]
    fn ratio_counts_changed_block() {
        let a = solid(100, 100, [10, 10, 10, 255]);
        let mut b = a.clone();
        for y in 0..20 {
            for x in 0..50 {
                b.put_pixel(x, y, Rgba([200, 10, 10, 255]));
            }
        }
        let r = changed_ratio(&a, &b, CHANNEL_THRESHOLD);
        assert!((r - 0.10).abs() < 1e-9, "{r}");
        // differences under the threshold are noise
        let c = solid(100, 100, [20, 25, 15, 255]);
        assert_eq!(changed_ratio(&a, &c, CHANNEL_THRESHOLD), 0.0);
        // different sizes are compared after resizing
        let big = solid(200, 200, [10, 10, 10, 255]);
        assert_eq!(changed_ratio(&a, &big, CHANNEL_THRESHOLD), 0.0);
    }

    #[test]
    fn dhash_detects_structure_change() {
        let a = gradient(90, 80);
        let b = RgbaImage::from_fn(90, 80, |x, y| Rgba([255 - (x * 255 / 90) as u8, (y * 255 / 80) as u8, 128, 255]));
        assert!(hamming(dhash(&a), dhash(&b)) > 32);
        // brightness shift keeps the structure: small distance
        let brighter = RgbaImage::from_fn(90, 80, |x, y| {
            let p = a.get_pixel(x, y);
            Rgba([p[0].saturating_add(10), p[1].saturating_add(10), p[2], 255])
        });
        assert!(hamming(dhash(&a), dhash(&brighter)) <= 4);
        // scale invariant
        assert!(hamming(dhash(&a), dhash(&downscale(&a, 30))) <= 4);
        assert_eq!(hamming(0, u64::MAX), 64);
    }

    #[test]
    fn downscale_caps_long_side() {
        let a = gradient(4000, 1000);
        let d = downscale(&a, 1024);
        assert_eq!(d.dimensions(), (1024, 256));
        assert_eq!(downscale(&d, 2048).dimensions(), (1024, 256));
    }

    #[test]
    fn crop_maps_screen_to_image_coords() {
        // image of a 2000x1000 screen area at half scale
        let img = RgbaImage::from_fn(1000, 500, |x, _| Rgba([if x >= 500 { 255 } else { 0 }, 0, 0, 255]));
        let rect = Rect::new(100.0, 100.0, 2000.0, 1000.0);
        let right = crop_to(&img, &rect, &Rect::new(1200.0, 200.0, 400.0, 200.0)).unwrap();
        assert_eq!(right.dimensions(), (200, 100));
        assert!(right.pixels().all(|p| p[0] == 255));
        assert!(crop_to(&img, &rect, &Rect::new(0.0, 0.0, 50.0, 50.0)).is_none());
    }
}
