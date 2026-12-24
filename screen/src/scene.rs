// SPDX-License-Identifier: GPL-3.0-only
//! Scenes: what Hermes draws on the lock screen (docs/scenes.md, src/lantern/scenes.py).
//!
//! A scene is a small canvas of layers. It is drawn here, one canvas pixel at a time, and the
//! window scales it up with hard edges, so it looks the same on every panel and costs little: a
//! 160x120 canvas is 19,200 pixels, however large the screen. Whatever does not move is drawn once
//! and kept. The service has checked every number already; this clamps them again, because a scene
//! must never be able to stop the screen.

use crate::dither;
use crate::media;
use font8x8::UnicodeFonts;
use serde::Deserialize;
use serde_json::Value;
use std::collections::HashMap;

pub type Rgb = [u8; 3];

const MAX_W: u32 = 640;
const MAX_H: u32 = 480;
const TAU: f32 = std::f32::consts::TAU;

#[derive(Debug, Clone, Deserialize)]
pub struct Spec {
    canvas: [u32; 2],
    fps: f32,
    background: String,
    #[serde(default)]
    palette: HashMap<String, String>,
    #[serde(default)]
    sprites: HashMap<String, SpriteSpec>,
    layers: Vec<LayerSpec>,
    #[serde(default)]
    pub clock: Value,
    #[serde(default)]
    pub widgets: Value,
    #[serde(default)]
    pub shade: f32,
}

#[derive(Debug, Clone, Deserialize)]
struct SpriteSpec {
    frames: Vec<Vec<String>>,
    #[serde(default)]
    fps: f32,
}

#[derive(Debug, Clone, Deserialize)]
struct LayerSpec {
    #[serde(default)]
    x: f32,
    #[serde(default)]
    y: f32,
    #[serde(default = "one")]
    opacity: f32,
    #[serde(rename = "move")]
    moving: Option<Move>,
    wave: Option<Wave>,
    blink: Option<Blink>,
    #[serde(flatten)]
    what: What,
}

fn one() -> f32 {
    1.0
}

fn whole() -> u32 {
    1
}

#[derive(Debug, Clone, Deserialize)]
struct Key {
    t: f32,
    #[serde(default)]
    x: f32,
    #[serde(default)]
    y: f32,
    #[serde(default = "one")]
    opacity: f32,
}

#[derive(Debug, Clone, Deserialize)]
struct Move {
    keys: Vec<Key>,
    #[serde(rename = "loop", default)]
    looping: String,
    #[serde(default)]
    ease: String,
}

#[derive(Debug, Clone, Deserialize)]
struct Wave {
    #[serde(default)]
    x: f32,
    #[serde(default)]
    y: f32,
    every_s: f32,
}

#[derive(Debug, Clone, Deserialize)]
struct Blink {
    on_s: f32,
    off_s: f32,
}

#[derive(Debug, Clone, Default, Deserialize)]
struct Scroll {
    #[serde(default)]
    x: f32,
    #[serde(default)]
    y: f32,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "type", rename_all = "lowercase")]
enum What {
    Gradient {
        w: i32,
        h: i32,
        colours: Vec<String>,
        #[serde(default)]
        direction: String,
        #[serde(default)]
        bands: u32,
        #[serde(default)]
        dither: bool,
    },
    Rect {
        w: i32,
        h: i32,
        colour: String,
        #[serde(default)]
        radius: i32,
    },
    Circle {
        r: f32,
        colour: String,
    },
    Line {
        x2: f32,
        y2: f32,
        colour: String,
    },
    Sprite {
        sprite: String,
        #[serde(default = "whole")]
        scale: u32,
        #[serde(default)]
        flip: bool,
        #[serde(default)]
        tile: String,
        #[serde(default)]
        scroll: Scroll,
    },
    Picture {
        from: String,
        w: u32,
        h: u32,
        #[serde(default)]
        fit: String,
        #[serde(default = "whole")]
        pixels: u32,
        #[serde(default)]
        colours: usize,
        palette: Option<String>,
        #[serde(default)]
        dither: bool,
        #[serde(default)]
        dim: f32,
    },
    Particles {
        kind: String,
        count: u32,
        colours: Vec<String>,
        #[serde(default = "one")]
        speed: f32,
        #[serde(default = "whole")]
        size: u32,
    },
    Text {
        text: String,
        #[serde(default = "whole")]
        size: u32,
        colour: String,
        #[serde(default)]
        align: String,
    },
    Program {
        code: String,
    },
}

/// What is playing, for a scene that follows it.
#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Art {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub by: String,
    /// Where the service has its cover.
    pub cover: Option<String>,
    /// Whether the cover may be changed: Spotify asks that its own are not.
    #[serde(default)]
    pub restyle: bool,
}

/// The words a text layer may use.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Words {
    pub time: String,
    pub day: String,
    pub date: String,
    pub title: String,
    pub by: String,
}

/// A colour as written: its own, or one of the cover's.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Ink {
    Own(Rgb),
    Art(usize),
}

pub fn hex(text: &str) -> Option<Rgb> {
    let h = text.strip_prefix('#')?;
    if h.len() != 6 || !h.is_ascii() {
        return None;
    }
    let n = u32::from_str_radix(h, 16).ok()?;
    Some([(n >> 16) as u8, (n >> 8) as u8, n as u8])
}

fn ink(text: &str) -> Ink {
    match text {
        "art" => Ink::Art(0),
        "art2" => Ink::Art(1),
        "art3" => Ink::Art(2),
        _ => Ink::Own(hex(text).unwrap_or([255, 0, 255])),
    }
}

/// The colours a scene takes from a cover, before there is one.
const NO_ART: [Rgb; 3] = [[111, 147, 255], [35, 40, 96], [170, 176, 214]];

struct Bitmap {
    w: u32,
    h: u32,
    rgba: Vec<u8>,
}

struct Sprite {
    w: i32,
    h: i32,
    fps: f32,
    /// Each frame's cells; None is see-through.
    frames: Vec<Vec<Option<Ink>>>,
}

pub struct Renderer {
    pub w: u32,
    pub h: u32,
    pub fps: f32,
    background: Ink,
    layers: Vec<LayerSpec>,
    sprites: HashMap<String, Sprite>,
    pictures: HashMap<usize, Bitmap>,
    art: [Rgb; 3],
    depth16: bool,
    shade: f32,
    /// The background and the still layers over it, up to the first that moves.
    base: Vec<u8>,
    still: usize,
    canvas: Vec<u8>,
}

/// What a layer's picture comes from: a path on the service.
pub fn picture_path(from: &str, art: &Option<Art>) -> Option<String> {
    if from == "art" {
        art.as_ref()?.cover.clone()
    } else {
        Some(format!("/scene/picture/{from}"))
    }
}

impl Spec {
    pub fn parse(v: &Value) -> Result<Spec, String> {
        serde_json::from_value(v.clone()).map_err(|e| format!("this screen cannot read the scene: {e}"))
    }

    pub fn program(&self) -> Option<&str> {
        self.layers.iter().find_map(|l| match &l.what {
            What::Program { code } => Some(code.as_str()),
            _ => None,
        })
    }

    pub fn canvas(&self) -> (u32, u32) {
        (self.canvas[0].clamp(1, MAX_W), self.canvas[1].clamp(1, MAX_H))
    }

