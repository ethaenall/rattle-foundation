#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""How fast is Rattle compared to Rust? One script, raw results as JSON.

  python3 bench.py --pkg /path/to/rattle-x86_64-linux --work /work --out results.json

Needs: python3.11+, rustc and cargo (stable), taskset, and an unpacked Rattle package (--pkg). `perf` is optional.
Everything is measured one command at a time; the order inside every round is shuffled (fixed seed).
Each sample is the wall clock and the CPU time of the child (user + system, from wait4).
"""
import argparse, json, os, platform, random, re, shutil, statistics, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAMS = ["sha256", "sieve", "matmul", "nbody", "sort", "wordcount", "binary_trees", "numbers"]
LIBS = "core,os,access,heap,global,alloc,std"
V3 = "-C target-cpu=x86-64-v3"
CHECKED = " -C overflow-checks=on -C panic=abort"
FAT = {"CARGO_PROFILE_RELEASE_LTO": "fat", "CARGO_PROFILE_RELEASE_CODEGEN_UNITS": "1"}
# name -> (cargo profile flag, RUSTFLAGS, extra environment)
RUST_RUN_VARIANTS = {
    "rust-release": ("--release", "", {}),                           # cargo's defaults: opt-level 3, 16 codegen units, no LTO, x86-64
    "rust-release-v3": ("--release", V3, {}),
    "rust-release-v3-checked": ("--release", V3 + CHECKED, {}),      # the same work as Rattle's Rust dialect: overflow panics, a panic aborts
    "rust-release-fat": ("--release", V3, FAT),
    "rust-release-fat-checked": ("--release", V3 + CHECKED, FAT),
}
RUST_ALL = dict(RUST_RUN_VARIANTS)
RUST_ALL["rust-debug"] = ("", "", {})
RUST_ALL["rust-debug-o1"] = ("", "", {"CARGO_PROFILE_DEV_OPT_LEVEL": "1"})
# the diagnostics: the allocator of the C library against mimalloc (a crate), and the hash function of wordcount
for _k in ("rust-release-v3-checked",):
    RUST_ALL[_k + "-mimalloc"] = (RUST_RUN_VARIANTS[_k][0], RUST_RUN_VARIANTS[_k][1], dict(RUST_RUN_VARIANTS[_k][2], MIMALLOC="1"))
DIAG_PROGRAMS = ["wordcount_fx", "wordcount_sip"]
ALIAS_INPUT = {"wordcount_fx": "wordcount", "wordcount_sip": "wordcount"}


def sh(cmd, **kw):
    return subprocess.run(cmd, shell=isinstance(cmd, str), check=True, capture_output=True, text=True, **kw)


def timed(cmd, env=None, cwd=None, stdout=None, pin=None, perf=False):
    """Run cmd once. Returns a dict of wall, cpu (user+sys), user, sys, exit status, plus perf counters.
    The largest resident set is not recorded: Linux hands a child the peak of the process that started it, so a small program would show Python's."""
    full = list(cmd)
    if pin is not None:
        full = ["taskset", "-c", str(pin)] + full
    pf = None
    if perf:
        pf = f"/tmp/perf.{os.getpid()}.csv"
        full = ["perf", "stat", "-x,", "-o", pf, "-e", "instructions,cycles"] + full
    t0 = time.perf_counter()
    p = subprocess.Popen(full, env=env, cwd=cwd, stdout=stdout or subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _, status, ru = os.wait4(p.pid, 0)
    wall = time.perf_counter() - t0
    r = {"wall": wall, "user": ru.ru_utime, "sys": ru.ru_stime, "cpu": ru.ru_utime + ru.ru_stime,
         "status": os.waitstatus_to_exitcode(status)}
    if pf and os.path.exists(pf):
        for line in open(pf):
            f = line.strip().split(",")
            if len(f) > 2 and f[0] and not f[0].startswith("#") and f[0].replace(".", "").isdigit():
                r["perf:" + f[2]] = float(f[0])
        os.remove(pf)
    return r


def stats(xs):
    xs = sorted(xs)
    n = len(xs)
    med = statistics.median(xs)
    q = statistics.quantiles(xs, n=4) if n >= 4 else [xs[0], med, xs[-1]]
    mad = statistics.median([abs(x - med) for x in xs])
    return {"n": n, "median": med, "min": xs[0], "max": xs[-1], "q1": q[0], "q3": q[2], "mad": mad,
            "mean": statistics.fmean(xs), "stdev": statistics.stdev(xs) if n > 1 else 0.0}


def summarize(samples):
    keys = [k for k in samples[0] if k not in ("status",)]
    return {k: stats([s[k] for s in samples if k in s]) for k in keys}


def environment(pkg):
    cpu = [l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")][0]
    flags = [l for l in open("/proc/cpuinfo") if l.startswith("flags")][0]
    cgroup = None
    for path in ("/sys/fs/cgroup/cpu.max", "/sys/fs/cgroup/cpu/cpu.cfs_quota_us"):
        if os.path.exists(path):
            cgroup = open(path).read().strip()
    perf_ok = {}
    for ev in ("instructions", "cycles"):
        r = subprocess.run(["perf", "stat", "-x,", "-e", ev, "true"], capture_output=True, text=True) if shutil.which("perf") else None
        perf_ok[ev] = bool(r and r.returncode == 0 and re.search(r"^\d+,", r.stderr, re.M))
    gov = "/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor"
    return {
        "date_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu": cpu, "nproc": os.cpu_count(), "affinity": sorted(os.sched_getaffinity(0)),
        "cgroup_cpu_max": cgroup, "kernel": platform.release(), "machine": platform.machine(),
        "has_avx2": " avx2" in flags, "has_fma": " fma" in flags, "has_avx512f": " avx512f" in flags,
        "governor": open(gov).read().strip() if os.path.exists(gov) else None,
        "mem_total_kb": int(re.search(r"MemTotal:\s+(\d+)", open("/proc/meminfo").read()).group(1)),
        "loadavg_start": open("/proc/loadavg").read().split()[:3],
        "rustc": sh("rustc -V").stdout.strip(), "rustc_verbose": sh("rustc -vV").stdout.strip(),
        "cargo": sh("cargo -V").stdout.strip(),
        "rattle_version": sh([os.path.join(pkg, "rattle"), "--version"]).stdout.strip(),
        "rattle_package_VERSION": open(os.path.join(pkg, "VERSION")).read().strip(),
        "rattle_sha256": sh(["sha256sum", os.path.join(pkg, "rattle")]).stdout.split()[0],
        "perf_counters_usable": perf_ok, "python": platform.python_version(),
    }


class Bench:
    def __init__(self, a):
        self.a = a
        self.pkg = os.path.abspath(a.pkg)
        self.work = os.path.abspath(a.work)
        self.rattle = os.path.join(self.pkg, "rattle")
        self.rng = random.Random(20261223)
        self.pin = sorted(os.sched_getaffinity(0))[-1] if a.pin else None
        self.programs = a.only.split(",") if a.only else PROGRAMS
        env_info = environment(self.pkg)
        # perf stat is used only where the processor's counters can be read (virtual machines often forbid it)
        self.perf = shutil.which("perf") is not None and all(env_info["perf_counters_usable"].values())
        self.res = {"environment": env_info, "args": vars(a), "build": {}, "run": {}, "run_debug": {}, "run_diag": {},
                    "size": {}, "proof": {}, "outputs": {},
                    "program_lines": {p: len(open(os.path.join(HERE, "programs", p + ".rs")).read().splitlines()) for p in self.programs}}

    def log(self, *x):
        print(time.strftime("%H:%M:%S"), *x, file=sys.stderr, flush=True)

    # ---- file names
    def src(self, p, v=None):
        if v and RUST_ALL.get(v, ("", "", {}))[2].get("MIMALLOC"):
            d = os.path.join(self.work, "mi")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, p + ".rs")
            open(path, "w").write("#[global_allocator]\nstatic ALLOC: mimalloc::MiMalloc = mimalloc::MiMalloc;\n"
                                  + open(os.path.join(HERE, "programs", p + ".rs")).read())
            return path
        return os.path.join(HERE, "programs", p + ".rs")
    def inp(self, scale, p): return os.path.join(self.work, "in-" + scale, ALIAS_INPUT.get(p, p) + ".in")
    def binpath(self, v, p): return os.path.join(self.work, "bin", v, p)
    def cargo_dir(self, v, p): return os.path.join(self.work, "cargo", p)  # + "/" + v, see write_cargo
    def target(self, v, p): return os.path.join(self.work, "target", v, p)

    # ---- build commands (one per variant)
    def build_cmd(self, v, p):
        """Returns (argv, env, output file). Cold: the caller removes the output folder first."""
        env = dict(os.environ, CARGO_INCREMENTAL="0")
        env.pop("RUSTFLAGS", None)
        if v in RUST_ALL:
            profile, flags, extra = RUST_ALL[v]
            if flags:
                env["RUSTFLAGS"] = flags
            env.update({k: x for k, x in extra.items() if k != "MIMALLOC"})
            t = self.target(v, p)
            cmd = ["cargo", "build", "--quiet"] + ([] if extra.get("MIMALLOC") else ["--offline"]) + [ "--manifest-path", os.path.join(self.cargo_dir(v, p), v, "Cargo.toml"),
                   "--target-dir", t] + ([profile] if profile else [])
            out = os.path.join(t, "release" if profile else "debug", p)
            return cmd, env, out, t
        out = self.binpath(v, p)
        if v.startswith("rustc-"):
            flags = ["-C", "opt-level=3"] if v == "rustc-release" else []
            return ["rustc", "--edition", "2024", "--crate-name", p, "-o", out] + flags + [self.src(p)], env, out, None
        libs = [f"{c}={self.pkg}/std/{c}.rti" for c in LIBS.split(",")]
        cmd = [self.rattle, "build", "--unproved", "--crate-name", p, "--output", out, "--library-crates", LIBS] + libs
        if v == "rattle-O3":
            cmd.insert(3, "-O3")
        cmd.append(f"{p}={self.src(p)},core,std")
        return cmd, env, out, None

    def setup(self):
        for d in ("bin", "cargo", "target", "in-big", "in-small"):
            os.makedirs(os.path.join(self.work, d), exist_ok=True)
        subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), os.path.join(self.work, "in-big"), str(self.a.scale)], check=True)
        subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), os.path.join(self.work, "in-small"), str(self.a.scale * self.a.debug_scale)], check=True)
        for p in self.programs + ["hello"] + DIAG_PROGRAMS:
            for v in RUST_ALL:
                self.write_cargo(v, p)

    def build_once(self, v, p, keep=True):
        cmd, env, out, tdir = self.build_cmd(v, p)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        if tdir:
            shutil.rmtree(tdir, ignore_errors=True)
        elif os.path.exists(out):
            os.remove(out)
        r = timed(cmd, env=env, perf=self.perf and self.a.perf)
        if r["status"] != 0 or not os.path.exists(out):
            raise SystemExit(f"build failed: {v} {p}: {' '.join(cmd)}")
        return r, out

    # ---- the stages
    def stage_builds(self):
        """Cold builds: cargo's target folder is removed, rattle's output deleted. Rattle's libraries are built (in the package)."""
        variants = ["rust-debug", "rust-debug-o1", "rust-release", "rustc-debug", "rustc-release", "rattle-dev", "rattle-O3"]
        combos = [(v, p) for v in variants for p in self.programs]
        for v, p in combos:                       # warm-up: one untimed build, which also leaves the artefact
            self.build_once(v, p)
        self.compare_outputs("build", variants, "small", self.programs)      # all seven builds, the plain rustc ones too, before any is timed
        samples = {f"{v}/{p}": [] for v, p in combos}
        for rnd in range(self.a.runs):
            self.rng.shuffle(combos)
            for v, p in combos:
                r, _ = self.build_once(v, p)
                samples[f"{v}/{p}"].append(r)
            self.log(f"builds: round {rnd + 1}/{self.a.runs}")
        for k, s in samples.items():
            self.res["build"][k] = {"samples": s, "summary": summarize(s)}
        # the three flavours of release that are only run: built once, not timed

    def stage_sizes(self):
        names = self.programs + ["hello"]
        for p in names:
            self.res["size"][p] = {}
        for v in ["rust-debug", "rust-release", "rattle-dev", "rattle-O3"]:
            self.build_once(v, "hello")
            for p in names:
                out = self.build_cmd(v, p)[2]
                stripped = os.path.join(self.work, "strip.tmp")
                shutil.copy(out, stripped)
                subprocess.run(["strip", stripped], check=False, capture_output=True)
                e = {"bytes": os.path.getsize(out), "stripped_bytes": os.path.getsize(stripped)}
                if shutil.which("file"):
                    e["file"] = subprocess.run(["file", "-b", out], capture_output=True, text=True).stdout.strip()
                if shutil.which("objdump"):
                    n = subprocess.run(f"objdump -d {out} 2>/dev/null | grep -c -E 'ymm|vfmadd'", shell=True, capture_output=True, text=True).stdout.strip()
                    e["ymm_or_fma_instructions"] = int(n or 0)
                self.res["size"][p][v] = e

    def write_cargo(self, v, p):
        d = os.path.join(self.cargo_dir(v, p), v)
        os.makedirs(d, exist_ok=True)
        dep = '\n[dependencies]\nmimalloc = "0.1"\n' if RUST_ALL[v][2].get("MIMALLOC") else ""
        open(os.path.join(d, "Cargo.toml"), "w").write(
            f'[package]\nname = "{p}"\nversion = "0.0.0"\nedition = "2024"\n\n[[bin]]\nname = "{p}"\npath = "{self.src(p, v)}"\n{dep}')

    def run_args(self, scale, p):
        extra = {"sha256": [str(self.a.sha_rounds if scale == "big" else 1)]}
        return [self.inp(scale, p)] + extra.get(p, [])

    def compare_outputs(self, key, variants, scale, progs):
        """Every build of a program must print the same bytes; they are written down. Nothing is timed here."""
        for p in progs:
            outs = {}
            for v in variants:
                path = self.build_cmd(v, p)[2]
                o = subprocess.run([path] + self.run_args(scale, p), capture_output=True, text=True)
                outs[v] = (o.returncode, o.stdout)
            first = next(iter(outs.values()))
            if first[0] != 0 or any(x != first for x in outs.values()):
                raise SystemExit(f"outputs differ or fail for {p}: { {v: (c, o[:80]) for v, (c, o) in outs.items()} }")
            self.res["outputs"][f"{key}/{p}"] = first[1]

    def run_stage(self, key, variants, scale, programs=None):
        progs = programs or self.programs
        combos = [(v, p) for v in variants for p in progs]
        for v, p in combos:
            if not os.path.exists(self.build_cmd(v, p)[2]):
                self.build_once(v, p)
        self.compare_outputs(key, variants, scale, progs)
        for v, p in combos:                      # warm-up
            for _ in range(self.a.warmup):
                timed([self.build_cmd(v, p)[2]] + self.run_args(scale, p), pin=self.pin)
        samples = {f"{v}/{p}": [] for v, p in combos}
        for rnd in range(self.a.runs):
            self.rng.shuffle(combos)
            for v, p in combos:
                r = timed([self.build_cmd(v, p)[2]] + self.run_args(scale, p), pin=self.pin, perf=self.perf and self.a.perf)
                if r["status"] != 0:
                    raise SystemExit(f"run failed {v} {p}")
                samples[f"{v}/{p}"].append(r)
            self.log(f"{key}: round {rnd + 1}/{self.a.runs}")
        for k, s in samples.items():
            self.res[key][k] = {"samples": s, "summary": summarize(s)}

    def stage_proofs(self):
        """`cargo-rattle prove` on a fresh package (nothing built before) for each program, on 1 CPU and on 4.
        For a Rust-dialect program the verdict says that it is safe (no undefined behavior); a package in proofs/ has contracts."""
        env = dict(os.environ, PATH=self.pkg + os.pathsep + os.environ["PATH"])
        subjects = [(p, self.src(p)) for p in self.programs] + [("hello", os.path.join(HERE, "programs", "hello.rs"))]
        pdir = os.path.join(HERE, "proofs")
        subjects += [(n, os.path.join(pdir, n)) for n in sorted(os.listdir(pdir))] if os.path.isdir(pdir) else []
        if self.a.proof_subjects:
            want = self.a.proof_subjects.split(",")
            subjects = [x for x in subjects if x[0] in want]
        affinity = sorted(os.sched_getaffinity(0))
        counts = [n for n in self.a.proof_cpus if n <= len(affinity)]
        combos = [(n, c) for n, _ in subjects for c in counts]
        paths = dict(subjects)

        def once(name, ncpu):
            d = os.path.join(self.work, "prove", name)
            parent = os.path.dirname(d)
            os.makedirs(parent, exist_ok=True)
            shutil.rmtree(d, ignore_errors=True)
            if os.path.isdir(paths[name]):
                shutil.copytree(paths[name], d)
            else:
                subprocess.run(["cargo-rattle", "new", name], cwd=parent, env=env, capture_output=True, check=True)
                for f in os.listdir(os.path.join(d, "src")):
                    os.remove(os.path.join(d, "src", f))
                shutil.copy(paths[name], os.path.join(d, "src", "main.rs"))
            cpus = ",".join(map(str, affinity[:ncpu]))
            t0 = time.perf_counter()
            p = subprocess.Popen(["taskset", "-c", cpus, "cargo-rattle", "prove"], cwd=d, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            out = p.communicate()[0]
            wall = time.perf_counter() - t0
            m = re.search(r"Proved `[^`]*` \((\d+) steps?, ([\d.]+)s\)", out)
            if not m or p.returncode != 0:      # a refused proof is a failure like a failed build, not a time
                raise SystemExit(f"proof refused: {name} on {ncpu} processors (exit {p.returncode}); the end of the output:\n{out[-600:]}")
            return {"wall": wall, "status": p.returncode, "proved": True, "step_seconds": float(m.group(2))}
        for ncpu in counts:                            # one untimed run per processor count, which also fills the caches
            once(subjects[0][0], ncpu)
        samples = {f"{n}@{c}cpu": [] for n, c in combos}
        for rnd in range(self.a.proof_runs):
            self.rng.shuffle(combos)
            for name, ncpu in combos:
                samples[f"{name}@{ncpu}cpu"].append(once(name, ncpu))
            self.log(f"proofs: round {rnd + 1}/{self.a.proof_runs}")
        for k, v in samples.items():
            num = [{x: y for x, y in s.items() if isinstance(y, (int, float)) and not isinstance(y, bool)} for s in v]
            self.res["proof"][k] = {"samples": v, "summary": summarize(num)}

    def save(self):
        for lock in __import__("glob").glob(os.path.join(self.work, "cargo", "*", "*mimalloc", "Cargo.lock"))[:1]:
            self.res["mimalloc_lock"] = open(lock).read()
        self.res["environment"]["loadavg_end"] = open("/proc/loadavg").read().split()[:3]
        self.res["environment"]["finished_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with open(self.a.out, "w") as f:
            json.dump(self.res, f, indent=1)
        self.log("wrote", self.a.out)

    def main(self):
        self.setup()
        stages = self.a.stages.split(",")
        if "builds" in stages: self.stage_builds(); self.save()
        if "sizes" in stages: self.stage_sizes(); self.save()
        if "run" in stages:
            self.run_stage("run", ["rust-release", "rust-release-v3", "rust-release-v3-checked", "rust-release-fat", "rust-release-fat-checked", "rattle-O3"], "big"); self.save()
        if "debug" in stages:
            self.run_stage("run_debug", ["rust-debug", "rust-debug-o1", "rattle-dev"], "small"); self.save()
        if "diag" in stages:
            self.run_stage("run_diag", ["rust-release-v3-checked", "rust-release-v3-checked-mimalloc", "rattle-O3"], "big",
                           [p for p in ("binary_trees", "wordcount", "wordcount_fx", "wordcount_sip") if p in self.programs + DIAG_PROGRAMS]); self.save()
        if "proof" in stages: self.stage_proofs(); self.save()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--pkg", required=True, help="the unpacked Rattle package (holds rattle, std/, cargo-rattle)")
    ap.add_argument("--work", required=True)
    ap.add_argument("--out", default="results.json")
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--warmup", type=int, default=2)
    ap.add_argument("--proof-runs", type=int, default=5)
    ap.add_argument("--proof-subjects", default="hello,spikes,sha256,nbody,wordcount", help="comma separated; empty means all")
    ap.add_argument("--proof-cpus", type=int, nargs="+", default=[1, 4])
    ap.add_argument("--scale", type=float, default=1.0, help="multiplies the size of every input")
    ap.add_argument("--debug-scale", type=float, default=0.1, help="inputs of the debug-build table, relative to --scale")
    ap.add_argument("--sha-rounds", type=int, default=1)
    ap.add_argument("--only", help="comma separated program names")
    ap.add_argument("--stages", default="builds,sizes,run,debug,diag,proof")
    ap.add_argument("--no-pin", dest="pin", action="store_false", help="don't pin runs to one CPU")
    ap.add_argument("--no-perf", dest="perf", action="store_false")
    Bench(ap.parse_args()).main()
