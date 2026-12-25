# AnTT @VERSION@ for macOS (Apple silicon)

> **This is a preview, not a finished release.** It is not affiliated with or endorsed by Anthropic PBC. A proof that the checker accepts means the statement holds if the checker is right and the statement is the one you meant; the checker itself is not verified. Details are under "What checked means" below.
>
> **This is an early preview, and nobody has audited it.** There may be security bugs in it. Use it only on code that you trust, and don't rely on it for anything that matters yet.

AnTT is a proof assistant: a program that checks mathematical proofs, and the language you write them in. This is a preview. It works, it has
rough edges, and the list under "What does not work yet" is not short.

AnTT began as a research preview at Anthropic. This build is of a modified copy that volunteers maintain. See `NOTICE` for who wrote what.

This package is built from commit `@COMMIT@`.

## What you need

- A Mac with an Apple silicon chip (M1 or newer). The programs are **built for macOS 11 and later, tested on macOS 15**: the first is what the programs ask of the system, the second is the only macOS that the package was tried on (the runner of GitHub, see `BUILD-INFO.md`). Read the first as no promise that they start on macOS 11 to 14.
- Nothing else. No Rust, no Xcode, no Python, no network.
- About 250 MB of disk after unpacking.

## Unpack and check that it runs

Download `SHA256SUMS` from the same release page into the same folder. Then:

    grep ' \*antt-aarch64-macos.tar.gz$' SHA256SUMS | shasum -a 256 -c
    tar xzf antt-aarch64-macos.tar.gz
    cd antt-aarch64-macos
    shasum -a 256 -c --quiet SHA256SUMS
    ./antt --version

The checks print nothing but `OK` for the archive when every file is whole. The last command prints a line that starts with `antt @VERSION@+@SHORT@`: the
version, and the first twelve letters of the commit.

## Check the standard library

    ./antt check lib

This checks the whole standard library (`lib/`), several thousand definitions and proofs. It takes a few seconds. The result
is kept in a cache folder (`~/.cache/antt`, or the folder in `ANTT_CACHE_DIR`), so the next run takes a few seconds. The last line says how many declarations were admitted and
that none were refused, and the exit status is 0.

## Your first proof

`examples/first-proof/` is a small project: the natural numbers, addition, and two facts about it. Check it:

    ./antt check examples/first-proof

It says that 4 declarations were admitted and none refused. Open `examples/first-proof/src/Lib.antt` and read it: the comments say what each
line does. A project is a folder with a file `antt-project.json` and the source in `src/`. Its `mounts` line says where the standard library is.

## A proof that is refused

`examples/wrong-proof/` is the same project with one proof broken: the case for `suc n` of `plus_zero` has lost its `ap suc`.

    ./antt check examples/wrong-proof; echo "exit $?"

The checker says `TypeMismatch`, shows what it expected and what it found, and the exit status is 1. A refusal is the normal way AnTT tells
you what is wrong, and the message is meant to be read. Put `ap suc (plus_zero n)` back and it passes again.

Exit statuses: 0 everything was accepted, 1 something was refused, 2 you called it wrongly, 3 a limit of the checker was reached.

## If macOS refuses to start it

A download with `curl` or `gh` leaves no mark on the files, and you need none of what follows. Downloaded with a browser such as Safari, the files you unpack
carry the mark `com.apple.quarantine`, and macOS 27 refuses the first start with this message:

> **"antt" Not Opened**
>
> Apple could not verify "antt" is free of malware that may harm your Mac or compromise your privacy.

It has two buttons, "Move to Trash" and "Done". Press "Done". In the Terminal, `./antt` then ends with exit status 137 and prints nothing.
The file is not damaged: the programs carry only the signature that Apple's linker writes by itself (it is "ad hoc": it vouches
for no person), and Apple has not notarized them. After you have checked the sums above, remove the mark from this folder and nothing else:

    xattr -dr com.apple.quarantine antt-aarch64-macos

If you would rather not use the command: try to start `./antt` once, open System Settings, Privacy & Security, and press "Open Anyway" under the message
about `antt` (it stays there for about an hour after the refused start; do the same for `antt-core` if you use it).
Do this only to a download whose checksum matched the one that is published beside it.

## What "checked" means, and what it does not

When `antt check` says a declaration is admitted, a small kernel has checked its term against its type, after the larger elaborator, which
turns your text into terms, did its work. If the statement is what you meant and the checker has no bug, the theorem is true.

That is two conditions, and AnTT meets neither for you.

- **Is the statement the one you meant?** A proof of the wrong statement is a correct proof of the wrong thing. Read what you proved.
- **Is the checker right?** It is a program, and no part of it has itself been proved correct. `antt-core`, in this package, is a second, slower
  checker that rechecks the terms that `antt check` wrote to its cache (`./antt-core --help` prints how to call it, and exits with status 2, as a wrong call does). It is a second opinion, and no proof.
  A bug that makes a false statement pass would be a security problem for this project: see "Where to report".

## What does not work yet

- This is the package for Apple silicon. There is none for Intel Macs, and the Rattle compiler has no macOS package: it runs on x86-64 Linux and Windows.
- Nothing is signed by a developer, and nothing is notarized by Apple (see the next section). The checksums tell you that the file is the one that was published, not who made it.
- There is no installer and no package index. Libraries other than `lib/` have to be copied into a folder and mounted by hand.
- The editor support (`antt lsp`) and the formatter (`antt fmt`) are in the program, and are not tested for this package.
- Binaries built on other systems, or by another compiler, are not covered by these checksums.
- The package was made and tested on GitHub's macOS runner, not on a Mac of ours. Say in an issue what your macOS and chip are if something fails.

## What is in this folder

| | |
|---|---|
| `antt` | the checker and the editor server |
| `antt-core` | the slow second kernel |
| `lib/` | the standard library |
| `examples/` | the project of the first proof and the one that is refused |
| `licenses/`, `LICENSE`, `NOTICE`, `NOTICE-antt.md` | the licenses (Apache License 2.0) and the notices of the code that is built in |
| `BUILD-INFO.md`, `SHA256SUMS`, `VERSION` | what was built, from which commit, and the checksum of every file |

## Where to report

A fault: https://github.com/rattle-foundation/rattle/issues. Say which package, the output of `./antt --version`, the command, and what it
printed.

If AnTT accepts something false, or reading a crafted file crashes it or runs code: do not open a public issue. Use "Report a vulnerability" on
https://github.com/rattle-foundation/rattle/security, and describe the smallest input that shows it.