    /// Whether it shows what is playing, so the lock screen need not say it again.
    pub fn follows_music(&self) -> bool {
        let art = |c: &String| c.starts_with("art");
        art(&self.background)
            || self.palette.values().any(art)
            || self.layers.iter().any(|l| match &l.what {
                What::Picture { from, .. } => from == "art",
                What::Text { text, colour, .. } => text.contains("{title}") || text.contains("{by}") || art(colour),
                What::Gradient { colours, .. } | What::Particles { colours, .. } => colours.iter().any(art),
                What::Rect { colour, .. } | What::Circle { colour, .. } | What::Line { colour, .. } => art(colour),
                _ => false,
            })
    }
}

impl Renderer {
    /// Everything that can be got ready before the first frame. `fetch` brings a picture's bytes;
    /// one that cannot be had is left out, and the rest of the scene still shows.
    pub fn new(
        spec: &Spec,
        art: &Option<Art>,
        depth16: bool,
        fetch: impl Fn(&str) -> Result<Vec<u8>, String>,
    ) -> Renderer {
        let (w, h) = spec.canvas();
        let palette: HashMap<char, Ink> =
            spec.palette.iter().filter_map(|(k, v)| Some((k.chars().next()?, ink(v)))).collect();
        let sprites = spec
            .sprites
            .iter()
            .filter_map(|(name, s)| {
                let first = s.frames.first()?;
                let (sw, sh) = (first.first()?.chars().count().min(64), first.len().min(64));
                let frames = s
                    .frames
                    .iter()
                    .take(24)
                    .map(|rows| {
                        let mut cells = vec![None; sw * sh];
                        for (y, row) in rows.iter().take(sh).enumerate() {
                            for (x, c) in row.chars().take(sw).enumerate() {
                                cells[y * sw + x] = palette.get(&c).copied();
                            }
                        }
                        cells
                    })
                    .collect();
                Some((name.clone(), Sprite { w: sw as i32, h: sh as i32, fps: s.fps.clamp(0.0, 30.0), frames }))
            })
            .collect();
        let mut out = Renderer {
            w,
            h,
            fps: spec.fps.clamp(1.0, 15.0),
            background: ink(&spec.background),
            layers: spec.layers.iter().take(40).cloned().collect(),
            sprites,
            pictures: HashMap::new(),
            art: NO_ART,
            depth16,
            shade: spec.shade.clamp(0.0, 0.9),
            base: Vec::new(),
            still: 0,
            canvas: vec![0; (w * h * 3) as usize],
        };
        let cover = art.as_ref().and_then(|a| fetch(a.cover.as_deref()?).ok());
        if let Some(bytes) = &cover {
            if let Ok(small) = media::prepare(bytes, 48, 48, true, false) {
                out.art = art_colours(&small.rgba);
            }
        }
        for i in 0..out.layers.len() {
            let What::Picture { from, w, h, fit, pixels, colours, palette, dither, dim } = out.layers[i].what.clone()
            else {
                continue;
            };
            let bytes = if from == "art" {
                match (&cover, art) {
                    (Some(b), Some(a)) if a.restyle => b.clone(),
                    _ => continue, // its colours only: drawn as a gradient of them
                }
            } else {
                match picture_path(&from, art).ok_or(String::new()).and_then(|p| fetch(&p)) {
                    Ok(b) => b,
                    Err(e) => {
                        crate::link::log::info(&format!("scene: picture {from}: {e}"));
                        continue;
                    }
                }
            };
            let look = Look { pixels: pixels.clamp(1, 32), colours, palette: palette.as_deref(), dither, dim, depth16 };
            match restyle(&bytes, w.clamp(1, 1024), h.clamp(1, 1024), fit != "contain", &look, &out.art) {
                Ok(b) => {
                    out.pictures.insert(i, b);
                }
                Err(e) => crate::link::log::info(&format!("scene: picture {from}: {e}")),
            }
        }
        out.still = out.layers.iter().position(|l| out.moves(l)).unwrap_or(out.layers.len());
        // Words are drawn afresh each time, so nothing over them can be kept either.
        let words = out.layers.iter().position(|l| matches!(&l.what, What::Text { text, .. } if text.contains('{')));
        out.still = out.still.min(words.unwrap_or(usize::MAX));
        out.base = vec![0; out.canvas.len()];
        let bg = out.colour(out.background);
        out.base.as_chunks_mut::<3>().0.iter_mut().for_each(|p| *p = bg);
        let mut base = std::mem::take(&mut out.base);
        for i in 0..out.still {
            out.layer(&mut base, i, 0.0, &Words::default(), None);
        }
        out.base = base;
        out
    }

    fn moves(&self, l: &LayerSpec) -> bool {
        l.moving.is_some()
            || l.wave.is_some()
            || l.blink.is_some()
            || match &l.what {
                What::Particles { .. } | What::Program { .. } => true,
                What::Sprite { sprite, scroll, .. } => {
                    scroll.x != 0.0
                        || scroll.y != 0.0
                        || self.sprites.get(sprite).is_some_and(|s| s.frames.len() > 1 && s.fps > 0.0)
                }
                _ => false,
            }
    }

    /// Whether it needs drawing again as time passes (a still one only when its words change).
    pub fn animated(&self) -> bool {
        self.layers.iter().any(|l| self.moves(l))
    }

    /// A colour as a scene writes it, for the clock.
    pub fn named(&self, text: &str) -> Rgb {
        self.colour(ink(text))
    }

    fn colour(&self, i: Ink) -> Rgb {
        match i {
            Ink::Own(c) => c,
            Ink::Art(n) => self.art[n.min(2)],
        }
    }

    /// The frame at `t` seconds, as RGB. `program` is the program's own picture, RGBA, if it has one.
    pub fn frame(&mut self, t: f64, words: &Words, program: Option<&[u8]>) -> &[u8] {
        // An hour's worth of precision is enough for f32, and every loop is shorter than that.
        let t = (t.max(0.0) % 86_400.0) as f32;
        let mut canvas = std::mem::take(&mut self.canvas);
        canvas.copy_from_slice(&self.base);
        for i in self.still..self.layers.len() {
            self.layer(&mut canvas, i, t, words, program);
        }
        if self.shade > 0.0 {
            let k = ((1.0 - self.shade) * 256.0) as u32;
            canvas.iter_mut().for_each(|v| *v = ((*v as u32 * k) >> 8) as u8);
        }
        self.canvas = canvas;
        &self.canvas
    }

