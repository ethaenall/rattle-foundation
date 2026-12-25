// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same work as ../../programs/numbers.rs, with the numbers parsed from the bytes and no allocation per line.
use std::fmt::Write;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read(&args[1]).unwrap();
    let mut sum = 0u64;
    let mut out = String::new();
    let mut n = 0u64;
    for line in text.split(|&b| b == b'\n') {
        if line.is_empty() {
            continue;
        }
        let mut x = 0u64;
        for &d in line {
            x = x * 10 + (d - b'0') as u64;
        }
        sum = sum.wrapping_add(x);
        n += 1;
        if n % 1000 == 0 {
            write!(out, "{}: {}\n", n, sum).unwrap();
        }
    }
    println!("{}", out.len());
    println!("{} {}", n, sum);
}
