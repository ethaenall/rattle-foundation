//! A file of the Rust dialect, whose name is not its module's.

pub fn add(left: u32, right: u32) -> u32 {
    left.wrapping_add(right)
}
