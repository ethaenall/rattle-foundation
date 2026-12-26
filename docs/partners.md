# Partner projects

Projects of other people that are built with a published Rattle compiler, so that anyone can see whether the release builds real programs, how long it takes, and whether a build gives the same bytes twice. The list is `tools/partners/projects.json`: the project, its address, a pinned commit, and its Bazel targets. A project is on it only after its author agreed.

Each target is built twice, each time with a new output volume and a new product volume, in a container without network. The table has what the last run found.

<!-- results: python3 tools/partners/check.py --table results.jsonl -->
| project | target | exit | seconds (run 1, 2) | peak memory | size | same bytes twice | compiler |
|---|---|---|---|---|---|---|---|
| bob | `//:bob` | 0, 0 | 22, 24 | 1.1 GiB | 1.17 MB | yes | `49a6dd26898f` |
| bob | `//:bob_proved` | 0, 0 | 775, 854 | 8.6 GiB | 1.59 MB | yes | `49a6dd26898f` |
| cascabel | `//core:cascabel_core` | 0, 0 | 684, 510 | 8.6 GiB | 4.64 MB | yes | `49a6dd26898f` |
| cascabel | `//examples/hello:hello` | 0, 0 | 627, 738 | 8.9 GiB | 1.41 MB | yes | `49a6dd26898f` |
| merm | `//crates/merm_core:merm_core` | 0, 0 | 500, 548 | 8.7 GiB | 4.64 MB | yes | `49a6dd26898f` |
| merm | `//:merm` | 0, 0 | 479, 514 | 8.8 GiB | 0.23 MB | yes | `49a6dd26898f` |

The run of this table: preview 2 as it was published (`rattle-x86_64-linux.tar.xz`), one run for all three projects, one target at a time with 4 CPUs and 10 GB, on a machine that did a lot of other work beside it (its load stayed above 100). So the seconds are rough, and the rest isn't.

"Peak memory" is the largest sum of the resident sizes of all processes in the container, sampled every two seconds. "Same bytes twice" says whether every output file of the two builds of a target has the same SHA-256, and "size" is all of them together. The run of this table looked at the first file only, for both columns (see below). The compiler is named by the first 12 digits of its SHA-256; `results.jsonl` of a run has the full hashes, the exit status of both runs and the size.

## The projects

