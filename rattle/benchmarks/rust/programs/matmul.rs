// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// C = A * B for two n*n matrices of f64 in the input file (n as the first 8 bytes), loop order i, k, j.
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = std::fs::read(&args[1]).unwrap();
    let n = u64::from_le_bytes([data[0], data[1], data[2], data[3], data[4], data[5], data[6], data[7]]) as usize;
    let mut a = vec![0.0f64; n * n];
    let mut b = vec![0.0f64; n * n];
    for i in 0..n * n {
        let o = 8 + 8 * i;
        a[i] = f64::from_le_bytes([data[o], data[o + 1], data[o + 2], data[o + 3], data[o + 4], data[o + 5], data[o + 6], data[o + 7]]);
        let p = 8 + 8 * (n * n + i);
        b[i] = f64::from_le_bytes([data[p], data[p + 1], data[p + 2], data[p + 3], data[p + 4], data[p + 5], data[p + 6], data[p + 7]]);
    }
    let mut c = vec![0.0f64; n * n];
    for i in 0..n {
        for k in 0..n {
            let aik = a[i * n + k];
            for j in 0..n {
                c[i * n + j] += aik * b[k * n + j];
            }
        }
    }
    let mut sum = 0.0f64;
    for i in 0..n * n {
        sum += c[i];
    }
    println!("{:016x}", sum.to_bits());
}