    fn layer(&self, out: &mut [u8], i: usize, t: f32, words: &Words, program: Option<&[u8]>) {
        let l = &self.layers[i];
        if let Some(b) = &l.blink {
            let (on, off) = (b.on_s.max(0.2), b.off_s.max(0.2));
            if t % (on + off) >= on {
                return;
            }
        }
        let (mut x, mut y, mut a) = (l.x, l.y, l.opacity);
        if let Some(m) = &l.moving {
            let (dx, dy, o) = along(m, t);
            x += dx;
            y += dy;
            a *= o;
        }
        if let Some(w) = &l.wave {
            let s = (t / w.every_s.max(0.2) * TAU).sin();
            x += w.x * s;
            y += w.y * s;
        }
        let a = a.clamp(0.0, 1.0);
        if a <= 0.0 || !x.is_finite() || !y.is_finite() {
            return;
        }
        // Far off any canvas is far enough, and leaves room for every sum below.
        let (x, y) = (x.clamp(-OFF, OFF), y.clamp(-OFF, OFF));
        let (xi, yi) = (x.round() as i32, y.round() as i32);
        let mut c = Canvas { px: out, w: self.w as i32, h: self.h as i32 };
        match &l.what {
            What::Gradient { w, h, colours, direction, bands, dither } => {
                let stops: Vec<Rgb> = colours.iter().map(|c| self.colour(ink(c))).collect();
                self.gradient(&mut c, (xi, yi, *w, *h), &stops, direction, *bands, *dither, a);
            }
            What::Rect { w, h, colour, radius } => {
                let ink = self.colour(ink(colour));
                let (w, h) = (&(*w).min(OFF as i32), &(*h).min(OFF as i32));
                let r = (*radius).clamp(0, (*w).min(*h).max(0) / 2);
                for yy in yi.max(0)..(yi + h).min(c.h) {
                    // Rounded corners: how far in this row starts.
                    let from_edge = (yy - yi).min(yi + h - 1 - yy);
                    let inset = if from_edge < r {
                        let d = (r - from_edge) as f32 - 0.5;
                        r - ((r * r) as f32 - d * d).max(0.0).sqrt().round() as i32
                    } else {
                        0
                    };
                    c.row(xi + inset, xi + w - inset, yy, ink, a);
                }
            }
            What::Circle { r, colour } => c.disc(x, y, r.clamp(0.5, 480.0), self.colour(ink(colour)), a),
            What::Line { x2, y2, colour } => {
                c.line(x, y, x2 + x - l.x, y2 + y - l.y, self.colour(ink(colour)), a);
            }
            What::Sprite { sprite, scale, flip, tile, scroll } => {
                if let Some(s) = self.sprites.get(sprite) {
                    let n = s.frames.len();
                    let at = if s.fps > 0.0 { (t * s.fps) as usize % n } else { 0 };
                    let k = (*scale).clamp(1, 8) as i32;
                    let (sw, sh) = (s.w * k, s.h * k);
                    // A tiled one comes round again each time it has moved its own size.
                    let moved = |tiled: bool, by: f32, size: i32| {
                        let by = by * t;
                        (if tiled { by.rem_euclid(size.max(1) as f32) } else { by.clamp(-OFF, OFF) }).round() as i32
                    };
                    let (across, down) = (matches!(tile.as_str(), "x" | "both"), matches!(tile.as_str(), "y" | "both"));
                    let (ox, oy) = (xi + moved(across, scroll.x, sw), yi + moved(down, scroll.y, sh));
                    let span = |tiled: bool, o: i32, size: i32, limit: i32| -> Vec<i32> {
                        if tiled {
                            (0..=limit / size + 1).map(|i| o.rem_euclid(size) - size + i * size).collect()
                        } else {
                            vec![o]
                        }
                    };
                    for sy in span(down, oy, sh, c.h) {
                        for sx in span(across, ox, sw, c.w) {
                            self.stamp(&mut c, s, at, sx, sy, k, *flip, a);
                        }
                    }
                }
            }
            What::Picture { from, w, h, dim, .. } => match self.pictures.get(&i) {
                Some(b) => {
                    let (ox, oy) = (xi + (*w as i32 - b.w as i32) / 2, yi + (*h as i32 - b.h as i32) / 2);
                    c.blit(&b.rgba, b.w as i32, b.h as i32, ox, oy, a);
                }
                None if from == "art" => {
                    let k = 1.0 - dim.clamp(0.0, 1.0);
                    let stops = self.art.map(|c| c.map(|v| (v as f32 * k) as u8));
                    let (w, h) = (*w as i32, *h as i32);
                    self.gradient(&mut c, (xi, yi, w, h), &[stops[1], stops[0], stops[1]], "down", 0, true, a);
                }
                None => {}
            },
            What::Particles { kind, count, colours, speed, size } => {
                let inks: Vec<Rgb> = colours.iter().map(|c| self.colour(ink(c))).collect();
                particles(
                    &mut c,
                    kind,
                    (*count).min(200),
                    &inks,
                    speed.clamp(0.1, 5.0),
                    (*size).clamp(1, 4) as i32,
                    t,
                    a,
                );
            }
            What::Text { text, size, colour, align } => {
                let said = text
                    .replace("{time}", &words.time)
                    .replace("{day}", &words.day)
                    .replace("{date}", &words.date)
                    .replace("{title}", &words.title)
                    .replace("{by}", &words.by);
                let k = (*size).clamp(1, 6) as i32;
                let long = said.chars().count().min(200) as i32 * 8 * k;
                let from = match align.as_str() {
                    "centre" => xi - long / 2,
                    "right" => xi - long,
                    _ => xi,
                };
                c.text(&said, from, yi, k, self.colour(ink(colour)), a);
            }
            What::Program { .. } => {
                if let Some(p) = program.filter(|p| p.len() == (self.w * self.h * 4) as usize) {
                    c.blit(p, self.w as i32, self.h as i32, xi, yi, a);
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)] // where, what and how, each one plain fact
    fn stamp(&self, c: &mut Canvas, s: &Sprite, frame: usize, x: i32, y: i32, k: i32, flip: bool, a: f32) {
        if x >= c.w || y >= c.h || x + s.w * k <= 0 || y + s.h * k <= 0 {
            return;
        }
        let cells = &s.frames[frame];
        for cy in 0..s.h {
            for cx in 0..s.w {
                let from = if flip { s.w - 1 - cx } else { cx };
                if let Some(i) = cells[(cy * s.w + from) as usize] {
                    let ink = self.colour(i);
                    for yy in 0..k {
                        c.row(x + cx * k, x + (cx + 1) * k, y + cy * k + yy, ink, a);
                    }
                }
            }
        }
    }

    #[allow(clippy::too_many_arguments)] // as above
    fn gradient(
        &self,
        c: &mut Canvas,
        (x, y, w, h): (i32, i32, i32, i32),
        stops: &[Rgb],
        direction: &str,
        bands: u32,
        dithered: bool,
        a: f32,
    ) {
        if stops.len() < 2 || w < 1 || h < 1 {
            return;
        }
        for yy in y.max(0)..(y.saturating_add(h)).min(c.h) {
            for xx in x.max(0)..(x.saturating_add(w)).min(c.w) {
                let (fx, fy) = ((xx - x) as f32 / (w - 1).max(1) as f32, (yy - y) as f32 / (h - 1).max(1) as f32);
                let mut f = match direction {
                    "right" => fx,
                    "out" => (((fx - 0.5).powi(2) + (fy - 0.5).powi(2)).sqrt() * std::f32::consts::SQRT_2).min(1.0),
                    _ => fy,
                };
                if bands > 1 {
                    let n = bands as f32;
                    let nudge = if dithered { bayer(xx, yy) } else { 0.0 };
                    f = ((f * n + nudge).floor() / (n - 1.0)).clamp(0.0, 1.0);
                }
                let at = f * (stops.len() - 1) as f32;
                let i = (at as usize).min(stops.len() - 2);
                let k = at - i as f32;
                let v: [f32; 3] =
                    std::array::from_fn(|n| stops[i][n] as f32 + (stops[i + 1][n] as f32 - stops[i][n] as f32) * k);
                let ink = if self.depth16 && bands < 2 {
                    let (r, g, b) = dither::to565(v[0], v[1], v[2], xx as u32, yy as u32);
                    [r, g, b]
                } else {
                    v.map(|n| n as u8)
                };
                c.dot(xx, yy, ink, a);
            }
        }
    }
}

/// A 4x4 ordered threshold, -0.5 to 0.5.
fn bayer(x: i32, y: i32) -> f32 {
    const B: [[f32; 4]; 4] =
        [[0.0, 8.0, 2.0, 10.0], [12.0, 4.0, 14.0, 6.0], [3.0, 11.0, 1.0, 9.0], [15.0, 7.0, 13.0, 5.0]];
    (B[(y & 3) as usize][(x & 3) as usize] + 0.5) / 16.0 - 0.5
}

/// Where a moving layer is at `t`: how far from its place, and its opacity.
fn along(m: &Move, t: f32) -> (f32, f32, f32) {
    let (Some(first), Some(last)) = (m.keys.first(), m.keys.last()) else {
        return (0.0, 0.0, 1.0);
    };
    let long = last.t.max(0.05);
    let t = match m.looping.as_str() {
        "once" => t.min(long),
        "bounce" => {
            let u = t % (2.0 * long);
            if u > long {
                2.0 * long - u
            } else {
                u
            }
        }
        _ => t % long,
    };
    if t <= first.t {
        return (first.x, first.y, first.opacity);
    }
    for pair in m.keys.windows(2) {
        let (a, b) = (&pair[0], &pair[1]);
        if t <= b.t {
            let f = ((t - a.t) / (b.t - a.t).max(0.001)).clamp(0.0, 1.0);
            let f = match m.ease.as_str() {
                "smooth" => f * f * (3.0 - 2.0 * f),
                "step" => 0.0,
                _ => f,
            };
            let mix = |p: f32, q: f32| p + (q - p) * f;
            return (mix(a.x, b.x), mix(a.y, b.y), mix(a.opacity, b.opacity));
        }
    }
    (last.x, last.y, last.opacity)
}

// -- drawing -------------------------------------------------------------------------------------

struct Canvas<'a> {
    px: &'a mut [u8],
    w: i32,
    h: i32,
}

impl Canvas<'_> {
    fn dot(&mut self, x: i32, y: i32, c: Rgb, a: f32) {
        if x < 0 || y < 0 || x >= self.w || y >= self.h {
            return;
        }
        let at = ((y * self.w + x) * 3) as usize;
        let p = &mut self.px[at..at + 3];
        if a >= 0.999 {
            p.copy_from_slice(&c);
        } else {
            for (p, c) in p.iter_mut().zip(c) {
                *p = (*p as f32 + (c as f32 - *p as f32) * a).round() as u8;
            }
        }
    }

