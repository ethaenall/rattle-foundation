// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! A frame whose header is no frame is refused as one, and not as a break of the kernel.
use antt_proved::Kernel;

#[test]
fn a_limit_that_does_not_fit_64_bits_is_no_frame() {
    // the first limit is a number of eleven groups
    let frame = [[0xff; 10].as_slice(), &[0x7f], &[0, 0]].concat();
    let (kernel, mut answer) = (Kernel::open(), Vec::new());
    assert!(!kernel.connect().exchange(&frame, 0, &mut answer));
    assert_eq!(String::from_utf8_lossy(&answer), "");
}

/// The definition `Type 0 : Type 1` with this rank.
fn ranked(rank: &[u8]) -> bool {
    let nodes = [4, 0, 0, 0, 4, 1, 1, 0];
    let frame = [
        &[255, 255, 127, 255, 255, 127, 1, 9, 2],
        &nodes[..],
        &[0],
        rank,
        &[0, 1, 0],
    ]
    .concat();
    let mut answer = Vec::new();
    let framed = Kernel::open().connect().exchange(&frame, 0, &mut answer);
    assert_eq!(framed, answer.first() == Some(&0), "{answer:?}");
    framed
}

#[test]
fn a_rank_that_does_not_fit_128_bits_is_no_frame() {
    assert!(ranked(&[5]));
    assert!(ranked(&[&[255; 18][..], &[3]].concat()));
    assert!(!ranked(&[&[128; 18][..], &[4]].concat()));
    assert!(!ranked(&[&[128; 19][..], &[1]].concat()));
}
