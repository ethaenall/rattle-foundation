#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Plants four bugs in the model, one at a time, and requires compare.py to find each.

    plant.py [compare.py options, e.g. --cc CC --emulator CMD]

A comparison that has never failed has not shown that it can. Each bug is one edit to
a file of `A64/` in a throwaway copy of the model, which is built and run through
compare.py with the seed and counts below. The edit must make compare.py exit with 1 and
print a difference in one of the forms the bug can reach. Exit status 0 when all four
are found, 1 when one is not."""
import os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.dirname(HERE)
# what the bug is, the file of A64/ that holds it, the text, its replacement, the forms that can show it
BUGS = [
    ("the carry flag of ADDS and SUBS misses a sum of exactly 2^64",
     "Exec.lean", "c := a.toNat + b.toNat + cin ≥ 2 ^ 64,", "c := a.toNat + b.toNat + cin > 2 ^ 64,",
     {"adds_imm", "adds_reg", "adds_ext", "subs_imm", "subs_reg", "subs_ext"}),
    ("B.GE and B.LT test N = V the wrong way round",
     "Exec.lean", "| 5 => f.n == f.v ", "| 5 => f.n != f.v ",
     {"b_cond"}),
    ("SXTW in an extended register is a zero extension",
     "Exec.lean", "| 6 => (w.setWidth 32).signExtend 64", "| 6 => (w.setWidth 32).setWidth 64",
     {"add_ext", "adds_ext", "sub_ext", "subs_ext"}),
    ("LDR keeps only the low 8 bits of its 12-bit offset",
     "Decode.lean", "some (.ldr rt rn (f 21 10))", "some (.ldr rt rn (f 17 10))",
     {"ldr"}),
]


def main():
    found = 0
    with tempfile.TemporaryDirectory() as t:
        copy = os.path.join(t, "arm64-model")
        # With what is built: each bug then rebuilds only the files that depend on it. Lake compares contents.
        shutil.copytree(MODEL, copy, ignore=shutil.ignore_patterns("__pycache__"))
        for name, source, old, new, forms in BUGS:
            path = os.path.join(copy, "A64", source)
            with open(path, encoding="utf-8", newline="") as f:
                text = f.read()
            assert text.count(old) == 1, f"the bug `{old}` is not in {source} exactly once"
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text.replace(old, new))
            b = subprocess.run(["lake", "build", "a64-oracle"], cwd=copy, capture_output=True, text=True)
            if b.returncode:
                sys.exit("the planted model did not build:\n" + b.stdout[-2000:] + b.stderr[-2000:])
            r = subprocess.run([sys.executable, "-I", os.path.join(HERE, "compare.py"), "--seed", "1", "--count", "300",
                                "--oracle", os.path.join(copy, ".lake", "build", "bin", "a64-oracle")] + sys.argv[1:],
                               capture_output=True, text=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            first = next((l for l in r.stdout.splitlines() if l.startswith("DIFFERENCE in ")), "")
            hit = first.split()[2].rstrip(":") if first else ""
            ok = r.returncode == 1 and hit in forms
            found += ok
            print(f"{'FOUND' if ok else 'MISSED'}  {name}\n        exit {r.returncode}; {first or 'no difference printed'}")
            if not ok:
                print(r.stdout[-1500:], r.stderr[-1500:])
    print(f"{found} of {len(BUGS)} planted bugs found")
    return 0 if found == len(BUGS) else 1


if __name__ == "__main__":
    sys.exit(main())