    fn row(&mut self, x0: i32, x1: i32, y: i32, c: Rgb, a: f32) {
        for x in x0.max(0)..x1.min(self.w) {
            self.dot(x, y, c, a);
        }
    }

    fn disc(&mut self, cx: f32, cy: f32, r: f32, c: Rgb, a: f32) {
        for y in ((cy - r).floor().max(0.0) as i32)..=((cy + r).ceil().min(self.h as f32) as i32) {
            let half = r * r - (y as f32 - cy).powi(2);
            if half >= 0.0 {
                let half = half.sqrt();
                self.row((cx - half).round() as i32, (cx + half).round() as i32 + 1, y, c, a);
            }
        }
    }

    fn line(&mut self, x0: f32, y0: f32, x1: f32, y1: f32, c: Rgb, a: f32) {
        let steps = (x1 - x0).abs().max((y1 - y0).abs()).ceil().clamp(1.0, 10_000.0) as i32;
        for i in 0..=steps {
            let f = i as f32 / steps as f32;
            self.dot((x0 + (x1 - x0) * f).round() as i32, (y0 + (y1 - y0) * f).round() as i32, c, a);
        }
    }

    fn blit(&mut self, rgba: &[u8], w: i32, h: i32, x: i32, y: i32, a: f32) {
        for yy in y.max(0)..(y + h).min(self.h) {
            for xx in x.max(0)..(x + w).min(self.w) {
                let at = (((yy - y) * w + xx - x) * 4) as usize;
                let p = &rgba[at..at + 4];
                if p[3] > 0 {
                    self.dot(xx, yy, [p[0], p[1], p[2]], a * p[3] as f32 / 255.0);
                }
            }
        }
    }

    fn text(&mut self, text: &str, x: i32, y: i32, k: i32, c: Rgb, a: f32) {
        glyphs(text, |cx, cy| {
            for yy in 0..k {
                self.row(x + cx * k, x + (cx + 1) * k, y + cy * k + yy, c, a);
            }
        });
    }
}

/// Each lit cell of `text` in the 8x8 font, from its top left.
pub fn glyphs(text: &str, mut lit: impl FnMut(i32, i32)) {
    for (i, ch) in text.chars().take(200).enumerate() {
        let glyph = font8x8::BASIC_FONTS.get(ch).or_else(|| font8x8::LATIN_FONTS.get(ch)).or_else(|| plain(ch));
        for (y, bits) in glyph.unwrap_or([0, 0x7e, 0x42, 0x42, 0x42, 0x42, 0x7e, 0]).into_iter().enumerate() {
            for x in 0..8 {
                if bits & (1 << x) != 0 {
                    lit(i as i32 * 8 + x, y as i32);
                }
            }
        }
    }
}

/// Curly quotes and dashes, which titles are full of, as their plain selves.
fn plain(c: char) -> Option<[u8; 8]> {
    let to = match c {
        '\u{2018}' | '\u{2019}' => '\'',
        '\u{201c}' | '\u{201d}' => '"',
        '\u{2010}'..='\u{2015}' => '-',
        '\u{2026}' => '.',
        _ => return None,
    };
    font8x8::BASIC_FONTS.get(to)
}

/// A number from 0 to 1 that is always the same for the same particle.
fn chance(i: u32, salt: u32) -> f32 {
    let mut v = i.wrapping_mul(0x9e37_79b9) ^ salt.wrapping_mul(0x85eb_ca6b);
    v = (v ^ (v >> 15)).wrapping_mul(0x2c1b_3c6d);
    v = (v ^ (v >> 12)).wrapping_mul(0x297a_2d39);
    ((v ^ (v >> 15)) & 0xffff) as f32 / 65535.0
}

/// Every particle's place comes from the time alone, so there is nothing to keep between frames.
#[allow(clippy::too_many_arguments)] // where, what and how, each one plain fact
fn particles(c: &mut Canvas, kind: &str, count: u32, inks: &[Rgb], speed: f32, size: i32, t: f32, a: f32) {
    if inks.is_empty() {
        return;
    }
    let (w, h) = (c.w as f32, c.h as f32);
    let t = t * speed;
    for i in 0..count {
        let (px, py, v, s) = (chance(i, 1), chance(i, 2), 0.5 + chance(i, 3), chance(i, 4) * TAU);
        let ink = inks[i as usize % inks.len()];
        let fall = |rate: f32| (py * (h + 8.0) + t * rate * v).rem_euclid(h + 8.0) - 4.0;
        let (x, y, b) = match kind {
            "rain" => {
                let (x, y) = ((px * (w + 20.0) - t * 20.0 * v).rem_euclid(w + 20.0) - 10.0, fall(110.0));
                c.line(x, y, x - 1.0, y + 3.0 * size as f32, ink, a * (0.4 + 0.4 * v / 1.5));
                continue;
            }
            "stars" => (px * w, py * h, 0.55 + 0.45 * (t * v * 1.6 + s).sin()),
            "fireflies" => (
                px * w + 9.0 * (t * 0.5 * v + s).sin(),
                py * h + 6.0 * (t * 0.7 * v + s * 2.0).cos(),
                (0.5 + 0.7 * (t * 1.3 * v + s).sin()).max(0.0),
            ),
            "bubbles" => (px * w + 3.0 * (t * v + s).sin(), h - fall(16.0), 0.8),
            "dust" => ((px * w + t * 5.0 * v).rem_euclid(w), (py * h + 4.0 * (t * 0.3 + s).sin()).rem_euclid(h), 0.5),
            _ => (px * w + 5.0 * (t * 0.8 * v + s).sin(), fall(14.0), 0.95),
        };
        let (x, y) = (x.round() as i32, y.round() as i32);
        for yy in 0..size {
            c.row(x, x + size, y + yy, ink, a * b.clamp(0.0, 1.0));
        }
    }
}

