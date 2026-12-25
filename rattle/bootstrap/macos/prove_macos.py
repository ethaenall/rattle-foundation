#!/usr/bin/env python3
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0
"""Native macOS formal verification driver for Rattle (without Bazel).

Uses `build/rattle` + `build/libantt_facade.dylib` to:
  1. Check and cache the full Rattle AnTT logic (`rattle logic`) once for each build of the two
     and each state of the logic's sources.
  2. Prove standalone Rattle programs (`rattle theorem` + `rattle verdict`)
     and write an executable. A proof covers the program's MIR; no theorem covers ARM64 code.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO

MACOS_DIR = Path(__file__).resolve().parent
RATTLE_DIR = MACOS_DIR.parents[1]
REPO_DIR = RATTLE_DIR.parent
sys.path.insert(0, str(MACOS_DIR))
import generate_sources as gs  # noqa: E402

# The checker is in this library, which `rattle` loads from its own folder. On Linux it may be part of `rattle` itself.
LIBRARY = "libantt_facade.dylib" if sys.platform == "darwin" else "libantt_facade.so"


def collect_logic_libraries() -> list[tuple[str, Path]]:
    """Return all 42 `(library_name, src_dir)` pairs for `linux_logic` in dependency order."""
    if not (RATTLE_DIR / "build/call-table/src/Lib.antt").exists():
        subprocess.run([sys.executable, str(MACOS_DIR / "generate_mounts.py")], check=True)

    bazel_text = (RATTLE_DIR / "bazel/BUILD.bazel").read_text(encoding="utf-8")
    in_block = False
    entries: list[tuple[str, str]] = []
    for line in bazel_text.splitlines():
        if re.search(r'name = "(compiler_logic|stated_logic|logic|linux_logic)"', line):
            in_block = True
            continue
        if in_block:
            if line.strip() == ")":
                in_block = False
                continue
            m = re.search(r'"//([^"]+)":\s*"([^"]+)"', line)
            if m:
                entries.append((m.group(1), m.group(2)))

    result: list[tuple[str, Path]] = []
    for folder, library in entries:
        if folder == "antt:std":
            mapped = "antt/lib"
        elif folder == "antt:native":
            mapped = "antt/lib/native"
        elif folder == "antt:text":
            mapped = "antt/lib/native-text"
        elif folder == "antt:reals":
            mapped = "antt/lib/reals"
        elif folder == "antt:reals_classical":
            mapped = "antt/lib/reals-classical"
        elif folder.startswith("antt:"):
            mapped = "antt/port/" + folder[len("antt:") :]
        elif folder == "logic/linux/table":
            mapped = "build/call-table"
        else:
            mapped = folder
        result.append((library, RATTLE_DIR / mapped / "src"))
    return result


def compiler_identity(rattle: Path) -> str:
    """The SHA-256 of `rattle` and of the library beside it. Sizes and times don't tell builds apart: `cp -p` keeps them.
    What this can't see, antt's own build id does: a library that the loader takes from elsewhere, or one that is replaced
    between two steps."""
    library = rattle.with_name(LIBRARY)
    files = (rattle, library) if sys.platform == "darwin" or library.exists() else (rattle,)
    return "".join(f"{file.name} {hashlib.sha256(file.read_bytes()).hexdigest()}\n" for file in files)


def take_lock(lock: IO[str], *, shared: bool) -> None:
    """Locks an open file against other runs until it is closed, and waits for them if it has to. If the file has a lock
    already, `flock` gives that up first: another run may get in between, and two that both want more don't block each other.
    A step that the run starts has the lock too (`run_step`): if only this script is killed, nobody writes beside that step."""
    import fcntl  # not at the top: there is none on Windows, where the test of this file is skipped

    kind = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
    try:
        fcntl.flock(lock, kind | fcntl.LOCK_NB)
    except BlockingIOError:
        print(f"[prove] waiting for another run, which has {lock.name} ...", flush=True)
        fcntl.flock(lock, kind)


def run_step(cmd: list[str], *locks: IO[str]) -> int:
    """Runs one step of the compiler, which inherits these locks, and gives its exit code."""
    return subprocess.run(cmd, cwd=RATTLE_DIR, pass_fds=[lock.fileno() for lock in locks]).returncode


@contextlib.contextmanager
def checked_logic(rattle: Path, cache_dir: Path, threads: int) -> Iterator[tuple[Path, Path, list[tuple[str, Path]], IO[str]]]:
    """The logic's folder as this very compiler checked it from these sources: checked now, from an empty folder, unless the
    marker says that it was. No other run changes the folder before the `with` block ends: runs that reuse it share a lock,
    and a run that checks the logic has it alone, to its own end."""
    libs = collect_logic_libraries()
    cache_dir.mkdir(parents=True, exist_ok=True)
    hashes_file = cache_dir / "linux_logic.hashes"
    checked_dir = cache_dir / "checked_linux_logic"
    marker = cache_dir / ".logic_checked_ok"

    with (cache_dir / ".lock").open("a") as lock:
        for shared in (True, False):
            take_lock(lock, shared=shared)
            # (looked at anew under each lock: another run may have had it in between)
            new_hashes = "".join(gs.hash_library(name, src_dir) for name, src_dir in libs)
            identity = compiler_identity(rattle)
            marker_val = f"{identity}{hashes_file.name} {hashlib.sha256(new_hashes.encode()).hexdigest()}\n"
            if (
                marker.exists()
                and marker.read_text(encoding="utf-8") == marker_val
                and hashes_file.exists()
                and hashes_file.read_text(encoding="utf-8") == new_hashes
                and checked_dir.exists()
            ):
                break
        else:
            # The marker goes first, so that a run that is cut off leaves none.
            marker.unlink(missing_ok=True)
            remove_folder(checked_dir)
            hashes_file.write_text(new_hashes, encoding="utf-8")
            cmd = [
                str(rattle),
                "logic",
                "--crate-name",
                "checked_linux_logic",
                "--output",
                str(checked_dir),
                "--threads",
                str(threads),
                "--logic-hashes",
                str(hashes_file),
            ]
            for name, src_dir in libs:
                cmd += ["--logic", f"{name}={src_dir}"]
            print(f"[prove] checking {len(libs)} AnTT logic libraries with {rattle.name} ...", flush=True)
            t0 = time.monotonic()
            exit_code = run_step(cmd, lock)
            if exit_code != 0:
                raise RuntimeError(f"rattle logic failed with exit code {exit_code}")
            if compiler_identity(rattle) != identity:
                raise RuntimeError(f"{rattle.name} or {LIBRARY} changed while the logic was checked; run this again")
            marker.write_text(marker_val, encoding="utf-8")
            print(f"[prove] checked all {len(libs)} logic libraries in {time.monotonic() - t0:.1f}s", flush=True)

        yield hashes_file, checked_dir, libs, lock


@contextlib.contextmanager
def alone_with(output: Path) -> Iterator[IO[str]]:
    """No other run writes this theorem or program, or empties the cache beside it, before the `with` block ends. The lock file
    stays: if it were removed, a run that waits for it and a new one could both go on."""
    with output.with_name(output.name + ".lock").open("a") as lock:
        take_lock(lock, shared=False)
        yield lock


def remove_folder(folder: Path) -> None:
    """Removes a folder of checked files if it is there, and fails if it can't: nothing may be reused from it."""
    if folder.exists() or folder.is_symlink():
        shutil.rmtree(folder)


