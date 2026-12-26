# SPDX-License-Identifier: Apache-2.0
# Adapted from A64 Crosscheck 0.1.0 (see NOTICE). Keep only the reader used by the mixed run.
"""Build a trusted local A64 model without changing the supplied checkout."""
from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
from pathlib import Path

from .corpus import Batch, difference

HEADER = "A64CHECK 1"
ADAPTER = Path(__file__).with_name("Crosscheck.lean")
LAKE = """name = "crosscheck"
leanOptions = { autoImplicit = false }

[[lean_lib]]
name = "A64"
globs = ["A64.*"]
"""


def source_files(folder: Path):
    adapter = folder / "test/Crosscheck.lean"
    yield Path("lean-toolchain"), folder / "lean-toolchain"
    yield Path("A64.lean"), folder / "A64.lean"
    for src in sorted((folder / "A64").rglob("*.lean")):
        yield src.relative_to(folder), src
    yield Path("Crosscheck.lean"), adapter if adapter.is_file() else ADAPTER


def fingerprint(folder: Path, *, core_only: bool = False) -> str:
    digest = hashlib.sha256()
    for name, src in source_files(folder):
        if core_only and name in (Path("lean-toolchain"), Path("Crosscheck.lean")):
            continue
        digest.update(name.as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(src.read_bytes()).digest())
    return digest.hexdigest()


def build(folder: Path, destination: Path) -> Path:
    """Use only the Lean sources, their toolchain pin and the selected reader."""
    work = destination.resolve() / "model"
    work.mkdir()
    for name, src in source_files(folder):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, work / name)
    (work / "lakefile.toml").write_text(LAKE, encoding="utf-8")
    commands = [
        ["lake", "build", "A64:static"],
        ["lake", "env", "lean", "-DwarningAsError=true", "-c", "reader.c", "Crosscheck.lean"],
        ["lake", "env", "leanc", "-O2", "-o", "reader", "reader.c",
         ".lake/build/lib/libcrosscheck_A64.a"],
    ]
    for cmd in commands:
        run = subprocess.run(cmd, cwd=work, capture_output=True, text=True, timeout=300)
        if run.returncode:
            raise RuntimeError(f"model build failed in {' '.join(cmd)}\n{(run.stdout+run.stderr)[-1600:]}")
    return work / "reader"


def request(batch: Batch) -> bytes:
    out = io.StringIO()
    print(HEADER, file=out)
    for program in batch.programs:
        print("P", len(program.trials), program.pc, *program.words, file=out)
        for trial in program.trials:
            print("I", *trial.args, file=out)
    return out.getvalue().encode("ascii")


def validate(output: bytes, batch: Batch) -> None:
    stream = io.BytesIO(output)
    if stream.readline() != b"A64CHECK 1\n":
        raise ValueError("wrong model protocol header")
    total = steps = 0
    for i, program in enumerate(batch.programs, 1):
        for j, trial in enumerate(program.trials, 1):
            context = f"model function {i} ({program.ops!r}), input {j}"
            row = stream.readline().split()
            if len(row) != 11 or row[:3] != [b"O", str(i).encode(), str(j).encode()]:
                raise ValueError(f"{context} missing or out of order")
            if not all(len(f) <= 20 and f.isdigit() for f in row[3:]):
                raise ValueError(f"{context} invalid output")
            x, y, nzcv = trial.args[:3]
            difference(f"{context}, x={x} y={y} nzcv={nzcv}",
                       "x0 x1 nzcv sp fp lr pc steps", trial.want, tuple(map(int, row[3:])))
            steps += trial.want[-1]
            total += 1
    if not total or stream.read() != f"END {len(batch.programs)} {total} {steps}\n".encode():
        raise ValueError("wrong model totals or trailing data")


def check(binary: Path, batch: Batch) -> None:
    result = subprocess.run([binary], input=request(batch), capture_output=True, timeout=900)
    if result.returncode:
        diagnostic = result.stderr.decode(errors="replace").strip()[-600:]
        raise RuntimeError(f"model exited {result.returncode} {diagnostic}")
    validate(result.stdout, batch)