// -- pictures as pixel art --------------------------------------------------------------------------

struct Look<'a> {
    pixels: u32,
    colours: usize,
    palette: Option<&'a str>,
    dither: bool,
    dim: f32,
    depth16: bool,
}

const GAMEBOY: &[Rgb] = &[[15, 56, 15], [48, 98, 48], [139, 172, 15], [155, 188, 15]];
const MONO: &[Rgb] = &[[0, 0, 0], [255, 255, 255]];
const PICO8: &[Rgb] = &[
    [0, 0, 0],
    [29, 43, 83],
    [126, 37, 83],
    [0, 135, 81],
    [171, 82, 54],
    [95, 87, 79],
    [194, 195, 199],
    [255, 241, 232],
    [255, 0, 77],
    [255, 163, 0],
    [255, 236, 39],
    [0, 228, 54],
    [41, 173, 255],
    [131, 118, 156],
    [255, 119, 168],
    [255, 204, 170],
];
const C64: &[Rgb] = &[
    [0, 0, 0],
    [255, 255, 255],
    [136, 57, 50],
    [103, 182, 189],
    [139, 63, 150],
    [85, 160, 73],
    [64, 49, 141],
    [191, 206, 114],
    [139, 84, 41],
    [87, 66, 0],
    [184, 105, 98],
    [80, 80, 80],
    [120, 120, 120],
    [148, 224, 137],
    [120, 105, 196],
    [159, 159, 159],
];
const NES: &[Rgb] = &[
    [0, 0, 0],
    [84, 84, 84],
    [152, 150, 152],
    [236, 238, 236],
    [0, 30, 116],
    [8, 76, 196],
    [76, 154, 236],
    [168, 204, 236],
    [48, 0, 136],
    [92, 30, 228],
    [176, 98, 236],
    [92, 0, 48],
    [160, 20, 100],
    [236, 88, 180],
    [84, 4, 0],
    [152, 34, 32],
    [236, 106, 100],
    [60, 24, 0],
    [120, 60, 0],
    [212, 136, 32],
    [228, 196, 144],
    [32, 42, 0],
    [84, 90, 0],
    [160, 170, 0],
    [0, 64, 0],
    [8, 124, 0],
    [76, 208, 32],
    [0, 60, 0],
    [56, 204, 108],
    [0, 50, 60],
    [0, 102, 120],
    [56, 180, 204],
];

fn nearest(p: [f32; 3], palette: &[Rgb]) -> Rgb {
    // Weighted roughly as the eye is.
    let far = |c: &Rgb| {
        let d: [f32; 3] = std::array::from_fn(|i| p[i] - c[i] as f32);
        d[0] * d[0] * 0.3 + d[1] * d[1] * 0.59 + d[2] * d[2] * 0.11
    };
    *palette.iter().min_by(|a, b| far(a).total_cmp(&far(b))).unwrap_or(&[0, 0, 0])
}

/// A picture scaled to blocks of `pixels`, in the colours asked for, at `w` by `h` or fitted inside.
fn restyle(bytes: &[u8], w: u32, h: u32, cover: bool, look: &Look, art: &[Rgb; 3]) -> Result<Bitmap, String> {
    let k = look.pixels;
    let mut p = media::prepare(bytes, w.div_ceil(k).max(1), h.div_ceil(k).max(1), cover, false)?;
    let own;
    let palette: Option<&[Rgb]> = match look.palette {
        Some("gameboy") => Some(GAMEBOY),
        Some("pico8") => Some(PICO8),
        Some("c64") => Some(C64),
        Some("nes") => Some(NES),
        Some("mono") => Some(MONO),
        Some("art") => {
            own = shades(art);
            Some(&own)
        }
        _ if look.colours >= 2 => {
            own = median_cut(&p.rgba, look.colours.min(64));
            Some(&own)
        }
        _ => None,
    };
    let bright = 1.0 - look.dim.clamp(0.0, 1.0);
    let spread = palette.map_or(0.0, |c| 200.0 / (c.len() as f32).sqrt());
    for (i, px) in p.rgba.as_chunks_mut::<4>().0.iter_mut().enumerate() {
        let (x, y) = (i as i32 % p.width as i32, i as i32 / p.width as i32);
        let mut c = [px[0], px[1], px[2]];
        if let Some(palette) = palette {
            let nudge = if look.dither { bayer(x, y) * spread } else { 0.0 };
            c = nearest(c.map(|v| v as f32 + nudge), palette);
        }
        for (to, from) in px.iter_mut().zip(c) {
            *to = (from as f32 * bright) as u8;
        }
    }
    if look.depth16 && palette.is_none() && k == 1 {
        dither::rgba_in_place(&mut p.rgba, p.width);
    }
    if k == 1 {
        return Ok(Bitmap { w: p.width, h: p.height, rgba: p.rgba });
    }
    let (bw, bh) = ((p.width * k).min(w), (p.height * k).min(h));
    let mut rgba = Vec::with_capacity((bw * bh * 4) as usize);
    for y in 0..bh {
        for x in 0..bw {
            let at = ((y / k * p.width + x / k) * 4) as usize;
            rgba.extend_from_slice(&p.rgba[at..at + 4]);
        }
    }
    Ok(Bitmap { w: bw, h: bh, rgba })
}

/// Canvas pixels off to one side that nothing on it can be seen from.
const OFF: f32 = 100_000.0;

fn luminance(c: Rgb) -> f32 {
    let [r, g, b] = c.map(|v| {
        let v = v as f32 / 255.0;
        if v <= 0.04045 {
            v / 12.92
        } else {
            ((v + 0.055) / 1.055).powf(2.4)
        }
    });
    0.2126 * r + 0.7152 * g + 0.0722 * b
}

fn contrast(a: Rgb, b: Rgb) -> f32 {
    let (a, b) = (luminance(a), luminance(b));
    (a.max(b) + 0.05) / (a.min(b) + 0.05)
}

/// How far words must stand out from a picture behind them (WCAG AA).
const READS: f32 = 4.5;

