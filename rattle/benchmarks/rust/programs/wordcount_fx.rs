// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same as wordcount.rs, but with a hash function written here (the FxHash multiply), so that Rust and Rattle
// hash with the same code and no random keys.
use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};

#[derive(Default)]
struct Fx(u64);

impl Hasher for Fx {
    fn write(&mut self, bytes: &[u8]) {
        for &b in bytes {
            self.0 = (self.0.rotate_left(5) ^ (b as u64)).wrapping_mul(0x517cc1b727220a95);
        }
    }
    fn finish(&self) -> u64 {
        self.0
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).unwrap();
    let mut counts: HashMap<String, u32, BuildHasherDefault<Fx>> = HashMap::default();
    for word in text.split_whitespace() {
        *counts.entry(word.to_string()).or_insert(0) += 1;
    }
    let mut pairs: Vec<(&String, &u32)> = counts.iter().collect();
    pairs.sort_by(|a, b| b.1.cmp(a.1).then(a.0.cmp(b.0)));
    println!("{} distinct", pairs.len());
    for (w, n) in pairs.iter().take(10) {
        println!("{} {}", w, n);
    }
}
