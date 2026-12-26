# SPDX-License-Identifier: Apache-2.0
# Adapted from A64 Crosscheck 0.1.0 (see NOTICE). Keep the mixed hardware schedule and its digest.
"""One reproducible schedule for the processor, the reference and every model."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from random import Random

from . import native, spec

# Fixtures exercise all symbols individually before composing them. The depth
# stress case also detects unwinding bugs that a single BL cannot exercise.
OPS = "asxftmpqkvelbzc"
FIXED = ("", *OPS, "c" * 32, "ve", "vl", "vb", "pe", "qb", "kl", "qz",
         "cvelb", "vce", "pcqlcze", "c" * 32 + "elbz" * 4, "afcmt", "zpcl")
MASK = 2**64 - 1
SIGN = 2**63
EDGES = ((0, 0), (1, 1), (0, 1), (MASK, 1), (SIGN - 1, 1), (SIGN, 1),
         (SIGN, MASK), (SIGN, SIGN), (1, MASK), (SIGN - 1, MASK), (0, SIGN),
         (MASK, MASK), (0xaaaaaaaaaaaaaaaa, 0x5555555555555555),
         (1, SIGN), (SIGN - 1, SIGN), (MASK, 0))


@dataclass(frozen=True)
class Plan:
    seed: int = 23
    functions: int = 64
    inputs: int = 64
    profile: str = "mixed"

    def __post_init__(self):
        if self.profile != "mixed":
            raise ValueError("unknown profile")
        for value, lo, hi, name in ((self.seed, 0, 2**32-1, "seed"),
                                    (self.functions, 1, 512, "functions"),
                                    (self.inputs, 1, 4096, "inputs")):
            if type(value) is not int or not lo <= value <= hi:
                raise ValueError(f"{name} must be an integer in {lo}..{hi}")
        if self.functions * self.inputs > 131072:
            raise ValueError("at most 131072 cases per run")

    def generate(self):
        # Use independent streams. Increasing either limit preserves every
        # existing function and input, including the first failing example.
        rng = Random(self.seed)
        names = list(FIXED[:self.functions])
        while len(names) < self.functions:
            ops = "".join(OPS[rng.getrandbits(16) % len(OPS)]
                          for _ in range(3 + rng.getrandbits(5)))
            if ops.count("c") <= 32 and ops not in names:
                names.append(ops)
        groups = []
        for i in range(len(names)):
            stream = Random((self.seed << 16) + i)
            group = [(x, y, (j + i) % 16) for j, (x, y) in enumerate(EDGES[:self.inputs])]
            taken = set(group)
            while len(group) < self.inputs:
                row = stream.getrandbits(64), stream.getrandbits(64), stream.getrandbits(4)
                if row not in taken:
                    group.append(row)
                    taken.add(row)
            groups.append(group)
        return names, groups


@dataclass(frozen=True)
class Trial:
    args: tuple[int, ...]   # x, y, NZCV, sp, fp, lr
    want: tuple[int, ...]   # x0, x1, NZCV, sp, fp, lr, pc, steps


@dataclass(frozen=True)
class Program:
    ops: str
    pc: int
    words: list[int]
    trials: list[Trial]


@dataclass(frozen=True)
class Batch:
    plan: Plan
    programs: list[Program]

    def portable(self) -> bytes:
        # Never serialize process addresses. All three registers must be
        # restored before an observation can be admitted to this corpus.
        images = []
        for p in self.programs:
            rows = [t.args[:3] + t.want[:3] for t in p.trials]
            images.append([p.ops, p.words, rows])
        obj = dict(format="a64check-1", seed=self.plan.seed, functions=self.plan.functions,
                   inputs=self.plan.inputs, images=images)
        return (json.dumps(obj, separators=(",", ":")) + "\n").encode("ascii")

    def summary(self):
        return {
            "functions": len(self.programs),
            "cases": sum(len(p.trials) for p in self.programs),
            "steps_per_model": sum(t.want[-1] for p in self.programs for t in p.trials),
            "max_depth": max(p.ops.count("c") for p in self.programs),
            "corpus_sha256": hashlib.sha256(self.portable()).hexdigest(),
            "seed": self.plan.seed,
            "profile": self.plan.profile,
        }


def difference(where, fields, want, got):
    if len(fields.split()) != len(want) or len(want) != len(got):
        raise ValueError(f"{where} wrong result width")
    for field, expected, actual in zip(fields.split(), want, got):
        if expected != actual:
            msg = f"{where} mismatch in {field}"
            if field in {"x0", "x1", "nzcv", "steps"}:
                msg += f" (expected {expected}, got {actual})"
            raise ValueError(msg)


def collect(plan: Plan) -> Batch:
    names, groups = plan.generate()
    observations = native.observe(names, groups)
    programs = []
    if len(names) != plan.functions or len(groups) != plan.functions:
        raise ValueError("incomplete schedule")
    for i, (ops, inputs) in enumerate(zip(names, groups), 1):
        if len(inputs) != plan.inputs:
            raise ValueError(f"function {i} has an incomplete input schedule")
        words = spec.encode(ops)
        item = next(observations, None)
        if item is None:
            raise ValueError(f"missing hardware function {i}")
        pc, linked, records = item
        if linked != words:
            raise ValueError(f"function {i} ({ops!r}) linked words disagree with the encoder")
        words = linked
        if len(records) != len(inputs):
            raise ValueError(f"wrong number of observations for function {i}")
        trials = []
        for j, (x, y, flags) in enumerate(inputs):
            result, final_flags, steps = spec.evaluate(ops, x, y, flags)
            sp, fp, lr, x0, x1, sp1, fp1, lr1, f = records[j]
            where = f"hardware function {i} ({ops!r}), input {j+1}, x={x} y={y} nzcv={flags}"
            difference(where, "x0 x1 nzcv sp fp lr", (result, y, final_flags, sp, fp, lr),
                       (x0, x1, f, sp1, fp1, lr1))
            # Forward the validated measurements. The observation site
            # identifies the PC and only the reference supplies the count.
            expected = (x0, x1, f, sp1, fp1, lr1, lr, steps)
            trials.append(Trial((x, y, flags, sp, fp, lr), expected))
        programs.append(Program(ops, pc, words, trials))
    if next(observations, None) is not None:
        raise ValueError("extra hardware function")
    return Batch(plan, programs)
