#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests that the cache's build id covers the dynamic library that AnTT is in, and the program that loads it.

    library_build_id.py [--target-dir DIR]

A small program loads a library with antt-elab in it and prints what `kernel_build` says. Here the library is built twice,
with one line of its own changed, and so is the program. Each pair of the two has to get an id of its own, and the first
library, built again from its first text, its first id. If the id went back to the main program alone, a stricter checker in
a rebuilt library would take the old one's "proved" from the cache (docs/macos-build-id.md, docs/windows-build-id.md).

It is for macOS and Windows. On Linux the id is the main program's, and AnTT is in no library there. It needs cargo and the
workspace's crates at hand (`--offline`), and builds antt-elab once: in DIR, or in a temporary folder.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ANTT = Path(__file__).resolve().parents[2]
WINDOWS = os.name == "nt"

MANIFEST = """[package]
name = "holds_antt"
version = "0.0.0"
edition = "2024"

[lib]
path = "lib.rs"
crate-type = ["cdylib"]

[dependencies]
antt-elab = {{ path = {elab} }}

[profile.dev]
opt-level = 1
debug = 0

[workspace]
"""

LIBRARY = """
#[unsafe(no_mangle)]
pub extern "C" fn line() -> i32 {{ {line} }}
#[unsafe(no_mangle)]
pub extern "C" fn say() {{
    if let Some(why) = antt_elab::artifact::build_unidentified_because() {{ println!("no id: {{why}}"); }}
    println!("{{}}", antt_elab::artifact::kernel_build());
}}
"""

PROGRAM = """
use std::ffi::{{CStr, c_char, c_int, c_void}};
#[cfg(windows)]
#[link(name = "kernel32")]
unsafe extern "system" {{
    fn LoadLibraryW(name: *const u16) -> *mut c_void;
    fn GetProcAddress(library: *mut c_void, name: *const c_char) -> *mut c_void;
}}
#[cfg(unix)]
unsafe extern "C" {{
    fn dlopen(name: *const c_char, mode: c_int) -> *mut c_void;
    fn dlsym(library: *mut c_void, name: *const c_char) -> *mut c_void;
}}
fn main() {{
    let path = std::env::args().nth(1).unwrap();
    #[cfg(windows)]
    let path: Vec<u16> = path.encode_utf16().chain([0]).collect();
    #[cfg(unix)]
    let path = std::ffi::CString::new(path).unwrap();
    // SAFETY: the names end with a zero byte, and the types are those of the library's own two functions.
    unsafe {{
        #[cfg(windows)]
        let (library, find) = (LoadLibraryW(path.as_ptr()), GetProcAddress);
        #[cfg(unix)]
        let (library, find) = (dlopen(path.as_ptr(), 2), dlsym);
        assert!(!library.is_null(), "the library doesn't load");
        let function = |name: &CStr| {{
            let it = find(library, name.as_ptr());
            assert!(!it.is_null());
            it
        }};
        let line = std::mem::transmute::<*mut c_void, extern "C" fn() -> c_int>(function(c"line"));
        println!("{{}} {line}", line());
        std::mem::transmute::<*mut c_void, extern "C" fn()>(function(c"say"))();
    }}
}}
"""


def run(command, cwd, **more):
    done = subprocess.run([str(it) for it in command], cwd=cwd, stdout=subprocess.PIPE, text=True, **more)
    if done.returncode:
        sys.exit(f"library_build_id: {command[0]} ended with {done.returncode}\n{done.stdout}")
    return done.stdout


def build_library(folder, target, line):
    """Builds the library with `line` in it, and copies it to a folder of its own. The file keeps its name."""
    (folder / "lib.rs").write_text(LIBRARY.format(line=line), encoding="utf-8")
    environment = dict(os.environ)
    # the file is looked for in the folder of a build for this machine
    environment.pop("CARGO_BUILD_TARGET", None)
    if WINDOWS:
        # with /Brepro, as rattle_host.dll has it; the first of these two would win over the second
        environment.pop("CARGO_ENCODED_RUSTFLAGS", None)
        environment["RUSTFLAGS"] = "-C link-arg=/Brepro"
    run(["cargo", "build", "--offline", "--target-dir", target], folder, env=environment)
    name = "holds_antt.dll" if WINDOWS else "libholds_antt.dylib"
    into = Path(tempfile.mkdtemp(dir=folder)) / name
    shutil.copy2(target / "debug" / name, into)
    return into


def build_program(folder, line):
    source = folder / "program.rs"
    source.write_text(PROGRAM.format(line=line), encoding="utf-8")
    into = Path(tempfile.mkdtemp(dir=folder)) / ("program.exe" if WINDOWS else "program")
    flags = ["-C", "link-arg=/Brepro"] if WINDOWS else []
    run(["rustc", "--edition", "2024", *flags, "-o", into, source], folder)
    return into


def main():
    options = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    options.add_argument("--target-dir", type=Path)
    options = options.parse_args()
    if not WINDOWS and sys.platform != "darwin":
        sys.exit("library_build_id: this is for macOS and Windows")

    folder = Path(tempfile.mkdtemp()).resolve()
    try:
        target = (options.target_dir or folder / "target").resolve()
        (folder / "Cargo.toml").write_text(MANIFEST.format(elab=json.dumps(str(ANTT / "crates/antt-elab"), ensure_ascii=False)), encoding="utf-8")
        for name in ("Cargo.lock", "rust-toolchain.toml"):
            shutil.copy(ANTT / name, folder)
        libraries = [build_library(folder, target, line) for line in (1, 2, 1)]
        programs = [build_program(folder, line) for line in (1, 2)]

        def id_of(program, library, lines):
            said = run([programs[program], libraries[library]], folder)
            found = re.fullmatch(r"(\d) (\d)\nsrc-[0-9a-f]+\.bid-([0-9a-f]+)\n", said)
            if "no id: " in said:
                sys.exit(f"library_build_id: FAILED: the program could not tell which build it is:\n{said}")
            if not found or (int(found[1]), int(found[2])) != lines:
                sys.exit(f"library_build_id: the program should print \"{lines[0]} {lines[1]}\" and then a build id, and printed:\n{said}")
            return found[3]

        first = id_of(0, 0, (1, 1))
        other_library = id_of(0, 1, (2, 1))
        other_program = id_of(1, 0, (1, 2))
        again = id_of(0, 2, (1, 1))
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    print(f"first library, first program   {first}")
    print(f"second library, first program  {other_library}")
    print(f"first library, second program  {other_program}")
    wrong = []
    if first == other_library:
        wrong.append("a change of the library alone leaves the id as it was: the new library would take the old one's cache")
    if first == other_program:
        wrong.append("a change of the program alone leaves the id as it was")
    if first != again:
        wrong.append(f"the first library, built again, has another id: {again}")
    if wrong:
        sys.exit("library_build_id: FAILED\n" + "\n".join(wrong))
    print("library_build_id: ok")


if __name__ == "__main__":
    main()
