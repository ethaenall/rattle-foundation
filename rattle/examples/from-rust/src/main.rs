//! Splits a byte stream into frames (one length byte, then that many bytes) with a function
//! that is written and proved in Rattle: frames/src/lib.rt.

mod ffi {
    extern "C" {
        pub fn frame_len(data: *const u8, len: usize) -> usize;
        pub fn frame_byte(data: *const u8, len: usize, index: usize) -> u8;
    }
}

/// The bytes that the first frame takes, or `None` if `data` ends inside it.
fn frame_len(data: &[u8]) -> Option<usize> {
    // SAFETY: a slice is valid for `len` bytes. The function has no other requirement.
    match unsafe { ffi::frame_len(data.as_ptr(), data.len()) } {
        0 => None,
        n => Some(n),
    }
}

/// The byte at `index`. Rattle checks nothing here, since its contract says
/// `requires { index < length data.now }`: this is where the caller keeps it.
fn frame_byte(data: &[u8], index: usize) -> Option<u8> {
    if index >= data.len() {
        return None;
    }
    // SAFETY: the index is in range, as the contract asks.
    Some(unsafe { ffi::frame_byte(data.as_ptr(), data.len(), index) })
}

fn main() {
    let mut rest: &[u8] = &[3, b'a', b'b', b'c', 0, 2, b'h', b'i', 5, b'x'];
    while !rest.is_empty() {
        let Some(size) = frame_len(rest) else {
            println!("{} bytes are cut short", rest.len());
            break;
        };
        println!("frame of {} bytes, first payload byte {:?}", size, frame_byte(&rest[..size], 1));
        rest = &rest[size..];
    }
}