def start_step(output: Path) -> None:
    """Before `theorem` or `verdict`: each begins with an empty cache, which it keeps beside its output."""
    remove_folder(output.with_name(output.name + ".cache"))


def prove_standalone(
    rattle: Path,
    source: Path,
    crate_name: str,
    out_bin: Path,
    work_dir: Path,
    logic_cache: Path,
    threads: int,
    target: str,
    proof_files: list[str] | None = None,
    cpu: str | None = None,
    image: str | None = None,
    axioms: list[str] | None = None,
    dynamic_linker: str | None = None,
) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    out_bin.parent.mkdir(parents=True, exist_ok=True)
    theorem_file = work_dir / f"{crate_name}.theorem"
    if out_bin.resolve() == theorem_file.resolve():
        raise RuntimeError(f"the program can't have the path of its theorem file, {theorem_file}")
    with (
        checked_logic(rattle, logic_cache, threads) as (hashes_file, checked_dir, libs, *locks),
        alone_with(theorem_file) as theorem_lock,
        alone_with(out_bin) as program_lock,
    ):
        locks += [theorem_lock, program_lock]
        logic_args = [
            "--checked-logic",
            str(checked_dir),
            "--logic-hashes",
            str(hashes_file),
            "--threads",
            str(threads),
        ]
        for name, src_dir in libs:
            logic_args += ["--logic", f"{name}={src_dir}"]

        proof_args: list[str] = []
        for pf in proof_files or []:
            if "=" in pf:
                rel, raw_path = pf.split("=", 1)
                proof_args += ["--antt", f"{rel}={Path(raw_path).resolve()}"]
            else:
                p = Path(pf).resolve()
                proof_args += ["--antt", f"{p.name}={p}"]

        t0 = time.monotonic()
        cmd_thm = [
            str(rattle),
            "theorem",
            "--crate-name",
            crate_name,
            "--output",
            str(theorem_file),
            *logic_args,
            *proof_args,
            "--untracked",
            str(source),
        ]
        print(f"[prove] proving theorem for `{crate_name}` ({source.name}) ...", flush=True)
        start_step(theorem_file)
        exit_code = run_step(cmd_thm, *locks)
        if exit_code != 0:
            raise RuntimeError(f"rattle theorem failed with exit code {exit_code}")
        print(f"[prove] theorem PROVED in {time.monotonic() - t0:.1f}s ({theorem_file.stat().st_size:,} bytes)", flush=True)

        t1 = time.monotonic()
        cmd_verdict = [
            str(rattle),
            "verdict",
            "--crate-name",
            crate_name,
            "--target",
            target,
            "--output",
            str(out_bin),
            *logic_args,
        ]
        if cpu:
            cmd_verdict += ["--cpu", cpu]
        if image:
            cmd_verdict += ["--image", image]
        if dynamic_linker:
            cmd_verdict += ["--dynamic-linker", dynamic_linker]
        for ax in axioms or []:
            cmd_verdict += ["--axiom", ax]
        cmd_verdict.append(str(theorem_file))
        print(f"[prove] running verdict -> {out_bin} (target={target}) ...", flush=True)
        start_step(out_bin)
        exit_code = run_step(cmd_verdict, *locks)
        if exit_code != 0:
            raise RuntimeError(f"rattle verdict failed with exit code {exit_code}")
        print(
            f"[prove] VERDICT PASSED & binary emitted in {time.monotonic() - t1:.1f}s "
            f"({out_bin.stat().st_size:,} bytes)",
            flush=True,
        )


