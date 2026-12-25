//! `http`: HTTP/1.1 for the Rattle back end.
//!
//! Owns: reading a request head and a chunked body from bytes, writing a response to bytes,
//! routing a method and path to a handler, and choosing what to send from
//! the `Accept` fields (`negotiate`). All of it is pure: no socket, no
//! clock, no thread. The `server` crate does the I/O and calls
//! this crate, so everything here can be proved.
//!
//! Like `ui`, these files are Rattle's Rust dialect (`.rs`), so rustc builds
//! them today; contracts come when a file is renamed to `.rt`.

pub mod chunked;
pub mod negotiate;
// `head.rt` beside it is the same text with contracts, and Rattle refuses a module that has two files.
#[path = "head.rs"]
mod head;
pub mod request;
pub mod response;
pub mod router;
pub mod sfv;

#[cfg(test)]
mod negotiate_tests;
#[cfg(test)]
mod sfv_tests;
#[cfg(test)]
mod framing_cases;
#[cfg(test)]
mod tests;
