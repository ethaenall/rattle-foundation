// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// Allocate and free many small trees (the Benchmarks Game's binary-trees); the input file holds the depth.
struct Node {
    left: Option<Box<Node>>,
    right: Option<Box<Node>>,
}

fn make(depth: u32) -> Option<Box<Node>> {
    if depth == 0 {
        Some(Box::new(Node { left: None, right: None }))
    } else {
        Some(Box::new(Node { left: make(depth - 1), right: make(depth - 1) }))
    }
}

fn check(n: &Option<Box<Node>>) -> u32 {
    match n {
        None => 0,
        Some(b) => 1 + check(&b.left) + check(&b.right),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let max: u32 = std::fs::read_to_string(&args[1]).unwrap().trim().parse().unwrap();
    let min = 4;
    let stretch = make(max + 1);
    println!("stretch {}", check(&stretch));
    drop(stretch);
    let long = make(max);
    let mut d = min;
    while d <= max {
        let iters = 1u32 << (max - d + min);
        let mut total = 0;
        for _ in 0..iters {
            let t = make(d);
            total += check(&t);
        }
        println!("{} trees of depth {} check {}", iters, d, total);
        d += 4;
    }
    println!("long lived {}", check(&long));
}
