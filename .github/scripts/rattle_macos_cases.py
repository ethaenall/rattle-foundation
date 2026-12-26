# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Exercise only the tools and source crates in an unpacked Mac package."""
from concurrent.futures import ThreadPoolExecutor
import re
import shutil
import struct
import sys


TYPE_ERROR = "fn main() { let x: u32 = true; }\n"
SYNTAX_ERROR = "fn main() { let x = ; }\n"


def program(value):
    return f"""#[unconfined]
fn main() {{
    let mut values = Vec::new();
    values.push(13u32);
    values.push({value}u32);
    println!("合計 {{}}", values[0] + values[1]);
}}
"""


def output(name, done, expected):
    if done.stdout != expected:
        raise ValueError(f"{name}: expected {expected!r}, got {done.stdout[:300]!r}")


def diagnostic(stderr, message, location):
    # Check the location belonging to this error, even with several edits on stderr.
    lines = stderr.splitlines()
    for error, place in zip(lines, lines[1:]):
        if error == f"error: {message}" and place.lstrip().startswith("--> ") and place.endswith(location):
            return
    raise ValueError(f"missing {message!r} at {location}: {stderr[-1000:]}")


def deployment(run, name, exe):
    """Read the deployment target, independent of the SDK used to link the file."""
    info = run(name + "-deployment", ["/usr/bin/otool", "-l", exe]).stdout
    commands = re.split(r"(?m)^[ \t]*cmd[ \t]+", info)[1:]
    builds = [block for block in commands if block.partition("\n")[0].strip() == "LC_BUILD_VERSION"]
    if len(builds) != 1:
        raise ValueError(f"{name}: expected exactly one LC_BUILD_VERSION")
    platforms = re.findall(r"(?m)^[ \t]*platform[ \t]+(\S+)[ \t]*$", builds[0])
    if len(platforms) != 1 or platforms[0].lower() not in {"1", "macos"}:
        raise ValueError(f"{name}: expected the macOS platform, got {platforms}")
    versions = re.findall(r"(?m)^[ \t]*minos[ \t]+(\S+)[ \t]*$", builds[0])
    if len(versions) != 1 or not re.fullmatch(r"[1-9][0-9]*\.[0-9]+(?:\.[0-9]+)?", versions[0]):
        raise ValueError(f"{name}: missing or invalid minos in LC_BUILD_VERSION")
    if tuple(map(int, versions[0].split("."))) > (15, 0, 0):
        raise ValueError(f"{name}: minos {versions[0]} is newer than macOS 15.0")
    return versions[0]


def native(run, name, exe):
    # A successful launch under Rosetta would not establish the architecture.
    with exe.open("rb") as f:
        header = f.read(16)
    if len(header) != 16 or struct.unpack("<II4xI", header) != (0xFEEDFACF, 0x0100000C, 2):
        raise ValueError(f"{name}: expected an arm64 Mach-O executable")
    deployment(run, name, exe)
    run(name + "-signature", ["/usr/bin/codesign", "--verify", "--strict", exe])


def project(package, work, run):
    cargo = [sys.executable, "-I", "-B", package / "cargo-rattle"]
    run("cargo-new", [*cargo, "new", "--no-agents", "sample"])
    folder = work / "sample"
    source = folder / "src/main.rt"
    if not (folder / "Rattle.json").is_file() or not source.is_file():
        raise ValueError("cargo-rattle new did not create a manifest and source file")

    def command(name, *args, fail=False):
        return run(name, [*cargo, *args, "--compiler", package], cwd=folder, fail=fail)

    built = command("cargo-build", "build", "-j", "2")
    if "nothing was proved" not in built.stderr:
        raise ValueError("the Mac build lost its warning about proofs")
    debug = folder / "target/debug/sample"
    native(run, "cargo-debug", debug)
    before = debug.stat()
    cached = command("cargo-run", "run", "-j", "2")
    output("new project", cached, "Hello, Rattle! Twice 21 is 42.\n")
    after = debug.stat()
    if (before.st_ino, before.st_mtime_ns) != (after.st_ino, after.st_mtime_ns):
        raise ValueError("cargo-rattle rebuilt an unchanged project")

    # A failed rebuild may keep the last successful binary. It must never run it.
    source.write_text(TYPE_ERROR, encoding="utf-8")
    refused = command("cargo-run-invalid", "run", "-j", "2", fail=True)
    if refused.returncode != 101:
        raise ValueError(f"invalid project exited {refused.returncode}, expected 101")
    output("invalid project", refused, "")
    diagnostic(refused.stderr, "expected `u32`, found `bool`", "src/main.rt:1:26")
    source.write_text(program(31), encoding="utf-8")
    command("cargo-check", "check", "-j", "2")
    output("repaired project", command("cargo-recover", "run", "-j", "2"), "合計 44\n")
    release = command("cargo-release", "build", "--release", "-j", "2", "-v")
    if not {"-O3", "--whole-program"}.issubset(release.stderr.split()) or "nothing was proved" not in release.stderr:
        raise ValueError("the Mac release build must request whole-program -O3 and warn about proofs")
    exe = folder / "target/release/sample"
    native(run, "cargo-release", exe)
    output("cargo release", run("cargo-release-run", [exe]), "合計 44\n")
    proof = command("cargo-prove", "prove", fail=True)
    if proof.returncode != 1 or "nothing models macOS" not in proof.stderr:
        raise ValueError(f"unexpected reason for refusing prove: {proof.stderr[-500:]}")


