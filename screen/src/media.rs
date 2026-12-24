// SPDX-License-Identifier: GPL-3.0-only
//! Pictures: fetched from the service, decoded under limits, scaled once to the size they are
//! shown at, dithered for 16-bit panels, and kept in a small cache.

use crate::dither;
use crate::link::{self, Endpoint};
use image::imageops::FilterType;
use std::collections::HashMap;
use std::io::Cursor;

/// The most a picture's bytes may be (the service's proxy caps remote ones at 10 MB too).
pub const MAX_BYTES: usize = 12 * 1024 * 1024;
/// The most pixels on a side, and the most memory one decode may take.
const MAX_SIDE: u32 = 8192;
const MAX_DECODE: u64 = 64 * 1024 * 1024;

/// A picture ready for the screen: RGBA, already at the size it is drawn.
#[derive(Clone)]
pub struct Picture {
    pub width: u32,
    pub height: u32,
    pub rgba: Vec<u8>,
}

/// Where a picture comes from, on the service.
pub fn source_path(url: &str) -> Option<String> {
    if ["/media/", "/avatar/", "/proxy/image?", "/art/", "/scene/picture/"].iter().any(|p| url.starts_with(p)) {
        Some(url.to_string())
    } else if url.starts_with("https://") || url.starts_with("http://") {
        Some(format!("/proxy/image?url={}", percent(url)))
    } else {
        None // nothing else is ever fetched
    }
}

fn percent(text: &str) -> String {
    text.bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => (b as char).to_string(),
            _ => format!("%{b:02X}"),
        })
        .collect()
}

/// Fetches, decodes and scales one picture to fit `max_w` by `max_h` physical pixels, never
/// enlarging it past twice its own size. `cover` fills the box instead (avatars).
pub fn load(ep: &Endpoint, url: &str, max_w: u32, max_h: u32, cover: bool, depth16: bool) -> Result<Picture, String> {
    let path = source_path(url).ok_or("not a picture the desk fetches")?;
    let bytes = link::get(ep, &path, MAX_BYTES)?;
    prepare(&bytes, max_w, max_h, cover, depth16)
}

pub fn prepare(bytes: &[u8], max_w: u32, max_h: u32, cover: bool, depth16: bool) -> Result<Picture, String> {
    let mut reader = image::ImageReader::new(Cursor::new(bytes)).with_guessed_format().map_err(|e| e.to_string())?;
    let mut limits = image::Limits::default();
    limits.max_image_width = Some(MAX_SIDE);
    limits.max_image_height = Some(MAX_SIDE);
    limits.max_alloc = Some(MAX_DECODE);
    reader.limits(limits);
    let mut decoder = reader.into_decoder().map_err(|e| e.to_string())?;
    use image::ImageDecoder;
    let orientation = decoder.orientation().unwrap_or(image::metadata::Orientation::NoTransforms);
    let mut img = image::DynamicImage::from_decoder(decoder).map_err(|e| e.to_string())?;
    img.apply_orientation(orientation);
    let (w, h) = (img.width().max(1), img.height().max(1));
    let (tw, th) = if cover {
        (max_w, max_h)
    } else {
        let s = (max_w as f32 / w as f32).min(max_h as f32 / h as f32).min(2.0);
        (((w as f32 * s).round() as u32).max(1), ((h as f32 * s).round() as u32).max(1))
    };
    let scaled = if cover {
        img.resize_to_fill(tw, th, FilterType::Lanczos3)
    } else if (tw, th) == (w, h) {
        img
    } else {
        img.resize_exact(tw, th, FilterType::Lanczos3)
    };
    let mut rgba = scaled.to_rgba8();
    if depth16 {
        dither::rgba_in_place(&mut rgba, tw);
    }
    Ok(Picture { width: rgba.width(), height: rgba.height(), rgba: rgba.into_raw() })
}

/// Scaled pictures by source and width, with a byte budget; the least recently used go first.
/// Generic so the screen can keep them as ready-made Slint images.
pub struct Cache<T: Clone> {
    budget: usize,
    used: usize,
    tick: u64,
    items: HashMap<(String, u32), (u64, usize, T)>,
}

impl<T: Clone> Cache<T> {
    pub fn new(budget: usize) -> Self {
        Cache { budget, used: 0, tick: 0, items: HashMap::new() }
    }

    pub fn get(&mut self, url: &str, width: u32) -> Option<T> {
        self.tick += 1;
        let tick = self.tick;
        let item = self.items.get_mut(&(url.to_string(), width))?;
        item.0 = tick;
        Some(item.2.clone())
    }

    /// Keeps `value`, which takes `bytes` of memory.
    pub fn put(&mut self, url: &str, width: u32, value: T, bytes: usize) {
        self.tick += 1;
        self.used += bytes;
        if let Some((_, old, _)) = self.items.insert((url.to_string(), width), (self.tick, bytes, value)) {
            self.used -= old;
        }
        while self.used > self.budget && self.items.len() > 1 {
            let oldest = self.items.iter().min_by_key(|(_, (t, _, _))| *t).map(|(k, _)| k.clone()).unwrap();
            if let Some((_, b, _)) = self.items.remove(&oldest) {
                self.used -= b;
            }
        }
    }

    pub fn used(&self) -> usize {
        self.used
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn png(w: u32, h: u32) -> Vec<u8> {
        let img =
            image::RgbaImage::from_fn(w, h, |x, y| image::Rgba([(x * 255 / w) as u8, (y * 255 / h) as u8, 128, 255]));
        let mut out = Vec::new();
        image::DynamicImage::ImageRgba8(img).write_to(&mut Cursor::new(&mut out), image::ImageFormat::Png).unwrap();
        out
    }

    #[test]
    fn pictures_are_scaled_once_to_fit_and_keep_their_shape() {
        let p = prepare(&png(1600, 900), 296, 144, false, false).unwrap();
        assert_eq!((p.width, p.height), (256, 144));
        // Never enlarged past twice its size.
        let small = prepare(&png(40, 20), 296, 144, false, false).unwrap();
        assert_eq!((small.width, small.height), (80, 40));
        // An avatar fills its square.
        let a = prepare(&png(300, 200), 52, 52, true, true).unwrap();
        assert_eq!((a.width, a.height), (52, 52));
    }

    #[test]
    fn anything_that_is_not_a_picture_is_refused() {
        assert!(prepare(b"<svg xmlns='http://www.w3.org/2000/svg'/>", 100, 100, false, false).is_err());
        assert!(prepare(b"not a picture", 100, 100, false, false).is_err());
    }

    #[test]
    fn only_the_service_is_asked_for_pictures() {
        assert_eq!(source_path("/media/abc").as_deref(), Some("/media/abc"));
        assert_eq!(
            source_path("https://example.com/a b.png").as_deref(),
            Some("/proxy/image?url=https%3A%2F%2Fexample.com%2Fa%20b.png")
        );
        assert_eq!(source_path("file:///etc/passwd"), None);
        assert_eq!(source_path("//evil.example/x.png"), None);
    }

    #[test]
    fn the_cache_keeps_to_its_budget() {
        let pic = |n: usize| Picture { width: 1, height: 1, rgba: vec![0; n] };
        let mut c = Cache::new(1000);
        c.put("a", 10, pic(400), 400);
        c.put("b", 10, pic(400), 400);
        assert!(c.get("a", 10).is_some()); // a is now the most recent
        c.put("c", 10, pic(400), 400);
        assert!(c.used() <= 1000);
        assert!(c.get("b", 10).is_none(), "the least recently used went");
        assert!(c.get("a", 10).is_some() && c.get("c", 10).is_some());
    }
}
