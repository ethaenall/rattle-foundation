// fmod.rs N: prints `x y x % y` (bits, hex) for f32 and f64: all pairs of edge values, then N random pairs
// whose exponents are spread over the whole range. Rust's `%` on floats is C's fmod, which is what
// `RattleIeee.Arithmetic.rem` says it is.
use std::env;
struct Rng(u64);
impl Rng { fn next(&mut self) -> u64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; self.0 } }
fn main() {
    let n: usize = env::args().nth(1).unwrap().parse().unwrap();
    let w: u32 = env::args().nth(2).unwrap().parse().unwrap();
    let mut r = Rng(0x9E3779B97F4A7C15);
    if w == 32 {
        let mut edge: Vec<u32> = vec![0, 1, 2, 0x7fffff, 0x800000, 0x800001, 0x3f800000, 0x3fc00000, 0x40000000, 0x40490fdb, 0x7f7fffff, 0x7f800000, 0x7fc00000, 0x7f800001, 0x4b000000, 0x4b800000, 0x00400000];
        let m = edge.len();
        for i in 0..m { edge.push(edge[i] | 0x80000000); }
        for &a in &edge { for &b in &edge { println!("{:08x} {:08x} {:08x}", a, b, (f32::from_bits(a) % f32::from_bits(b)).to_bits()); } }
        for _ in 0..n {
            let a = (r.next() as u32 & 0x807fffff) | (((r.next() % 255) as u32) << 23);
            let b = (r.next() as u32 & 0x807fffff) | (((r.next() % 255) as u32) << 23);
            println!("{:08x} {:08x} {:08x}", a, b, (f32::from_bits(a) % f32::from_bits(b)).to_bits());
        }
    } else {
        let mut edge: Vec<u64> = vec![0, 1, 2, 0xfffffffffffff, 0x10000000000000, 0x10000000000001, 0x3ff0000000000000, 0x3ff8000000000000, 0x4000000000000000, 0x400921fb54442d18, 0x7fefffffffffffff, 0x7ff0000000000000, 0x7ff8000000000000, 0x7ff0000000000001, 0x4330000000000000, 0x4340000000000000, 0x0008000000000000];
        let m = edge.len();
        for i in 0..m { edge.push(edge[i] | 0x8000000000000000); }
        for &a in &edge { for &b in &edge { println!("{:016x} {:016x} {:016x}", a, b, (f64::from_bits(a) % f64::from_bits(b)).to_bits()); } }
        for _ in 0..n {
            let a = (r.next() & 0x800fffffffffffff) | ((r.next() % 2047) << 52);
            let b = (r.next() & 0x800fffffffffffff) | ((r.next() % 2047) << 52);
            println!("{:016x} {:016x} {:016x}", a, b, (f64::from_bits(a) % f64::from_bits(b)).to_bits());
        }
    }
}