def compiler(package, work, run):
    source, exe = work / "incremental.rt", work / "edited program"
    lib = package / "library"
    args = [package / "rattle", "build", "--unproved", "--target", "arm64-macos",
            "--threads", "2", "--crate-name", "sample", "--output", exe,
            "--library-crates", "core,os,access,heap,global,alloc,std"]
    crates = [f"core={lib}/core/src/lib.rt", f"os={lib}/os/src/lib.rt,core",
              f"global={lib}/global/src/lib.rt,core", f"access={lib}/access/src/lib.rt,core,os",
              f"alloc={lib}/alloc/src/lib.rt,core,global", f"heap={lib}/heap/src/lib.rt,core,os,access,alloc",
              f"std={lib}/std/src/lib.rt,core,os,access,heap,global,alloc", f"sample={source},core,os,std"]
    edits = [("cold", program(29), 42), ("edit", program(58), 71),
             ("type", TYPE_ERROR, None), ("syntax", SYNTAX_ERROR, None), ("recover", program(31), 44)]

    def exchange(proc):
        # The compiler reads the first source at launch and each edit on a newline.
        replies = []
        for name, text, expected in edits:
            if replies:
                source.write_text(text, encoding="utf-8")
                proc.stdin.write("\n")
                proc.stdin.flush()
            line = proc.stdout.readline()
            replies.append(line)
            if line != ("failed\n" if expected is None else "ok\n"):
                return replies, f"incremental {name}: unexpected status {line!r}"
            if expected is None:
                if exe.exists():
                    return replies, f"incremental {name}: stale executable after a rejected edit"
            else:
                # Keep each version for a separate native execution after the session.
                try:
                    shutil.copy(exe, work / name)
                except OSError as error:
                    return replies, f"incremental {name}: {error}"
        return replies, None

    def session(proc):
        # Drain diagnostics during every edit, even if they exceed a pipe buffer.
        with ThreadPoolExecutor(max_workers=1) as pool:
            errors = pool.submit(proc.stderr.read)
            with proc.stdin:
                replies, failure = exchange(proc)
            # communicate() can bypass replies already buffered by readline.
            tail = proc.stdout.read()
            err = errors.result()
            proc.wait()  # Reap before raising. The session timer still bounds the wait.
        if failure:
            raise ValueError(f"{failure}: {err[-1000:]}")
        if tail:
            raise ValueError(f"extra incremental replies: {tail[:200]!r}")
        return "".join(replies), err

    source.write_text(edits[0][1], encoding="utf-8")
    result = run("incremental", [*args, "--incremental", *crates], interact=session)
    diagnostic(result.stderr, "expected `u32`, found `bool`", "incremental.rt:1:26")
    diagnostic(result.stderr, "expected an expression", "incremental.rt:1:21")
    for name, _, expected in edits:
        if expected is not None:
            native(run, "incremental-" + name, work / name)
            output(name, run("incremental-" + name, [work / name]), f"合計 {expected}\n")
    # Build the recovered source afresh. -O3 alone can retry with fewer optimizations.
    exe.unlink()
    run("optimized", [*args, "-O3", "--whole-program", "--no-fallback", *crates])
    native(run, "optimized", exe)
    output("optimized", run("optimized-run", [exe]), "合計 44\n")


def exercise(package, work, run):
    project(package, work, run)
    compiler(package, work, run)