/// The picture behind the chat, as desk.toml's `[chat]` has it (`v`), at the window's own pixels:
/// opaque RGB, mixed into the page's colour `bg` by `dim`, and further if `words` (the fainter of the
/// chat's text colours) would not read over its brightest parts, or its darkest on a light page.
pub fn backdrop(
    v: &Value,
    bytes: &[u8],
    w: u32,
    h: u32,
    bg: Rgb,
    words: Rgb,
    depth16: bool,
) -> Result<Vec<u8>, String> {
    let whole = |key: &str, low: u64, high: u64| v.get(key).and_then(Value::as_u64).unwrap_or(low).clamp(low, high);
    let look = Look {
        pixels: whole("pixels", 1, 32) as u32,
        colours: whole("colours", 0, 64) as usize,
        palette: v.get("palette").and_then(Value::as_str).filter(|p| *p != "art"),
        dither: v.get("dither").and_then(Value::as_bool).unwrap_or(false),
        dim: 0.0,
        depth16: false,
    };
    let cover = v.get("fit").and_then(Value::as_str) != Some("contain");
    let p = restyle(bytes, w, h, cover, &look, &NO_ART)?;
    let mut lights = [0u32; 256];
    let level = |c: &[u8]| (luminance([c[0], c[1], c[2]]).sqrt() * 255.0) as usize;
    for px in p.rgba.as_chunks::<4>().0 {
        lights[level(px).min(255)] += 1;
    }
    // The level that all but a hundredth of the picture is on the easy side of.
    let (spare, light_words) = (p.w * p.h / 100, luminance(words) > luminance(bg));
    let mut seen = 0;
    let mut hardest = |i: &usize| {
        seen += lights[*i];
        seen > spare
    };
    let worst =
        if light_words { (0..256).rev().find(|i| hardest(i)) } else { (0..256).find(|i| hardest(i)) }.unwrap_or(0);
    // A grey of that level: sRGB's curve undone.
    let l = (worst as f32 / 255.0).powi(2);
    let grey = if l <= 0.0031308 { l * 12.92 } else { 1.055 * l.powf(1.0 / 2.4) - 0.055 };
    let grey = [(grey * 255.0) as u8; 3];
    let mix = |c: Rgb, k: f32| -> Rgb {
        std::array::from_fn(|i| (c[i] as f32 + (bg[i] as f32 - c[i] as f32) * k).round() as u8)
    };
    let mut dim = v.get("dim").and_then(Value::as_f64).unwrap_or(0.7).clamp(0.6, 1.0) as f32;
    while dim < 0.96 && contrast(mix(grey, dim), words) < READS {
        dim += 0.02;
    }
    let mut out: Vec<u8> = [bg[0], bg[1], bg[2], 255].repeat((w * h) as usize);
    let (ox, oy) = (w.saturating_sub(p.w) / 2, h.saturating_sub(p.h) / 2);
    for y in 0..p.h.min(h) {
        for x in 0..p.w.min(w) {
            let from = ((y * p.w + x) * 4) as usize;
            let to = (((y + oy) * w + x + ox) * 4) as usize;
            // What is see-through shows the page.
            let k = 1.0 - (1.0 - dim) * p.rgba[from + 3] as f32 / 255.0;
            out[to..to + 3].copy_from_slice(&mix([p.rgba[from], p.rgba[from + 1], p.rgba[from + 2]], k));
        }
    }
    if depth16 && look.pixels == 1 && look.palette.is_none() && look.colours < 2 {
        dither::rgba_in_place(&mut out, w);
    }
    Ok(out.as_chunks::<4>().0.iter().flat_map(|p| [p[0], p[1], p[2]]).collect())
}

/// A cover's colours from dark to light, for the `art` palette.
fn shades(art: &[Rgb; 3]) -> Vec<Rgb> {
    let mut out = vec![[0, 0, 0], [255, 255, 255]];
    for c in art {
        for k in [0.25f32, 0.5, 0.75, 1.0] {
            out.push(c.map(|v| (v as f32 * k) as u8));
        }
        out.push(c.map(|v| (v as f32 + (255.0 - v as f32) * 0.5) as u8));
    }
    out
}

/// The `n` colours that stand best for a picture (median cut).
fn median_cut(rgba: &[u8], n: usize) -> Vec<Rgb> {
    let all: Vec<Rgb> = rgba.as_chunks::<4>().0.iter().filter(|p| p[3] > 127).map(|p| [p[0], p[1], p[2]]).collect();
    if all.is_empty() {
        return vec![[0, 0, 0]];
    }
    let mut boxes = vec![all];
    while boxes.len() < n {
        // Split the box whose colours are spread furthest, weighted by how many there are.
        let spread = |b: &Vec<Rgb>| -> (usize, u32) {
            (0..3)
                .map(|c| {
                    let (lo, hi) = b.iter().fold((255u8, 0u8), |(l, h), p| (l.min(p[c]), h.max(p[c])));
                    (c, (hi.saturating_sub(lo)) as u32)
                })
                .max_by_key(|(_, s)| *s)
                .unwrap_or((0, 0))
        };
        let Some((i, channel)) = boxes
            .iter()
            .enumerate()
            .map(|(i, b)| (i, spread(b), b.len()))
            .filter(|(_, (_, s), len)| *s > 0 && *len > 1)
            .max_by_key(|(_, (_, s), len)| *s as u64 * (*len as f64).sqrt() as u64)
            .map(|(i, (c, _), _)| (i, c))
        else {
            break;
        };
        let mut b = boxes.swap_remove(i);
        b.sort_unstable_by_key(|p| p[channel]);
        let rest = b.split_off(b.len() / 2);
        boxes.push(b);
        boxes.push(rest);
    }
    boxes
        .iter()
        .map(|b| std::array::from_fn(|c| (b.iter().map(|p| p[c] as u64).sum::<u64>() / b.len() as u64) as u8))
        .collect()
}

/// Three colours a cover is known by: the strongest, then the strongest unlike those before.
fn art_colours(rgba: &[u8]) -> [Rgb; 3] {
    let mut bins: HashMap<[u8; 3], (f32, [f32; 3], f32)> = HashMap::new();
    for p in rgba.as_chunks::<4>().0.iter().filter(|p| p[3] > 127) {
        let c = [p[0], p[1], p[2]];
        let (hi, lo) = (*c.iter().max().unwrap() as f32, *c.iter().min().unwrap() as f32);
        // Vivid colours speak for a cover more than its greys do.
        let weight = 0.15 + (hi - lo) / 255.0 + if (40.0..235.0).contains(&hi) { 0.1 } else { 0.0 };
        let bin = bins.entry(c.map(|v| v >> 5)).or_insert((0.0, [0.0; 3], 0.0));
        bin.0 += weight;
        bin.2 += 1.0;
        for (sum, v) in bin.1.iter_mut().zip(c) {
            *sum += v as f32;
        }
    }
    let mut ranked: Vec<(f32, Rgb)> = bins.into_values().map(|(w, sum, n)| (w, sum.map(|v| (v / n) as u8))).collect();
    ranked.sort_by(|a, b| b.0.total_cmp(&a.0).then(a.1.cmp(&b.1)));
    let mut out: Vec<Rgb> = Vec::new();
    for apart in [90, 40, 0] {
        for (_, c) in &ranked {
            let unlike = |o: &Rgb| o.iter().zip(c).map(|(a, b)| a.abs_diff(*b) as u32).sum::<u32>() > apart;
            if out.len() < 3 && out.iter().all(unlike) {
                out.push(*c);
            }
        }
    }
    std::array::from_fn(|i| out.get(i).or(out.first()).copied().unwrap_or(NO_ART[i]))
}

