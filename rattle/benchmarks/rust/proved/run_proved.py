#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Does a proof make a Rattle program faster? Builds the eight programs as plain Rattle (proved), as the Rust-dialect file
that bench.py measures, and as Rust (with checks, without overflow checks, and written by an expert), and times them.

  python3 run_proved.py build --pkg PKG --work WORK          # needs cargo-rattle, rustc, the proved/ folder next to this file
  python3 run_proved.py run   --pkg PKG --work WORK --out results.json --runs 15

`build` proves each package (the verdict of `cargo-rattle prove`), builds its verdict again with -O3, and builds the other variants.
`run` checks that every variant prints the same bytes, and times them one command at a time, in shuffled rounds, pinned to one processor.
"""
import argparse, json, os, random, re, shutil, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import bench  # the measuring functions of bench.py, which lies one folder up

PROGRAMS = ["sha256", "sieve", "matmul", "nbody", "sort", "wordcount", "binary_trees", "numbers"]
LIBS = "core,os,access,heap,global,alloc,std"
V3 = ["-C", "target-cpu=x86-64-v3"]
VARIANTS = ["rattle-proved-O3", "rattle-rt-unproved-O3", "rattle-rs-O3", "rust-checked", "rust-plain", "rust-expert"]


def sh(cmd, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise SystemExit(f"failed: {' '.join(map(str, cmd))}\n{r.stdout[-800:]}{r.stderr[-1500:]}")
    return r


def binpath(work, v, p):
    return os.path.join(work, "pbin", v, p)


def build(a):
    env = dict(os.environ, PATH=a.pkg + os.pathsep + os.environ["PATH"])
    progs = a.only.split(",") if a.only else PROGRAMS
    info = {"proof": {}, "lines": {}}
    for p in progs:
        d = os.path.join(HERE, p)
        shutil.rmtree(os.path.join(d, "target"), ignore_errors=True)
        t0 = time.perf_counter()
        r = sh(["cargo-rattle", "prove", "-v"], cwd=d, env=env)
        wall = time.perf_counter() - t0
        m = re.search(r"Proved `[^`]*` \((\d+) steps?, ([\d.]+)s\)", r.stdout + r.stderr)
        if not m:
            raise SystemExit(f"{p} is not proved:\n{(r.stdout + r.stderr)[-1500:]}")
        info["proof"][p] = {"wall_s": wall, "step_seconds": float(m.group(2))}
        verdict = [l for l in (r.stdout + r.stderr).splitlines() if re.search(r"Running .*rattle verdict ", l)][-1]
        cmd = verdict.strip()[len("Running `"):-1].split()
        out_i = cmd.index("--output") + 1
        o3 = os.path.join(d, "target", "prove", "crates", p, p + ".o3.verdict")
        cmd[out_i] = o3
        os.makedirs(os.path.dirname(binpath(a.work, "rattle-proved-O3", p)), exist_ok=True)
        t0 = time.perf_counter()
        sh(cmd + ["-O3", "--threads", "4"], cwd=d, env=env)
        info["proof"][p]["o3_verdict_wall_s"] = time.perf_counter() - t0
        shutil.copy(o3, binpath(a.work, "rattle-proved-O3", p))
        src = os.path.join(d, "src", "main.rt")
        info["lines"][p] = {"rt_lines": len(open(src).read().splitlines()),
                            "rs_lines": len(open(os.path.join(HERE, "..", "programs", p + ".rs")).read().splitlines()),
                            "expert_lines": len(open(os.path.join(HERE, "expert", p + ".rs")).read().splitlines()),
                            "antt_lines": sum(len(open(os.path.join(d, "proofs", f)).read().splitlines()) for f in os.listdir(os.path.join(d, "proofs")))}
        # the same source, built with no verdict
        libs = [f"{c}={a.pkg}/std/{c}.rti" for c in LIBS.split(",")]
        os.makedirs(os.path.dirname(binpath(a.work, "rattle-rt-unproved-O3", p)), exist_ok=True)
        sh([os.path.join(a.pkg, "rattle"), "build", "--unproved", "-O3", "--crate-name", p, "--output", binpath(a.work, "rattle-rt-unproved-O3", p),
            "--library-crates", LIBS] + libs + [f"{p}={src},core,std"], env=env)
        os.makedirs(os.path.dirname(binpath(a.work, "rattle-rs-O3", p)), exist_ok=True)
        sh([os.path.join(a.pkg, "rattle"), "build", "--unproved", "-O3", "--crate-name", p, "--output", binpath(a.work, "rattle-rs-O3", p),
            "--library-crates", LIBS] + libs + [f"{p}={os.path.join(HERE, '..', 'programs', p + '.rs')},core,std"], env=env)
        for v, flags, source in [("rust-checked", V3 + ["-C", "overflow-checks=on", "-C", "panic=abort"], os.path.join(HERE, "..", "programs", p + ".rs")),
                                 ("rust-plain", V3, os.path.join(HERE, "..", "programs", p + ".rs")),
                                 ("rust-expert", V3 + ["-C", "codegen-units=1"], os.path.join(HERE, "expert", p + ".rs"))]:
            os.makedirs(os.path.dirname(binpath(a.work, v, p)), exist_ok=True)
            sh(["rustc", "--edition", "2024", "--crate-name", p, "-C", "opt-level=3", "-o", binpath(a.work, v, p)] + flags + [source], env=env)
        print("built", p, file=sys.stderr, flush=True)
    json.dump(info, open(os.path.join(a.work, "pbuild.json"), "w"), indent=1)


def run(a):
    progs = a.only.split(",") if a.only else PROGRAMS
    gen = os.path.join(HERE, "..", "gen.py")
    for scale, name in ((1.0, "in-big"), (0.01, "in-small")):
        d = os.path.join(a.work, "pin", name)
        if not os.path.isdir(d):
            sh([sys.executable, gen, d, str(scale)])
    rng = random.Random(7)
    def args(scale, p):
        extra = {"sha256": ["1"]}
        return [os.path.join(a.work, "pin", scale, p + ".in")] + extra.get(p, [])
    res = {"environment": bench.environment(a.pkg), "programs": {}, "outputs": {}, "args": vars(a)}
    res["environment"]["loadavg_start"] = open("/proc/loadavg").read().split()[:3]
    for scale in ("in-small", "in-big"):
        for p in progs:
            outs = {}
            for v in VARIANTS:
                o = subprocess.run([binpath(a.work, v, p)] + args(scale, p), capture_output=True, text=True)
                outs[v] = (o.returncode, o.stdout)
            first = next(iter(outs.values()))
            if first[0] != 0 or any(x != first for x in outs.values()):
                raise SystemExit(f"outputs differ or fail for {p} on {scale}: { {v: (c, o[:60]) for v, (c, o) in outs.items()} }")
            res["outputs"][f"{scale}/{p}"] = first[1]
    print("all outputs equal", file=sys.stderr, flush=True)
    pin = sorted(os.sched_getaffinity(0))[0]
    combos = [(v, p) for v in VARIANTS for p in progs]
    for v, p in combos:
        for _ in range(2):
            bench.timed([binpath(a.work, v, p)] + args("in-big", p), pin=pin)
    samples = {f"{v}/{p}": [] for v, p in combos}
    for rnd in range(a.runs):
        rng.shuffle(combos)
        for v, p in combos:
            r = bench.timed([binpath(a.work, v, p)] + args("in-big", p), pin=pin)
            if r["status"] != 0:
                raise SystemExit(f"run failed {v} {p}")
            samples[f"{v}/{p}"].append(r)
        print(time.strftime("%H:%M:%S"), f"round {rnd + 1}/{a.runs}", open("/proc/loadavg").read().split()[:3], file=sys.stderr, flush=True)
    res["programs"] = {k: {"samples": s, "summary": bench.summarize(s)} for k, s in samples.items()}
    res["environment"]["loadavg_end"] = open("/proc/loadavg").read().split()[:3]
    res["environment"]["pinned_to"] = pin
    for v in VARIANTS:
        for p in progs:
            res.setdefault("sizes", {})[f"{v}/{p}"] = os.path.getsize(binpath(a.work, v, p))
    if os.path.exists(os.path.join(a.work, "pbuild.json")):
        res["build"] = json.load(open(os.path.join(a.work, "pbuild.json")))
    json.dump(res, open(a.out, "w"), indent=1)
    print("wrote", a.out, file=sys.stderr)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["build", "run"])
    ap.add_argument("--pkg", required=True)
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", default="proved-results.json")
    ap.add_argument("--runs", type=int, default=15)
    ap.add_argument("--only")
    a = ap.parse_args()
    {"build": build, "run": run}[a.stage](a)
