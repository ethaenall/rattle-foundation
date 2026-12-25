// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// Count the words of a text file in a HashMap and print the ten most frequent.
use std::collections::HashMap;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).unwrap();
    let mut counts: HashMap<String, u32> = HashMap::new();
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
