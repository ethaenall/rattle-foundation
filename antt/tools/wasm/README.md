# AnTT as a WebAssembly module

This builds `antt` for a browser: the same program as on the command line, with its main kernel, on one thread. The project's website runs it on [the page where you can try a proof](https://rattle-foundation.github.io/check/).

| File | What it is |
|---|---|
| `build.sh` | Builds the module, with the flags in `../cfg/wasm.toml` |
| `fixtures.mjs` | Runs the fixtures on the module and on a native `antt`, and compares status and text |
| `known-differences.txt` | The fixtures on which the module meets a limit of its own. A fixture that the module accepts and native doesn't can't be excused there |
| `pr-fixtures.txt` | The fixtures that a pull request runs. The night runs all of them (`.github/workflows/wasm.yml`) |
| `pack.mjs` | Packs the library and the results of an earlier check of it into one file for a page |

## Build and check it

From `antt/`, with Node 22.22.3 or newer for the second part:

```sh
rustup component add rust-src
rustup target add wasm32-wasip1
CARGO_PROFILE_RELEASE_OPT_LEVEL=z CARGO_PROFILE_RELEASE_LTO=fat CARGO_PROFILE_RELEASE_STRIP=symbols ./tools/wasm/build.sh --locked
cargo build --release -p antt --locked
node tools/wasm/fixtures.mjs --wasm target/wasm32-wasip1/release/antt.wasm --native target/release/antt
```

For the page the module also goes through `wasm-opt` (Binaryen 134):

```sh
wasm-opt --enable-exception-handling --enable-bulk-memory --enable-sign-ext --enable-nontrapping-float-to-int \
  --enable-mutable-globals --enable-multivalue --enable-reference-types -Oz antt.wasm -o antt.oz.wasm
```

## What a verdict from it means

- Only exit status 0 is a yes. Every limit ends in exit status 3, or in a trap that ends the module, and neither says anything about the text.
- The proved kernel isn't in the module, so a verdict that matters comes from the command line, with that kernel.
- The library's earlier results are taken on trust, as the command line does with its cache.
- Recursion uses the browser's own call stack, which the module can't see. It counts its own stack instead, and stops at 900 KiB unless `ANTT_STACK_KIB` names another number. The page sets 1100, and `fixtures.mjs` does too: a proof by `grind` on numbers below 2 ^ 32 needs more than 900.
- The memory ends at 1 GiB. A module never gives memory back, so a page should run each check in a worker of its own and end it afterward.

## Size and time

Measured on 24 December 2026 with the files that the page loads, built from commit `9e688268cc77`.

| | |
|---|---|
| Module after `wasm-opt` | 30.0 MB, 11.3 MB with gzip |
| Library with its earlier results | 10.5 MB, 3.6 MB with gzip |
| First verdict | 2.1 s after the click |
| Each later verdict | 1.0 s |
| Memory of the whole browser during a check | 1.1 GB in Chromium 161, 1.4 GB in Firefox 162, 1.5 GB in WebKit 27.2 |
| Memory after it | 0.3 GB, 0.7 GB, 0.6 GB |

The times are the middle of five first and ten later checks of two facts about 32-bit numbers, in Chrome 159 on a laptop (AMD Ryzen AI 9 365), with the files on the same machine. The download comes on top of the first one: 14.9 MB, so about 5 s at 25 Mbit/s. The memory was measured on a Linux server, over six checks.
