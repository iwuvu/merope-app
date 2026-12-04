//! Biomimetic motor kinematics (pure, platform-independent, deterministic with a seed).
//!
//! Cursor path: a port of the ghost-cursor `path()` idea (MIT, github.com/Xetera/ghost-cursor): a cubic Bézier
//! whose two control points sit at random spots off the straight line, sampled with a step count from Fitts's law
//! (MT = a + b·log2(D/W + 1)). On top of that: a minimum-jerk velocity profile (slow start, fast middle, slow
//! landing), a 1-D value-noise micro-tremor scaled by speed (0.3–1.2 px, zero at both ends so the endpoints are
//! exact), an overshoot past the target with a short correction sub-path for long moves (> 300 px), and a hover
//! dwell before the click.
//!
//! Also: inertial scroll (exponentially decaying wheel deltas that sum exactly to the request) and human typing
//! cadence (per-character delays with bigram bursts, pauses after spaces/punctuation and rare thinking pauses).

use crate::proto::{Point, Profile};
use rand::{RngExt, SeedableRng};
use rand_chacha::ChaCha8Rng;

/// Moves longer than this overshoot the target and come back.
pub const OVERSHOOT_MIN_DIST: f64 = 300.0;
pub const TREMOR_MIN_PX: f64 = 0.3;
pub const TREMOR_MAX_PX: f64 = 1.2;
/// Sample period of the generated path (ms), about 125 Hz.
pub const SAMPLE_MS: f64 = 8.0;

#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize)]
pub struct TimedPoint {
    pub x: f64,
    pub y: f64,
    /// Milliseconds from the start of the motion.
    pub t_ms: f64,
}

impl TimedPoint {
    pub fn point(&self) -> Point {
        Point::new(self.x, self.y)
    }
}

#[derive(Debug, Clone)]
pub struct MotionOptions {
    pub profile: Profile,
    /// Target width for Fitts's law (px). Smaller targets take longer.
    pub target_width: f64,
    pub seed: u64,
    /// Overshoot long moves (human profile only).
    pub overshoot: bool,
}

impl Default for MotionOptions {
    fn default() -> Self {
        MotionOptions { profile: Profile::Human, target_width: 24.0, seed: 0, overshoot: true }
    }
}

#[derive(Debug, Clone)]
pub struct MotionPlan {
    pub points: Vec<TimedPoint>,
    /// The overshoot point, when the move went past the target first.
    pub overshoot: Option<Point>,
    pub duration_ms: f64,
}

impl MotionPlan {
    pub fn path(&self) -> Vec<Point> {
        self.points.iter().map(|p| p.point()).collect()
    }
}

pub fn rng(seed: u64) -> ChaCha8Rng {
    ChaCha8Rng::seed_from_u64(seed)
}

/// Fitts's law movement time in ms: MT = a + b·log2(D/W + 1).
pub fn fitts_ms(distance: f64, width: f64, profile: Profile) -> f64 {
    let (a, b) = match profile {
        Profile::Human => (90.0, 115.0),
        Profile::Fast => (25.0, 35.0),
    };
    let w = width.max(1.0);
    a + b * (distance.max(0.0) / w + 1.0).log2()
}

/// Number of path samples for a move (from the Fitts time, at least 2 so endpoints exist).
pub fn step_count(distance: f64, width: f64, profile: Profile) -> usize {
    if distance < 0.5 {
        return 2;
    }
    let min = match profile {
        Profile::Human => 12,
        Profile::Fast => 4,
    };
    ((fitts_ms(distance, width, profile) / SAMPLE_MS).ceil() as usize).max(min)
}

/// Minimum-jerk position profile s(τ) = 10τ³ − 15τ⁴ + 6τ⁵ (0→0, 1→1, zero velocity and acceleration at both ends).
pub fn min_jerk(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    t * t * t * (10.0 - 15.0 * t + 6.0 * t * t)
}

/// Its derivative, normalised so the peak (τ = 0.5) is 1.
fn min_jerk_speed(t: f64) -> f64 {
    let t = t.clamp(0.0, 1.0);
    (30.0 * t * t * (1.0 - t) * (1.0 - t)) / 1.875
}

