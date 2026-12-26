# Rattle on macOS

The preview compiler runs on Apple silicon and makes native ARM64 programs for macOS 15 or later. **No proof covers the executable.** If you need a proved program, use [x86-64 Linux](WHAT-IS-PROVED.md).

Use a native Terminal shell, the Xcode Command Line Tools and Python 3.11 or later for `cargo-rattle`. Check for `arm64`, macOS 15 or newer and the Python version before you start.

```sh
uname -m
sw_vers -productVersion
python3 --version
xcrun --find clang
```

## Get the compiler

The Mac download in [preview 3](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.3) contains only AnTT, the proof checker. To try Rattle, use one of the two paths below. Each sets `kit` to a fresh compiler folder. Keep the same shell open and stop if a check fails.

If a trusted CI run offers `rattle-aarch64-macos`, open that artifact's zip file and [start with the test archive](#from-a-test-archive). Otherwise you'll need Git and the two artifacts below.

### From a run of the Mac tests

1. Sign in to GitHub and pick a successful [Mac CI run](https://github.com/rattle-foundation/rattle/actions/workflows/rattle-macos-ci.yml) for a **push** to `test/mac-joined-3` that you trust. Download both `stage-a` and `libantt_facade` from that run. Keep the two zip files in `~/Downloads`. If Safari opens them automatically, keep the original archives for the checksum step. The [workflow](../../.github/workflows/rattle-macos-ci.yml) keeps the library for only three days.
2. Start at the root of a clean checkout of **the same commit**. Compare the first line below with the run's commit and both SHA-256 sums with the artifact digests on the run. A compiler, library and sources from different runs can disagree.

```sh
git rev-parse HEAD
shasum -a 256 "$HOME/Downloads/stage-a.zip" "$HOME/Downloads/libantt_facade.zip"
```

The Linux job makes the native compiler. The Mac job builds its matching dynamic library. Copy the seven library crates as source, following the links in the checkout.

```sh
kit=$(mktemp -d "$HOME/rattle.XXXXXXXX")
unzip -q "$HOME/Downloads/stage-a.zip" rattle -d "$kit"
unzip -q "$HOME/Downloads/libantt_facade.zip" libantt_facade.dylib -d "$kit"
chmod +x "$kit/rattle"
for lib in core os access heap global alloc std; do
    mkdir -p "$kit/library/$lib"
    cp -RL "rattle/library/$lib/src" "$kit/library/$lib/"
done
cp stack/cargo-rattle/cargo-rattle "$kit/"
```

If the artifacts have expired, use a newer run with its matching checkout. To build on the Mac itself with a trusted seed compiler, follow the [native bootstrap](../bootstrap/macos/README.md). It has its own hello-world test and needs Rust and the Xcode command line tools.

### From a test archive

Start in a new folder containing just the trusted [compiler archive](../../.github/scripts/rattle_macos_package.py) and its checksum. Check the archive before extracting it, then check the individual files. The second check is silent on success.

```sh
shasum -a 256 -c rattle-aarch64-macos.tar.gz.sha256 &&
    tar -xzf rattle-aarch64-macos.tar.gz &&
    (cd rattle-aarch64-macos && shasum -a 256 --quiet -c SHA256SUMS) &&
    kit="$PWD/rattle-aarch64-macos"
```

A browser can mark the archive as downloaded from the internet. On macOS, tar can carry that quarantine mark to both the compiler and its library. Run the diagnostics [below](#if-it-fails) if the compiler is blocked. Check the source and checksum before deciding whether to allow it. A checksum from the same download alone cannot establish who published it.

## Build and run a first program

Keep `rattle`, `libantt_facade.dylib`, `library/` and `cargo-rattle` together. The ad hoc signature checks the executable's bytes. It cannot tell you who built it. Check the commit and `target arm64-macos` in the version line.

```sh
codesign --verify "$kit/rattle" &&
    "$kit/rattle" --version &&
    printf 'Compiler folder: %s\n' "$kit"
```

Make a project outside the compiler folder. The script runs directly with Python, so you don't need Rust's Cargo for this.

```sh
work=$(mktemp -d "$HOME/Rattle demo.XXXXXXXX")
cd "$work"
python3 "$kit/cargo-rattle" new --no-agents hello
cd hello
python3 "$kit/cargo-rattle" run --compiler "$kit"
```

After the note that nothing was proved, the program prints `Hello, Rattle! Twice 21 is 42.` Edit `src/main.rt` and repeat the last line to run your changes. To check the project and run an optimized build of the same program, stay in `hello`.

```sh
python3 "$kit/cargo-rattle" check --compiler "$kit"
python3 "$kit/cargo-rattle" build --release --compiler "$kit"
file target/release/hello
./target/release/hello
```

Expect `Mach-O 64-bit executable arm64` and the same answer. [`cargo-rattle`](../../stack/cargo-rattle/cargo-rattle) calls `rattle build --unproved --target arm64-macos` and adds `-O3 --whole-program` for release.

If you call the compiler yourself, **pass the target explicitly**. The host in `--version` is the Mac, but the default target, first in `--print target-list`, is `x86_64-linux`.

## What works and what does not

- **Projects.** The compiler builds a whole program from source. On a Mac, `check` builds the selected programs and checks any remaining libraries with a temporary program. To check only the libraries, run `cargo rattle check --lib`. Neither `check` nor `watch` runs the temporary program. The compiler still cannot build a library on its own. The [Mac tests](../../.github/workflows/rattle-macos-ci.yml) run a library example with `test --doc` and exercise [incremental builds](../bootstrap/macos/tests/arm64_incremental/run_tests.py), including recovery after a bad edit.
- **System calls.** The [runtime](../compiler/backend/arm64/src/runtime.rt) translates Linux calls to Darwin's `libSystem`. The [native tests](../bootstrap/macos/check_native.py) exercise file I/O, clocks, threads, sockets and child processes. There is no separate `os::macos` with contracts for these calls yet. Memory mapping is internal to the runtime. See [where the two systems differ](../bootstrap/macos/README.md#numbers-that-linux-and-darwin-give-differently) and [tests the port skips](../bootstrap/macos/exceptions.json), including Linux's `signalfd`.
- **Proofs.** `cargo-rattle prove` exits with status 1 on macOS. In a [source build](../bootstrap/macos/README.md#proof-boundary), an AnTT verdict for ARM64 covers MIR, the compiler's intermediate code. It stops before instruction selection, the Darwin runtime and the Mach-O writer. The [ARM64 model](../../arm64-model/README.md) covers a subset of the instructions. Matching compilers after a [self-hosted rebuild](../bootstrap/macos/README.md#rebuild-the-full-compiler-and-test-it) demonstrate reproducibility for that build. Neither result proves the executable correct.

## If it fails

Run the diagnostics against this copy. They check the dynamic library, look for the standard library and try building and running a new project. The proof check is skipped on macOS.

```sh
RATTLE_COMPILER="$kit/rattle" python3 "$kit/cargo-rattle" doctor
```

| Symptom | What to check |
|---|---|
| `uname -m` says `x86_64` | On an Apple silicon Mac, open Terminal without Rosetta. The preview doesn't target Intel Macs. |
| Python is too old | Put Python 3.11 or later first on your path, or give its full path in place of `python3`. |
| `dyld` can't load `libantt_facade.dylib` | Restore the library beside the compiler from the same run. If macOS blocks a download, check its origin before running it. |
| Missing standard library | Check for `library/std/src/lib.rt` inside `$kit`. The Linux and Windows packages use prebuilt interfaces instead. |

When reporting a problem, include the Mac and Python versions, compiler commit, exact command and smallest example that fails. [Issue #32](https://github.com/rattle-foundation/rattle/issues/32) tracks the port. [Ethan (@ethaenall) integrated the native bootstrap](https://github.com/rattle-foundation/rattle/pull/294) on top of [xymoxy’s port and the other contributors’ work](../bootstrap/macos/README.md#source-and-credit). See also the [whole-function hardware checks](https://github.com/rattle-foundation/rattle/pull/293) and [Mach-O table readback](https://github.com/rattle-foundation/rattle/pull/507).
