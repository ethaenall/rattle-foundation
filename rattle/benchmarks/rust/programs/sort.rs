// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The input file holds little-endian u64 numbers. Sort them twice (stable and unstable) and print what is at a few places.
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = std::fs::read(&args[1]).unwrap();
    let mut v: Vec<u64> = Vec::with_capacity(data.len() / 8);
    let mut i = 0;
    while i + 8 <= data.len() {
        v.push(u64::from_le_bytes([data[i], data[i + 1], data[i + 2], data[i + 3], data[i + 4], data[i + 5], data[i + 6], data[i + 7]]));
        i += 8;
    }
    let mut w = v.clone();
    v.sort();
    w.sort_unstable();
    let mut ok = v == w;
    for k in 1..v.len() {
        if v[k - 1] > v[k] {
            ok = false;
        }
    }
    println!("{} {} {} {} {}", ok, v[0], v[v.len() / 2], v[v.len() - 1], v.len());
}
