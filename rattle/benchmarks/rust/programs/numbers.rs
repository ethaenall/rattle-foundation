// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The input file has one decimal number per line. Parse them, add them up, and print each running total of every
// 1000th line (formatting work).
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).unwrap();
    let mut sum = 0u64;
    let mut out = String::new();
    let mut n = 0u64;
    for line in text.lines() {
        let x: u64 = line.trim().parse().unwrap();
        sum = sum.wrapping_add(x);
        n += 1;
        if n % 1000 == 0 {
            out.push_str(&format!("{}: {}\n", n, sum));
        }
    }
    println!("{}", out.len());
    println!("{} {}", n, sum);
}
