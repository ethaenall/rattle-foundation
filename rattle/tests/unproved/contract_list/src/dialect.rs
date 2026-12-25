//! In the Rust dialect, where a `#[path]` can name a file.

#[path = "elsewhere/other_name.rs"]
pub mod moved;

/// `r#match` is a name that needs its mark.
pub fn twice(r#match: u32) -> u32 {
    moved::add(r#match, r#match)
}

/// `Ord` takes the hidden type itself, which the list writes as `Self`.
pub fn ordered(number: u32) -> impl Ord {
    number
}
