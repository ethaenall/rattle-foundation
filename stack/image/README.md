# image

PNG and JPEG read and written, and pictures made smaller, in plain Rust, for the asset pipeline ([`assets`](../assets/README.md)). Tracking: [#40](https://github.com/rattle-foundation/rattle/issues/40).

```rust
let (format, picture) = image::decode(&std::fs::read("photo.jpg")?)?;
let width = picture.width().min(800);
// `None` if the new size is over `MAX_PIXELS`, which no picture made smaller in proportion is.
let small = image::resize(&picture, width, image::resize::height_for(&picture, width)).unwrap();
let bytes = match format {
    image::Format::Jpeg => image::jpeg::encode(&small, 82).unwrap(),
    image::Format::Png => image::png::encode(&small),
};
```

| Module | Function | Notes |
|---|---|---|
| (root) | `Image`, `decode(bytes)`, `Format::of(bytes)` | 8-bit RGBA, colour not multiplied by alpha, with the file's ICC profile; at most `MAX_PIXELS` (8192 × 8192) |
| `png` | `decode(bytes)`, `encode(&Image)` | Every colour type, bit depth and interlacing; writes the smallest of grey, colour and a palette of 1 to 8 bits; with an ICC profile, only the layouts that go with its space |
| `jpeg` | `decode(bytes)`, `encode(&Image, quality)` | Baseline, extended and progressive with Huffman codes; writes baseline 4:2:0 with tables made for each picture; the scans of all of a file together may do the work of 32 passes over the blocks of the largest picture, a scan that refines counting up to four times, so a progressive picture of four components near `MAX_PIXELS` is refused as having too many scans |
| `resize` | `resize(&Image, width, height)`, `height_for(&Image, width)` | Lanczos with three lobes, in linear light, colour weighted by alpha |

## What it promises

- **Reading matches other decoders.** A JPEG reads as libjpeg-turbo reads it (Pillow, and most browsers): the same integer inverse DCT, the same smooth upsampling of half-size chroma, the same YCbCr to RGB. A PNG reads exactly, with 16-bit samples rounded to the nearest 8-bit value.
- **Writing keeps the picture.** A PNG reads back as exactly the pixels given. A JPEG is written as libjpeg writes it, step by step: Pillow with `optimize=True, subsampling=2` writes the same bytes.
- **Resizing works on light.** Pixels are averaged in linear light, with the colour weighted by its alpha: a black and white checkerboard becomes the grey it looks like (188 in sRGB, not 128), and a transparent pixel's colour never shows at the edge of an opaque one.
- **What would look different is refused.** A file that uses a part of its format not read here is `Unsupported`, so a caller can leave it as it is: an animated PNG (its other frames would be lost), a PNG whose colours are given by a gamma or primaries other than sRGB's with no `sRGB` or `iCCP` chunk, a CMYK JPEG, arithmetic coding, 12-bit and lossless JPEG.
- **A damaged file is an error, never a panic.** Truncated and changed files, a picture larger than `MAX_PIXELS` (refused before its pixels take memory), and a small zlib stream that would inflate past the picture's size are all errors.
- **The same input gives the same bytes**, so a resized picture's hashed name in `assets` changes only when its source does.

A JPEG's EXIF orientation is applied when it is read, so a picture is upright as a browser shows it, and the files written carry no EXIF. The ICC profile is kept from the file read to the file written, so a Display P3 photo stays Display P3; resizing treats the numbers with sRGB's curve, which is also Display P3's.

## What it does not do

- **AVIF and WebP**: the next step. An AV1 encoder is its own large piece of work.
- **GIF**, and the other frames of an animated PNG.
- **Colour conversion** between profiles: a profile is carried, not applied.
- **16-bit output**: 16-bit PNGs are read as 8 bits.
- **The smallest PNG**: the DEFLATE encoder of `compress` writes only the fixed Huffman codes, so PNGs come out larger than zlib's would. Picking the layout makes up for much of it: over the 60 pictures of `test.py` (seed 323) they come to 490 KB, Pillow's `optimize=True` to 524 KB; with another seed, 584 KB to 582 KB.

## Tests

`stack/test.sh image`: fixed files from other encoders (Pillow, ImageMagick) in every PNG layout and the JPEG layouts above, with the pixels Pillow and ImageMagick read from them; round trips; the layout PNG writing picks; colour chunks; damaged, truncated and mutated files; and resizing (linear light, alpha, flat pictures, gradients). `jpeg_fixtures.py` and `png_fixtures.py` write the fixtures into the tests.

`python3 -B stack/image/test.py` (Pillow and ImageMagick) reads 200 random JPEGs and 200 random PNGs of every kind with this crate and with Pillow or ImageMagick, and compares every pixel; it also has Pillow read back 40 JPEGs and 60 PNGs written here, and compares 30 resized pictures with Pillow's Lanczos filter run in linear light on colour multiplied by alpha (NumPy). On the last run every JPEG read identical to Pillow, every JPEG written was byte for byte Pillow's, every PNG read exactly as the others read it, and no resized pixel was more than 1 from the reference.
