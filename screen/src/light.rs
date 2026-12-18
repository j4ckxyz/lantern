// SPDX-License-Identifier: GPL-3.0-only
//! The state light: Hermes's state as a soft light behind the avatar (`mini.css`, `aura.css`).
//!
//! It is drawn here rather than as a live gradient, into a small opaque picture composited over
//! the background, because on a 16-bit panel a wide dark gradient bands. Drawing it ourselves
//! lets it be dithered onto the RGB565 grid exactly, and lets the caller choose how often it
//! changes: a few times a second on SPI, more on the Touch Display.

use crate::dither;

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rgb(pub f32, pub f32, pub f32);

impl Rgb {
    pub fn hex(text: &str) -> Option<Rgb> {
        let h = text.trim().strip_prefix('#')?;
        if h.len() != 6 {
            return None;
        }
        let n = u32::from_str_radix(h, 16).ok()?;
        Some(Rgb(((n >> 16) & 255) as f32, ((n >> 8) & 255) as f32, (n & 255) as f32))
    }
}

/// One light per state, as in tokens.css: its colour and strength.
#[derive(Debug, Clone, Copy)]
pub struct Lights {
    pub idle: (Rgb, f32),
    pub working: (Rgb, f32),
    pub waiting: (Rgb, f32),
    pub away: (Rgb, f32),
    /// The working light's extra breathing field (landscape).
    pub boost: f32,
}

impl Lights {
    pub fn dark() -> Self {
        Lights {
            idle: (Rgb(40.0, 56.0, 160.0), 0.5),
            working: (Rgb(72.0, 112.0, 255.0), 0.42),
            waiting: (Rgb(245.0, 165.0, 64.0), 0.36),
            away: (Rgb(120.0, 124.0, 146.0), 0.16),
            boost: 0.16,
        }
    }

    pub fn light() -> Self {
        Lights {
            idle: (Rgb(47.0, 88.0, 214.0), 0.1),
            working: (Rgb(47.0, 88.0, 214.0), 0.15),
            waiting: (Rgb(226.0, 150.0, 30.0), 0.22),
            away: (Rgb(100.0, 104.0, 128.0), 0.08),
            boost: 0.06,
        }
    }
}

/// Where the light sits.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Shape {
    /// The small screen's header: an ellipse spilling from the avatar across the top.
    Header,
    /// Behind the landscape panel: a halo at the avatar and a field behind the panel.
    Panel { panel: f32 },
    /// The lock screen: a field behind the clock.
    Lock,
}

/// An elliptical radial gradient, in logical pixels, with stops of (position, strength).
struct Field {
    cx: f32,
    cy: f32,
    rx: f32,
    ry: f32,
    stops: &'static [(f32, f32)],
    /// Scaled about its own centre (breathing)
    scale: f32,
}

impl Field {
    fn at(&self, x: f32, y: f32) -> f32 {
        let dx = (x - self.cx) / (self.rx * self.scale);
        let dy = (y - self.cy) / (self.ry * self.scale);
        let t = (dx * dx + dy * dy).sqrt();
        let stops = self.stops;
        if t >= stops[stops.len() - 1].0 {
            return stops[stops.len() - 1].1;
        }
        for pair in stops.windows(2) {
            let ((t0, a0), (t1, a1)) = (pair[0], pair[1]);
            if t <= t1 {
                let f = if t1 > t0 { ((t - t0) / (t1 - t0)).clamp(0.0, 1.0) } else { 1.0 };
                return a0 + (a1 - a0) * f;
            }
        }
        0.0
    }
}