fn bezier(p0: Point, p1: Point, p2: Point, p3: Point, s: f64) -> Point {
    let u = 1.0 - s;
    let (a, b, c, d) = (u * u * u, 3.0 * u * u * s, 3.0 * u * s * s, s * s * s);
    Point::new(a * p0.x + b * p1.x + c * p2.x + d * p3.x, a * p0.y + b * p1.y + c * p2.y + d * p3.y)
}

/// Small 1-D value noise (smoothstep-interpolated random lattice), output in [-1, 1].
#[derive(Debug, Clone)]
pub struct ValueNoise {
    lattice: Vec<f64>,
}

impl ValueNoise {
    pub fn new(rng: &mut ChaCha8Rng, size: usize) -> Self {
        let size = size.max(4);
        ValueNoise { lattice: (0..size).map(|_| rng.random_range(-1.0..=1.0)).collect() }
    }

    pub fn sample(&self, x: f64) -> f64 {
        let n = self.lattice.len();
        let xf = x.rem_euclid(n as f64);
        let i = xf.floor() as usize % n;
        let j = (i + 1) % n;
        let f = xf - xf.floor();
        let s = f * f * (3.0 - 2.0 * f);
        self.lattice[i] * (1.0 - s) + self.lattice[j] * s
    }
}

/// One Bézier sub-path from `a` to `b` starting at time `t0`. `spread` caps how far the control points leave the
/// straight line. Endpoints are exact.
#[allow(clippy::too_many_arguments)]
fn sub_path(
    rng: &mut ChaCha8Rng,
    a: Point,
    b: Point,
    t0: f64,
    width: f64,
    profile: Profile,
    spread: f64,
    tremor: bool,
) -> Vec<TimedPoint> {
    let d = a.dist(&b);
    let steps = step_count(d, width, profile);
    let duration = if d < 0.5 { SAMPLE_MS } else { fitts_ms(d, width, profile) };
    let (dx, dy) = (b.x - a.x, b.y - a.y);
    let len = d.max(1e-9);
    let (nx, ny) = (-dy / len, dx / len); // unit normal
    // Control points biased to one side of the line (an arc), as a hand sweeps from the wrist.
    let side = if rng.random_bool(0.5) { 1.0 } else { -1.0 };
    let off1 = side * rng.random_range(0.15..=1.0) * spread;
    let off2 = side * rng.random_range(-0.25..=1.0) * spread;
    let t1 = rng.random_range(0.2..=0.45);
    let t2 = rng.random_range(0.55..=0.8);
    let c1 = Point::new(a.x + dx * t1 + nx * off1, a.y + dy * t1 + ny * off1);
    let c2 = Point::new(a.x + dx * t2 + nx * off2, a.y + dy * t2 + ny * off2);
    let noise_x = ValueNoise::new(rng, 32);
    let noise_y = ValueNoise::new(rng, 32);
    let freq = rng.random_range(0.12..=0.22); // lattice cells per sample (~8–12 Hz physiological tremor)
    let mut out = Vec::with_capacity(steps);
    for k in 0..steps {
        let tau = k as f64 / (steps - 1) as f64;
        let mut p = bezier(a, c1, c2, b, min_jerk(tau));
        if tremor && k > 0 && k < steps - 1 {
            let speed = min_jerk_speed(tau);
            let amp = TREMOR_MIN_PX + (TREMOR_MAX_PX - TREMOR_MIN_PX) * speed;
            // zero at both ends, so the endpoints stay exact
            let env = (std::f64::consts::PI * tau).sin();
            p.x += amp * env * noise_x.sample(k as f64 * freq);
            p.y += amp * env * noise_y.sample(k as f64 * freq);
        }
        out.push(TimedPoint { x: p.x, y: p.y, t_ms: t0 + duration * tau });
    }
    if let Some(last) = out.last_mut() {
        last.x = b.x;
        last.y = b.y;
    }
    if let Some(first) = out.first_mut() {
        first.x = a.x;
        first.y = a.y;
    }
    out
}

