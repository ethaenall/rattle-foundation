// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What the elaborator and the programs share: terms, levels, the tables of a session, what is derived from a declaration, and the doors
//! by which an item or a judgment is put to a kernel ([`behind`]). Nothing here types or evaluates a term.
//!
//! | module | document |
//! |---|---|
//! | [`level`] | `core.md` "Universes" |
//! | [`syntax`] | `core.md` "Raw syntax" |
//! | `scope` | `raw-terms.md` |
//! | [`interval`] | `cubical.md` (the cofibration theory) |
//! | [`globals`], [`published`], [`error`] | `interface.md`, `parallelism.md` |
//! | [`prelude`] | `universe.md` (the built-in definitions) |
//! | [`data`], [`record`] | `signatures.md`, `eliminators.md`, `indexed-families.md`, `hits.md` |
//! | [`native`] | `native-extensions.md` |
//!
//! Deep terms recurse deeply: work on a thread with a large stack ([`with_large_stack`], [`stack`]).
#![forbid(unsafe_code)]

pub mod behind;
pub mod data;
pub mod error;
pub mod eval;
pub mod globals;
pub(crate) mod inline_buf;
pub mod interval;
pub mod level;
pub mod native;
pub mod prelude;
pub mod published;
pub mod quote;
pub mod record;
pub(crate) mod scope;
pub(crate) mod sexp;
pub mod stack;
pub mod store;
pub mod syntax;
mod token;
pub mod trace;
pub mod trust;
pub mod value;

// The unit tests print and hash by antt-text's files, which say `antt_terms::…`.
#[cfg(test)]
extern crate self as antt_terms;
#[cfg(test)]
use antt_appendvec::sha_ni::compress as sha256_by_the_cpu;
#[cfg(test)]
#[allow(dead_code)]
#[path = "../../antt-text/src/digest.rs"]
mod digest;
#[cfg(test)]
#[allow(dead_code, clippy::wrong_self_convention)]
#[path = "../../antt-bytes/src/hash.rs"]
mod hash;
#[cfg(test)]
#[allow(dead_code)]
#[path = "../../antt-text/src/print.rs"]
mod print;
#[cfg(test)]
#[allow(dead_code)]
#[path = "../../antt-text/src/words.rs"]
mod words;

#[cfg(test)]
mod tests;

/// Why a session's term arena could not be reserved (`Globals::try_with_limits`).
pub use antt_appendvec::ReserveError;
/// The process's address-space limit, for a driver sizing its arena to fit (as the `antt`
/// binary does for its default arena).
pub use antt_appendvec::address_space_limit;
pub use error::{Error, ErrorKind};
pub use globals::Globals;
pub use stack::StackBudget;

// What the parallel checker (`docs/parallelism.md`, stage two) shares between worker threads
// or hands from one to another must be `Send + Sync`: the shared term arena every task reads, the
// records a finished item publishes (`Def`, `DataDecl`, `RecordDecl`, each with its `Trace`),
// and an item's verdict (`Error`). Checked here at compile time, so that an `Rc` or a `Cell`
// creeping into one of them is a build error.
const _: () = {
    const fn send_sync<T: Send + Sync>() {}
    send_sync::<syntax::SharedTerms>();
    send_sync::<globals::Def>();
    send_sync::<data::DataDecl>();
    send_sync::<record::RecordDecl>();
    send_sync::<trace::Trace>();
    send_sync::<Error>();
    send_sync::<published::Board>();
    send_sync::<globals::Checking>();
    const fn send<T: Send>() {}
    send::<globals::PreparedItem>();
    send::<Globals>();
    send::<globals::Kept>();
};

/// Whether this crate was compiled with debug assertions. Only tests read it.
pub const DEBUG_ASSERTIONS: bool = cfg!(debug_assertions);

/// The stack the kernel expects: 1 GiB reserved (committed lazily by the OS).
///
/// On WebAssembly the one thread's stack is part of the module's memory, and the recursion also uses the engine's own stack, about 1 MB in a browser, which
/// the module cannot see or grow. The budget is counted in the module's stack, for each level of recursion takes some of both, and it is small enough that the engine's
/// stack is not spent first: 900 KiB takes the prelude of the library with a little to spare, and Chrome, Firefox and WebKit (Playwright's build, not Safari itself) have all ended a deeper recursion with the refusal, not with their own error. The link makes the module's stack larger (`-z stack-size`, `tools/cfg/wasm.toml`) so that nothing else can run out first.
/// A recursion that reaches the budget ends in the checker's own refusal, as on any other stack.
#[cfg(not(target_family = "wasm"))]
pub const STACK_BYTES: usize = 1 << 30;
/// See above.
#[cfg(target_family = "wasm")]
pub const STACK_BYTES: usize = 900 << 10;

/// Run `f` on a fresh thread with [`STACK_BYTES`] of stack and return its result. The depth of
/// recursion follows the depth of the terms given, and Rust cannot grow the main thread's stack,
/// so callers create their `Globals` and do all kernel work inside this.
/// `f` receives the thread's [`StackBudget`], measured in its first frame: handed to the kernel
/// (`Limits::with_stack`, through `Globals::with_limits`) it turns recursion deeper than the
/// stack can hold into an `ErrorKind::ResourceLimit` for the item instead of a process abort; a
/// caller that ignores it keeps the abort.
///
/// Panics if the thread cannot be started: [`try_with_large_stack`] returns the reason instead.
pub fn with_large_stack<T: Send + 'static>(f: impl FnOnce(StackBudget) -> T + Send + 'static) -> T {
    try_with_large_stack(f).expect("spawning the kernel thread")
}

/// [`with_large_stack`] for a program that has something better to do than panic when the thread
/// cannot be started. Under an address-space limit (`ulimit -v`) there may be no room for its
/// stack. `Err` holds the operating system's reason, and `f` has not been called. A panic in `f`
/// is raised again on the calling thread, as in `with_large_stack`.
pub fn try_with_large_stack<T: Send + 'static>(
    f: impl FnOnce(StackBudget) -> T + Send + 'static,
) -> std::io::Result<T> {
    let thread = std::thread::Builder::new()
        .name("antt-terms".into())
        .stack_size(STACK_BYTES)
        .spawn(move || f(StackBudget::at_thread_entry(STACK_BYTES)))?;
    Ok(thread
        .join()
        .unwrap_or_else(|panic| std::panic::resume_unwind(panic)))
}
