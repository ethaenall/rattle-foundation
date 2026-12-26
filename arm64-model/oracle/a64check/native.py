# SPDX-License-Identifier: Apache-2.0
"""Capture linked instructions and before/after observations on AArch64.

The assembly templates extend Ethan's arm64-model/oracle/functions.py from
rattle-foundation/rattle PR #293 with flag writers and conditional branches.
There is no executable buffer. The compiler only sees fixed templates and
internal numeric labels. Input operands travel to a child process as data.
"""
from __future__ import annotations

import platform
import shutil
import struct
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

_HARDWARE = Path(__file__).resolve().parent / "hardware"
# Numeric labels are local. 1f addresses the next nested function. Each
# branch to 2f skips exactly one operation, even next to another branch.
_ASM = {
    "a": "add x0, x0, x1",
    "s": "sub x0, x0, x1",
    "x": "eor x0, x0, x1",
    "f": "eor x0, x0, x0, lsl #13",
    "t": "add x0, x0, x0, lsl #2",
    "m": "sub x0, x0, x1, lsl #7",
    "p": "adds x0, x0, x1",
    "q": "subs x0, x0, x1",
    "k": "ands x0, x0, x1",
    "v": "cmp x0, x1",
    "e": "b.eq 2f\n    add x0, x0, #1\n2:",
    "l": "b.lt 2f\n    sub x0, x0, #1\n2:",
    "b": "b.cs 2f\n    eor x0, x0, x1\n2:",
    "z": "cbz x0, 2f\n    add x0, x0, x1\n2:",
    "c": """stp x29, x30, [sp, #-16]!
    mov x29, sp
    bl 1f
    add x0, x0, x1
    ldp x29, x30, [sp], #16
    ret
1:""",
}

Case = tuple[int, int, int]
Record = tuple[int, int, int, int, int, int, int, int, int]
Observation = tuple[int, list[int], list[Record]]
_IMAGE = struct.Struct("<4Q")
_ROW = struct.Struct("<13Q")


def _request(programs: list[str], cases: list[list[Case]]) -> bytearray:
    if not 1 <= len(programs) <= 512 or len(programs) != len(cases):
        raise ValueError("supply one input group for each of 1 to 512 programs")
    data = bytearray()
    total = 0
    for i, (program, group) in enumerate(zip(programs, cases)):
        if (type(program) is not str or len(program) > 48 or program.count("c") > 32
                or any(op not in _ASM for op in program)):
            raise ValueError(f"invalid native program {i}")
        total += len(group)
        if not 1 <= len(group) <= 4096 or total > 131072:
            raise ValueError("supply 1 to 4096 cases per program and at most 131072 overall")
        data.extend(struct.pack("<2Q", i, len(group)))
        for j, (x, y, flags) in enumerate(group):
            if (any(type(n) is not int for n in (x, y, flags))
                    or not (0 <= x < 2**64 and 0 <= y < 2**64 and 0 <= flags < 16)):
                raise ValueError(f"invalid inputs for program {i}, case {j}")
            data.extend(struct.pack("<3Q", x, y, flags))
    return data


def _build(directory: Path, programs: list[str]) -> Path:
    prefix = "_" if sys.platform == "darwin" else ""
    assembly = [".text", ".p2align 2"]
    header, entries = [], []
    for i, program in enumerate(programs):
        name = f"example_{i}"
        label = prefix + name
        header += [f"extern uint64_t {name}(uint64_t, uint64_t);",
                   f"extern const unsigned char {name}_end[];"]
        entries.append(f"    {{{name}, {name}_end}},")
        assembly += [f".globl {label}", f"{label}:"]
        assembly.extend("    " + _ASM[op] for op in program)
        assembly += ["    ret", f".globl {label}_end", f"{label}_end:"]
    if sys.platform == "linux":
        assembly.append('.section .note.GNU-stack,"",%progbits')
    header += ["static const struct program programs[] = {", *entries, "};"]
    (directory / "programs.h").write_text("\n".join(header) + "\n", encoding="ascii")
    source = directory / "programs.s"
    source.write_text("\n".join(assembly) + "\n", encoding="ascii")
    # A Lean toolchain may put a clang without host SDK headers first.
    cc = "/usr/bin/cc" if sys.platform == "darwin" else shutil.which("cc") or shutil.which("clang")
    if not cc:
        raise RuntimeError("install clang or a native C compiler for hardware capture")
    binary = directory / "reader"
    subprocess.run([cc, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", directory,
                    _HARDWARE / "reader.c", _HARDWARE / "observe.S", source, "-o", binary],
                   check=True, timeout=90)
    return binary


def _read(data: bytes, programs: list[str], cases: list[list[Case]]) -> list[Observation]:
    # Check the entire response before yielding its first result. Repeated
    # rows must not silently replace missing cases, even for identical inputs.
    offset = 0
    results = []
    for i, (program, group) in enumerate(zip(programs, cases)):
        if len(data) - offset < _IMAGE.size:
            raise RuntimeError(f"missing image for program {i}")
        index, count, pc, size = _IMAGE.unpack_from(data, offset)
        offset += _IMAGE.size
        expected = 1 + len(program) + 5 * program.count("c") + sum(op in "elbz" for op in program)
        if (index != i or count != len(group) or size != expected
                or not pc or pc % 4 or pc + 4 * size > 2**64):
            raise RuntimeError(f"invalid image header for program {i}")
        if len(data) - offset < size * 4 + count * _ROW.size:
            raise RuntimeError(f"short observation for program {i}")
        words = list(struct.unpack_from(f"<{size}I", data, offset))
        offset += size * 4
        records = []
        for j, (x, y, flags) in enumerate(group):
            row = _ROW.unpack_from(data, offset)
            offset += _ROW.size
            if row[:4] != (j, x, y, flags):
                raise RuntimeError(f"wrong input echo for program {i}, case {j}")
            sp, fp, lr = row[4:7]
            if (not sp or sp % 16 or sp < 16 * program.count("c") or not fp or not lr
                    or lr % 4 or pc <= lr < pc + 4 * size or row[-1] >= 16):
                raise RuntimeError(f"invalid native record for program {i}, case {j}")
            records.append(row[4:])
        results.append((pc, words, records))
    if offset != len(data):
        raise RuntimeError("unexpected trailing native data")
    return results


def observe(programs: list[str], cases: list[list[Case]]) -> Iterator[Observation]:
    """Yield (PC, linked words, records) in the order requested.

    Each record contains SP, FP, LR on entry and X0, X1, SP, FP, LR, NZCV on
    return. NZCV is a nibble. Keep real process addresses out of reports.
    """
    data = _request(programs, cases)
    if (sys.platform not in {"darwin", "linux"} or sys.byteorder != "little"
            or platform.machine().lower() not in {"arm64", "aarch64"}):
        raise RuntimeError("hardware capture requires little-endian ARM64 macOS or Linux")
    with tempfile.TemporaryDirectory(prefix="a64check-") as tmp:
        binary = _build(Path(tmp), programs)
        run = subprocess.run([binary], input=data, capture_output=True, timeout=120)
        if run.returncode:
            raise RuntimeError(f"native capture failed with exit status {run.returncode}")
    yield from _read(run.stdout, programs, cases)
