# Packages: a guide

This guide takes you from an empty folder to a Rattle package that you can pack, use in a program and publish. It uses only commands that `cargo rattle` has on `main`, and it says where each one stops. [The README](README.md) is the reference for every option; this page is the order to read in.

The outputs below are real, with long paths and hashes shortened. They come from running `cargo-rattle` (v0.1.0) on 21 December 2026 with Python 3.14 on Windows, in a scratch folder. Commands that need Bazel or a compiler were not run to the end here; each says so.

## What exists today

| You want to | Command | Needs |
|---|---|---|
| Start a package, build it, run it | `new`, `init`, `build`, `run`, `check`, `clean` | Python, and a [compiler package](README.md#start-a-program) |
| Make an archive of a package | `pack` | Python |
| Use a package in a program | `add URL`, `add NAME` | Python, the network for an `https://` URL, and the index for a `NAME` |
| Use a folder in place of a package | `add --path DIR` | Python |
| See the dependencies | `metadata`, `tree` | Python |
| Pin and copy them | `lock`, `vendor` | Python |
| Check a package against the index's rules | `publish`, `yank`, `unyank` | Python; `gh` only for `--submit` |
| Find and update packages | `search`, `update` | Python and a [filled index](#what-is-not-there-yet) |
| Use your own index, or short names for commands | [`.rattle/config.toml`](README.md#settings) | Python |
| Run tests | `test` | Bazel (`--doc`: a compiler) |
| Time programs | `bench` | A compiler |
| Install a program | `install --path DIR`, `uninstall` | Bazel |
| Keep and choose compilers | `toolchain` | Python; a compiler that you built or were given |
| Show a `proved` mark | `proof-status` | A `rattle.toml` |
| List what each function stands on | `status` | The source, and `target/prove` if `prove` ran |

`new` starts a package and `run` builds it with a downloaded compiler and runs it, with no proofs ([Start a program](README.md#start-a-program) says how; it never starts a compiler that lies in the current folder or above it, only one that you name or that is on `PATH`, beside the script or in `~/.rattle`, `~/Downloads` or `~`). What `new` writes already proves: `cargo rattle prove` in the new folder ends in `Proved`. The sections below write a package by hand, which is what `new` does for you, and publish it. Bazel builds and proves it ([Use a package](#use-a-package)).

## Install

`cargo rattle` is the Python script [`cargo-rattle`](cargo-rattle) in this folder. It needs Python 3.11 or later and nothing else. Put it on `PATH` as `cargo-rattle`, and Cargo runs it as `cargo rattle`.

On Windows, Cargo only finds `cargo-rattle.exe`: [the README](README.md#install) says how to make one, or run the script with Python instead. The first argument `rattle` that Cargo adds is optional:

```console
> python path\to\cargo-rattle pack
```

Check that it runs:

```console
$ cargo rattle --version
$ cargo rattle --help
```

## Make a package

A package is a `.zip` of source files with a manifest, `Rattle.json`. Nothing in it runs when it is fetched. Make a folder `tiny`:

```text
tiny/
  Rattle.json
  rattle.toml
  src/lib.rt
```

`Rattle.json` names the package and its crates. `path` is the crate's folder, and `deps` lists the crates it uses, and `std` is the standard library:

```json
{
  "name": "tiny",
  "version": "0.1.0",
  "crates": {
    "tiny": {"path": ".", "deps": ["std"]}
  }
}
```

`rattle.toml` holds what the index records and the manifest does not. Only `cargo rattle` reads it:

```toml
[package]
license = "Apache-2.0"
description = "Adds two numbers"
repository = "https://github.com/you/tiny"
```

`src/lib.rt`:

```rust
#![dialect(Rust)]

/// ```
/// assert_eq!(tiny::add(2, 3), 5);
/// ```
pub fn add(a: u32, b: u32) -> u32 {
    a.wrapping_add(b)
}
```

The rules that `pack` and the index apply, so that you meet them here and not later:

- **A name** is lowercase letters, digits, `-` and `_`, and starts with a letter: `tiny` or `tiny-text`, not `Tiny`. In code each `-` is a `_`: the crate of `tiny-text` is `tiny_text`. So `tiny-text` and `tiny_text` are one name, and a program can use only one of them. The index wants 3 to 64 characters and refuses a few reserved names. A name cannot be the name of a crate in Rattle's own library.
- **A version** is three numbers, like `0.1.0`.
- **Crates are named after the package**: `tiny`, or `tiny_` and more. A crate is known by its name alone, so two packages cannot share one.
- **Only some files are seen.** Below each crate's `src/`, `specs/`, `lemmas/` and `proofs/`, the build sees `.rt`, `.rs` and `.antt` files. A build file (`BUILD.bazel`, a `.bzl` file) or a symbolic link there is an error, and `pack` leaves build files out. The build writes its own.
- **The other keys of a crate** are `deps`, `test_deps`, `axioms`, `const_eval` (`prove` accepts it, and does it for every crate), `sliced`, `unproved`, `unproved_tests` and the limits on memory and threads. Any other key is an error. A package cannot have foreign code (`cc_deps`, `rust_deps`).
- **A library and a program in one crate**, `src/lib.rt` and `src/main.rt`, as in Cargo: `cargo rattle` reads it as the library `tiny` and the program `tiny_main` above it, which names `tiny` and reads the same `src/`. Everything that you do on the package works on both: `check`, `build`, `run`, `prove` and `status`. The program is `target/debug/tiny_main`, and `--bin tiny` or `--bin tiny_main` picks it. The `specs/`, `lemmas/` and `proofs/` of the folder are the library's. `prove` proves the program with the default tactic and without them, so a program that needs contracts or proofs of its own, or that declares the library's modules again with `mod`, gets a crate of its own (its own `path`, with `tiny` in `deps`). A package that others use is used by its library; its program is not built for them. **Bazel reads such a package differently:** its rules make one `rattle_library` from `src/lib.rt` and leave `src/main.rt` as a file that nothing compiles, so a Bazel proof of the package does not cover the program, and `cargo rattle prove` does.
- **At most 32 MiB** as an archive.
- **No other package yet**: see [below](#what-is-not-there-yet).

Pack it, from inside the folder:

```console
$ cargo rattle pack
cargo rattle: wrote tiny-0.1.0.zip (759 bytes)
  sha256: 988fe8332fb4ff57673225e499b78956ea88dd8690d0401fd23258222424c8ba
  upload it to a release, then: cargo rattle add <its-url>
```

The same files always give the same bytes, whatever their times and whatever machine packs them. So anyone can pack your commit and compare the hash. A second `pack` of this folder printed the same sha256.

Without a `Rattle.json`, `pack` makes one from a `rattle.toml` and a `BUILD.bazel`, so that an older repository can be packed. If no crate there fits the repository's name (`rattle-json` with the crate `json`), the package gets the name of its crate.

## Check as you type

```console
$ cargo rattle check        # once: names, types and borrows, and what is unused; exit 0, 101 or 1
$ cargo rattle watch        # again at every save, on one screen
$ cargo rattle watch --run --prove
```

`check` runs no program and proves nothing. On a Mac it builds each selected program and uses a
temporary program for any libraries left over. Use `check --lib` to check just the libraries.
`watch` shows separate answers for `check` (the code reads), `run` and `test` (with `--run`, `--test`)
and `proof` (`PROVED` only when
`cargo rattle prove` proved these very files, otherwise `NOT PROVED` and which functions changed). With
`--prove` the proof runs by itself when you stop typing (Linux). Editors use
`--message-format json`. The README has the details.

## Try your own Rust project

Before you port anything by hand, ask how much of a Rust project builds with Rattle. In the folder with its
`Cargo.toml`:

```
cargo rattle try
```

It works on a copy in `target/rattle-try` and leaves your project alone. The report says how many functions the
compiler made code for, what stops the others (counted by cause, with one place of each and what you can do), and
the smallest next step: the file that is nearest to building, and a function of numbers and slices that is worth
proving first. `cargo rattle try --json` gives the same for a tool. "Builds" means that the compiler made code for
it, not that it behaves as it does in rustc, and nothing is proved. A program that you then build with no proof checks each index, sum, division and shift as it runs, as Rust's debug build does; only `cargo rattle prove` shows that none of them can fail. Macros of other crates, proc macros and
`build.rs` are a wall: they are named, and not run. See the README for what the numbers mean.

## Test and time it

`test` and `bench` need a toolchain that this guide cannot give you in one line. Build the compiler first ([Rattle's README](../../rattle/README.md#building-from-source)).

```console
$ cargo rattle test                         # the rattle_test targets of a Bazel module
$ cargo rattle test --doc --compiler DIR    # only the examples in /// comments
$ cargo rattle bench --compiler DIR         # the programs in benches/
```

- `test` looks for a `MODULE.bazel` above the current folder, finds the `rattle_test` targets and runs `bazel test`. Without a module it stops:

      cargo rattle: no MODULE.bazel in ... or above it: run this inside a Bazel module with Rattle crates (the stack/ crates run with stack/rattle.sh instead)

- Doc tests build each example with `rattle build --unproved`. `DIR` holds `rattle` and `std/`, and `$RATTLE_COMPILER` names it too. `cargo rattle toolchain link NAME DIR` and `toolchain default NAME` save typing it ([the README](README.md#toolchains)). Without a compiler, the command refuses and exits 1:

      cargo rattle: 1 doc test in `tiny`, and no compiler to run them: name a compiler package (`rattle` and `std/`) with --compiler or $RATTLE_COMPILER, choose one with `cargo rattle toolchain`, or leave them out with --no-doc

- `bench` times whole programs, `benches/NAME.rt` or `benches/NAME/main.rt`, with criterion's lines. Nothing is proved there. The README says what is measured and what is not.

A filter picks a test target, not a single test, because the test harness cannot run one test alone.

## Use a package

Say you have an archive with a URL and a hash. In the folder of your program, next to its `MODULE.bazel`, run:

```console
$ cargo rattle add file:///C:/work/tiny/tiny-0.1.0.zip
cargo rattle: added tiny 0.1.0
  sha256: 988fe8332fb4ff57673225e499b78956ea88dd8690d0401fd23258222424c8ba
  wrote the entry into Rattle.json; Bazel fetches the archive and checks the hash at build time, so nothing here has to be believed
```

`add` takes an `https://` or a `file:///` URL. It downloads the archive, checks its manifest and writes `Rattle.json`:

```json
{
  "packages": {
    "tiny": {
      "version": "0.1.0",
      "url": "file:///C:/work/tiny/tiny-0.1.0.zip",
      "sha256": "988fe8332fb4ff57673225e499b78956ea88dd8690d0401fd23258222424c8ba"
    }
  }
}
```

A name from an index does the same without a download: `cargo rattle add tiny --index maraca` writes the entry of the newest version that is not yanked, and `cargo rattle add tiny@0.1.0 --index maraca` that of one version. There is no default index: without `--index`, the command lists the known ones and shows the one line, `registry.default = "maraca"` in `.rattle/config.toml`, that chooses for good. [The README](README.md#choosing-an-index) has the output.

That file is also the lock file: a build reads nothing else, and it checks the hash. A new release by someone else cannot change your build. While you work on a package and its user together, give a folder instead of a URL. `cargo rattle add --path ../tiny` writes `"tiny": {"version": "0.1.0", "path": "../tiny"}`, in place of the entry that was there.

`cargo rattle remove tiny` takes the entry out again, unless another listed package requires it.

Tell Bazel about the file once in `MODULE.bazel`, and list each package you use:

```python
crates = use_extension("@rattle//bazel:crates.bzl", "crates")
crates.from_file(file = "//:Rattle.json")
use_repo(crates, "tiny")
```

Then a package's crate is a dependency like any other, written `@PACKAGE//CRATE`:

```python
rattle_binary(
    name = "program",
    deps = ["@tiny//tiny", "@rattle//library/std"],
)
```

A working copy of all this, with a package that has two crates, is [`rattle/tests/packages`](../../rattle/tests/packages). `check.sh` there tests it and the refusals. Building `program` proves the package's crates from their source, like your own. The package's author is not believed.

**What to read before you trust a package.** Its contracts and `specs/`, not `proofs/`. A package with a weak `ensures` still builds and proves.

### See and pin what you have

All of these read local files. `metadata` and `tree` never download.

```console
$ cargo rattle tree
program (/work/app)
└── tiny v0.1.0

$ cargo rattle metadata --pretty    # the same graph as JSON, format_version 1
$ cargo rattle lock
cargo rattle: wrote Rattle.lock.json (1 package(s))
$ cargo rattle lock --locked
cargo rattle: Rattle.lock.json is up to date
```

`lock` writes what the archives say but `Rattle.json` does not: which packages each one `requires`. A build never reads `Rattle.lock.json`. It exists so that `--locked` can fail when it is out of date.

Vendor the sources, so that a build needs no network:

```console
$ cargo rattle vendor
cargo rattle: vendored tiny 0.1.0
...
{
  "packages": {
    "tiny": {
      "version": "0.1.0",
      "path": "vendor/tiny"
    }
  }
}
```

It copies each package into `vendor/`, after checking its hash and the index's rules for names. It prints, on standard output, the `packages` to put in place of the one in `Rattle.json`. A second run says `unchanged`. `--frozen` is `--locked` and `--offline`.

## Publish a package

The index is a Git repository, `rattle-foundation/crates-index`, with one JSON Lines file for each package. Publishing is adding one line to one file, by pull request. A bot validates it and merges. Read [the RFC](../../rfcs/0000-package-index.md) for every rule. `cargo rattle` checks the same rules on your machine first, so that a refusal comes before the pull request.

1. **Upload the archive** that `pack` made, as an asset of a release of your repository. GitHub's own archive of a tag is not the same bytes and is refused. The URL looks like `https://github.com/you/tiny/releases/download/v0.1.0/tiny-0.1.0.zip`. The index takes archives only from the hosts in its `hosts.txt`: `github.com` to begin with.

2. **Check it.** Nothing is sent:

   ```console
   $ cargo rattle publish --url https://github.com/you/tiny/releases/download/v0.1.0/tiny-0.1.0.zip
   cargo rattle: wrote tiny-0.1.0.zip (759 bytes); upload exactly this file
   cargo rattle: publish tiny 0.1.0 (sha256 988fe83..., 759 bytes)
     ok    the record is valid, and is the one that the validator builds from the manifest in the archive
     ok    the names in the archive follow V5 (one top folder, nothing that Windows or Bazel reads otherwise)
     ok    the host github.com is in hosts.txt
     ok    the name tiny is free
     note  the first version of a name makes you its owner (you, id 1000001)
     ...
   The index file is packages/ti/tiny.json (a new file). Add these lines at its end:

   {"t":"owners","github":[{"id":1000001,"login":"you"}]}
   {"t":"version","vers":"0.1.0","url":"https://github.com/you/tiny/releases/download/v0.1.0/tiny-0.1.0.zip","sha256":"988fe83...",...}
   Nothing was sent.
   ```

   It needs a license (`--license`, or `license` in `rattle.toml`). `--description` and `--repository` are optional. `publish` also takes a `.zip` that `pack` made, or the URL of an uploaded archive. It learns your numeric GitHub id from `gh api user`, a read. Without a signed-in `gh` it stops with `refused (owner-author)`; `--owner ID=LOGIN` gives the id yourself. Give `--owner ID=LOGIN` to work without `gh`. `--index FOLDER` checks against a checkout of the index.

3. **Send it.** The same command with `--submit` asks the URL for the archive, refuses if the bytes differ from the ones it hashed, and then, with your own `gh` login, forks the index, adds the line on a branch and opens the pull request. It prints those four steps before it takes the first. Or add the printed lines to the printed file yourself.

4. **Yank a bad version.** A yank is a new line, since no line of the index is ever changed. Locks that name the version keep building; `add` and `update` skip it:

   ```console
   $ cargo rattle yank tiny 0.1.0 "wrong sum for large numbers"
   $ cargo rattle yank tiny 0.1.0 --undo      # or: cargo rattle unyank tiny 0.1.0
   ```

   A yank prints its line and sends nothing unless you add `--submit`.

To bump a version, change `version` in `Rattle.json`, pack again and publish the new archive. An existing version never changes.

## Find and update packages

```console
$ cargo rattle search parser
$ cargo rattle update --dry-run
$ cargo rattle update              # moves each package to its newest compatible version
```

`search` reads `search.json` of the index's website, or a checkout of the index with `--index FOLDER`. `update` moves each entry of `Rattle.json` to the newest version that is not yanked and compatible with the one you have: the same first number, or the same first two while the first is 0. It writes `Rattle.json` and `Rattle.lock.json`. `--precise VERSION` sets one package, and `--dry-run` writes nothing. It never removes an entry. Both read the index; see the next section for what that gives today.

## Install a program

```console
$ cargo rattle install --path DIR          # DIR is a Bazel module with a rattle_binary
$ cargo rattle install --list
$ cargo rattle uninstall NAME
```

`install` builds a `rattle_binary` with `bazel build`, and copies the executable into `ROOT/bin`. `ROOT` is `--root`, else `$CARGO_INSTALL_ROOT`, else `$CARGO_HOME`, else `~/.cargo`. A proved program is proved by that build; `install` adds no way to skip a proof. Several programs in one module need `--bin NAME`. It records what it installed in `ROOT/.rattle-install.json`, and `uninstall` removes only what that file names.

## What is not there yet

| Missing | What happens today |
|---|---|
| `doc` | Not a command. The [`docs` command](../docs/README.md) writes API pages |
| Installing a package by name | `cargo rattle install tiny` is refused: `cannot install tiny from the index yet: a package archive holds crates and no build file ...`. Only `--path DIR` works. `--git` and `--registry` are not there |
| A package that needs another package | A manifest with `requires`, or a `deps` entry that names a crate of another package, is refused by `publish` and by `crates.bzl`, so no such package can be built. Only `std` and the crates of the package itself can be named |
| An index of our own | This project runs no index. `add NAME`, `search` and `update` read an index that you choose (`--index maraca`, run by others); `publish` and `yank` write for `rattle-foundation/crates-index`, which does not exist yet, and say so. |
| `audit`, `review`, `owners` | Planned in the RFCs, not commands |
| Lock file in the build | A build never reads `Rattle.lock.json` |
| Test of one test | The unit is a Bazel target |
| `bench` of one call | A sample is one run of a whole program |
| `proof-status` as a proof | It prints the `proved` mark and the `[proof]` table of `rattle.toml`. It checks nothing |
| `status` as a proof | It reads the source and `target/prove`, and starts no compiler. A verdict counts only while the SHA-256 of every file that the proof read, of the verdict, of the compiler and of the proof kit is the one that `prove` recorded; file times are never looked at. It lists no function that a macro writes, and it cannot say which functions the tests run, so it never says "tested" |

Packages are unproved as shipped: a build proves them from their source on your machine, and the mark on a website would only be a statement by whoever runs it.

## Tests of the tool

```console
$ cd stack/cargo-rattle
$ python3 -m unittest discover -s tests -v
```

## Where to read more

- [README.md](README.md): every option and every rule, command by command.
- [`rfcs/0000-packages.md`](../../rfcs/0000-packages.md): the design, and the order of its steps.
- [`rfcs/0000-package-index.md`](../../rfcs/0000-package-index.md): the index, its validator and its bot.
- [`stack/README.md`](../README.md#packing-and-publishing-a-crate): which crates of `stack/` are packages.
- [`rattle/bazel/crates.bzl`](../../rattle/bazel/crates.bzl): the build side, which reads `Rattle.json`.
