#!/usr/bin/env python3
"""Berkeley TestFloat vectors as AnTT theorems about RattleIeee, the model of binary32 and binary64.

  gen.py sample VECDIR PER_OP PER_THEOREM OUT.antt
      One file of lists, a few vectors of every operation, for the repository's own test.
  gen.py run --testfloat-gen PATH --antt PATH --tests DIR --work DIR [--level N] [--n N]
             [--every K] [--ops REGEX] [--chunk C] [--jobs J] [--fmod DIR]
      Makes the vectors with `testfloat_gen`, writes one theorem for each, checks them with
      `antt check`, and prints a table: operation, vectors, agree, differ, limit, other, seconds.
      A vector counts as agreeing only where `antt` says it admitted it. If `antt` judged fewer vectors
      than were written (it was killed, or could not read a file), `run` stops with an error.
      DIR of --tests is rattle/logic/semantics/ieee/tests; --work is a scratch folder.
      Each vector is its own theorem, so that a verdict is one per vector: TypeMismatch is a vector
      that differs, ResourceLimit is one that met the step limit (50 000 000 steps a theorem).

What is compared, vector by vector. The model has no exception flags, so these are not compared.
  add sub mul div sqrt mulAdd  the result's bits; any NaN counts as any other NaN
  eq le lt                     the 0 or 1 of the result
  roundToInt                   the result's bits, for each of the five rounding modes
  f32_to_f64, f64_to_f32       the result's bits; any NaN counts as any other
  i32 ui32 i64 ui64 to float   the result's bits
  float to i32 or i64          the integer, after truncation. Where TestFloat's flags say invalid
                               it expects the x86 "indefinite" integer; Rust saturates and turns
                               a NaN into 0, so those vectors expect that instead.
  f32_fmod, f64_fmod           (from --fmod DIR, which holds `f32_fmod.txt` and `f64_fmod.txt`, lines `x y x % y` made by `fmod.rs`) C's fmod, as Rust's `%`
Not in TestFloat, so not here: the model's `remainder` is C's fmod, not IEEE's remainder.
"""
import sys, os, argparse

W = {"f32": 32, "f64": 64}
FMT = {"f32": "binary32", "f64": "binary64"}
INT_BITS = {"i32": 32, "ui32": 32, "i64": 64, "ui64": 64}
ROUND = {"rminMag": "toward_zero", "rmin": "toward_negative", "rmax": "toward_positive",
         "rnear_maxMag": "ties_away", "rnear_even": "ties_even"}
INVALID = 0x10


def h(x):
    return "0x%x" % x


def is_nan(f, bits):
    w = W[f]
    m = 8 if w == 32 else 11
    fr = w - 1 - m
    return ((bits >> fr) & ((1 << m) - 1)) == (1 << m) - 1 and (bits & ((1 << fr) - 1)) != 0


def sext(x, bits):
    return x - (1 << bits) if x >> (bits - 1) else x


def convert(op, mode, parts):
    """(format, term, extra): a term of `Case`, or of `Vec` when extra."""
    ints = [int(p, 16) for p in parts]
    src = op.split("_")
    kind = src[1] if len(src) > 1 else ""
    f = op[:3]
    if f in W and kind in ("add", "sub", "mul", "div"):
        x, y, r, fl = ints
        c = {"add": "adding", "sub": "subtracting", "mul": "multiplying", "div": "dividing"}[kind]
        return FMT[f], "%s %s %s %s" % (c, h(x), h(y), h(r)), False
    if f in W and kind == "fmod":  # not TestFloat's: from fmod.rs, Rust's `%`
        x, y, r = ints
        return FMT[f], "remainder %s %s %s" % (h(x), h(y), h(r)), False
    if f in W and kind == "sqrt":
        x, r, fl = ints
        return FMT[f], "root %s %s" % (h(x), h(r)), False
    if f in W and kind == "mulAdd":
        x, y, z, r, fl = ints
        return FMT[f], "fusing %s %s %s %s" % (h(x), h(y), h(z), h(r)), False
    if f in W and kind in ("eq", "le", "lt", "eq_signaling", "le_quiet", "lt_quiet"):
        x, y, r, fl = ints
        c = {"eq": "equal", "le": "at_most", "lt": "less"}[kind.split("_")[0]]
        return FMT[f], "%s %s %s %s" % (c, h(x), h(y), h(r)), False
    if f in W and kind == "roundToInt":
        x, r, fl = ints
        return FMT[f], "rounding %s %s %s" % (ROUND[mode], h(x), h(r)), False
    if f in W and kind == "to" and src[2] in W:
        t = src[2]
        x, r, fl = ints
        return FMT[t], "from_other_format %s %s" % (h(x), h(r)), False
    if src[0] in INT_BITS and kind == "to":
        i, t = src[0], src[2]
        x, r, fl = ints
        if i.startswith("ui"):
            return FMT[t], "from_unsigned %s %s" % (h(x), h(r)), True
        if i == "i32":
            x = sext(x, 32) % (1 << 64)
        return FMT[t], "from_i64 %s %s" % (h(x), h(r)), False
    if f in W and kind == "to" and src[2] in INT_BITS:
        i = src[2]
        x, r, fl = ints
        b = INT_BITS[i]
        if fl & INVALID:
            if is_nan(f, x):
                r = 0
            elif x >> (W[f] - 1):
                r = 1 << (b - 1)
            else:
                r = (1 << (b - 1)) - 1
        if b == 64:
            return FMT[f], "to_i64 %s %s" % (h(x), h(r)), False
        return FMT[f], "to_i32 %s %s" % (h(x), h(r)), True
    raise SystemExit("unknown op " + op)