// -- previews ----------------------------------------------------------------------------------------

/// The most bytes a preview may be: the service takes one message of about a megabyte, as base64.
const MOST_SENT: usize = 700_000;

/// RGB pixels as a PNG small enough to send, at half the size (and half again) if it has to be.
pub fn small_png(px: Vec<u8>, w: u32, h: u32) -> Result<Vec<u8>, String> {
    let mut img = image::RgbImage::from_raw(w, h, px).ok_or("no picture")?;
    loop {
        let out = png(img.as_raw(), img.width(), img.height())?;
        if out.len() <= MOST_SENT {
            return Ok(out);
        }
        img = image::imageops::thumbnail(&img, (img.width() / 2).max(1), (img.height() / 2).max(1));
    }
}

/// RGB pixels as a PNG.
fn png(px: &[u8], w: u32, h: u32) -> Result<Vec<u8>, String> {
    use image::ImageEncoder;
    let mut out = Vec::new();
    image::codecs::png::PngEncoder::new(&mut out)
        .write_image(px, w, h, image::ExtendedColorType::Rgb8)
        .map_err(|e| e.to_string())?;
    Ok(out)
}

/// Hermes's `preview_scene`: the scene at each of `at`, side by side, as a PNG, with boxes where the
/// clock and the widgets go (`boxes`: each a name and x, y, w, h as shares of the screen). A drawn
/// stand-in takes the cover's place, so a preview never says what the owner listens to.
pub fn preview(
    v: &Value,
    at: &[f64],
    screen: (f32, f32),
    boxes: &[(&str, [f32; 4])],
    depth16: bool,
    fetch: impl Fn(&str) -> Result<Vec<u8>, String>,
) -> Result<Vec<u8>, String> {
    let spec = Spec::parse(v)?;
    let art = Some(Art { title: "Song title".into(), by: "Artist".into(), cover: Some(String::new()), restyle: true });
    let mut r = Renderer::new(&spec, &art, depth16, |p| if p.is_empty() { stand_in() } else { fetch(p) });
    let words = Words {
        time: "09:41".into(),
        day: "Thursday".into(),
        date: "24 December".into(),
        title: "Song title".into(),
        by: "Artist".into(),
    };
    let mut program = match spec.program() {
        Some(code) => Some(crate::program::Program::start(code, r.w, r.h)?),
        None => None,
    };
    // The part of the canvas the screen shows: it covers the screen, so one pair of edges may be cut.
    let k = (screen.0 / r.w as f32).max(screen.1 / r.h as f32);
    let (vw, vh) = ((screen.0 / k).round().max(1.0) as u32, (screen.1 / k).round().max(1.0) as u32);
    let (vw, vh) = (vw.min(r.w), vh.min(r.h));
    let (ox, oy) = ((r.w - vw) / 2, (r.h - vh) / 2);
    let n = at.len().max(1) as u32;
    let up = (1280 / ((vw + 4) * n)).clamp(1, 4);
    let (fw, fh) = (vw * up, vh * up);
    let (pw, ph) = (n * fw + (n - 1) * 4, fh);
    let mut out = vec![128u8; (pw * ph * 3) as usize];
    let mut order: Vec<usize> = (0..at.len()).collect();
    order.sort_by(|a, b| at[*a].total_cmp(&at[*b]));
    let (mut last, began) = (0u64, std::time::Instant::now());
    for i in order {
        let picture = match program.as_mut() {
            Some(p) => {
                // As it would have run, or its last second for a time far in.
                let to = (at[i] * r.fps as f64).round() as u64;
                let mut frame = Vec::new();
                if began.elapsed().as_secs() >= 8 {
                    return Err(
                        "The program is slow, so the preview took too long. Draw less, or ask for one time.".into()
                    );
                }
                for f in last.max(to.saturating_sub(r.fps as u64))..=to {
                    frame = p.wait(f as f64 / r.fps as f64, f)?;
                }
                last = to + 1;
                Some(frame)
            }
            None => None,
        };
        let px = r.frame(at[i], &words, picture.as_deref()).to_vec();
        let left = i as u32 * (fw + 4);
        for y in 0..fh {
            for x in 0..fw {
                let from = (((y / up + oy) * r.w + x / up + ox) * 3) as usize;
                let to = ((y * pw + left + x) * 3) as usize;
                out[to..to + 3].copy_from_slice(&px[from..from + 3]);
            }
        }
        let mut c = Canvas { px: &mut out, w: pw as i32, h: ph as i32 };
        for (name, [bx, by, bw, bh]) in boxes {
            let (x0, y0) = (left as i32 + (bx * fw as f32) as i32, (by * fh as f32) as i32);
            let (x1, y1) = (x0 + (bw * fw as f32) as i32 - 1, y0 + (bh * fh as f32) as i32 - 1);
            for (ax, ay, zx, zy) in [(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1), (x1, y0, x1, y1)] {
                c.line(ax as f32, ay as f32, zx as f32, zy as f32, [255, 255, 255], 0.6);
            }
            c.text(name, x0 + 3, y0 + 3, 1, [255, 255, 255], 0.9);
        }
    }
    let png = png(&out, pw, ph)?;
    if png.len() > MOST_SENT {
        return Err("The preview was too big to send. Ask for fewer times at once.".into());
    }
    Ok(png)
}

