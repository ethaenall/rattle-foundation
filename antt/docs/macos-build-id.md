# How the cache tells builds apart on macOS

AnTT's cache stores what one build of `antt` has checked. A cache entry is only sound for the build that wrote it: if a changed `antt` reads an older build's entries, it can accept something it would have refused. Stale caches are the first hole the [threat model](../../rattle/docs/THREAT_MODEL.md) lists. So the cache key must tell apart any two builds of `antt`, or of a program with AnTT in it, that could judge differently.

This page argues that the key does this on macOS. This copy added macOS support in commit 25eb98022; upstream supports Linux only.

## What the key is

`build_stamp()` in [`artifact.rs`](../crates/antt-elab/src/artifact.rs) joins two parts:

| Part | What it covers | Where it comes from |
|---|---|---|
| `src-<hash>` | The sources of `antt-elab` and the workspace crates it depends on by path | `build.rs`, at compile time |
| `bid-<uuid>` | The whole linked executable, and the dynamic library that AnTT is in, if it is in one | The linker's build id, read at run time |

On Linux the build id is the GNU build-id note, read through `/proc/self/exe`. macOS has no `/proc`, so there it is the UUID that the linker writes into the executable's `LC_UUID` load command.

A program can also have AnTT in a dynamic library that it loads. The executable's UUID says nothing about that library, so there the id is two UUIDs, 64 hex digits: the library's, then the executable's. The executable counts too, since a host's own code can decide what AnTT is given (["What a host may lean on"](packaging.md)). The `antt` command is one image, and its id is one UUID.

## Why the UUID tells builds apart

- **Apple's linker derives the UUID from the output.** By default `ld` hashes the file it writes and stores that hash as the UUID. Different code, a different compiler, different flags or a different dependency gives different bytes, and so a different UUID. The same bytes give the same UUID, which is correct: those are the same build. This is the linker of `antt`, and of any library that cargo builds.
- **Another linker has to do the same.** The id of a host that another linker wrote is as good as the UUID that this linker makes: it has to come from the host's code and data.
- **It is read from the running image, not from the file.** `own_load_commands` in `antt-process-sys` takes a function of `antt-elab` and asks dyld which image holds it (`dladdr`). It returns the load commands of that image as dyld mapped it, and those of image 0 (`_dyld_get_image_header(0)`), which is the main executable, if that is another. It checks the 64-bit magic and the file type of each first: `MH_EXECUTE` for the main executable, `MH_DYLIB` or `MH_BUNDLE` for a library. With `DYLD_INSERT_LIBRARIES`, image 0 is the inserted library (seen on macOS 27), which no id covers, so there is no id. A rebuild that replaces the file at the same path while `antt` runs cannot change the id it reports. Linux gets the same property from `/proc/self/exe`.
- **The parser refuses what doesn't hold together.** `uuid_among` returns nothing for a truncated command list, a command size under 8 or past the end, a short `LC_UUID`, or an all-zero UUID. Its unit test `a_build_id_is_read_from_an_lc_uuid_command_and_from_nothing_else` covers each case.
- **No id means no cache.** If there is no readable UUID, in either image where there are two, the stamp becomes unique to the process (`unidentified-<pid>-<time>`). Nothing is shared between runs, so a missing id cannot cause a stale hit. `antt` is then only slower. A host that runs its steps as separate processes, as Rattle does, cannot hand checked files from one step to the next, and refuses them.
- **The source part does not depend on the OS.** `build.rs` counts the macOS-only dependency (`antt-process-sys`) in the source hash only when the target is macOS. Linux and Bazel stamps are unchanged.

## Linker flags and later edits

| Case | Effect | Sound? |
|---|---|---|
| Default link | UUID is a hash of the output | Yes |
| `-no_uuid` | No `LC_UUID`, and so no id. macOS 27 doesn't even start such a program, or load such a library | Yes |
| `-random_uuid` | A new UUID on every link, even for the same bytes | Yes; equal builds stop sharing the cache |
| `strip`, `codesign`, `install_name_tool` after linking | The UUID stays; code and data are unchanged | Yes |
| Patching code or data after linking without changing `LC_UUID` | Two executables that differ share a key | **No.** This is outside the threat model, the same as editing the Linux build-id note: whoever can rewrite the checker can make it say anything |
| Setting a fixed UUID by hand | Same as the row above | **No**, for the same reason |

## What this does not cover

- Any other dynamic library: the id covers the one that AnTT's elaborator is linked into, with all that is linked into it, and no more. A host that keeps the code of a plug-in in a second library of its own has to name that in the plug-in's identity.
- Dynamic libraries such as `libSystem` are not in the UUID, just as `libc` is not in the GNU build id. A changed system library is trusted, like the rest of the toolchain.
- Native extensions are loaded separately and have their own rules ([native-extensions.md](native-extensions.md)).

## How it was checked

On Apple silicon, the id `antt report lib` prints equals `dwarfdump --uuid target/release/antt`, and a second `antt check lib` loads all 85 modules from the cache.

[`library_build_id.py`](../tools/library-build-id/library_build_id.py) loads AnTT from a dynamic library, and tests that a change of only the library, or only the program, changes the id. The two halves are the UUIDs that `dwarfdump --uuid` prints for the two files.

The linker's behavior was measured with `ld-27200` (Xcode's current linker): linking the same C file twice gave the same UUID; a file differing in one constant gave a different one; `-random_uuid` gave a new one each time.

To check a key change before trusting it, follow the advice in the [README](../README.md#trusted-base): run with a fresh `ANTT_CACHE_DIR` and the slow kernel.