const HEADER: &[(f32, f32)] = &[(0.0, 1.0), (0.18, 0.6), (0.42, 0.3), (0.7, 0.1), (1.0, 0.0)];
const HALO: &[(f32, f32)] = &[(0.0, 1.0), (0.52, 1.0), (0.7, 0.45), (0.86, 0.12), (1.0, 0.0)];
const PANEL: &[(f32, f32)] = &[(0.0, 0.8), (0.34, 0.52), (0.64, 0.22), (0.86, 0.06), (1.0, 0.0)];
const BREATH: &[(f32, f32)] = &[(0.0, 1.0), (0.36, 0.6), (0.68, 0.2), (1.0, 0.0)];
const LOCK: &[(f32, f32)] = &[(0.0, 0.75), (1.0, 0.0)];

/// The size of the light's picture for a shape, in logical pixels.
pub fn extent(shape: Shape, width: f32, height: f32) -> (f32, f32) {
    match shape {
        Shape::Header => (width, 132.0f32.min(height)),
        Shape::Panel { panel } => ((panel + 60.0).min(width), height),
        Shape::Lock => (width, height),
    }
}

/// How the four lights are mixed right now: each state's weight, 0 to 1, and the breath.
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct Mix {
    pub idle: f32,
    pub working: f32,
    pub waiting: f32,
    pub away: f32,
    /// 1 at rest, smaller as the working light draws in
    pub breath: f32,
}

impl Mix {
    /// Moves the weights toward `target` (0 idle, 1 working, 2 waiting, 3 away) over `fade_s`.
    /// Returns whether anything moved.
    pub fn toward(&mut self, target: usize, dt: f32, fade_s: f32) -> bool {
        let step = if fade_s <= 0.0 { 1.0 } else { dt / fade_s };
        let mut moved = false;
        for (i, w) in [&mut self.idle, &mut self.working, &mut self.waiting, &mut self.away].into_iter().enumerate() {
            let goal = if i == target { 1.0 } else { 0.0 };
            let next = if *w < goal { (*w + step).min(goal) } else { (*w - step).max(goal) };
            if next != *w {
                *w = next;
                moved = true;
            }
        }
        moved
    }

    pub fn settled(&self) -> bool {
        [self.idle, self.working, self.waiting, self.away].iter().all(|w| *w == 0.0 || *w == 1.0)
    }
}

/// Draws the light into an opaque RGB picture `pw` by `ph` physical pixels (`scale` per logical
/// pixel), composited over `bg`. With `depth16`, it is dithered onto the RGB565 grid.
#[allow(clippy::too_many_arguments)] // each is one plain fact about the picture
pub fn draw(shape: Shape, mix: &Mix, lights: &Lights, bg: Rgb, pw: u32, ph: u32, scale: f32, depth16: bool) -> Vec<u8> {
    let (lw, lh) = (pw as f32 / scale, ph as f32 / scale);
    let breath = if mix.breath > 0.0 { mix.breath } else { 1.0 };
    // Each state's fields, in the order the web stacks them.
    let layers: Vec<(Rgb, f32, Vec<Field>)> = [
        (lights.idle, mix.idle),
        (lights.working, mix.working),
        (lights.waiting, mix.waiting),
        (lights.away, mix.away),
    ]
    .into_iter()
    .enumerate()
    .filter(|(_, (_, w))| *w > 0.0)
    .map(|(i, ((colour, strength), w))| {
        let fields = match shape {
            Shape::Header => vec![Field {
                cx: 23.0,
                cy: 20.0,
                rx: 210.0,
                ry: 104.0,
                stops: HEADER,
                scale: if i == 1 { breath } else { 1.0 },
            }],
            Shape::Panel { panel } => {
                let mut f = vec![
                    Field { cx: 38.0, cy: 40.0, rx: 40.0, ry: 40.0, stops: HALO, scale: 1.0 },
                    Field { cx: panel * 0.62, cy: lh * 0.52, rx: 114.0, ry: 154.0, stops: PANEL, scale: 1.0 },
                ];
                if i == 1 {
                    f.push(Field {
                        cx: panel * 0.62,
                        cy: lh * 0.52,
                        rx: 104.0,
                        ry: 140.0,
                        stops: BREATH,
                        scale: 0.78 + (breath - 0.72) / 0.28 * 0.22,
                    });
                }
                f
            }
            Shape::Lock => vec![Field { cx: lw * 0.28, cy: lh * 0.5, rx: 130.0, ry: 150.0, stops: LOCK, scale: 1.0 }],
        };
        (colour, strength * w, fields)
    })
    .collect();

    let mut out = vec![0u8; (pw * ph * 3) as usize];
    for py in 0..ph {
        let y = (py as f32 + 0.5) / scale;
        for px in 0..pw {
            let x = (px as f32 + 0.5) / scale;
            let (mut r, mut g, mut b) = (bg.0, bg.1, bg.2);
            for (colour, strength, fields) in &layers {
                for (n, field) in fields.iter().enumerate() {
                    // The breathing field adds to the working light (its strength is the boost).
                    let a = if matches!(shape, Shape::Panel { .. }) && n == 2 {
                        lights.boost * field.at(x, y) * (strength / lights.working.1.max(0.001))
                    } else {
                        strength * field.at(x, y)
                    };
                    if a > 0.0 {
                        r += (colour.0 - r) * a;
                        g += (colour.1 - g) * a;
                        b += (colour.2 - b) * a;
                    }
                }
            }
            let i = ((py * pw + px) * 3) as usize;
            let (r, g, b) = if depth16 {
                dither::to565(r, g, b, px, py)
            } else {
                (r.round() as u8, g.round() as u8, b.round() as u8)
            };
            out[i] = r;
            out[i + 1] = g;
            out[i + 2] = b;
        }
    }
    out
}

