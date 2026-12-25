#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Make a program that differs small, so that a report has ten lines and not three hundred.

    python3 tools/fuzz/reduce.py --rattle PACKAGE/build.sh --seed 4711 [--level=-O3] [--features a,b] [--out reduced]
    python3 tools/fuzz/reduce.py --rattle PACKAGE/build.sh --file fuzz-out/seed-4711/p.rs "--level=-O3 --whole-program"

It takes the program of a seed (or a file) that differs between rustc and Rattle at one level of build, and removes what it can:
whole items and statements first, then the insides of blocks that stay, then single lines again, until nothing more goes. A
candidate counts only if rustc builds it, it ends with status 0, 101 or an exit code, and Rattle still differs in the same
way (output, exit status or panic). Candidates that rustc refuses cost one rustc build and no Rattle build.
`reduce(source, interesting)` is the part that does not need a compiler: `interesting(text)` says whether a text still shows the fault.
"""
import argparse
import hashlib
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import generate  # noqa: E402
import run  # noqa: E402


def units(lines):
    """Split lines into units: a line, or a line that opens a block with everything up to the line that closes it."""
    out, i = [], 0
    while i < len(lines):
        depth = lines[i].count("{") - lines[i].count("}")
        j = i
        while depth > 0 and j + 1 < len(lines):
            j += 1
            depth += lines[j].count("{") - lines[j].count("}")
        out.append(lines[i:j + 1])
        i = j + 1
    return out


def flat(parts):
    return [line for part in parts for line in part]


class Budget:
    def __init__(self, calls, seconds):
        self.calls, self.deadline, self.seen, self.used = calls, time.monotonic() + seconds, {}, 0

    def ask(self, interesting, text):
        key = hashlib.sha256(text.encode()).hexdigest()
        if key not in self.seen:
            if self.used >= self.calls or time.monotonic() > self.deadline:
                return False
            self.used += 1
            self.seen[key] = bool(interesting(text))
        return self.seen[key]


def ddmin(parts, keeps, chunk_start=None):
    """Remove as many parts as possible: `keeps(parts)` says whether the rest still shows the fault. Chunks of half, then of
    a quarter, down to one part."""
    n = max(len(parts) // 2, 1)
    while n >= 1 and parts:
        i, changed = 0, False
        while i < len(parts):
            trial = parts[:i] + parts[i + n:]
            if len(trial) < len(parts) and keeps(trial):
                parts, changed = trial, True
            else:
                i += n
        if not changed:
            if n == 1:
                break
            n = max(n // 2, 1)
        elif n > len(parts):
            n = max(len(parts) // 2, 1)
    return parts


def shrink_block(lines, keeps_lines):
    """Reduce `lines`; `keeps_lines(new)` tests the whole program with `new` in place of these lines."""
    parts = ddmin(units(lines), lambda p: keeps_lines(flat(p)))
    for k, part in enumerate(parts):
        if len(part) > 2 and part[0].rstrip().endswith("{") and part[-1].strip().startswith("}"):
            head, body, tail = part[:1], part[1:-1], part[-1:]

            def keeps_inner(new, k=k, head=head, tail=tail):
                return keeps_lines(flat(parts[:k]) + head + new + tail + flat(parts[k + 1:]))
            new_body = shrink_block(body, keeps_inner)
            parts[k] = head + new_body + tail
    return flat(parts)


def reduce(source, interesting, calls=400, seconds=1800):
    """The smallest program found that `interesting` still accepts. `source` itself must be interesting."""
    budget = Budget(calls, seconds)
    lines = source.rstrip("\n").split("\n")
    if not budget.ask(interesting, "\n".join(lines) + "\n"):
        raise ValueError("the program does not show the fault to begin with")
    while True:
        before = len(lines)
        lines = shrink_block(lines, lambda new: budget.ask(interesting, "\n".join(new) + "\n"))
        if len(lines) == before:
            break
    # blank lines and a few leftovers
    before = "\n".join(lines) + "\n"
    lines = [line for line in lines if line.strip()]
    text = "\n".join(lines) + "\n"
    # `before` is a text that `interesting` accepted; the text without blank lines only if it still shows the fault
    return text if text == before or budget.ask(interesting, text) else before


def kind_of(found):
    return found.split(":", 1)[0].split(",", 1)[0].strip()


def compiler_check(options, level, kind):
    """interesting(text) for a real Rattle: rustc builds it and ends well, Rattle builds it and differs in the same kind of way."""
    def interesting(text):
        with tempfile.TemporaryDirectory(prefix="rattle-reduce-", ignore_cleanup_errors=True) as work:
            Path(work, "p.rs").write_text("\n" + text, encoding="utf-8", newline="\n")
            Path(work, "p.rt").write_text(run.DIALECT + text, encoding="utf-8", newline="\n")
            built = run.limited([options.rustc, *run.RUSTC_FLAGS, "p.rs", "-o", "reference" + run.EXE], work, options.build_timeout)
            if built.status != 0:
                return False
            reference = run.limited([str(Path(work, "reference" + run.EXE))], work, options.run_timeout)
            if reference.status is None or not (0 <= reference.status < 128):
                return False
            program = "rattle" + run.EXE
            built = run.limited([str(options.rattle), "p.rt", program] + run.LEVELS[level], work, options.build_timeout)
            if built.status != 0 or not Path(work, program).exists():
                return False
            got = run.limited([str(Path(work, program))], work, options.run_timeout)
            found = run.difference(reference, got)
            return found is not None and kind_of(found) == kind
    return interesting


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rattle", required=True, type=Path)
    parser.add_argument("--rustc", default="rustc")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--seed", type=int)
    source.add_argument("--file", type=Path, help="a p.rs or p.rt (a first line `#![dialect(Rust)]` is dropped)")
    parser.add_argument("--features", metavar="LIST")
    parser.add_argument("--level", default="default", choices=sorted(run.LEVELS))
    parser.add_argument("--out", type=Path, default=Path("reduced"))
    parser.add_argument("--max-builds", type=int, default=400)
    parser.add_argument("--max-minutes", type=float, default=30)
    parser.add_argument("--build-timeout", type=float, default=900)
    parser.add_argument("--run-timeout", type=float, default=30)
    options = parser.parse_args(argv)
    options.rattle = options.rattle.resolve()  # the builds run in a temporary folder
    if options.seed is not None:
        features = None if options.features is None else [x for x in options.features.split(",") if x and x != "none"]
        text = generate.generate(options.seed, features)
    else:
        text = options.file.read_text(encoding="utf-8").replace("\r\n", "\n")
        text = text.replace(run.DIALECT, "", 1).lstrip("\n")
    # What kind of difference does the whole program show?
    with tempfile.TemporaryDirectory(prefix="rattle-reduce-", ignore_cleanup_errors=True) as work:
        Path(work, "p.rs").write_text("\n" + text, encoding="utf-8", newline="\n")
        Path(work, "p.rt").write_text(run.DIALECT + text, encoding="utf-8", newline="\n")
        built = run.limited([options.rustc, *run.RUSTC_FLAGS, "p.rs", "-o", "reference" + run.EXE], work, options.build_timeout)
        if built.status != 0:
            print("rustc refuses the program: " + run.first_error(built), file=sys.stderr)
            return 2
        reference = run.limited([str(Path(work, "reference" + run.EXE))], work, options.run_timeout)
        built = run.limited([str(options.rattle), "p.rt", "r" + run.EXE] + run.LEVELS[options.level], work, options.build_timeout)
        if built.status != 0:
            print("Rattle does not build the program: " + run.first_error(built), file=sys.stderr)
            return 2
        got = run.limited([str(Path(work, "r" + run.EXE))], work, options.run_timeout)
        found = run.difference(reference, got)
    if found is None:
        print("no difference at this level: nothing to reduce", file=sys.stderr)
        return 2
    kind = kind_of(found)
    small = reduce(text, compiler_check(options, options.level, kind), options.max_builds, options.max_minutes * 60)
    options.out.mkdir(parents=True, exist_ok=True)
    (options.out / "p.rs").write_text("\n" + small, encoding="utf-8", newline="\n")
    (options.out / "p.rt").write_text(run.DIALECT + small, encoding="utf-8", newline="\n")
    print(f"level {options.level}; {found}")
    print(f"{len(text.splitlines())} lines reduced to {len(small.splitlines())}, in {options.out}/p.rt")
    print(small, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
