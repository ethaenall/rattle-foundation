//! The mask is put on four bytes at a time and an ASCII run is taken at once by the UTF-8 check. Each is
//! compared with the plain way (a byte at a time, `key[i % 4]`, and `std::str::from_utf8`) on random input, on
//! text cut in the middle of a character, and on text that is broken.

use super::{masked, read, text, Rng, BINARY, LAST, MORE, TEXT, TEXT_MORE};
use crate::close::Error;
use crate::decode::{Event, Limits, Role};
use crate::frame::mask;
use crate::utf8::Utf8;

/// Random text with characters of every length, and so every kind of lead byte.
fn random_text(rng: &mut Rng, chars: u64) -> String {
    (0..chars)
        .map(|_| match rng.below(10) {
            0..=4 => char::from(0x20 + rng.below(0x5f) as u8),
            5 => char::from_u32(0x80 + rng.below(0x780) as u32).unwrap(),
            6 => char::from_u32(0x800 + rng.below(0xd000) as u32).unwrap(),
            7 => char::from_u32(0xe000 + rng.below(0x1fff) as u32).unwrap(),
            8 => char::from_u32(0x10000 + rng.below(0x10ffff - 0x10000) as u32).unwrap(),
            _ => ['\0', '\n', '\u{7f}', '\u{ffff}', '\u{10ffff}', '\u{d7ff}', '\u{e000}', '\u{80}', '\u{7ff}', '\u{800}', '\u{10000}'][rng.below(11) as usize],
        })
        .collect()
}

#[test]
fn the_mask_is_the_key_byte_by_byte_wherever_the_payload_starts() {
    let mut rng = Rng(0x1234_5678_9abc_def1);
    for _ in 0..20_000 {
        let key = [rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8];
        let payload: Vec<u8> = (0..rng.below(90)).map(|_| rng.below(256) as u8).collect();
        let at = rng.below(1 << 20) as usize;
        let mut out: Vec<u8> = (0..rng.below(5)).map(|_| rng.below(256) as u8).collect();
        let before = out.clone();
        mask(&payload, key, at, &mut out);
        let plain: Vec<u8> = payload.iter().enumerate().map(|(i, b)| b ^ key[(at + i) % 4]).collect();
        assert_eq!(out[..before.len()], before[..], "what was there is kept");
        assert_eq!(out[before.len()..], plain[..], "key {key:?} at {at}, {} bytes", payload.len());
    }
}

#[test]
fn the_text_check_says_what_one_byte_at_a_time_says_wherever_the_pieces_are_cut() {
    // A character that is not finished takes no run of ASCII, however long (the fast path is for the middle of
    // text only).
    for lead in [0xc3u8, 0xe2, 0xf0] {
        for ascii in 14..40 {
            let mut bytes = vec![lead];
            bytes.extend(std::iter::repeat_n(b'a', ascii));
            let (mut slow, mut fast) = (Utf8::new(), Utf8::new());
            let slow_ok = bytes.iter().all(|&b| slow.push(b));
            assert!(!slow_ok);
            assert!(!fast.push_all(&bytes), "{bytes:?}");
        }
    }
    let mut rng = Rng(0x0bad_cafe_1234_5678);
    for case in 0..60_000 {
        let chars = rng.below(40);
        let mut bytes = random_text(&mut rng, chars).into_bytes();
        // A third valid, the rest broken: a byte changed, one put in, one taken out, or just noise.
        if case % 3 != 0 && !bytes.is_empty() {
            let at = rng.below(bytes.len() as u64) as usize;
            match rng.below(4) {
                0 => bytes[at] = rng.below(256) as u8,
                1 => bytes.insert(at, [0x80, 0xbf, 0xc0, 0xc1, 0xe0, 0xed, 0xf0, 0xf4, 0xf5, 0xff][rng.below(10) as usize]),
                2 => {
                    bytes.remove(at);
                }
                _ => bytes.truncate(at),
            }
        }
        let (mut slow, mut fast) = (Utf8::new(), Utf8::new());
        let mut rest = &bytes[..];
        let (mut slow_ok, mut fast_ok) = (true, true);
        while !rest.is_empty() {
            let n = (1 + rng.below(40) as usize).min(rest.len());
            let (piece, after) = rest.split_at(n);
            slow_ok = slow_ok && piece.iter().all(|&b| slow.push(b));
            fast_ok = fast_ok && fast.push_all(piece);
            assert_eq!(slow_ok, fast_ok, "{bytes:?}");
            if !slow_ok {
                break;
            }
            assert_eq!(format!("{slow:?}"), format!("{fast:?}"), "the state between pieces, {bytes:?}");
            rest = after;
        }
        if slow_ok {
            assert_eq!(slow.at_boundary(), fast.at_boundary());
            assert_eq!(slow_ok && fast.at_boundary(), std::str::from_utf8(&bytes).is_ok(), "{bytes:?}");
        } else {
            // Said no at some byte, so the whole is no text either.
            assert!(std::str::from_utf8(&bytes).is_err(), "{bytes:?}");
        }
    }
}

