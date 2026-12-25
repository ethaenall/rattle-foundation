// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
// The same product as ../../programs/matmul.rs, written the way an expert writes it for speed: rows by chunks and
// iterators, no indexing in the inner loops, and no checks that the iterators don't need.
fn main() {
    let args: Vec<String> = std::env::args().collect();
    let data = std::fs::read(&args[1]).unwrap();
    let n = u64::from_le_bytes(data[..8].try_into().unwrap()) as usize;
    let floats = |bytes: &[u8]| -> Vec<f64> { bytes.chunks_exact(8).map(|c| f64::from_le_bytes(c.try_into().unwrap())).collect() };
    let a = floats(&data[8..8 + 8 * n * n]);
    let b = floats(&data[8 + 8 * n * n..8 + 16 * n * n]);
    let mut c = vec![0.0f64; n * n];
    for (crow, arow) in c.chunks_exact_mut(n).zip(a.chunks_exact(n)) {
        for (&aik, brow) in arow.iter().zip(b.chunks_exact(n)) {
            for (cj, &bj) in crow.iter_mut().zip(brow) {
                *cj += aik * bj;
            }
        }
    }
    let mut sum = 0.0f64;
    for &x in &c {
        sum += x;
    }
    println!("{:016x}", sum.to_bits());
}
