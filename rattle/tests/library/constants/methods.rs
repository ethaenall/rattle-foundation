// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// Methods that a constant may call, on short and on long input, since the library treats those apart.

use std::alloc::Layout;
use std::cell::{Cell, OnceCell, RefCell};
use std::cmp::Ordering;
use std::ffi::CStr;
use std::io::Cursor;
use std::ops::ControlFlow;
use std::task::Poll;
use std::time::Duration;

const LONG: &str = "The quick brown fox jumps over the lazy dog, and then it runs back to where it came from: 0123456789 ABCDEF.";
const SHOUTED: &str = "THE QUICK BROWN FOX JUMPS OVER THE LAZY DOG, AND THEN IT RUNS BACK TO WHERE IT CAME FROM: 0123456789 ABCDEF.";

// Text and bytes. A proof can't be generated yet for a constant that points into another, so these look at such parts.
const ASCII: [bool; 4] = ["abc".is_ascii(), "é".is_ascii(), LONG.is_ascii(), "äöüäöüäöüäöüäöüäöüäöü".is_ascii()];
const SAME: [bool; 4] = [
    "abc".eq_ignore_ascii_case("ABC"),
    LONG.eq_ignore_ascii_case(SHOUTED),
    LONG.as_bytes().eq_ignore_ascii_case(b"no"),
    b"Host".eq_ignore_ascii_case(b"host"),
];
const TRIMMED: [bool; 4] = [
    matches!(" a b\n".trim_ascii().as_bytes(), b"a b"),
    matches!("\t x".trim_ascii_start().as_bytes(), b"x"),
    matches!("x \r".trim_ascii_end().as_bytes(), b"x"),
    matches!(b"  y ".trim_ascii(), b"y"),
];
const CUT: (usize, u8) = {
    let (front, back) = "naïve".split_at(4);
    (front.len(), back.as_bytes()[0])
};
const CUT_INSIDE: Option<(&str, &str)> = "naïve".split_at_checked(3);
const EDGES: [usize; 3] = ["naïve".floor_char_boundary(3), "naïve".ceil_char_boundary(3), "naïve".floor_char_boundary(99)];
const VALID: Result<&str, std::str::Utf8Error> = std::str::from_utf8("grün, und noch viel mehr Text als nötig".as_bytes());
const WRONG: Result<&str, std::str::Utf8Error> = std::str::from_utf8(b"ab\xffcd");
const PLACE: (usize, Option<usize>) = match WRONG {
    Err(error) => (error.valid_up_to(), error.error_len()),
    Ok(_) => (0, None),
};
const NAME: Result<&CStr, std::ffi::FromBytesWithNulError> = CStr::from_bytes_with_nul(b"name\0");
const NAME_LEN: (usize, bool) = match NAME {
    Ok(name) => (name.count_bytes(), name.is_empty()),
    Err(_) => (0, false),
};
const UNTIL: usize = match CStr::from_bytes_until_nul(b"two\0parts\0") {
    Ok(name) => name.count_bytes(),
    Err(_) => 0,
};

// Numbers
const PARSED: (Result<u8, std::num::ParseIntError>, u32, i64, u128, i8) = (
    u8::from_str_radix("300", 10),
    match u32::from_str_radix("ff00ff", 16) { Ok(it) => it, Err(_) => 0 },
    match i64::from_str_radix("-1234567890123", 10) { Ok(it) => it, Err(_) => 0 },
    match u128::from_str_radix("zz", 36) { Ok(it) => it, Err(_) => 0 },
    match i8::from_str_radix("-10000000", 2) { Ok(it) => it, Err(_) => 0 },
);
const DIGITS: (Option<char>, Option<char>, bool, bool) = (char::from_digit(11, 16), char::from_digit(9, 8), '7'.is_digit(8), 'g'.is_digit(16));
const CASES: [bool; 4] = ['ß'.is_lowercase(), 'Ä'.is_uppercase(), 'a'.is_uppercase(), '中'.is_lowercase()];
const SECONDS: (f64, f32) = (Duration::from_millis(1500).as_secs_f64(), Duration::from_millis(250).as_secs_f32());
const RATIO: (f64, f32) = (
    Duration::from_secs(3).div_duration_f64(Duration::from_secs(2)),
    Duration::from_secs(1).div_duration_f32(Duration::from_secs(4)),
);

