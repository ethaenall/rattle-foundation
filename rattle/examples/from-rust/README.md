# One proved function in a Rust program

`src/main.rs` splits a byte stream into frames (a length byte, then that many bytes). `frame_len`, which does the splitting, is Rattle with a contract (`frames/src/lib.rt`).

    PATH=/path/to/rattle-x86_64-linux:$PATH cargo run

Needs Linux, Cargo and a C compiler. `build.rs` runs `cargo rattle build --lib --shared`, which makes `libframes.so`, and Cargo links the Rust program to it. `cd frames && cargo rattle prove` proves the contract.

**Proved.** For any bytes, `frame_len` doesn't panic and reads nothing past the slice. The result is the length byte plus 1 if the slice holds that many bytes, and otherwise 0.

**Not proved.**
- No verdict covers the shared object or the Rust program. A verdict is for a whole Rattle program, and none exists for one that foreign code calls. Only the crate's theorem does.
- The pointer is trusted. Rust has to pass an address that is valid for `len` bytes. A slice is.
- Nothing checks the Rust side.

**The border.** A contract isn't checked when Rust calls. `frame_byte` says `requires { index < length data.now }`. If Rust breaks that, the check that this build puts before each index ends the process. A build with `--unchecked` reads other memory and returns. `main.rs` checks the index before it calls.

**A panic** in Rattle code, for example an unwrapped `None`, ends the process with SIGILL: no unwinding and no Rust destructor. `panic/` shows both, and `test_from_rust.py` runs them.

Linux only: Windows has no linker for this yet.
