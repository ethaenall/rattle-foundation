//! Resampling: a picture made smaller (or larger) with a Lanczos filter of
//! three lobes, one direction at a time, in linear light with the colour
//! weighted by its alpha.
//!
//! Each output pixel is a weighted average of the input pixels under the
//! filter, which is stretched by the scale when making smaller so that every
//! input pixel counts. Averaging the sRGB numbers themselves would darken
//! (a black and white checkerboard would become 50% sRGB, which is 21%
//! light); averaging colour that is not weighted by alpha would let the
//! colour of transparent pixels bleed into the visible ones.

use crate::Image;

/// The filter's half width, in input pixels at scale 1.
const LOBES: f64 = 3.0;

/// The sRGB number of each 8-bit value as linear light, 0 to 1.
fn to_linear_table() -> [f32; 256] {
    let mut table = [0.0; 256];
    for (i, slot) in table.iter_mut().enumerate() {
        let c = i as f64 / 255.0;
        *slot = if c <= 0.04045 { c / 12.92 } else { ((c + 0.055) / 1.055).powf(2.4) } as f32;
    }
    table
}

/// Linear light, 0 to 1, as the nearest 8-bit sRGB value.
fn to_srgb(linear: f32) -> u8 {
    let l = linear.clamp(0.0, 1.0) as f64;
    let c = if l <= 0.003_130_8 { l * 12.92 } else { 1.055 * l.powf(1.0 / 2.4) - 0.055 };
    (c * 255.0).round().clamp(0.0, 255.0) as u8
}

fn sinc(x: f64) -> f64 {
    if x == 0.0 {
        1.0
    } else {
        let px = std::f64::consts::PI * x;
        px.sin() / px
    }
}

fn lanczos(x: f64) -> f64 {
    if x.abs() < LOBES { sinc(x) * sinc(x / LOBES) } else { 0.0 }
}

/// For each output position along one direction, the first input position
/// it reads and the weights of the input positions from there, summing to 1.
struct Taps {
    first: Vec<usize>,
    weights: Vec<Vec<f32>>,
}

fn taps(from: u32, to: u32) -> Taps {
    let scale = to as f64 / from as f64;
    // Making smaller stretches the filter over more input pixels.
    let stretch = if scale < 1.0 { 1.0 / scale } else { 1.0 };
    let reach = LOBES * stretch;
    let mut first = Vec::with_capacity(to as usize);
    let mut weights = Vec::with_capacity(to as usize);
    for out in 0..to {
        // The centre of the output pixel, in input pixel coordinates.
        let centre = (out as f64 + 0.5) / scale;
        let lo = ((centre - reach).floor().max(0.0)) as usize;
        let hi = ((centre + reach).ceil() as usize).min(from as usize);
        let mut row: Vec<f64> = (lo..hi).map(|i| lanczos((i as f64 + 0.5 - centre) / stretch)).collect();
        let sum: f64 = row.iter().sum();
        if sum.abs() < 1e-12 {
            // Cannot happen for a filter wider than a pixel; be safe anyway.
            row = vec![0.0; hi - lo];
            let nearest = (centre.floor() as usize).clamp(lo, hi - 1);
            row[nearest - lo] = 1.0;
        } else {
            for w in &mut row {
                *w /= sum;
            }
        }
        first.push(lo);
        weights.push(row.into_iter().map(|w| w as f32).collect());
    }
    Taps { first, weights }
}

/// `image` resampled to `width` × `height`, with its ICC profile kept.
/// The same size gives the same picture. `None` if the new size is 0 or
/// over `MAX_PIXELS`.
pub fn resize(image: &Image, width: u32, height: u32) -> Option<Image> {
    crate::check_size(width, height).ok()?;
    if width == image.width() && height == image.height() {
        return Some(image.clone());
    }
    let (w, h) = (image.width() as usize, image.height() as usize);
    let table = to_linear_table();
    // Linear light, colour multiplied by alpha, four floats a pixel.
    let mut light = Vec::with_capacity(w * h * 4);
    for p in image.pixels().chunks_exact(4) {
        let a = p[3] as f32 / 255.0;
        light.extend_from_slice(&[table[p[0] as usize] * a, table[p[1] as usize] * a, table[p[2] as usize] * a, a]);
    }
    let (across, down) = (taps(image.width(), width), taps(image.height(), height));
    let (nw, nh) = (width as usize, height as usize);
    let mut pixels = Vec::with_capacity(nw * nh * 4);
    // Across first, to the new width, then down; but a picture that gets wider goes down first if that leaves less
    // in between. The two sizes that can lie in between, multiplied, give the old size times the new one, so the
    // smaller never has more pixels than the larger of the two pictures.
    if nw <= w || nw as u64 * h as u64 <= w as u64 * nh as u64 {
        let mut wide = Vec::with_capacity(nw * h * 4);
        for y in 0..h {
            (0..nw).for_each(|x| wide.extend(average(&light, &across, x, y * w, 1)));
        }
        for y in 0..nh {
            (0..nw).for_each(|x| pixels.extend(to_pixel(average(&wide, &down, y, x, nw))));
        }
    } else {
        let mut high = Vec::with_capacity(w * nh * 4);
        for y in 0..nh {
            (0..w).for_each(|x| high.extend(average(&light, &down, y, x, w)));
        }
        for y in 0..nh {
            (0..nw).for_each(|x| pixels.extend(to_pixel(average(&high, &across, x, y * w, 1))));
        }
    }
    Image::new(width, height, pixels).map(|resized| resized.with_icc(image.icc().map(<[u8]>::to_vec)))
}

/// The average for output position `out` over the pixels of `from` that lie `step` apart from `start` on.
fn average(from: &[f32], taps: &Taps, out: usize, start: usize, step: usize) -> [f32; 4] {
    let mut sum = [0f32; 4];
    for (k, weight) in taps.weights[out].iter().enumerate() {
        let at = ((taps.first[out] + k) * step + start) * 4;
        for (c, slot) in sum.iter_mut().enumerate() {
            *slot += from[at + c] * weight;
        }
    }
    sum
}

/// Linear light, weighted by its alpha, as a pixel.
fn to_pixel(sum: [f32; 4]) -> [u8; 4] {
    // The filter's negative lobes can overshoot: alpha stays in 0..1
    // and colour in 0..alpha.
    let a = sum[3].clamp(0.0, 1.0);
    let alpha = (a * 255.0).round() as u8;
    if alpha == 0 {
        return [0, 0, 0, 0];
    }
    let mut out = [0, 0, 0, alpha];
    for c in 0..3 {
        out[c] = to_srgb(sum[c].clamp(0.0, a) / a);
    }
    out
}

/// The height that keeps `image`'s shape at `width`: rounded, at least 1. (Of a very
/// narrow picture it can be more than [`resize`] takes.)
pub fn height_for(image: &Image, width: u32) -> u32 {
    let h = (image.height() as u64 * width as u64 + image.width() as u64 / 2) / image.width() as u64;
    h.clamp(1, u32::MAX as u64) as u32
}
