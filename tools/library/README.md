# tools/library: our library beside Rust's

`compare.py` lists what Rust's library has and ours lacks. `rust_tests.py` runs the tests of Rust's library with ours.

## compare.py

`compare.py` asks about each stable item of Rust's `core`, `alloc` and `std`: is it in Rattle's library, does it take and give the
same types, and may a `const fn` call it? It writes one line of Rust per question. rustc drops the lines that are wrong in Rust, and
Rattle's compiler answers the rest. So the table is not a search for names in our source.

    python3 tools/library/compare.py --rustdoc DOC --rustc RUSTC --rattle RATTLE --std STD --sources CRATES --output OUT
    python3 -m unittest discover -s tools/library -p 'test_*.py'            no compiler needed

`RATTLE` and `STD` are `rattle` and `std/` of a package. `--sources` can be given more than once. Each names a folder with one
folder per crate, and the table then says in how many crates a missing name is used. A run takes about 20 seconds.

`DOC` holds `core.json`, `alloc.json` and `std.json`. They are not in the repository. The component `rust-src` of a toolchain has
what they are made from, and rustdoc writes them in a minute:

    cp -r "$(rustc --print sysroot)/lib/rustlib/src/rust" rust && cd rust/library && mkdir -p .cargo
    printf '[source.crates-io]\nreplace-with = "vendored"\n[source.vendored]\ndirectory = "vendor"\n' > .cargo/config.toml
    RUSTC_BOOTSTRAP=1 RUSTDOCFLAGS="-Zunstable-options --output-format json" \
      cargo doc --offline --no-deps -p core -p alloc -p std --target-dir ../doc

`RUSTC` has to be the compiler of that toolchain.

### What the answers mean

| Word | Meaning |
|---|---|
| ours | Our compiler accepts the line. That says nothing of what the item does: only a test does |
| missing | No such name or impl, or for a call in a `const fn`, ours isn't `const` |
| takes or gives another type | The name is there, but Rust's types don't fit |
| the compiler's limit | A type with no size, a raw pointer to a slice, or an operator that the compiler doesn't know |

What it doesn't ask: an impl for `str`, a slice, a `dyn` or every type, an unstable item, a method whose types have no plain
text, and the items of other systems and processors. A type parameter is `u8` or what its bound needs, so an impl that holds only
of other types is asked about at one of them. `table.json` has each line, its answer and how many items were left out.

## rust_tests.py

It fetches test files of `core` and `alloc` from the tag of one Rust release, checks their SHA-256, and makes each `#[test]` a
program of its own, with the items of its file that it needs. rustc is the control: a test that doesn't build or pass there is left
out. The others are built with Rattle in the Rust dialect, with no proofs, and run.

    python3 tools/library/rust_tests.py --rustc RUSTC --rattle RATTLE --std STD --tests DIR
    python3 tools/library/rust_tests.py --rustc RUSTC --rattle RATTLE --std STD --tests DIR coretests/tests/option

`RUSTC` has to be the stable release that the script names. `RATTLE` and `STD` are as above, and `DIR` keeps the fetched files. The
first line writes [`RUST_TESTS.md`](RUST_TESTS.md), the table, and [`rust_tests.txt`](rust_tests.txt), a line for each test that
doesn't pass and why, and exits with 1 if one of them has changed. So a change of the library shows in a diff. The second prints
the answers for one file and writes nothing.

| Word | Meaning |
|---|---|
| passes | The program ends as with rustc: normally, or for `#[should_panic]` by a panic with the expected message |
| fails | It builds and ends in another way. Each is worth a look, but a panic aborts here, so a test that catches one fails too |
| doesn't build | Our compiler refuses it. The first error is given |
| left out | rustc refuses or fails it as a program of its own, mostly for a nightly feature |

To add a file, add its path and SHA-256 to `FILES`.