/// The full human cursor path from `from` to `to`.
pub fn plan_move(from: Point, to: Point, opts: &MotionOptions) -> MotionPlan {
    let mut r = rng(opts.seed);
    let d = from.dist(&to);
    let human = opts.profile == Profile::Human;
    let spread = if human { (d * 0.22).clamp(2.0, 200.0) } else { (d * 0.06).clamp(1.0, 40.0) };
    let tremor = human;
    if human && opts.overshoot && d > OVERSHOOT_MIN_DIST {
        let k = r.random_range(0.03..=0.08);
        let (ux, uy) = ((to.x - from.x) / d, (to.y - from.y) / d);
        let side = r.random_range(-0.4..=0.4) * k * d;
        let over = Point::new(to.x + ux * k * d - uy * side, to.y + uy * k * d + ux * side);
        let mut pts = sub_path(&mut r, from, over, 0.0, opts.target_width, opts.profile, spread, tremor);
        let pause = r.random_range(25.0..=70.0); // the eye catches the miss
        let t0 = pts.last().map(|p| p.t_ms).unwrap_or(0.0) + pause;
        let corr_spread = (over.dist(&to) * 0.2).clamp(1.0, 12.0);
        let back = sub_path(&mut r, over, to, t0, opts.target_width, opts.profile, corr_spread, tremor);
        // `back` starts with the overshoot point at t0, which holds the cursor there during the pause.
        pts.extend(back);
        let duration_ms = pts.last().map(|p| p.t_ms).unwrap_or(0.0);
        return MotionPlan { points: pts, overshoot: Some(over), duration_ms };
    }
    let pts = sub_path(&mut r, from, to, 0.0, opts.target_width, opts.profile, spread, tremor);
    let duration_ms = pts.last().map(|p| p.t_ms).unwrap_or(0.0);
    MotionPlan { points: pts, overshoot: None, duration_ms }
}

/// Hover dwell before a click (ms): the given value, or a short human pause.
pub fn hover_dwell_ms(requested: Option<u64>, profile: Profile, seed: u64) -> u64 {
    if let Some(v) = requested {
        return v.min(5000);
    }
    match profile {
        Profile::Human => rng(seed ^ 0xD3E11).random_range(60..=160),
        Profile::Fast => 0,
    }
}

/// Gap between the clicks of a double/triple click (ms), well inside the system double-click time.
pub fn multi_click_gap_ms(seed: u64, k: u64) -> u64 {
    rng(seed ^ (0xC11C + k)).random_range(55..=110)
}

/// Button hold time for one click (ms).
pub fn press_hold_ms(seed: u64, k: u64) -> u64 {
    rng(seed ^ (0x401D + k)).random_range(45..=95)
}

// ------------------------------------------------------------------ scroll

/// Units per wheel notch (Windows WHEEL_DELTA).
pub const WHEEL_UNITS: i32 = 120;

#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize)]
pub struct ScrollTick {
    /// Wheel units (120 = one notch). Positive = scroll down (or right), as in winput.wheel_inputs.
    pub delta: i32,
    pub delay_ms: u64,
}

/// Break a scroll of `notches` (fractional allowed) into ticks. Inertial: exponentially decaying deltas (a flick
/// that coasts out). Not inertial: one notch per tick at a steady rate. The deltas sum exactly to the request.
pub fn scroll_ticks(notches: f64, inertial: bool, seed: u64) -> Vec<ScrollTick> {
    let total = (notches * WHEEL_UNITS as f64).round() as i64;
    if total == 0 {
        return vec![];
    }
    let sign = total.signum();
    let abs = total.abs();
    let mut r = rng(seed ^ 0x5C2011);
    let mut out = Vec::new();
    if !inertial {
        let mut left = abs;
        while left > 0 {
            let d = left.min(WHEEL_UNITS as i64);
            out.push(ScrollTick { delta: (d * sign) as i32, delay_ms: r.random_range(28..=45) });
            left -= d;
        }
        return out;
    }
    let decay: f64 = r.random_range(0.72..=0.82);
    // enough ticks that the tail is below ~4 units
    let n = (((4.0 / abs as f64).ln() / decay.ln()).ceil() as usize).clamp(3, 60);
    let norm = (1.0 - decay.powi(n as i32)) / (1.0 - decay);
    let mut acc = 0.0f64;
    let mut sent = 0i64;
    for k in 0..n {
        acc += abs as f64 * decay.powi(k as i32) / norm;
        let target = if k == n - 1 { abs } else { acc.round() as i64 };
        let d = target - sent;
        sent = target;
        if d != 0 {
            // ticks space out as the motion slows down
            let delay = (12.0 + 6.0 * k as f64 + r.random_range(0.0..=4.0)) as u64;
            out.push(ScrollTick { delta: (d * sign) as i32, delay_ms: delay });
        }
    }
    out
}

