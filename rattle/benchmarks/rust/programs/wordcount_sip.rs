// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same as wordcount.rs, with SipHash-1-3 written in this file (fixed keys), so that Rust and Rattle compile the
// same hashing code instead of each calling its own library's.
use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};

struct Sip13 {
    v0: u64,
    v1: u64,
    v2: u64,
    v3: u64,
    tail: u64,
    length: u64,
}

impl Default for Sip13 {
    fn default() -> Sip13 {
        let (k0, k1) = (0x0123456789abcdefu64, 0xfedcba9876543210u64);
        Sip13 {
            v0: k0 ^ 0x736f6d6570736575,
            v1: k1 ^ 0x646f72616e646f6d,
            v2: k0 ^ 0x6c7967656e657261,
            v3: k1 ^ 0x7465646279746573,
            tail: 0,
            length: 0,
        }
    }
}

fn round(s: &mut Sip13) {
    s.v0 = s.v0.wrapping_add(s.v1);
    s.v1 = s.v1.rotate_left(13) ^ s.v0;
    s.v0 = s.v0.rotate_left(32);
    s.v2 = s.v2.wrapping_add(s.v3);
    s.v3 = s.v3.rotate_left(16) ^ s.v2;
    s.v0 = s.v0.wrapping_add(s.v3);
    s.v3 = s.v3.rotate_left(21) ^ s.v0;
    s.v2 = s.v2.wrapping_add(s.v1);
    s.v1 = s.v1.rotate_left(17) ^ s.v2;
    s.v2 = s.v2.rotate_left(32);
}

fn word(s: &mut Sip13, m: u64) {
    s.v3 ^= m;
    round(s);
    s.v0 ^= m;
}

impl Hasher for Sip13 {
    fn write(&mut self, bytes: &[u8]) {
        for &b in bytes {
            self.tail |= (b as u64) << (8 * (self.length & 7));
            self.length = self.length.wrapping_add(1);
            if self.length & 7 == 0 {
                let m = self.tail;
                word(self, m);
                self.tail = 0;
            }
        }
    }
    fn finish(&self) -> u64 {
        let mut s = Sip13 { v0: self.v0, v1: self.v1, v2: self.v2, v3: self.v3, tail: self.tail, length: self.length };
        let b = (s.length & 0xff) << 56 | s.tail;
        word(&mut s, b);
        s.v2 ^= 0xff;
        round(&mut s);
        round(&mut s);
        round(&mut s);
        s.v0 ^ s.v1 ^ s.v2 ^ s.v3
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).unwrap();
    let mut counts: HashMap<String, u32, BuildHasherDefault<Sip13>> = HashMap::default();
    for w in text.split_whitespace() {
        *counts.entry(w.to_string()).or_insert(0) += 1;
    }
    let mut pairs: Vec<(&String, &u32)> = counts.iter().collect();
    pairs.sort_by(|a, b| b.1.cmp(a.1).then(a.0.cmp(b.0)));
    println!("{} distinct", pairs.len());
    for (w, n) in pairs.iter().take(10) {
        println!("{} {}", w, n);
    }
}