// Slices and arrays
const TABLE: [u32; 8] = {
    let mut table = [0; 8];
    table.copy_from_slice(&[8, 7, 6, 5, 4, 3, 2, 1]);
    table.reverse();
    table.swap(0, 7);
    if let Some(first) = table.first_mut() {
        *first += 100;
    }
    if let Some(last) = table.last_mut() {
        *last += 200;
    }
    if let Some((_, rest)) = table.split_first_mut() {
        rest[0] = 42;
    }
    if let Some((front, _)) = table.split_at_mut_checked(4) {
        front[3] = 77;
    }
    table
};
const LARGE: [u64; 40] = {
    let mut all = [0; 40];
    let mut index = 0;
    while index < 40 {
        all[index] = index as u64;
        index += 1;
    }
    all.reverse();
    all
};
const CHUNKS: (usize, u8, &[u8]) = {
    let (whole, rest) = b"abcdefgh".as_chunks::<3>();
    (whole.len(), whole[1][2], if rest.len() == 2 { b"gh" } else { b"" })
};
const BACK: (usize, u8, usize) = {
    let (rest, whole) = b"abcdefgh".as_rchunks::<3>();
    (whole.len(), whole[0][0], rest.len())
};
const FLAT: (usize, u8) = {
    let flat = [[1u8, 2, 3], [4, 5, 6]].as_flattened();
    (flat.len(), flat[3])
};
const ENDS: (u8, u8, bool) = {
    let bytes: &[u8] = b"abcdefgh";
    let (Some(first), Some(last)) = (bytes.first_chunk::<2>(), bytes.last_chunk::<2>()) else { panic!() };
    (first[1], last[0], bytes.first_chunk::<9>().is_none())
};
const PARTS: (u8, usize) = match b"abcdefgh".split_first_chunk::<4>() {
    Some((first, rest)) => (first[3], rest.len()),
    None => (0, 0),
};
const WHOLE: &[u8] = [1, 2, 3].as_slice();

// Options, results and orders
const NESTED: (Option<u8>, Result<u8, u8>, Option<u8>) = (Some(Some(3)).flatten(), Ok::<_, u8>(Err::<u8, _>(4)).flatten(), Some(&5).copied());
const TURNED: (Result<Option<u8>, u8>, Option<Result<u8, u8>>) = (Some(Ok::<u8, u8>(1)).transpose(), Ok::<_, u8>(None::<u8>).transpose());
const REPLACED: (Option<u8>, Option<u8>) = {
    let mut slot = Some(1);
    let old = slot.replace(2);
    (old, slot)
};
const VIEWS: (u8, usize) = {
    let Ok(six) = Ok::<u8, u16>(6).as_ref() else { panic!() };
    (*six, Some(7).as_slice().len())
};
const ORDERS: [bool; 6] = {
    let less = Ordering::Less;
    [less.is_lt(), less.is_le(), less.is_gt(), less.is_ge(), less.is_eq(), less.is_ne()]
};
const THEN: Ordering = Ordering::Equal.then(Ordering::Greater);
const FLOW: (bool, bool, Result<u8, u16>) = {
    let flow: ControlFlow<u8, u16> = ControlFlow::Break(1);
    (flow.is_break(), flow.is_continue(), flow.break_ok())
};
const POLL: (bool, bool) = (Poll::Ready(1u8).is_ready(), Poll::<u8>::Pending.is_pending());

// Cells, layouts and pointers
const CELLS: (u8, Option<u8>, u8, u8) = {
    let cell = Cell::new(1);
    let old = cell.replace(9);
    (cell.into_inner(), OnceCell::new().into_inner(), RefCell::new(3).into_inner(), old)
};
const LAYOUTS: (usize, usize, usize) = {
    let Ok(layout) = Layout::from_size_align(13, 4) else { panic!() };
    let Ok(wider) = layout.align_to(16) else { panic!() };
    let Ok((both, offset)) = layout.extend(Layout::new::<u64>()) else { panic!() };
    (layout.pad_to_align().size(), wider.align(), both.size() * 100 + offset)
};
const READ: (u32, isize) = {
    let words = [10u32, 20, 30];
    let start = words.as_ptr();
    unsafe { (start.add(1).read(), start.add(2).offset_from(start)) }
};
const CURSOR: (u64, usize) = {
    let mut cursor = Cursor::new([1u8, 2, 3]);
    cursor.set_position(2);
    (cursor.position(), cursor.get_ref().len())
};
const EMPTY: (usize, bool, usize, bool, usize) = {
    let list = Vec::<u8>::new();
    let text = String::new();
    let seen = (list.len(), list.is_empty(), list.capacity(), text.is_empty(), text.len());
    std::mem::forget(list);
    std::mem::forget(text);
    seen
};

const fn lowered(mut byte: u8, mut letter: char) -> (u8, char) {
    byte.make_ascii_lowercase();
    letter.make_ascii_uppercase();
    (byte, letter)
}
const LOWERED: (u8, char) = lowered(b'Q', 'q');

fn main() {
    println!("{ASCII:?} {SAME:?}");
    println!("{TRIMMED:?} {CUT:?} {CUT_INSIDE:?} {EDGES:?}");
    println!("{VALID:?} {WRONG:?} {PLACE:?}");
    println!("{NAME:?} {NAME_LEN:?} {UNTIL}");
    println!("{PARSED:?}");
    println!("{DIGITS:?} {CASES:?} {SECONDS:?} {RATIO:?}");
    println!("{TABLE:?}");
    println!("{LARGE:?}");
    println!("{CHUNKS:?} {BACK:?} {FLAT:?}");
    println!("{ENDS:?} {PARTS:?} {WHOLE:?}");
    println!("{NESTED:?} {TURNED:?} {REPLACED:?} {VIEWS:?}");
    println!("{ORDERS:?} {THEN:?} {FLOW:?} {POLL:?}");
    println!("{CELLS:?} {LAYOUTS:?} {READ:?} {CURSOR:?} {EMPTY:?} {LOWERED:?}");
}