// ------------------------------------------------------------------ typing

const COMMON_BIGRAMS: &[&str] = &[
    "th", "he", "in", "er", "an", "re", "on", "at", "en", "nd", "ti", "es", "or", "te", "of", "ed", "is", "it",
    "al", "ar", "st", "to", "nt", "ng", "se", "ha", "as", "ou", "io", "le", "ve", "co", "me", "de", "hi", "ri",
    "ro", "ic", "ne", "ea", "ra", "ce", "ll", "ss", "ee", "oo",
];

pub const HUMAN_MIN_DELAY_MS: u64 = 18;
pub const HUMAN_MAX_DELAY_MS: u64 = 2200;
pub const FAST_MIN_DELAY_MS: u64 = 2;
pub const FAST_MAX_DELAY_MS: u64 = 14;

pub fn is_common_bigram(a: char, b: char) -> bool {
    let a = a.to_ascii_lowercase();
    let b = b.to_ascii_lowercase();
    COMMON_BIGRAMS.iter().any(|bg| {
        let mut c = bg.chars();
        c.next() == Some(a) && c.next() == Some(b)
    })
}

#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize)]
pub struct Keystroke {
    pub ch: char,
    /// Wait before this character (ms).
    pub delay_ms: u64,
}

/// Per-character schedule. Human: log-normal-ish base around 95 ms; common bigrams burst (×0.55); a space adds a
/// little; punctuation is followed by a 150–450 ms pause; at word starts there is a 3% chance of a 0.5–1.5 s
/// thinking pause. Fast: 2–14 ms.
pub fn typing_schedule(text: &str, cadence: Profile, seed: u64) -> Vec<Keystroke> {
    let mut r = rng(seed ^ 0x7E7E);
    let chars: Vec<char> = text.chars().collect();
    let mut out = Vec::with_capacity(chars.len());
    for (i, &ch) in chars.iter().enumerate() {
        let delay = match cadence {
            Profile::Fast => r.random_range(FAST_MIN_DELAY_MS..=FAST_MAX_DELAY_MS),
            Profile::Human => {
                if i == 0 {
                    r.random_range(30..=90)
                } else {
                    let prev = chars[i - 1];
                    // sum of three uniforms ≈ bell-shaped, skewed long by the exp
                    let z: f64 = (r.random_range(-1.0..=1.0) + r.random_range(-1.0..=1.0) + r.random_range(-1.0..=1.0)) / 3.0;
                    let mut d = 95.0 * (0.55 * z).exp();
                    if is_common_bigram(prev, ch) {
                        d *= 0.55;
                    }
                    if prev == ' ' {
                        d *= 1.25;
                        if r.random_bool(0.03) {
                            d += r.random_range(500.0..=1500.0);
                        }
                    }
                    if matches!(prev, '.' | ',' | ';' | ':' | '!' | '?' | '\n') {
                        d += r.random_range(150.0..=450.0);
                    }
                    if ch.is_uppercase() {
                        d += r.random_range(20.0..=60.0); // reaching for shift
                    }
                    (d.round() as u64).clamp(HUMAN_MIN_DELAY_MS, HUMAN_MAX_DELAY_MS)
                }
            }
        };
        out.push(Keystroke { ch, delay_ms: delay });
    }
    out
}

