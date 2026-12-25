// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! A frame that the grammar refuses leaves no table behind, whatever item it names.
//! The memory that the process has used at most is read from /proc, which the test has no other way to ask about.
#![cfg(target_os = "linux")]

fn peak_kib() -> usize {
    // Miri lets no test read a file: there the frame is still refused, and only the memory isn't measured.
    if cfg!(miri) {
        return 0;
    }
    let status =
        std::fs::read_to_string("/proc/self/status").expect("a Linux process has a status");
    let line = status
        .lines()
        .find(|it| it.starts_with("VmHWM:"))
        .expect("it tells its peak");
    line.split_whitespace()
        .nth(1)
        .and_then(|it| it.parse().ok())
        .expect("in KiB")
}

fn frame(numbers: &[u64]) -> Vec<u8> {
    let mut out = Vec::new();
    for &(mut n) in numbers {
        while n >= 128 {
            out.push(n as u8 | 128);
            n >>= 7;
        }
        out.push(n as u8);
    }
    out
}

#[test]
fn a_reference_to_a_far_item_is_refused_without_a_table_for_it() {
    // limits, a definition of id 0 with one node that names item 2^31 - 1, no level parameters, rank 0, kind 1, type 0
    let frame = frame(&[1 << 20, 4096, 1, 0, 1, 1, (1 << 31) - 1, 0, 0, 0, 1, 0]);
    let (kernel, mut answer) = (antt_proved::Kernel::open(), Vec::new());
    let mut door = kernel.connect();
    // (a first frame makes what a door makes once)
    assert!(door.exchange(b"\0\0\0\0\x0aPrim.Fiber", 0, &mut answer));
    answer.clear();
    let before = peak_kib();
    assert!(!door.exchange(&frame, 0, &mut answer));
    let spent = peak_kib().saturating_sub(before);
    assert!(
        spent < 1 << 15,
        "a frame of {} bytes took {spent} KiB",
        frame.len()
    );
}
