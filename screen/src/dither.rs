// SPDX-License-Identifier: GPL-3.0-only
//! Ordered dithering onto the RGB565 grid, for 16-bit panels.
//!
//! A 4x4 Bayer threshold spreads the rounding error of each channel across neighbouring pixels,
//! so photos and the soft state light do not band into visible steps. The result is expanded back
//! to 8 bits per channel exactly as RGB565 is read (the top bits repeated), so the renderer's own
//! conversion to RGB565 loses nothing more.

const BAYER: [[f32; 4]; 4] =
    [[0.0, 8.0, 2.0, 10.0], [12.0, 4.0, 14.0, 6.0], [3.0, 11.0, 1.0, 9.0], [15.0, 7.0, 13.0, 5.0]];

fn level(v: f32, bits: u32, threshold: f32) -> u8 {
    let max = ((1u32 << bits) - 1) as f32;
    let scaled = (v.clamp(0.0, 255.0) / 255.0) * max;
    let q = (scaled + threshold).floor().clamp(0.0, max) as u32;
    // Expand: 5 bits abcde -> abcdeabc, 6 bits abcdef -> abcdefab
    ((q << (8 - bits)) | (q >> (2 * bits - 8))) as u8
}

/// One pixel, dithered at (x, y).
pub fn to565(r: f32, g: f32, b: f32, x: u32, y: u32) -> (u8, u8, u8) {
    let t = (BAYER[(y & 3) as usize][(x & 3) as usize] + 0.5) / 16.0;
    (level(r, 5, t), level(g, 6, t), level(b, 5, t))
}

/// Dithers an RGBA picture in place (alpha is kept; colour is dithered as it is).
pub fn rgba_in_place(pixels: &mut [u8], width: u32) {
    for (i, px) in pixels.as_chunks_mut::<4>().0.iter_mut().enumerate() {
        let (x, y) = (i as u32 % width, i as u32 / width);
        let (r, g, b) = to565(px[0] as f32, px[1] as f32, px[2] as f32, x, y);
        px[0] = r;
        px[1] = g;
        px[2] = b;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn black_and_white_stay_exact() {
        for (x, y) in [(0, 0), (1, 2), (3, 3)] {
            assert_eq!(to565(0.0, 0.0, 0.0, x, y), (0, 0, 0));
            assert_eq!(to565(255.0, 255.0, 255.0, x, y), (255, 255, 255));
        }
    }

    #[test]
    fn a_shade_between_two_levels_is_spread_between_them() {
        // Halfway between two 5-bit red levels: the 4x4 tile holds both, about half each.
        let lo = level(16.0 * 255.0 / 31.0, 5, 0.0);
        let hi = level(17.0 * 255.0 / 31.0, 5, 0.0);
        let mid = 16.5 * 255.0 / 31.0;
        let mut counts = (0, 0);
        for y in 0..4 {
            for x in 0..4 {
                let (r, _, _) = to565(mid, 0.0, 0.0, x, y);
                if r == lo {
                    counts.0 += 1
                } else if r == hi {
                    counts.1 += 1
                } else {
                    panic!("{r} is neither {lo} nor {hi}")
                }
            }
        }
        assert_eq!(counts, (8, 8));
    }
}
