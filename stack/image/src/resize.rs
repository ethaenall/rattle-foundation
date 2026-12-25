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

use std::sync::LazyLock;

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
pub(crate) fn exact_srgb(linear: f32) -> u8 {
    let l = linear.clamp(0.0, 1.0) as f64;
    let c = if l <= 0.003_130_8 { l * 12.92 } else { 1.055 * l.powf(1.0 / 2.4) - 0.055 };
    (c * 255.0).round().clamp(0.0, 255.0) as u8
}

/// `exact_srgb` without the power for each pixel: for each byte from 1 up, the
/// least light that gives it.
pub(crate) struct Srgb {
    least: [f32; 256],
    /// The byte of the light `i / STEPS`, for each `i`. The curve rises by less
    /// than a byte in `1 / STEPS`, so a light up to the next one has this byte or
    /// the one after.
    first: Vec<u8>,
}

const STEPS: usize = 4096;

/// Made once: it takes about as many powers as a picture of 64 by 64 pixels has samples.
static SRGB: LazyLock<Srgb> = LazyLock::new(Srgb::new);

impl Srgb {
    pub(crate) fn new() -> Srgb {
        let mut least = [0f32; 256];
        for (byte, slot) in least.iter_mut().enumerate().skip(1) {
            // Floats from 0 up are in the order of their bits.
            let (mut below, mut from) = (0u32, 1f32.to_bits());
            while from - below > 1 {
                let middle = below + (from - below) / 2;
                if exact_srgb(f32::from_bits(middle)) as usize >= byte { from = middle } else { below = middle }
            }
            *slot = f32::from_bits(from);
        }
        Srgb { least, first: (0..=STEPS).map(|i| exact_srgb(i as f32 / STEPS as f32)).collect() }
    }

    /// `exact_srgb(light)`, for a light from 0 to 1.
    pub(crate) fn byte(&self, light: f32) -> u8 {
        let first = self.first[(light * STEPS as f32) as usize];
        if first < 255 && light >= self.least[first as usize + 1] { first + 1 } else { first }
    }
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
        let wide = pass_across(&light, w, &across, nw);
        finish_down(&wide, nw, &down, &mut pixels);
    } else {
        let high = pass_down(&light, w, &down, nh);
        finish_across(&high, w, &across, &mut pixels);
    }
    Image::new(width, height, pixels).map(|resized| resized.with_icc(image.icc().map(<[u8]>::to_vec)))
}

/// Each row of `from` (`w` pixels of four floats) averaged along the row to `nw` pixels. The sum for a sample
/// runs over the same pixels in the same order whichever way the picture is walked.
fn pass_across(from: &[f32], w: usize, taps: &Taps, nw: usize) -> Vec<f32> {
    let mut out = vec![0f32; from.len() / w * nw];
    for (row, line) in from.chunks_exact(w * 4).zip(out.chunks_exact_mut(nw * 4)) {
        across_row(row, taps, line);
    }
    out
}

/// One row of `pass_across`: `line` holds one sample of four floats for each of the `taps`.
fn across_row(row: &[f32], taps: &Taps, line: &mut [f32]) {
    for ((out, &first), weights) in line.chunks_exact_mut(4).zip(&taps.first).zip(&taps.weights) {
        let mut sum = [0f32; 4];
        for (p, weight) in row[first * 4..].chunks_exact(4).zip(weights) {
            for c in 0..4 {
                sum[c] += p[c] * weight;
            }
        }
        out.copy_from_slice(&sum);
    }
}

/// The columns of `from` (rows of `w` pixels) averaged down to `nh` rows, whole rows at a time in the order they
/// lie in memory.
fn pass_down(from: &[f32], w: usize, taps: &Taps, nh: usize) -> Vec<f32> {
    let mut out = vec![0f32; nh * w * 4];
    for (y, line) in out.chunks_exact_mut(w * 4).enumerate() {
        down_row(from, w, taps, y, line);
    }
    out
}

/// Row `y` of `pass_down`, summed into `line`, which holds zeros or is overwritten.
fn down_row(from: &[f32], w: usize, taps: &Taps, y: usize, line: &mut [f32]) {
    line.fill(0.0);
    for (row, weight) in from[taps.first[y] * w * 4..].chunks_exact(w * 4).zip(&taps.weights[y]) {
        for (sum, value) in line.iter_mut().zip(row) {
            *sum += value * weight;
        }
    }
}

/// The last pass, down, to bytes: one row of floats in between at a time.
fn finish_down(from: &[f32], w: usize, taps: &Taps, pixels: &mut Vec<u8>) {
    let srgb = &*SRGB;
    let mut line = vec![0f32; w * 4];
    for y in 0..taps.first.len() {
        down_row(from, w, taps, y, &mut line);
        pixels.extend(line.chunks_exact(4).flat_map(|sum| to_pixel(srgb, [sum[0], sum[1], sum[2], sum[3]])));
    }
}

/// The last pass, across, to bytes: one row of floats in between at a time.
fn finish_across(from: &[f32], w: usize, taps: &Taps, pixels: &mut Vec<u8>) {
    let srgb = &*SRGB;
    let mut line = vec![0f32; taps.first.len() * 4];
    for row in from.chunks_exact(w * 4) {
        across_row(row, taps, &mut line);
        pixels.extend(line.chunks_exact(4).flat_map(|sum| to_pixel(srgb, [sum[0], sum[1], sum[2], sum[3]])));
    }
}

/// Linear light, weighted by its alpha, as a pixel.
fn to_pixel(srgb: &Srgb, sum: [f32; 4]) -> [u8; 4] {
    // The filter's negative lobes can overshoot: alpha stays in 0..1
    // and colour in 0..alpha.
    let a = sum[3].clamp(0.0, 1.0);
    let alpha = (a * 255.0).round() as u8;
    if alpha == 0 {
        return [0, 0, 0, 0];
    }
    let mut out = [0, 0, 0, alpha];
    for c in 0..3 {
        out[c] = srgb.byte(sum[c].clamp(0.0, a) / a);
    }
    out
}

/// The height that keeps `image`'s shape at `width`: rounded, at least 1. (Of a very
/// narrow picture it can be more than [`resize`] takes.)
pub fn height_for(image: &Image, width: u32) -> u32 {
    let h = (image.height() as u64 * width as u64 + image.width() as u64 / 2) / image.width() as u64;
    h.clamp(1, u32::MAX as u64) as u32
}