def main() -> None:
    ap = argparse.ArgumentParser(description="Native macOS formal prover & verdict driver for Rattle")
    ap.add_argument("--rattle", type=Path, default=REPO_DIR / "build" / "rattle")
    ap.add_argument("--logic-cache", type=Path, default=REPO_DIR / "build" / "logic-cache")
    ap.add_argument("--work", type=Path, default=REPO_DIR / "build" / "verify" / "proofs")
    ap.add_argument("--crate-name", default=None)
    ap.add_argument("--target", default="arm64-macos", choices=["arm64-macos", "aarch64-linux", "arm64-linux", "x86_64-linux"])
    ap.add_argument("--cpu", default=None, choices=["armv8.0-a", "armv8.1-lse"])
    ap.add_argument("-j", "--threads", type=int, default=8)
    ap.add_argument("--proof", action="append", default=[], help="AnTT proof file (path or relname=path)")
    ap.add_argument("--image", default=None, help="Foreign shared library for conditional verdicts")
    ap.add_argument("--dynamic-linker", default=None, help="ELF PT_INTERP dynamic linker path on aarch64-linux")
    ap.add_argument("--axiom", action="append", default=[], help="Foreign axiom path (e.g. crate::*)")
    ap.add_argument("source", type=Path, help="Standalone .rt file to formally prove and compile")
    ap.add_argument("output", type=Path, help="Output executable path")
    args = ap.parse_args()

    cname = args.crate_name or args.source.stem
    prove_standalone(
        args.rattle.resolve(),
        args.source.resolve(),
        cname,
        args.output.resolve(),
        args.work.resolve(),
        args.logic_cache.resolve(),
        args.threads,
        args.target,
        proof_files=args.proof,
        cpu=args.cpu,
        image=args.image,
        axioms=args.axiom,
        dynamic_linker=args.dynamic_linker,
    )


if __name__ == "__main__":
    main()
