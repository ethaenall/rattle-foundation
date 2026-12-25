# Calling a proved Rattle function from Rust

You don't have to rewrite a project to try Rattle. This page shows a smaller
step: an ordinary Cargo project stays as it is, and calls one function that is
written in Rattle and has a contract that Rattle proves. The example is
[`rattle/examples/from-rust`](../examples/from-rust/README.md). The rules
behind it are in the [FFI README](../compiler/backend/abi/ffi/README.md).

## Run it

You need the [published Rattle](FIRST-PROOF.md#1-install-rattle), preview 3 or
later, on Linux x86-64, with its folder on your `PATH`. You also need Cargo and
a C compiler. Prove the Rattle function first, then run the Rust program:

```console
$ cd rattle/examples/from-rust/frames
$ cargo-rattle prove
...
      Proved `frames` (5 steps, 2.1s)
...
$ cd ..
$ cargo run
...
frame of 4 bytes, first payload byte Some(97)
frame of 1 bytes, first payload byte None
frame of 3 bytes, first payload byte Some(104)
2 bytes are cut short
```

`cargo run` is enough to build and run the program, since
[`build.rs`](../examples/from-rust/build.rs) calls
`cargo-rattle build --lib --shared`. That makes `libframes.so`, and Cargo links
the Rust program to it. It proves nothing, so `cargo-rattle prove` is a command
of its own. CI runs both with the published package
([`rust-example.yml`](../../.github/workflows/rust-example.yml)).

## What is proved

The Rattle side is [`frames/src/lib.rt`](../examples/from-rust/frames/src/lib.rt).
Its main function says how many bytes the first frame of a stream takes:

```rattle
#[unsafe(no_mangle)]
#[total]
pub extern "C" fn frame_len(data: &[u8]) -> usize
    ensures fits { result ≢ 0 → result ≤ length data.now }
    ensures value { (a : ℕ) → get_elem? data.now 0 ≡ Some a → result ≢ 0 → result ≡ a + 1 }
    ensures whole { (a : ℕ) → get_elem? data.now 0 ≡ Some a → a < length data.now → result ≢ 0 }
    ensures cut { length data.now < 1 → result ≡ 0 }
```

`cargo-rattle prove` checks this for every slice. As `#[total]` promises, the
function always ends and never panics. The result is the length byte plus 1 if
the slice holds that many bytes, and otherwise 0.

It doesn't prove more than the contract says. Without the clause `whole`, for
example, a function that always returns 0 would pass too. So read the contract,
and not only the verdict.

Two limits remain:

- **It's a library alone.** Some checks run only on a whole program, and
  `prove` says so in a note. A program that foreign code calls into gets no
  verdict, so here they never run.
- **The proof is about the source.** No verdict covers `libframes.so` or the
  Rust program.

## What the Rust side has to promise

Nothing checks the Rust side. It has to keep these by hand:

- **The declaration matches the export.** Nothing compares the two, and a wrong
  one is undefined behavior. A slice parameter is
  [two C parameters](../compiler/backend/abi/ffi/README.md#c), its address and
  its length. So `data: &[u8]` is `data: *const u8, len: usize` in Rust, and a
  single `&[u8]` there is wrong.
- **The pointer is valid for `len` bytes.** One that comes from a Rust slice is.
- **The arguments meet the `requires`.** The next section shows how.
- **The call has the shape that Rattle expects.** It
  [returns on the thread that made it](../compiler/backend/abi/ffi/README.md#calls-from-foreign-code),
  nothing unwinds or `longjmp`s past it, and it doesn't come from a signal
  handler. It also doesn't come
  [before the library has started](../compiler/backend/abi/ffi/README.md#a-library),
  as from `.preinit_array`.
- **The float mode is the default one:** round to nearest, with subnormals and
  no traps.

The example keeps the last two by construction: `main` calls on its own thread
after the start, and nothing changes the float mode.

## How a wrong argument is refused

`frame_byte` says `requires { index < length data.now }`. Rattle doesn't check
a `requires` when Rust calls, so the wrapper in
[`src/main.rs`](../examples/from-rust/src/main.rs) does, and it is the only
caller of the foreign function:

```rust
fn frame_byte(data: &[u8], index: usize) -> Option<u8> {
    if index >= data.len() {
        return None;
    }
    // SAFETY: the index is in range, as the contract asks.
    Some(unsafe { ffi::frame_byte(data.as_ptr(), data.len(), index) })
}
```

That is the `None` in the second line of the output. Without the wrapper, a
wrong index is outside of what is proved. In this build it meets the check that
a build with no proof puts before each index, which ends the whole process with
no Rust destructor run. With `--unchecked` it reads other memory and returns.
[`test_from_rust.py`](../examples/from-rust/test_from_rust.py) shows both with
the function `byte_at` in [`panic/`](../examples/from-rust/panic/src/lib.rt),
which has the same `requires`.

## What is still awkward

- `cargo run` doesn't prove, and nothing stops you from running a library whose
  proof fails. Run `cargo-rattle prove` in your CI.
- You write the Rust declarations by hand.
  [`cbindgen`](../../stack/cbindgen/README.md) writes a C header from the
  exports, but nothing writes the Rust side.
- `--shared` works on Linux only.
