// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same sieve as ../../programs/sieve.rs, with the inner loop as a strided iterator over a slice.
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let text = std::fs::read_to_string(&args[1]).unwrap();
    let n: usize = text.trim().parse().unwrap();
    let mut is_prime = vec![true; n + 1];
    is_prime[0] = false;
    is_prime[1] = false;
    let mut i = 2;
    while i * i <= n {
        if is_prime[i] {
            for p in is_prime[i * i..].iter_mut().step_by(i) {
                *p = false;
            }
        }
        i += 1;
    }
    let mut count = 0u64;
    let mut sum = 0u64;
    for (k, &p) in is_prime.iter().enumerate() {
        if p {
            count += 1;
            sum += k as u64;
        }
    }
    println!("{} {}", count, sum);
}