/// The breath at `t` seconds into a turn: in and out over 4.8 s each way, eased.
pub fn breath_at(t: f32) -> f32 {
    let phase = (t / 4.8) % 2.0;
    let p = if phase > 1.0 { 2.0 - phase } else { phase };
    let eased = 0.5 - 0.5 * (std::f32::consts::PI * p).cos();
    1.0 - 0.28 * eased
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_light_is_brightest_at_the_avatar_and_fades_to_the_background() {
        let mix = Mix { idle: 1.0, breath: 1.0, ..Default::default() };
        let (w, h) = (320, 132);
        let px = draw(Shape::Header, &mix, &Lights::dark(), Rgb(0.0, 0.0, 0.0), w, h, 1.0, false);
        let at = |x: u32, y: u32| {
            let i = ((y * w + x) * 3) as usize;
            px[i] as u32 + px[i + 1] as u32 + px[i + 2] as u32
        };
        assert!(at(23, 20) > at(120, 60));
        assert!(at(120, 60) > at(300, 125));
        assert_eq!(at(319, 131), 0, "the edges stay black");
    }

    #[test]
    fn sixteen_bit_output_sits_on_the_rgb565_grid() {
        let mix = Mix { working: 1.0, breath: 0.9, ..Default::default() };
        let px = draw(Shape::Header, &mix, &Lights::dark(), Rgb(0.0, 0.0, 0.0), 64, 32, 1.0, true);
        for c in px.chunks(3) {
            // Each channel is a 5- or 6-bit level expanded to 8 bits, so the panel shows it exactly.
            assert_eq!((c[0] >> 3) << 3 | (c[0] >> 5), c[0]);
            assert_eq!((c[1] >> 2) << 2 | (c[1] >> 6), c[1]);
            assert_eq!((c[2] >> 3) << 3 | (c[2] >> 5), c[2]);
        }
    }

    #[test]
    fn a_change_of_state_crossfades() {
        let mut mix = Mix { idle: 1.0, breath: 1.0, ..Default::default() };
        assert!(mix.toward(1, 0.45, 0.9));
        assert!((mix.idle - 0.5).abs() < 1e-6 && (mix.working - 0.5).abs() < 1e-6);
        assert!(!mix.settled());
        mix.toward(1, 1.0, 0.9);
        assert!(mix.settled() && mix.working == 1.0);
        assert!(!mix.toward(1, 0.1, 0.9));
    }
}
