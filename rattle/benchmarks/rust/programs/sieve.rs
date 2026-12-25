// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// Primes below the number in the input file, with a sieve of Eratosthenes on a Vec<bool>.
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
            let mut j = i * i;
            while j <= n {
                is_prime[j] = false;
                j += i;
            }
        }
        i += 1;
    }
    let mut count = 0u64;
    let mut sum = 0u64;
    let mut k = 0;
    while k <= n {
        if is_prime[k] {
            count += 1;
            sum += k as u64;
        }
        k += 1;
    }
    println!("{} {}", count, sum);
}
