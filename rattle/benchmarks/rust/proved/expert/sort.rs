// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same work as ../../programs/sort.rs, with the numbers read by chunks and the order checked by windows.
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = std::fs::read(&args[1]).unwrap();
    let mut v: Vec<u64> = data.chunks_exact(8).map(|c| u64::from_le_bytes(c.try_into().unwrap())).collect();
    let mut w = v.clone();
    v.sort();
    w.sort_unstable();
    let ok = v == w && v.windows(2).all(|p| p[0] <= p[1]);
    println!("{} {} {} {} {}", ok, v[0], v[v.len() / 2], v[v.len() - 1], v.len());
}
