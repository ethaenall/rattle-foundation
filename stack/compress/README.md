# compress

DEFLATE (RFC 1951), gzip (RFC 1952) and zlib (RFC 1950) in plain Rust, for the gzip layer of [`middleware`](../middleware/README.md) and the PNG files of [`image`](../image/README.md). Tracking: [#35](https://github.com/rattle-foundation/rattle/issues/35).

| Module | Function | Notes |
|---|---|---|
| `crc32` | `crc32(bytes)`, `update(crc, bytes)` | The CRC of gzip and PNG |
| `deflate` | `deflate(bytes) -> Vec<u8>` | Raw DEFLATE: the shortest of stored blocks, one fixed-code block and one dynamic-code block |
| `inflate` | `inflate(bytes, max) -> Result<Vec<u8>, Error>` | Stored, fixed and dynamic blocks; refuses more than `max` bytes of output |
| `gzip` | `gzip(bytes)`, `gunzip(bytes, max)` | Writes one member, no name and no time, so the output depends on the input alone; reads a series of members (RFC 1952 §2.2) |
| `zlib` | `zlib(bytes)`, `unzlib(bytes, max)`, `adler32(bytes)` | The wrapper PNG keeps its pixels in; no preset dictionary |

## Example

```rust
let input: &[u8] = b"hello hello hello";
let packed = compress::gzip(input);
let restored = compress::gunzip(&packed, input.len()).unwrap();
assert_eq!(restored.as_slice(), input);
```

The `max` bound stops decompression at that many output bytes, protecting memory from a small stream expanding without bound.

## What it does not do

- **Streaming.** Both directions take and give whole buffers. The middleware compresses whole bodies only.
- **`Content-Encoding: deflate`**: the middleware never sends it, since browsers disagree on whether it means a zlib stream or raw DEFLATE; gzip is what they all accept. The zlib format itself is here, for PNG.
## Limits

The encoder tries at most 64 earlier places for each repeat, so its time is linear in the input. Tokens are packed in a u32 each, so the token list uses at most 4 bytes per input byte; the output buffers grow with the input. Code lengths are limited to 15 bits for the literal/length and distance codes and to 7 bits for the code length code, as RFC 1951 section 3.2.7 requires. The decoder stops at `max` bytes of output, so a small stream cannot fill the memory (a 1 KB stream can expand to more than 1 MB). With several gzip members, `max` covers all of their outputs together.

## Sizes

Before the dynamic codes, the encoder wrote the shorter of one fixed-code block and stored blocks. The dynamic codes make repetitive input smaller:

| Shape | Input | Before | After |
|---|---|---|---|
| Repetitive HTML text | 3,500 bytes | at most 70 bytes | at most 70 bytes |
| One byte repeated | 100,000 bytes | at most 650 bytes | at most 120 bytes |
| Random bytes | 10,000 bytes | 10,005 bytes | 10,005 bytes |

A test asserts these as upper bounds, so the documentation cannot drift from the code.

## Tests

`stack/test.sh compress`. They check the CRC check values, that every input of many shapes (empty, noise, runs, text, a repeat at the edge of the window) comes back through `inflate` and `gunzip`, streams written by zlib (fixed, dynamic and stored) against fixed bytes, the output limit over several members together, that truncated, trailing, reserved and wrong-checksum streams are refused, that the dynamic code tables read back from the written bytes are complete and within the length limits, that long runs of code lengths use the repeat symbols, and that the dynamic codes are picked when they are the shortest and never make the output larger than the fixed-only encoder did; Adler-32 against its check value and a long run of 0xFF, and zlib streams from Python's zlib.