| project | what it does | how it is checked |
|---|---|---|
| [Bob](https://github.com/Bndrwe/bob) | A 3D modeling, lighting and rendering engine for AI agents | Proved in part: its `BUILD.bazel` says that `//:bob_proved` proves every operator, index and float operation in `src/` safe, and the contracts of its `kernel`. The release binary `//:bob` is built with the proofs skipped |
| [Cascabel](https://github.com/jsl/cascabel) by [Justin Leitgeb](https://github.com/jsl) | A web framework for Rattle | At the project's own compiler pin the [core contracts are proved](https://github.com/jsl/cascabel/blob/9c306294f909b70a8d8f114bd432158e3522557f/core/PROOF-STATUS.md). The notes app has a self-check that the partner build does not run. The server is experimental and has no whole-server proof. |
| [merm](https://github.com/apenugon/merm) by [Akul Penugonda](https://github.com/apenugon) | A Mermaid-to-SVG renderer in one static binary | Proved in part. Its [`PROOFS.md`](https://github.com/apenugon/merm/blob/3ea3c599021d2ae6e32ee9d5109e9f3924774c1e/PROOFS.md) says that the whole program `//:merm` is proved safe (no out-of-bounds access, no integer overflow, no division by zero), and that the contracts of `merm_core` are proved: which bytes an XML escape leaves as they are and that an escaped byte grows to at most 6, that a canvas size is always from 120 to 32768, glyph widths and node boxes, and some bounds and orders of the layout (non-overlap and containment tests, lifelines that only move right). It lists as tested, not proved: the Mermaid grammar, how a layout looks, and the file and standard-stream calls (`#[unconfined]`). The author calls it an early v0.1, and says that Rattle and AnTT have known soundness holes, so that the proofs are no security boundary. |
| [Proven](https://github.com/proven-api/Proven) by [hculap](https://github.com/hculap) | An API framework for coding agents: you declare the API and approve its contracts, the agent writes the handlers in Rattle and proves them | Proved in part. In `//runtime:runtime`, the function that sizes a request, `frame_extent`, [meets its contract](https://github.com/proven-api/Proven/blob/15221728cbb5aa00c300eca778729f62c7eac98f/runtime/src/lib.rt): the sum of header and body length if the header is at most 8192 bytes and the body at most 1024, and nothing otherwise. The rest of the runtime (parsing, routing, formatting, timing) is tested, not proved. `//toolchain/m1/app:inventory` is an early example, without an HTTP part and not written by Proven's generator; its two handlers are proved against [its contracts](https://github.com/proven-api/Proven/blob/15221728cbb5aa00c300eca778729f62c7eac98f/toolchain/m1/app/specs/Lib.antt): which answer is right, that a reservation takes exactly the requested quantity, that a refusal changes nothing, and that products not in the request stay as they were. Proven pins an older Rattle (`3237c14`). Both targets also build with previews 2 and 3, with no change to a proof. The project calls itself experimental. The partner build does not run the runtime's tests. |

The listings of [Cascabel](https://github.com/rattle-foundation/rattle/issues/327) and [merm](https://github.com/rattle-foundation/rattle/issues/364) use the `module` layout, which overrides the project's Rattle module with the release checkout during fetch, build and product lookup. The run of the table above compared only the first file that `bazel cquery --output=files` names for a target. The script now compares all of them. In that run the first file was the same 4.64 MB file for the cores of Cascabel and of merm (same size, same hash), so their "same bytes twice" says nothing about the code of either library; the programs' rows do. merm's `MODULE.bazel` and `BUILD.bazel` files were read at the pinned commit before the first fetch: they take modules from the central registry and a Rust toolchain by hash, and define no repository rule of their own.

[Proven](https://github.com/rattle-foundation/rattle/issues/532) was listed after the run of the table above, so it has no row there yet. It uses the `module` layout too. With the preview 3 package, both of its targets [built twice with the same bytes](https://github.com/rattle-foundation/rattle/issues/532). Its `MODULE.bazel` and the two `BUILD.bazel` files of these targets were read at the pinned commit: one dependency, the Rattle module, and no repository rule of their own.

"Proved" means that AnTT checks a stated property, and only that property; "tested" means that tests run it; "experiment" means that its author does not offer it for use yet. The words about a project are about the pinned commit.

The [README](../README.md#working-with) also names projects that we work with and that this check does not build. Elsewhere, [rattlebell](https://rattlebell.com) is an independent registry of Rattle packages, not run by this project.

## Ask to be listed

[Open an issue](https://github.com/rattle-foundation/rattle/issues/new/choose) as the author of the project, or with its author's yes written in the issue. Give its name, its address, what it does, whether it is proved, tested or an experiment, the commit to pin and the Bazel targets to build.

A listing is no review and no recommendation. Nobody here has audited a listed project, and a build that passes says that it builds, not that it is correct or safe. The author can ask to be taken off at any time.

## We use this in earnest

Nobody is listed here yet. The [README](../README.md#status) advises against production use today.

## Repeat it

You need Docker, Python 3.9 or newer, and the package of a release (`rattle-x86_64-linux`, as a `.tar.xz` or a `.tar.gz`):

    python3 tools/partners/check.py --package rattle-x86_64-linux.tar.xz --out results.jsonl
    python3 tools/partners/check.py --table results.jsonl

The script reads the package as a stream and refuses a name outside its folder and a link that is absolute, uses `..` or leaves the folder. It fetches this repository at the commit that the package was built from, and each project at its pinned commit. Then, for each target, twice: `bazel fetch` with network, and `bazel build` without. `--only NAME` runs one project (an unknown name is refused); `--docker "docker -H ssh://host"` uses Docker on another machine (a command that starts with `ssh` is refused: ssh would run half of a script outside the container); `--cpus` and `--memory` set the limits (a proof of a large project wants 12 GB).

What this trusts, and what it does not. Nothing of a project runs on your machine: everything runs in containers, as an ordinary user, with no capabilities. The git fetch runs no code of the project. **`bazel fetch` does run code of the project**: it evaluates the project's `MODULE.bazel` and repository rules, which can start any program, and it has network. It sees only the volumes of that one run of that one project (sources, repository cache, output folder), holds no credential, and can write neither this repository's checkout nor the Bazel binary, which are mounted read-only. A project's own `tools/bazel` wrapper is never run (`BAZELISK_SKIP_WRAPPER=1`). The builds have no network at all, and each of the two runs of a target gets new volumes for the sources, the repository cache, the output and the product, with a new checkout and a new `bazel fetch` (so the project is downloaded twice per target); the only volumes that both builds see are the checkout of this repository and the Bazel binary, and both are read-only in a build. So the second build has nothing of the first to read. The hashes of the products and of Bazel are taken afterwards in a container that runs none of the project's code. Seconds and peak memory are read inside the build container, so a project's own code could misstate them. Treat a project you do not know as untrusted, and run the script on a machine that you can throw away.
