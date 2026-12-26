# Rattle

*This README is from upstream. "We" in it means the Rattle authors at Anthropic, not the maintainers of this project.*

Rattle is a Rust-like language whose programs can be proved correct. This folder contains the language: its compiler, program logic, standard library and examples. If you are new to Rattle, start with [the guide](docs/GUIDE.md). Building the compiler takes hours (see [Building from source](#building-from-source)).

## How it works

- **Contracts**: Functions declare `requires` and `ensures` contracts written in AnTT. The compiler turns each function into proof obligations, discharges the routine ones from the borrow checker, and leaves the rest to a tactic or [handwritten proof](docs/BY_HAND.md).
- **Verified unsafe code**: `unsafe` blocks are verified along with everything else, so a verified program without foreign code has no undefined behavior.
- **A Rust dialect**: Rattle supports a Rust dialect, similar to how Rust handles editions. You can start from [ordinary Rust](tests/dialect/README.md) without contracts and get memory safety proofs, often without manual proof effort.
- **A verified backend**: Proofs are about MIR, the compiler's intermediate representation, and [the backend's theorem](compiler/backend/refinement/README.md) carries them down to the executable for programs without foreign code. The front end, which lowers source to MIR, is proven memory safe apart from its calls into AnTT, but we trust it to be correct.
- **Self-hosting**: The compiler is written in Rattle and [bootstraps from AnTT](#bootstrapping).

## Bootstrapping

The Rattle compiler is written in Rattle, so something else has to compile it first. Rattle uses AnTT for this, which means that you can [build the whole toolchain from source](#building-from-source) without a prebuilt Rattle binary.

1. **Build AnTT**: Cargo builds AnTT, which can run programs as well as check proofs. This currently trusts the production implementation of AnTT in Rust.
2. **Build a first compiler**: AnTT runs a small Rattle compiler that is itself written in AnTT, with a reference front end and a simple, verified backend. This compiles the real compiler's source into an executable.
3. **Self-host**: The compiler then rebuilds itself multiple times, ending with two O3 builds that must match byte for byte.

The final `rattle` executable is not verified, since it statically links AnTT and we build it without checking proofs. To avoid trusting it to check its own backend, we also [recheck those proofs](bootstrap/recheck/README.md) with AnTT alone. See [the bootstrap's README](bootstrap/README.md) for each stage and what is trusted.

## Limitations

Rattle proves executables for x86-64 Linux only. The previews for [Windows](docs/windows.md) and [macOS on Apple silicon](docs/macos.md) build and run programs without a proof of the executable. Other targets are tracked in [ROADMAP.md](../ROADMAP.md). The language and standard library are [incomplete](docs/GUIDE.md#what-is-missing).

A verified program can still abort by running out of stack or heap, and the backend's theorem allows a stack overflow at any call. [The threat model](docs/THREAT_MODEL.md) enumerates the trusted base and lists known holes.

## Getting started

The quickest way to try Rattle is the download: [0.1.0-preview.2](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.2) holds the compiler for Linux and Windows on x86-64, with no build. The [main README](../README.md#get-started) shows how to check and run it. It is early, nobody has audited it, and on Windows it proves nothing. The rest of this section builds the compiler from source.

You will need x86-64 Linux with AVX2, 16 GiB of memory, about 10 GB of disk, network access, gcc, and [Bazelisk](https://bazel.build/install/bazelisk) installed as `bazel`. [Build the compiler from source](#building-from-source), which takes four to six hours and also needs rustup and 32 GiB of memory, and then run the following from this folder.

```sh
echo hello | bazel run //tests/programs/cat   # prove a program that copies its input, and run it
bazel test //tests/runner/stack:stack_test    # run a crate's #[test] functions
```

The first build checks the logic and standard library, which takes about 5 minutes on 12 cores. See [`tests/outside`](tests/outside) for how to use Rattle from your own Bazel module.

## Building without proofs

`rattle build --unproved` skips all proofs, which is the fastest way to iterate. Rattle makes no guarantees for these builds, and even safe code can corrupt memory.

```sh
bazel build --output_groups=code //library/{core,os,access,heap,global,alloc,std}
build/rattle build --unproved --crate-name bank --output build/bank \
    --library-crates core,os,access,heap,global,alloc,std \
    $(for c in core os access heap global alloc std; do echo $c=bazel-bin/library/$c/$c.rti; done) \
    bank=tests/first_programs/bank/src/main.rt,core,std
build/bank
```

## Building from source

Bootstrapping the compiler took 2 h 15 min on 16 hardware threads, with a peak of 28 GB of memory (including the page cache) and 8 GB of disk; allow 32 GiB of memory. The stages and the comparison of the result with the published package are in [the record](docs/bootstrap-linux.md). You will need [rustup](https://rustup.rs), network access, Bash 4.4 or later, the GNU command line tools (coreutils 8.31 or later), and the x86 model in `../x86-model`. Then run:

```sh
(cd ../antt && rustup target add x86_64-unknown-linux-musl)
./bootstrap.sh
```

This builds AnTT with Cargo, uses AnTT to build a first compiler, and then rebuilds the compiler with itself four times, checking that the last two builds match byte for byte. The result is in `build/rattle`. The compiler prints its version and commit in `rattle --version`, and both are compiled into it, so two builds have the same bytes only if they were given the same two values. To get the bytes of a release, export `RATTLE_VERSION` (for example `0.1.0-preview.3`) and `RATTLE_COMMIT` (the 40 digits of the commit the release was built from) before you run `./bootstrap.sh`; without them, the version is unknown and the commit is the one of your checkout. A healthy run can be silent for an hour, and it prints a harmless note that some functions aren't compiled. After editing the compiler or the logic, run `./bootstrap.sh build/rattle` to rebuild from your existing compiler in about 45 minutes.

### Less disk

A proof run keeps, for each step, the cache that AnTT builds it with, and no step reads it again. On a whole run these caches were 79 of 155 GB, as measured on the machine that builds the release. `--config=small-disk` does not keep them: each step starts with an empty cache and removes it when it ends, so a step never meets a cache that another wrote.

```sh
bazel build --config=small-disk //library/core:core
```

The results are the same files, byte for byte, and take the same processor time. In trials of `//library/core:core` the output went from 4.02 to 1.85 GB (54 % less), and a program with its verdict from 7.77 to 3.47 GB. The one thing that needs those caches is [the recheck of the proved compiler](bootstrap/recheck/README.md), so build what you recheck without this option.

## Testing

The tests run unverified programs, so we recommend running them in a sandbox. These take about 90 and 45 minutes on 12 cores, and you should allow 32 GiB of memory and 100 GB of disk.

```sh
bazel test --define checked=off //...              # tests, and proofs of the logic, library and examples
bazel test //compiler:proved //compiler:verdicts   # the compiler's own proofs
```

The `rattle` executable checks these proofs itself, and it is not verified since it links AnTT and musl. You can [recheck the backend's proofs](bootstrap/recheck/README.md) with AnTT alone.

## Layout

| Folder | Contents |
|---|---|
| `compiler/` | The compiler, as ordinary Rattle crates |
| `library/` | `core`, `alloc`, `std` and the allocators, with their proofs |
| `logic/` | The semantics of MIR and the program logic, as AnTT libraries |
| `bootstrap/`, `reference/` | The backend and front end, written in AnTT, that bootstrap the compiler |
| `examples/` | Larger verified programs, such as [a compiler](examples/exprc/README.md), [zlib](examples/zlib/README.md) and [a ray tracer](examples/ray_tracer/README.md) |
| `tests/` | Compiler tests and [smaller verified programs](tests/programs/README.md) |
| `docs/` | The guide, the threat model, references for [macros](docs/MACROS.md) and handwritten proofs, and pages on [Windows](docs/windows.md) and [macOS](docs/macos.md) |
| `tools/` | [The formatter](tools/format/README.md), [a tracer](tools/tracer/README.md) and other utilities |
| `bazel/`, `antt/` | Bazel rules and links to AnTT's libraries |
| `third_party/` | Ported code, and the licenses of the projects that Rattle builds on |

Each crate keeps its specifications in `specs/` and its proofs in `proofs/`. See [RELATED_WORK.md](RELATED_WORK.md) and [NOTICE](NOTICE) for the work that Rattle builds on.