PREAMBLE = [
    "-- Vectors of Berkeley TestFloat (release 3e, BSD license, http://www.jhauser.us/arithmetic/TestFloat.html),",
    "-- made by `tests/testfloat/gen.py sample`: a dozen of each operation, taken from the systematic level 1",
    "-- (`testfloat_gen -level 1`, seed 1): one of each set of exception flags, the others evenly spread.",
    "-- `gen.py run`, in the same folder, checks all of them. Each theorem is a list that the checker computes.",
    "-- Compared: the result's bits, with any NaN as good as any other NaN. Not compared: the exception",
    "-- flags and a NaN's sign, quiet bit and payload, which the model leaves open. A conversion to an",
    "-- integer where TestFloat sets `invalid` expects what Rust's `as` gives: a saturated value, 0 for NaN.",
    "",
]


def header(text, lists):
    cases = [n for n in ("adding", "agrees", "all_agree", "at_most", "dividing", "equal", "from_i64",
             "from_other_format", "fusing", "less", "multiplying", "root", "rounding",
             "subtracting", "to_i64", "remainder") if (" " + n + " ") in text or ("(" + n + " ") in text]
    rnd = [n for n in ("ties_away", "ties_even", "toward_negative", "toward_positive",
           "toward_zero") if (" " + n + " ") in text]
    extra = [n for n in ("agrees_extra", "all_extra", "from_unsigned", "to_i32") if (" " + n + " ") in text or (n + " ") in text or ("(" + n + " ") in text]
    fm = [n for n in ("binary32", "binary64") if n in text]
    out = ["-- Copyright 2026 Open Rattle contributors", "-- SPDX-License-Identifier: Apache-2.0", ""]
    out += PREAMBLE
    if rnd:
        out.append("from RattleIeee.Arithmetic use " + ", ".join(rnd))
    out.append("from RattleIeee.Float use " + ", ".join(fm))
    if cases:
        out.append("from RattleIeeeTests.Cases use " + ", ".join(cases))
    if extra:
        out.append("from RattleIeeeTests.Extra use " + ", ".join(extra))
    if lists:
        out.append("from std.List use [], \u25cc\u2237\u25cc")
    out += ["from std.Bool use true", "from std.Path use refl, \u25cc\u2261\u25cc", ""]
    return "\n".join(out)


# The operations that the model has, as `name testfloat_gen-function rounding-mode`.
OPS = []
for _f in ("f32", "f64"):
    for _o in ("add", "sub", "mul", "div", "sqrt", "mulAdd", "eq", "le", "lt"):
        OPS.append((_f + "_" + _o, _f + "_" + _o, "rnear_even"))
    for _n, _m in (("zero", "rminMag"), ("down", "rmin"), ("up", "rmax"), ("away", "rnear_maxMag"),
                   ("even", "rnear_even")):
        OPS.append((_f + "_round_" + _n, _f + "_roundToInt", _m))
    for _i in ("i32", "i64"):
        OPS.append((_f + "_to_" + _i, _f + "_to_" + _i, "rminMag"))
OPS += [("f32_to_f64",) * 2 + ("rnear_even",), ("f64_to_f32",) * 2 + ("rnear_even",)]
for _i in ("i32", "i64", "ui32", "ui64"):
    for _f in ("f32", "f64"):
        OPS.append((_i + "_to_" + _f, _i + "_to_" + _f, "rnear_even"))


