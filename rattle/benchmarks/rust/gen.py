#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Writes the input files of every program, the same bytes every time (fixed seeds).
usage: gen.py OUTDIR [SCALE]   SCALE multiplies every size (default 1.0)."""
import math, random, struct, sys, os

out = sys.argv[1]
scale = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
os.makedirs(out, exist_ok=True)
S = lambda n: max(1, int(n * scale))

def w(name, data):
    with open(os.path.join(out, name), "wb" if isinstance(data, bytes) else "w") as f:
        f.write(data)

r = random.Random(1)
w("sha256.in", r.randbytes(S(64 * 1024 * 1024)))
w("sieve.in", f"{S(200_000_000)}\n")
n = max(8, int(700 * scale ** (1 / 3)))
r = random.Random(2)
w("matmul.in", struct.pack("<Q", n) + b"".join(struct.pack("<d", r.uniform(-1, 1)) for _ in range(2 * n * n)))
w("nbody.in", f"{S(10_000_000)}\n")
r = random.Random(3)
w("sort.in", b"".join(struct.pack("<Q", r.getrandbits(64)) for _ in range(S(5_000_000))))
r = random.Random(4)
vocab = ["".join(r.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(r.randint(2, 10))) for _ in range(50_000)]
weights = [1 / (i + 1) for i in range(len(vocab))]
words = r.choices(vocab, weights, k=S(3_000_000))
lines, cur = [], []
for i, x in enumerate(words):
    cur.append(x)
    if len(cur) == 12:
        lines.append(" ".join(cur)); cur = []
w("wordcount.in", "\n".join(lines) + "\n")
w("binary_trees.in", f"{max(4, round(18 + math.log2(scale)))}\n")      # the work doubles with each level
r = random.Random(5)
w("numbers.in", "".join(f"{r.getrandbits(r.randint(1, 40))}\n" for _ in range(S(5_000_000))))