/// Key combos that clear a focused text field: select all, then delete.
pub fn clear_field_combos(mac: bool) -> [&'static str; 2] {
    if mac {
        ["meta+a", "backspace"]
    } else {
        ["ctrl+a", "backspace"]
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn opts(seed: u64) -> MotionOptions {
        MotionOptions { seed, ..Default::default() }
    }

    #[test]
    fn deterministic_with_seed() {
        let a = plan_move(Point::new(10.0, 10.0), Point::new(800.0, 500.0), &opts(42));
        let b = plan_move(Point::new(10.0, 10.0), Point::new(800.0, 500.0), &opts(42));
        let c = plan_move(Point::new(10.0, 10.0), Point::new(800.0, 500.0), &opts(43));
        assert_eq!(a.points, b.points);
        assert_ne!(a.points, c.points);
    }

    #[test]
    fn endpoints_exact() {
        for seed in 0..50 {
            for (from, to) in [
                (Point::new(0.0, 0.0), Point::new(5.0, 3.0)),
                (Point::new(100.5, 200.25), Point::new(130.0, 180.0)),
                (Point::new(1919.0, 1079.0), Point::new(3.0, 7.0)),
            ] {
                for profile in [Profile::Human, Profile::Fast] {
                    let p = plan_move(from, to, &MotionOptions { seed, profile, ..Default::default() });
                    assert_eq!(p.points.first().unwrap().point(), from);
                    assert_eq!(p.points.last().unwrap().point(), to);
                    // time never goes backwards
                    assert!(p.points.windows(2).all(|w| w[1].t_ms >= w[0].t_ms));
                }
            }
        }
    }

    #[test]
    fn zero_distance_move() {
        let p = plan_move(Point::new(5.0, 5.0), Point::new(5.0, 5.0), &opts(1));
        assert!(p.points.len() >= 2);
        assert!(p.points.iter().all(|q| q.point() == Point::new(5.0, 5.0)));
    }

    #[test]
    fn fitts_monotonic_in_distance() {
        for profile in [Profile::Human, Profile::Fast] {
            let mut last_t = 0.0;
            let mut last_n = 0;
            for d in [1.0, 5.0, 20.0, 50.0, 100.0, 300.0, 800.0, 2000.0, 5000.0] {
                let t = fitts_ms(d, 24.0, profile);
                let n = step_count(d, 24.0, profile);
                assert!(t > last_t, "{d}");
                assert!(n >= last_n, "{d}");
                last_t = t;
                last_n = n;
            }
            // smaller targets take longer
            assert!(fitts_ms(500.0, 8.0, profile) > fitts_ms(500.0, 64.0, profile));
        }
    }

    #[test]
    fn overshoot_only_for_long_moves() {
        for seed in 0..40 {
            let short = plan_move(Point::new(0.0, 0.0), Point::new(250.0, 100.0), &opts(seed));
            assert!(short.overshoot.is_none());
            let long = plan_move(Point::new(0.0, 0.0), Point::new(900.0, 300.0), &opts(seed));
            let over = long.overshoot.expect("long move overshoots");
            let d = Point::new(0.0, 0.0).dist(&Point::new(900.0, 300.0));
            let past = over.dist(&Point::new(900.0, 300.0));
            assert!(past >= d * 0.03 * 0.99 && past <= d * 0.08 * 1.1, "overshoot {past}");
            // the overshoot point lies beyond the target along the direction of travel
            let along = (over.x - 900.0) * 900.0 / d + (over.y - 300.0) * 300.0 / d;
            assert!(along > 0.0);
            assert!(long.path().contains(&over));
            assert_eq!(long.points.last().unwrap().point(), Point::new(900.0, 300.0));
            let fast = plan_move(
                Point::new(0.0, 0.0),
                Point::new(900.0, 300.0),
                &MotionOptions { seed, profile: Profile::Fast, ..Default::default() },
            );
            assert!(fast.overshoot.is_none());
        }
    }

    #[test]
    fn tremor_bounded() {
        // Same seed with and without tremor: the difference is the tremor alone.
        for seed in 0..30 {
            let mut r1 = rng(seed);
            let mut r2 = rng(seed);
            let (a, b) = (Point::new(0.0, 0.0), Point::new(600.0, 200.0));
            let with = sub_path(&mut r1, a, b, 0.0, 24.0, Profile::Human, 100.0, true);
            let without = sub_path(&mut r2, a, b, 0.0, 24.0, Profile::Human, 100.0, false);
            assert_eq!(with.len(), without.len());
            let mut max: f64 = 0.0;
            for (p, q) in with.iter().zip(&without) {
                let dx = (p.x - q.x).abs();
                let dy = (p.y - q.y).abs();
                assert!(dx <= TREMOR_MAX_PX + 1e-9 && dy <= TREMOR_MAX_PX + 1e-9);
                max = max.max(dx.max(dy));
            }
            assert!(max > 0.05, "tremor present");
        }
    }

    #[test]
    fn velocity_profile_slow_ends_fast_middle() {
        let p = plan_move(Point::new(0.0, 0.0), Point::new(250.0, 0.0), &MotionOptions {
            seed: 3,
            profile: Profile::Fast,
            ..Default::default()
        });
        let pts = &p.points;
        let seg = |i: usize| pts[i].point().dist(&pts[i + 1].point());
        let n = pts.len() - 1;
        assert!(seg(n / 2) > seg(0) && seg(n / 2) > seg(n - 1));
        assert!((min_jerk(0.5) - 0.5).abs() < 1e-12 && min_jerk(0.0) == 0.0 && min_jerk(1.0) == 1.0);
    }

    #[test]
    fn value_noise_bounded_and_smooth() {
        let n = ValueNoise::new(&mut rng(9), 16);
        let mut prev = n.sample(0.0);
        for i in 1..1000 {
            let v = n.sample(i as f64 * 0.05);
            assert!((-1.0..=1.0).contains(&v));
            assert!((v - prev).abs() < 0.2);
            prev = v;
        }
    }

    #[test]
    fn inertial_scroll_sums_to_request() {
        for seed in 0..30 {
            for notches in [1.0, 3.0, -5.0, 0.5, 12.25, -0.25] {
                for inertial in [true, false] {
                    let ticks = scroll_ticks(notches, inertial, seed);
                    let sum: i64 = ticks.iter().map(|t| t.delta as i64).sum();
                    assert_eq!(sum, (notches * 120.0_f64).round() as i64, "{notches} {inertial}");
                    assert!(ticks.iter().all(|t| t.delta.signum() == notches.signum() as i32 || t.delta == 0));
                }
            }
            // decaying: the first tick is the largest
            let t = scroll_ticks(6.0, true, seed);
            assert!(t.len() >= 3);
            assert!(t[0].delta >= t.last().unwrap().delta);
        }
        assert!(scroll_ticks(0.0, true, 1).is_empty());
    }

    #[test]
    fn typing_cadence_ranges() {
        let text = "The quick brown fox, then: the end. Another sentence here and there!";
        let mut bigram = vec![];
        let mut plain = vec![];
        let mut after_punct = vec![];
        for seed in 0..40 {
            let s = typing_schedule(text, Profile::Human, seed);
            assert_eq!(s.len(), text.chars().count());
            let chars: Vec<char> = text.chars().collect();
            for (i, k) in s.iter().enumerate() {
                assert!((HUMAN_MIN_DELAY_MS..=HUMAN_MAX_DELAY_MS).contains(&k.delay_ms));
                assert_eq!(k.ch, chars[i]);
                if i == 0 {
                    continue;
                }
                let prev = chars[i - 1];
                if matches!(prev, ',' | ':' | '.' | '!') {
                    after_punct.push(k.delay_ms as f64);
                } else if is_common_bigram(prev, k.ch) && !k.ch.is_uppercase() {
                    bigram.push(k.delay_ms as f64);
                } else if prev != ' ' && k.ch != ' ' && !k.ch.is_uppercase() {
                    plain.push(k.delay_ms as f64);
                }
            }
            let f = typing_schedule(text, Profile::Fast, seed);
            assert!(f.iter().all(|k| (FAST_MIN_DELAY_MS..=FAST_MAX_DELAY_MS).contains(&k.delay_ms)));
        }
        let mean = |v: &Vec<f64>| v.iter().sum::<f64>() / v.len() as f64;
        assert!(mean(&bigram) < mean(&plain), "bigrams burst");
        assert!(mean(&after_punct) > mean(&plain) + 100.0, "pause after punctuation");
        let total: u64 = typing_schedule(text, Profile::Human, 1).iter().map(|k| k.delay_ms).sum();
        let cps = text.len() as f64 / (total as f64 / 1000.0);
        assert!((3.0..=15.0).contains(&cps), "plausible speed {cps} chars/s");
    }

    #[test]
    fn clear_field_combo_per_platform() {
        assert_eq!(clear_field_combos(false), ["ctrl+a", "backspace"]);
        assert_eq!(clear_field_combos(true), ["meta+a", "backspace"]);
    }
}