def sample(vecdir, per_op, per_theorem, out):
    """One file with all operations: about per_op vectors each, per_theorem to a theorem."""
    thms = []
    for name, tfop, mode in OPS:
        lines = [l for l in open(os.path.join(vecdir, name + ".txt")).read().split("\n") if l]
        chosen, by_flags = set(), {}
        for i, line in enumerate(lines):
            by_flags.setdefault(line.split()[-1], []).append(i)
        for fl in sorted(by_flags):
            idx = by_flags[fl]
            chosen.add(idx[len(idx) // 2])
        step = max(1, len(lines) // max(1, per_op - len(chosen)))
        chosen.update(range(step // 2, len(lines), step))
        rows = [convert(tfop, mode, lines[i].split()) for i in sorted(chosen)]
        for c in range(0, len(rows), per_theorem):
            part = rows[c:c + per_theorem]
            fn = "all_extra" if part[0][2] else "all_agree"
            if any(r[2] != part[0][2] for r in part):
                raise SystemExit("mixed")
            thms.append("%s_%d :\n    %s %s\n      [ %s ]\n    \u2261 true\n%s_%d = refl\n" % (
                name, c // per_theorem, fn, part[0][0], ",\n        ".join(r[1] for r in part), name, c // per_theorem))
    text = "\n".join(thms)
    with open(out, "w", encoding="utf8", newline="\n") as o:
        o.write(header(text, True) + "\n" + text)
    return len(thms)



def run_one(a, name, tfop, mode, vec, every):
    import re, shutil, subprocess, time, json
    d = os.path.join(a.work, name)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(d, "src"))
    proj = json.load(open(os.path.join(a.tests, "antt-project.json"), encoding="utf8"))
    proj["mounts"] = {k: os.path.abspath(os.path.join(a.tests, v)) for k, v in proj["mounts"].items()}
    json.dump(proj, open(os.path.join(d, "antt-project.json"), "w"))
    for f in ("Cases.antt", "Extra.antt"):
        shutil.copy(os.path.join(a.tests, "src", f), os.path.join(d, "src", f))
    mods = []
    lines = open(vec).read().split("\n")
    total = len([l for l in lines if l])
    rows = [(i, convert(tfop, mode, l.split())) for i, l in enumerate(lines) if l and i % every == 0]
    for c in range(0, len(rows), a.chunk):
        mod = "%s_%d" % (name, c // a.chunk)
        mods.append(mod)
        thms = ["v%d : %s %s (%s) \u2261 true\nv%d = refl\n" % (i, "agrees_extra" if x else "agrees", fm, t, i)
                for i, (fm, t, x) in rows[c:c + a.chunk]]
        text = "\n".join(thms)
        with open(os.path.join(d, "src", mod + ".antt"), "w", encoding="utf8", newline="\n") as o:
            o.write(header(text, False) + "\n" + text)
    with open(os.path.join(d, "src", "Lib.antt"), "w") as o:
        o.write("mod Cases\nmod Extra\n" + "".join("mod %s\n" % m for m in mods))
    t0 = time.time()
    p = subprocess.run([a.antt, "check", "--no-cache", "-j", "1", "src"], cwd=d, capture_output=True, text=True)
    secs = time.time() - t0
    agree, differ, limit, other = 0, set(), set(), set()
    said = p.stdout + p.stderr
    for line in said.splitlines():
        m = re.match(r"src/(\w+)\.antt: (\d+) declaration\(s\) admitted", line)
        if m and m.group(1) in mods:
            agree += int(m.group(2))
        m = re.match(r"src/\S+?:\d+:\d+: (\w+): in `(v\d+)`", line)
        if m:
            (differ if m.group(1) == "TypeMismatch" else limit if "Limit" in m.group(1) else other).add(m.group(2))
    shutil.rmtree(d, ignore_errors=True)
    # A vector agrees only if antt says that it admitted its theorem. Counting those without an error would count
    # every vector of a run that antt did not finish, or of a file that it could not parse.
    n = len(rows)
    if agree + len(differ | limit | other) != n:
        sys.exit("%s: antt judged %d of %d vectors (exit status %d). It ended with:\n%s" % (
            name, agree + len(differ | limit | other), n, p.returncode, said[-2000:]))
    return (name, n, agree, len(differ), len(limit), len(other), secs)


def run(argv):
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    ap = argparse.ArgumentParser()
    ap.add_argument("--testfloat-gen", required=True); ap.add_argument("--antt", required=True)
    ap.add_argument("--tests", required=True); ap.add_argument("--work", required=True)
    ap.add_argument("--level", type=int, default=1); ap.add_argument("--n", type=int, default=0)
    ap.add_argument("--seed", type=int, default=1); ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--ops", default=""); ap.add_argument("--chunk", type=int, default=250)
    ap.add_argument("--jobs", type=int, default=1); ap.add_argument("--fmod", default="")
    a = ap.parse_args(argv)
    import re
    os.makedirs(os.path.join(a.work, "vec"), exist_ok=True)
    jobs = []
    for name, tfop, mode in OPS:
        if a.ops and not re.search(a.ops, name):
            continue
        vec = os.path.join(a.work, "vec", "%s.l%d.txt" % (name, a.level))
        if not os.path.exists(vec):
            cmd = [a.testfloat_gen, "-level", str(a.level), "-seed", str(a.seed), "-" + mode] + (["-n", str(a.n)] if a.n else []) + [tfop]
            with open(vec, "w") as o:
                subprocess.run(cmd, stdout=o, check=True)
        jobs.append((name, tfop, mode, vec))
    if a.fmod:
        for w in ("f32", "f64"):
            jobs.append((w + "_fmod", w + "_fmod", "", os.path.join(a.fmod, w + "_fmod.txt")))
    print("op\tvectors\tagree\tdiffer\tlimit\tother\tseconds")
    with ThreadPoolExecutor(a.jobs) as ex:
        for r in ex.map(lambda j: run_one(a, j[0], j[1], j[2], j[3], a.every), jobs):
            print("%s\t%d\t%d\t%d\t%d\t%d\t%.1f" % r, flush=True)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "sample":
        n = sample(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.argv[5])
        print("%d theorems" % n)
        return
    if len(sys.argv) > 1 and sys.argv[1] == "run":
        return run(sys.argv[2:])
    sys.exit(__doc__)


if __name__ == "__main__":
    main()
