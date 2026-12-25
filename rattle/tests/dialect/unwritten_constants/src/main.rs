// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! The constants of `matched_constants` that hold raw pointers, or other crates' hidden types, or a `const fn`'s value:
//! no proof can be generated for them yet, so this program runs and claims no proof.

mod unwritten;

#[derive(Clone, Copy)]
struct Written(u8);

impl PartialEq for Written {
    fn eq(&self, other: &Written) -> bool {
        println!("compared {} and {}", self.0, other.0);
        true
    }
}

fn step(x: u8) -> u8 {
    x + 1
}

fn main() {
    unwritten::run();
}
