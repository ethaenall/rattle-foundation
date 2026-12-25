// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same trees as ../../programs/binary_trees.rs, in an arena: one Vec holds the nodes, a tree is an index, and
// freeing a tree is truncating the Vec. No allocation per node.
struct Arena {
    nodes: Vec<[u32; 2]>,
}

const NONE: u32 = u32::MAX;

impl Arena {
    fn make(&mut self, depth: u32) -> u32 {
        let at = self.nodes.len() as u32;
        self.nodes.push([NONE, NONE]);
        if depth > 0 {
            let l = self.make(depth - 1);
            let r = self.make(depth - 1);
            self.nodes[at as usize] = [l, r];
        }
        at
    }

    fn check(&self, at: u32) -> u32 {
        let [l, r] = self.nodes[at as usize];
        if l == NONE { 1 } else { 1 + self.check(l) + self.check(r) }
    }
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let max: u32 = std::fs::read_to_string(&args[1]).unwrap().trim().parse().unwrap();
    let min = 4;
    let mut arena = Arena { nodes: Vec::with_capacity(1 << (max + 2)) };
    let stretch = arena.make(max + 1);
    println!("stretch {}", arena.check(stretch));
    arena.nodes.clear();
    let long = arena.make(max);
    let keep = arena.nodes.len();
    let mut d = min;
    while d <= max {
        let iters = 1u32 << (max - d + min);
        let mut total = 0;
        for _ in 0..iters {
            let t = arena.make(d);
            total += arena.check(t);
            arena.nodes.truncate(keep);
        }
        println!("{} trees of depth {} check {}", iters, d, total);
        d += 4;
    }
    println!("long lived {}", arena.check(long));
}