/// The events that `frames` give when the decoder is fed in pieces of random sizes, and the error that stopped it.
fn cut(rng: &mut Rng, frames: &[u8]) -> (Vec<Event>, Option<Error>) {
    let mut pieces = Vec::new();
    let mut rest = frames;
    while !rest.is_empty() {
        let (piece, after) = rest.split_at((1 + rng.below(30) as usize).min(rest.len()));
        pieces.push(piece);
        rest = after;
    }
    read(Role::Server, Limits::new(1 << 20), &pieces)
}

#[test]
fn a_text_message_is_read_whole_or_refused_as_from_utf8_says_cut_anywhere_in_a_character() {
    let mut rng = Rng(0x5eed_5eed_5eed_5eed);
    let (mut good, mut bad) = (0, 0);
    for case in 0..30_000 {
        let chars = rng.below(60);
        let mut payload = random_text(&mut rng, chars).into_bytes();
        if case % 2 == 1 && !payload.is_empty() {
            let at = rng.below(payload.len() as u64) as usize;
            payload[at] = [0x80, 0xc0, 0xc1, 0xed, 0xf5, 0xff, rng.below(256) as u8][rng.below(7) as usize];
        }
        let key = [rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8];
        // In one frame, or in two or three fragments, cut anywhere.
        let mut frames = Vec::new();
        let mut at = 0;
        let mut first = true;
        loop {
            let take = if rng.below(2) == 0 { payload.len() - at } else { (rng.below((payload.len() - at) as u64 + 1)) as usize };
            let last = at + take == payload.len();
            let opcode = match (first, last) {
                (true, true) => TEXT,
                (true, false) => TEXT_MORE,
                (false, true) => LAST,
                (false, false) => MORE,
            };
            frames.extend(masked(opcode, &payload[at..at + take], key));
            at += take;
            first = false;
            if last {
                break;
            }
        }
        let (events, error) = cut(&mut rng, &frames);
        match String::from_utf8(payload.clone()) {
            Ok(s) => {
                good += 1;
                assert_eq!((events, error), (vec![text(&s)], None), "{payload:?}");
            }
            Err(_) => {
                bad += 1;
                assert!(matches!(error, Some(Error::BadUtf8(_))) && events.is_empty(), "{payload:?}: {events:?} {error:?}");
            }
        }
    }
    assert!(good > 5_000 && bad > 5_000, "{good} good, {bad} bad");
}

#[test]
fn a_binary_message_is_unmasked_as_it_was_whatever_its_length_and_cuts() {
    let mut rng = Rng(0xfeed_f00d_dead_beef);
    for _ in 0..10_000 {
        let payload: Vec<u8> = (0..rng.below(300)).map(|_| rng.below(256) as u8).collect();
        let key = [rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8, rng.below(256) as u8];
        let (events, error) = cut(&mut rng, &masked(BINARY, &payload, key));
        assert_eq!((events, error), (vec![crate::tests::binary(&payload)], None));
    }
}