/// A made-up cover: a sun over hills.
fn stand_in() -> Result<Vec<u8>, String> {
    let img = image::RgbImage::from_fn(96, 96, |x, y| {
        let (fx, fy) = (x as f32, y as f32);
        let sun = (fx - 48.0).powi(2) + (fy - 38.0).powi(2) < 420.0;
        let hill = fy > 66.0 + 8.0 * (fx / 14.0).sin();
        image::Rgb(match (hill, sun) {
            (true, _) => [32, 60, 92],
            (_, true) => [250, 206, 92],
            _ => [214 - y as u8, 84 + y as u8 / 2, 110],
        })
    });
    let mut out = std::io::Cursor::new(Vec::new());
    image::DynamicImage::ImageRgb8(img).write_to(&mut out, image::ImageFormat::Png).map_err(|e| e.to_string())?;
    Ok(out.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn scene(layers: Value) -> Renderer {
        let v = json!({"name": "t", "canvas": [32, 24], "fps": 10, "background": "#000000",
            "palette": {"r": "#ff0000", "a": "art"},
            "sprites": {"dot": {"frames": [["r."], [".r"]], "fps": 1}, "one": {"frames": [["r"]], "fps": 0}},
            "layers": layers});
        Renderer::new(&Spec::parse(&v).unwrap(), &None, false, |_| Err("none".into()))
    }

    fn at(px: &[u8], x: usize, y: usize) -> Rgb {
        let i = (y * 32 + x) * 3;
        [px[i], px[i + 1], px[i + 2]]
    }

    #[test]
    fn sprites_animate_scale_and_tile() {
        let mut r = scene(json!([{"type": "sprite", "sprite": "dot", "x": 4, "y": 2, "scale": 2}]));
        assert!(r.animated());
        let w = Words::default();
        let a = r.frame(0.0, &w, None).to_vec();
        assert_eq!((at(&a, 4, 2), at(&a, 5, 3), at(&a, 6, 2)), ([255, 0, 0], [255, 0, 0], [0, 0, 0]));
        let b = r.frame(1.0, &w, None).to_vec();
        assert_eq!((at(&b, 4, 2), at(&b, 6, 2)), ([0, 0, 0], [255, 0, 0]));
        // Tiled one way, every other pixel of the row is lit, and it scrolls round for ever.
        let mut r = scene(json!([{"type": "sprite", "sprite": "one", "tile": "both", "scroll": {"x": -3}}]));
        assert!(r.frame(500.0, &w, None).as_chunks::<3>().0.iter().all(|p| *p == [255, 0, 0]));
    }

    #[test]
    fn what_stands_still_is_drawn_once_and_the_order_is_kept() {
        let mut r = scene(json!([
            {"type": "rect", "w": 32, "h": 24, "colour": "#0000ff"},
            {"type": "circle", "r": 3, "colour": "#00ff00", "x": 10, "y": 10,
             "move": {"keys": [{"t": 0}, {"t": 2, "x": 10}], "loop": "once"}},
            {"type": "rect", "w": 32, "h": 2, "colour": "#ffffff", "opacity": 0.5}]));
        assert_eq!(r.still, 1);
        let w = Words::default();
        let a = r.frame(0.0, &w, None).to_vec();
        assert_eq!((at(&a, 10, 10), at(&a, 20, 10)), ([0, 255, 0], [0, 0, 255]));
        assert_eq!(at(&a, 0, 0), [128, 128, 255]);
        let b = r.frame(99.0, &w, None).to_vec();
        assert_eq!((at(&b, 10, 10), at(&b, 20, 10)), ([0, 0, 255], [0, 255, 0]));
    }

    #[test]
    fn words_change_a_still_scene() {
        let mut r = scene(json!([{"type": "text", "text": "{time}", "colour": "#ffffff"}]));
        assert!(!r.animated());
        let a = r.frame(0.0, &Words { time: "1".into(), ..Default::default() }, None).to_vec();
        let b = r.frame(0.0, &Words { time: "8".into(), ..Default::default() }, None).to_vec();
        assert!(a != b && a.contains(&255));
    }

    /// Numbers no scene the service passed would have still draw, or draw nothing: never a panic.
    #[test]
    fn nothing_in_a_scene_can_stop_the_screen() {
        let far = json!({"keys": [{"t": 0, "x": -4096}, {"t": 0, "x": 1e30, "opacity": 9}], "loop": "bounce"});
        let mut layers = vec![
            json!({"type": "gradient", "w": 4096, "h": 1, "colours": ["#000000", "art3"], "bands": 1, "dither": true}),
            json!({"type": "gradient", "w": 0, "h": -4, "colours": ["#000000"], "direction": "out"}),
            json!({"type": "rect", "w": 4096, "h": 4096, "colour": "?", "radius": 9999}),
            json!({"type": "circle", "r": 1e9, "colour": "#ffffff"}),
            json!({"type": "line", "x2": 4096, "y2": -4096, "colour": "#ffffff"}),
            json!({"type": "sprite", "sprite": "dot", "scale": 99, "tile": "both", "scroll": {"x": 400, "y": -400}}),
            json!({"type": "sprite", "sprite": "missing"}),
            json!({"type": "picture", "from": "gone", "w": 1, "h": 1}),
            json!({"type": "picture", "from": "art", "w": 4096, "h": 4096, "dim": 7}),
            json!({"type": "text", "text": "é ☃ \u{2019}", "size": 99, "colour": "art2", "align": "right"}),
        ];
        for kind in ["snow", "rain", "stars", "fireflies", "bubbles", "dust", "?"] {
            layers.push(json!({"type": "particles", "kind": kind, "count": 4000000, "colours": ["#ffffff"],
                               "speed": 1e9, "size": 900}));
        }
        for l in &mut layers {
            l["move"] = far.clone();
        }
        let mut r = scene(Value::Array(layers));
        for t in [0.0, 0.05, 1.0, 3599.0, 1e12, -5.0] {
            r.frame(t, &Words::default(), Some(&[1, 2, 3]));
        }
    }

    #[test]
    fn a_cover_gives_its_colours_and_becomes_pixel_art() {
        let cover = stand_in().unwrap();
        let v = json!({"canvas": [32, 24], "fps": 5, "background": "art", "layers": [
            {"type": "picture", "from": "art", "w": 32, "h": 24, "pixels": 8, "palette": "gameboy"}]});
        let spec = Spec::parse(&v).unwrap();
        assert!(spec.follows_music());
        let art = |restyle| Some(Art { cover: Some("/art/now".into()), restyle, ..Default::default() });
        let mut r = Renderer::new(&spec, &art(true), false, |_| Ok(cover.clone()));
        assert!(r.art != NO_ART);
        let px = r.frame(0.0, &Words::default(), None).to_vec();
        assert!(px.as_chunks::<3>().0.iter().all(|p| GAMEBOY.contains(p)));
        assert_eq!(at(&px, 0, 0), at(&px, 7, 7)); // one block
                                                  // One that must not be altered (Spotify's) lends only its colours.
        let mut r = Renderer::new(&spec, &art(false), false, |_| Ok(cover.clone()));
        assert!(r.pictures.is_empty());
        assert!(!GAMEBOY.contains(&at(r.frame(0.0, &Words::default(), None), 0, 0)));
    }

    #[test]
    fn a_preview_is_a_picture_of_each_time_asked_for() {
        let v = json!({"canvas": [160, 120], "fps": 5, "background": "#102030", "layers": [
            {"type": "particles", "kind": "snow", "count": 50, "colours": ["#ffffff"]}]});
        let boxes = [("clock", [0.0, 0.0, 0.5, 1.0])];
        let png = preview(&v, &[0.0, 2.0], (320.0, 240.0), &boxes, true, |_| Err("none".into())).unwrap();
        let img = image::load_from_memory(&png).unwrap();
        assert_eq!((img.width(), img.height()), (2 * 480 + 4, 360));
    }

    fn plain(rgb: Rgb) -> Vec<u8> {
        let img = image::RgbImage::from_pixel(8, 8, image::Rgb(rgb));
        let mut out = std::io::Cursor::new(Vec::new());
        img.write_to(&mut out, image::ImageFormat::Png).unwrap();
        out.into_inner()
    }

    #[test]
    fn words_read_over_any_picture_behind_the_chat() {
        for (bg, words) in [([0, 0, 0], [0xaa, 0xb0, 0xd6]), ([0xf4, 0xf5, 0xfb], [0x46, 0x4c, 0x76])] {
            for picture in [[255, 255, 255], [0, 0, 0], [255, 230, 0], [20, 60, 200]] {
                for dim in [0.0, 0.6, 1.0] {
                    let v = json!({"dim": dim});
                    let px = backdrop(&v, &plain(picture), 32, 24, bg, words, true).unwrap();
                    assert_eq!(px.len(), 32 * 24 * 3);
                    let worst = px.as_chunks::<3>().0.iter().map(|p| contrast(*p, words)).fold(99.0, f32::min);
                    assert!(worst > 4.2, "{picture:?} at {dim} behind {words:?}: {worst}");
                    // dithering moves a pixel a little
                }
            }
        }
        // What does not fill the page leaves the page's colour.
        let px = backdrop(&json!({"fit": "contain"}), &plain([255, 0, 0]), 64, 16, [1, 2, 3], [255, 255, 255], false)
            .unwrap();
        assert_eq!(&px[..3], &[1, 2, 3]);
    }
}
