//! The root of the `http` crate for its tests under Rattle (`stack/rattle.sh`). It has the modules of `src/lib.rs`, in
//! the same files.
//!
//! Rattle's `include_str!` reads nothing outside the folder of the crate's root, and the tests that hold `chunked.rs`
//! and `request.rs` to their proved texts read `chunked/src/chunked.rt` and `framing/src/framing.rt`. From here, those
//! are inside. Everything else builds `src/lib.rs`: rustc, and Rattle for the library.
//!
//! The test `the_two_roots_have_the_same_modules` fails if the two lists differ, so change both together.

#[path = "src/chunked.rs"]
pub mod chunked;
#[path = "src/negotiate.rs"]
pub mod negotiate;
#[path = "src/head.rs"]
mod head;
#[path = "src/request.rs"]
pub mod request;
#[path = "src/response.rs"]
pub mod response;
#[path = "src/router.rs"]
pub mod router;
#[path = "src/sfv.rs"]
pub mod sfv;

#[cfg(test)]
#[path = "src/negotiate_tests.rs"]
mod negotiate_tests;
#[cfg(test)]
#[path = "src/sfv_tests.rs"]
mod sfv_tests;
#[cfg(test)]
#[path = "src/framing_cases.rs"]
mod framing_cases;
#[cfg(test)]
#[path = "src/tests.rs"]
mod tests;
