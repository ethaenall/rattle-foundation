#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Turns results.json into plain-text tables (default) or into the tables of the web page (--page FILE).

  python3 report.py results.json                      # tables on the screen
  python3 report.py results.json --page speed.html    # the page: tables, and the facts that follow from the numbers by a rule

Nothing here explains why a number is what it is. The page says what was measured and what the ratios are; a reason (the
allocator, a hash function, machine code) is written by hand next to the numbers that carry it, for the run that is published.
"""
import argparse, html, json, math, re, statistics, sys

PROGRAMS = ["sha256", "sieve", "matmul", "nbody", "sort", "wordcount", "binary_trees", "numbers"]
NO_DIFFERENCE = 0.10   # a ratio within 10 percent of 1 is not a difference: the one limit, for the counts and for every sentence
RUST_DEFAULT, RUST_SAME, RUST_FAT = "rust-release", "rust-release-v3-checked", "rust-release-fat-checked"
# every Rust build whose run time is measured; "the fastest Rust" is the fastest of all of them
RUST_BUILDS = {"rust-release": "default", "rust-release-v3": "default + v3", RUST_SAME: "same work", "rust-release-fat": "v3 + LTO", RUST_FAT: "same work + LTO"}
STAGES = {"builds": "build", "sizes": "size", "run": "run"}   # what the page cannot do without: stage name -> key in results.json


def load(path):
    return json.load(open(path))


def need(r, keys=("builds", "sizes", "run")):
    missing = [k for k in keys if not r.get(STAGES[k])]
    if missing:
        raise SystemExit("results.json has no " + ", ".join(f"`{k}`" for k in missing) + " stage, which this report needs. "
                         "Run bench.py again with --stages that include " + ("it." if len(missing) == 1 else "them.") + " (the default has all six)")


def med(r, sec, v, p, key="wall"):
    return r[sec][f"{v}/{p}"]["summary"][key]["median"]


def spread(r, sec, v, p, key="wall"):
    """How far the middle half of the samples reaches from the median, as a share of it: the larger of the two distances."""
    s = r[sec][f"{v}/{p}"]["summary"][key]
    return max(s["q3"] - s["median"], s["median"] - s["q1"]) / s["median"] if s["median"] else 0.0


def gmean(xs):
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def facts(r):
    progs = [p for p in PROGRAMS if f"{RUST_SAME}/{p}" in r["run"]]
    f = {"progs": progs, "run": {}, "build": {}, "size": {}, "proof": {}, "diag": {}, "debug": {}}
    bests = [v for v in RUST_BUILDS if all(f"{v}/{p}" in r["run"] for p in progs)]
    f["rust_builds"] = bests
    for v in (RUST_DEFAULT, RUST_SAME, RUST_FAT):
        if v not in bests:
            raise SystemExit(f"results.json has no run times of `{v}` for every program; the `run` stage has to measure all the Rust builds")
    for p in progs:
        row = {v: med(r, "run", v, p) for v in bests}
        row["rattle-O3"] = med(r, "run", "rattle-O3", p)
        row["ratio"] = row["rattle-O3"] / row[RUST_SAME]
        fastest = min(bests, key=lambda v: row[v])
        row["best_name"] = fastest
        row["ratio_best"] = row["rattle-O3"] / row[fastest]
        row["spread_rattle"] = spread(r, "run", "rattle-O3", p)
        row["spread_rust"] = spread(r, "run", RUST_SAME, p)
        row["spread_best"] = spread(r, "run", fastest, p)
        row["cpu_rattle"], row["cpu_rust"] = med(r, "run", "rattle-O3", p, "cpu"), med(r, "run", RUST_SAME, p, "cpu")
        f["run"][p] = row
    ratios = [f["run"][p]["ratio"] for p in progs]
    # a difference must be larger than the one limit and larger than the spread of both measurements
    thr = {p: max(NO_DIFFERENCE, f["run"][p]["spread_rattle"], f["run"][p]["spread_rust"]) for p in progs}
    f["thr"] = thr
    f["win"] = [p for p in progs if f["run"][p]["ratio"] < 1 - thr[p]]
    f["lose"] = [p for p in progs if f["run"][p]["ratio"] > 1 + thr[p]]
    f["level"] = [p for p in progs if p not in f["win"] + f["lose"]]
    # the same rule against the fastest Rust build of each program
    thr_best = {p: max(NO_DIFFERENCE, f["run"][p]["spread_rattle"], f["run"][p]["spread_best"]) for p in progs}
    f["win_best"] = [p for p in progs if f["run"][p]["ratio_best"] < 1 - thr_best[p]]
    f["lose_best"] = [p for p in progs if f["run"][p]["ratio_best"] > 1 + thr_best[p]]
    f["level_best"] = [p for p in progs if p not in f["win_best"] + f["lose_best"]]
    f["differ"] = [p for p in progs if (p in f["win"], p in f["lose"]) != (p in f["win_best"], p in f["lose_best"])]
    f["ratio_min"], f["ratio_max"], f["ratio_gmean"] = min(ratios), max(ratios), gmean(ratios)
    f["best_min"], f["best_max"] = min(f["run"][p]["ratio_best"] for p in progs), max(f["run"][p]["ratio_best"] for p in progs)
    for p in progs:
        if f"rust-debug/{p}" in r.get("run_debug", {}):
            f["debug"][p] = {v: med(r, "run_debug", v, p) for v in ("rust-debug", "rust-debug-o1", "rattle-dev")}
    # builds: for each tool the median over the programs of the median wall and cpu time
    for t in ["rust-debug", "rustc-debug", "rust-debug-o1", "rattle-dev", "rust-release", "rustc-release", "rattle-O3"]:
        if r.get("build") and all(f"{t}/{p}" in r["build"] for p in progs):
            wall = [med(r, "build", t, p) for p in progs]
            cpu = [med(r, "build", t, p, "cpu") for p in progs]
            f["build"][t] = {"wall": statistics.median(wall), "wall_min": min(wall), "wall_max": max(wall), "cpu": statistics.median(cpu),
                             "cpu_min": min(cpu), "cpu_max": max(cpu), "per": dict(zip(progs, wall)),
                             "spread": statistics.median([spread(r, "build", t, p) for p in progs])}
    b = f["build"]
    if all(t in b for t in ("rust-debug", "rust-debug-o1", "rustc-debug", "rattle-dev", "rattle-O3", "rust-release")):
        f["build_ratio_debug"] = [b["rust-debug"]["per"][p] / b["rattle-dev"]["per"][p] for p in progs]
        f["build_ratio_o1"] = [b["rust-debug-o1"]["per"][p] / b["rattle-dev"]["per"][p] for p in progs]
        f["build_ratio_rustc_debug"] = [b["rustc-debug"]["per"][p] / b["rattle-dev"]["per"][p] for p in progs]
        f["build_ratio_release"] = [b["rattle-O3"]["per"][p] / b["rust-release"]["per"][p] for p in progs]
        f["build_ratio_release_cpu"] = [med(r, "build", "rattle-O3", p, "cpu") / med(r, "build", "rust-release", p, "cpu") for p in progs]
    # sizes
    for p, d in r.get("size", {}).items():
        f["size"][p] = d
    if r.get("size") and all(p in r["size"] for p in progs):
        f["size_ratio"] = gmean([r["size"][p]["rust-release"]["stripped_bytes"] / r["size"][p]["rattle-O3"]["stripped_bytes"] for p in progs])
        f["size_ratio_raw"] = gmean([r["size"][p]["rust-release"]["bytes"] / r["size"][p]["rattle-O3"]["bytes"] for p in progs])
    # proofs
    for k, v in r.get("proof", {}).items():
        f["proof"][k] = {"wall": v["summary"]["wall"]["median"], "min": v["summary"]["wall"]["min"], "max": v["summary"]["wall"]["max"],
                         "n": v["summary"]["wall"]["n"], "ok": all(s["proved"] for s in v["samples"])}
    # diagnostics
    for k, v in r.get("run_diag", {}).items():
        f["diag"][k] = v["summary"]["wall"]["median"]
    return f


def text_tables(r):
    f = facts(r)
    out = []
    out.append(f"RUN (wall s, median)  rust default | rust same work | rust same work LTO | rattle -O3 | ratio vs same work | vs fastest of {len(f['rust_builds'])} Rust builds")
    for p in f["progs"]:
        x = f["run"][p]
        out.append(f"{p:13s} {x[RUST_DEFAULT]:.4f} {x[RUST_SAME]:.4f} {x[RUST_FAT]:.4f} {x['rattle-O3']:.4f}  {x['ratio']:.2f}  {x['ratio_best']:.2f} ({RUST_BUILDS[x['best_name']]})"
                   f"  (spread rattle ±{x['spread_rattle']*100:.1f}% rust ±{x['spread_rust']*100:.1f}%)")
    out.append(f"win {f['win']} level {f['level']} lose {f['lose']}  gmean {f['ratio_gmean']:.2f}  (no difference within {NO_DIFFERENCE:.0%} or the spread)")
    if f["build"]:
        out.append("BUILD (median over programs, wall s / cpu s)")
        for t, x in f["build"].items():
            out.append(f"{t:14s} wall {x['wall']:.3f} ({x['wall_min']:.3f}..{x['wall_max']:.3f}) cpu {x['cpu']:.3f}")
    if "build_ratio_debug" in f:
        out.append("build ratio cargo-debug/rattle-dev " + " ".join(f"{x:.1f}" for x in f["build_ratio_debug"]))
        out.append("build ratio cargo-o1/rattle-dev " + " ".join(f"{x:.1f}" for x in f["build_ratio_o1"]))
        out.append("build ratio rattle-O3/cargo-release " + " ".join(f"{x:.2f}" for x in f["build_ratio_release"]))
    if "size_ratio" in f:
        out.append(f"SIZE gmean stripped rust/rattle {f['size_ratio']:.2f}, unstripped {f['size_ratio_raw']:.2f}")
    for k, x in f["proof"].items():
        out.append(f"PROOF {k:20s} {x['wall']:.1f}s ({x['min']:.1f}..{x['max']:.1f}) n={x['n']} ok={x['ok']}")
    for k, x in f["diag"].items():
        out.append(f"DIAG {k:50s} {x:.4f}")
    return "\n".join(out)


# ---------------------------------------------------------------------------------------------- the page

def sec(x):
    if x is None:
        return "n/a"
    return f"{x:.3f}".rstrip("0").rstrip(".") if x < 10 else f"{x:.1f}"


def ms(x):
    return f"{x * 1000:.0f} ms" if x < 1 else f"{x:.2f} s"


def kb(n):
    return f"{n / 1024:.0f} KB" if n < 1024 * 1024 else f"{n / 1024 / 1024:.1f} MB"


def times(x):
    return f"{x:.1f}" if x >= 1.95 else f"{x:.2f}"


WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def count(n, noun):
    """'one program', 'eight programs': the number as measured, never a fixed one."""
    return f"{WORDS[n] if n < len(WORDS) else n} {noun}{'' if n == 1 else 's'}"


def as_fast(x):
    """x is the other tool's time divided by Rattle's. By the one limit: faster, slower or about as fast."""
    if x > 1 + NO_DIFFERENCE:
        return f"{times(x)} times as fast as"
    if x < 1 - NO_DIFFERENCE:
        return f"{times(1 / x)} times as slow as"
    return "about as fast as"


QUIET = "The processors were shared with other work when the numbers were taken, so I give CPU time beside the wall clock."


def release_label(r):
    """The name of the release that was measured, from the VERSION file of its package."""
    m = re.match(r"version (\S+)", r["environment"].get("rattle_package_VERSION", ""))
    if not m:
        raise SystemExit("results.json names no version of the Rattle package; say what was measured with --label")
    preview = re.fullmatch(r"\d+\.\d+\.\d+-preview\.(\d+)", m.group(1))
    return f"Rattle preview {preview.group(1)}" if preview else f"Rattle {m.group(1)}"


def render(r, label, raw=None, quiet=QUIET):
    need(r)
    f = facts(r)
    for k, x in f["proof"].items():
        if not x["ok"]:
            raise SystemExit(f"results.json holds a refused proof ({k}); a proof time cannot be shown for it")
    for key in ("build_ratio_debug", "size_ratio"):
        if key not in f:
            raise SystemExit("results.json lacks builds of some programs (or their sizes); run bench.py with all programs, or without --only, for the page")
    e = r["environment"]
    run, b = f["run"], f["build"]
    n = len(f["progs"])
    INSTR = ("This machine does not let me read the processor’s instruction counter, so there are no instruction counts, only time. The spread is the way to see how steady a number is."
             if not e["perf_counters_usable"].get("instructions") else
             "Instruction and cycle counts of every run are in the results file beside the times.")
    cm = e.get("cgroup_cpu_max")
    try:
        q, per = cm.split()
        cpus_text = f"{int(q) / int(per):g} processors"
    except Exception:
        cpus_text = f"{len(e['affinity'])} processors"
    debug_speed = statistics.median(f["build_ratio_debug"])
    o1_speed = statistics.median(f["build_ratio_o1"])
    rustc_speed = statistics.median(f["build_ratio_rustc_debug"])
    release_slow = statistics.median(f["build_ratio_release"])
    cpu_slow = statistics.median(f["build_ratio_release_cpu"])
    counts = sorted({int(k.split("@")[1][:-3]) for k in f["proof"]})
    cmax = counts[-1] if counts else 1
    plural = "s" if cmax > 1 else ""
    proof4 = f["proof"].get(f"hello@{cmax}cpu", {}).get("wall")
    nb = len(f["rust_builds"])
    best_names = ", ".join(RUST_BUILDS[v] for v in f["rust_builds"])
    runs, warm = r["args"]["runs"], r["args"]["warmup"]
    programs = count(n, "program")

    def side(label, win, lose, level, key):
        """One comparison as a sentence part: the counts, and the worst loss only among the programs that lose by the rule."""
        t = f"against {label}, Rattle is level on {len(level)} of {n}, faster on {len(win)} and slower on {len(lose)}"
        if lose:
            worst = max(lose, key=lambda p: run[p][key])
            t += f", by up to {times(run[worst][key])} times (<code>{worst}</code>)"
        return t, (len(lose), max((run[p][key] for p in lose), default=0))
    pl = [r["program_lines"][p] for p in f["progs"] if p in r.get("program_lines", {})]
    line_range = ("few lines" if not pl else f"{min(pl)} to {max(pl)} lines" if min(pl) != max(pl) else f"{pl[0]} lines")
    each = " each" if n > 1 else ""
    small_programs = f"{count(n, 'program').capitalize()} " + (f"of {min(pl)} to {max(pl)} lines{each}" if pl and min(pl) != max(pl) else f"of {pl[0]} lines{each}" if pl else "this small") \
        + (" is" if n == 1 else " are")
    SAME_LABEL = "Rust built to do the same work (overflow checks on, a panic aborts, <code>x86-64-v3</code>)"
    BEST_LABEL = f"the fastest of the {nb} Rust builds I timed, in each row"
    s_same, k_same = side(SAME_LABEL, f["win"], f["lose"], f["level"], "ratio")
    s_best, k_best = side(BEST_LABEL, f["win_best"], f["lose_best"], f["level_best"], "ratio_best")
    first, second = (s_best, s_same) if k_best > k_same else (s_same, s_best)     # the one that looks worse for Rattle comes first
    differ = ("" if not f["differ"] else " The two differ for every program." if len(f["differ"]) == n
              else f" The two differ for {', '.join(f'<code>{p}</code>' for p in f['differ'])}.")
    run_s = f"{first}; {second}.{differ}"
    lede = (f"Compiling without optimization is {as_fast(debug_speed)} <code>cargo build</code>; with <code>-O3</code> a build takes {times(release_slow)} times as long as "
            f"<code>cargo build --release</code>, and {times(cpu_slow)} times its CPU time. "
            f"Running the optimized program, {run_s} "
            + (f"Proving a small program takes {proof4:.0f} seconds on {cmax} processor{plural}." if proof4 else ""))

    def lost(lst, key, named):
        return ", ".join(f"<code>{p}</code> ({times(run[p][key])} times as long{', against ' + RUST_BUILDS[run[p]['best_name']] if named else ''})"
                         for p in sorted(lst, key=lambda p: -run[p][key]))
    def noisy(level, key):
        lst = [p for p in level if abs(run[p][key] - 1) > NO_DIFFERENCE]
        return ", ".join(f"<code>{p}</code> ({times(run[p][key])})" for p in lst)
    n_same, n_best = noisy(f["level"], "ratio"), noisy(f["level_best"], "ratio_best")
    noisy_text = ((f" Counted as level although the ratio is more than {NO_DIFFERENCE:.0%} from 1, because the spread is wider: against the same-work build {n_same}" if n_same else "")
                  + (f"{';' if n_same else ' Counted as level although the ratio is more than ' + format(NO_DIFFERENCE, '.0%') + ' from 1, because the spread is wider:'} against the fastest build {n_best}" if n_best else "")
                  + ("." if n_same or n_best else ""))
    plain_slow = f" The plain build takes {times(1 / debug_speed)} times as long as <code>cargo build</code>." if debug_speed < 1 - NO_DIFFERENCE else ""
    o3_slow = f" The build with <code>-O3</code> takes {times(release_slow)} times as long as <code>cargo build --release</code>." if release_slow > 1 + NO_DIFFERENCE else ""
    parts = []
    A = parts.append

    A(f'<div class="opening">\n<h1>How fast is Rattle compared to Rust?</h1>\n<p class="lede">{lede}</p>\n'
      f'<p>I measured {programs} that are the same file for both compilers. Where Rattle loses, the table says so in the same type. '
      f'Against Rust built to do the same work: {lost(f["lose"], "ratio", False) or "nowhere"}. '
      f'Against the fastest Rust build: {lost(f["lose_best"], "ratio_best", True) or "nowhere"}.{noisy_text}{plain_slow}{o3_slow} '
      f'The numbers are for {html.escape(label)}, measured on a cloud server; how, and what I did not measure, is below.</p>\n</div>')

    # --- run time
    rows = ""
    for p in sorted(f["progs"], key=lambda p: run[p]["ratio"]):
        x = run[p]
        rows += (f'<tr><th scope="row"><code>{p}</code></th><td><b>{times(x["ratio"])}</b></td><td>{times(x["ratio_best"])} ({RUST_BUILDS[x["best_name"]]})</td>'
                 f'<td>{sec(x[RUST_DEFAULT])}</td><td>{sec(x[RUST_SAME])}</td><td>{sec(x[RUST_FAT])}</td><td>{sec(x["rattle-O3"])}</td></tr>\n')
    svg = chart(f)
    ratios_text = f"{times(f['best_min'])} to {times(f['best_max'])}"
    A(f'''<div class="part">
<h2>Running the program</h2>
<div class="body">
<p>Seconds for the whole program, median of {runs} runs, so the file is read and the result printed as well. “Rust, same work” is what Rattle’s Rust dialect does: overflow panics, a panic stops the program, and the processor is {html.escape('x86-64-v3')} (AVX2). The second column is Rattle’s time divided by the “same work” column; the third is Rattle’s time divided by the fastest of all {nb} Rust builds that were timed ({best_names}), with the build that was fastest.</p>
{svg}
<p class="chart-key">Against Rust built to do the same work. Hollow: Rattle is level or faster. Filled: slower. The numbers are the table’s second column; the third column has the fastest Rust build of each row.</p>
<div class="scroll" tabindex="0">
<table>
<thead><tr><th scope="col">Program</th><th scope="col">Rattle ÷ Rust, same work</th><th scope="col">Rattle ÷ fastest Rust</th><th scope="col">Rust, default</th><th scope="col">Rust, same work</th><th scope="col">Rust, same work, LTO</th><th scope="col">Rattle, -O3</th></tr></thead>
<tbody>
{rows}</tbody>
</table>
</div>
<p>In every row the middle half of the runs lies within ±{max(x["spread_rattle"] for x in run.values())*100:.0f}% of the median for Rattle and within ±{max(x["spread_rust"] for x in run.values())*100:.0f}% for Rust (the larger of the two distances from the median, the widest row). I call a ratio a difference only when it is more than {NO_DIFFERENCE:.0%} away from 1 and also farther than the spread of both numbers in its row; the counts above use the same rule. Rust, default is <code>cargo build --release</code> with nothing set. Same work adds <code>-C target-cpu=x86-64-v3 -C overflow-checks=on -C panic=abort</code>. The LTO column adds <code>lto="fat"</code> and <code>codegen-units=1</code>. Rattle’s ratio against the fastest Rust build of each row is {ratios_text}.</p>
</div>
</div>''')

    # --- the allocator and hash diagnostics: the numbers only
    d = f["diag"]
    wc = d.get
    MI = RUST_SAME + "-mimalloc"

    def drow(label, name):
        a, m, t = wc(f"{RUST_SAME}/{name}"), wc(f"{MI}/{name}"), wc(f"rattle-O3/{name}")
        if a is None and m is None and t is None:
            return ""
        ratio = times(t / m) if (t and m) else "n/a"
        return f'<tr><th scope="row">{label}</th><td>{sec(a)}</td><td>{sec(m)}</td><td>{sec(t)}</td><td>{ratio}</td></tr>\n'
    if d:
        A(f'''<div class="part">
<h2>The same programs with another allocator and another hash function</h2>
<div class="body">
<p>For <code>binary_trees</code> and <code>wordcount</code> I also built the same Rust source with mimalloc as the allocator, and for <code>wordcount</code> with two hash functions that are written into the file, so that both compilers compile the same hashing code. Seconds for the whole program, median of {runs} runs; “same work” flags as above.</p>
<div class="scroll" tabindex="0">
<table>
<thead><tr><th scope="col">Program</th><th scope="col">Rust, C library allocator</th><th scope="col">Rust, mimalloc</th><th scope="col">Rattle</th><th scope="col">Rattle ÷ Rust, mimalloc</th></tr></thead>
<tbody>
{drow("<code>binary_trees</code>", "binary_trees")}{drow("<code>wordcount</code> with each library’s own hash function", "wordcount")}{drow("<code>wordcount</code> with SipHash-1-3 written in the file", "wordcount_sip")}{drow("<code>wordcount</code> with a multiplying hash written in the file", "wordcount_fx")}</tbody>
</table>
</div>
</div>
</div>''')

    # --- builds
    def brow(name, key, note=""):
        x = b[key]
        return (f'<tr><th scope="row">{name}</th><td>{ms(x["wall"])}</td><td>{ms(x["wall_min"])} to {ms(x["wall_max"])}</td><td>{ms(x["cpu"])}</td><td>{note}</td></tr>\n')
    dbg = f["debug"]
    if dbg:
        sp = statistics.median([dbg[p]["rust-debug"] / dbg[p]["rattle-dev"] for p in dbg])
        o1 = statistics.median([dbg[p]["rust-debug-o1"] / dbg[p]["rattle-dev"] for p in dbg])
        debug_text = (f" The programs of the plain builds, run on smaller inputs: Rust’s time divided by Rattle’s is {sp:.2f} for <code>cargo build</code> and {o1:.2f} for the <code>opt-level=1</code> build "
                      f"(median over programs; below 1 Rust is faster).")
    else:
        debug_text = " The programs of the plain builds were not run (no <code>debug</code> stage)."
    A(f'''<div class="part">
<h2>Building it</h2>
<div class="body">
<p>A cold build of one file, with the standard library already built (Rust’s comes built too). Median over {programs} of each program’s median of {runs} builds. The container that ran this could use {cpus_text}.</p>
<div class="scroll" tabindex="0">
<table>
<thead><tr><th scope="col">Build</th><th scope="col">Wall clock</th><th scope="col">Range over programs</th><th scope="col">CPU time</th><th scope="col">What it is</th></tr></thead>
<tbody>
{brow("<code>rattle build</code>", "rattle-dev", "Rattle’s default, no <code>-O3</code>")}{brow("<code>cargo build</code>", "rust-debug", "no optimization")}{brow("<code>rustc</code>, no flags", "rustc-debug", "the compiler alone, no Cargo")}{brow("<code>cargo build</code> with <code>opt-level=1</code>", "rust-debug-o1", "opt-level 1")}{brow("<code>rattle build -O3</code>", "rattle-O3", "Rattle’s optimizing mode")}{brow("<code>cargo build --release</code>", "rust-release", "opt-level 3, 16 codegen units")}{brow("<code>rustc -C opt-level=3</code>", "rustc-release", "the compiler alone")}</tbody>
</table>
</div>
<p>Wall clock of Rust’s build divided by Rattle’s plain build: {debug_speed:.1f} for <code>cargo build</code>, {rustc_speed:.1f} for <code>rustc</code> alone, {o1_speed:.1f} for Cargo with <code>opt-level=1</code>. Wall clock of <code>rattle build -O3</code> divided by <code>cargo build --release</code>: {release_slow:.2f}; CPU time: {cpu_slow:.2f}.{debug_text}</p>
</div>
</div>''')

    # --- sizes
    def srow(p):
        s = f["size"][p]
        return (f'<tr><th scope="row"><code>{p}</code></th><td>{kb(s["rattle-O3"]["bytes"])}</td><td>{kb(s["rust-release"]["bytes"])}</td><td>{kb(s["rattle-O3"]["stripped_bytes"])}</td><td>{kb(s["rust-release"]["stripped_bytes"])}</td></tr>\n')
    A(f'''<div class="part">
<h2>How big it is</h2>
<div class="body">
<p>The executable of <code>rattle build -O3</code> and of <code>cargo build --release</code>. “Stripped” is after <code>strip</code>. Rust’s stripped size divided by Rattle’s, geometric mean over the programs: {f["size_ratio"]:.2f}.</p>
<div class="scroll" tabindex="0">
<table>
<thead><tr><th scope="col">Program</th><th scope="col">Rattle, -O3</th><th scope="col">Rust, release</th><th scope="col">Rattle, stripped</th><th scope="col">Rust, stripped</th></tr></thead>
<tbody>
{srow("hello")}{"".join(srow(p) for p in f["progs"])}</tbody>
</table>
</div>
</div>
</div>''')

    # --- proofs
    def prow(label, name, note):
        cells = ""
        for c in counts:
            x = f["proof"].get(f"{name}@{c}cpu")
            if not x:
                return ""
            cells += f'<td>{x["wall"]:.1f} s</td>'
        return f'<tr><th scope="row">{label}</th>{cells}<td>{note}</td></tr>\n'
    if f["proof"]:
        counts_text = " and ".join(str(c) for c in counts)
        pheads = "".join(f'<th scope="col">{c} processor{"s" if c > 1 else ""}</th>' for c in counts)
        proved = [p for p in f["progs"] if f"{p}@{counts[0]}cpu" in f["proof"]]
        prows = prow("<code>hello</code>", "hello", "prints one line") + prow("<code>count_above</code> and <code>midpoint</code>", "spikes", "two functions with a contract, one with a loop invariant") \
            + "".join(prow(f"<code>{p}</code>", p, "the program from above") for p in proved)
        skipped = [p for p in f["progs"] if p not in proved]
        not_tried = (f" I did not try the proof of {', '.join(f'<code>{p}</code>' for p in skipped)}." if skipped else "")
        A(f'''<div class="part">
<h2>How long the proof takes</h2>
<div class="body">
<p>Rust has no proof step, so there is nothing to put beside these. <code>cargo-rattle prove</code> on a new package, nothing built before, median of {r["args"]["proof_runs"]} runs, on {counts_text} processor{plural}. A refused proof stops the measurement, so every time here is the time of a proof that went through. A program in Rust’s syntax gets a verdict that it is safe, which says it has no undefined behavior and nothing about what it computes. The two functions with contracts are proved to do what the contract says.{not_tried}</p>
<div class="scroll" tabindex="0">
<table>
<thead><tr><th scope="col">Package</th>{pheads}<th scope="col">What it is</th></tr></thead>
<tbody>
{prows}</tbody>
</table>
</div>
</div>
</div>''')
    else:
        A('<div class="part">\n<h2>How long the proof takes</h2>\n<div class="body">\n<p>The proofs were not timed in this run (no <code>proof</code> stage).</p>\n</div>\n</div>')

    # --- how
    raw_text = (f' The raw samples of every run are in <a href="{{{{repo}}}}/tree/main/rattle/benchmarks/rust/{raw}">the results file</a>.' if raw else "")
    raw_repeat = (", with the raw results of the run above" if raw else "")
    A(f'''<div class="part">
<h2>How I measured</h2>
<div class="body">
<ul>
<li>One source file per program, the same file for <code>rustc</code> and for <code>rattle build</code> (Rust syntax, in a <code>.rs</code> file). Inputs come from files made with fixed seeds. Before the builds are timed, all {WORDS[len(b)] if len(b) < len(WORDS) else len(b)} of them (the plain <code>rustc</code> ones too) run on a small input, and before each run stage is timed the builds of that stage run on its input; the script stops if two outputs differ.</li>
<li>{warm} warm-up run{"s" if warm > 1 else ""} that {"are" if warm > 1 else "is"} not counted, then {runs} runs of each program and build. In every round the order of all programs and compilers is shuffled. Programs are pinned to one processor.</li>
<li>Wall clock, and CPU time (user plus system) of the child, from <code>wait4</code>. Median, and the middle half of the runs as the spread. I do not record memory: Linux gives a child the peak of the process that started it, so a small program would show the script’s.{raw_text}</li>
<li>Rust {html.escape(e["rustc"].replace("rustc ", ""))}, stable. “Rust, default” is <code>cargo build --release</code>: <code>opt-level=3</code>, <code>codegen-units=16</code>, no LTO, no overflow checks, unwinding panics, the processor <code>x86-64</code>. The other columns add what they say, through <code>RUSTFLAGS</code> and <code>CARGO_PROFILE_RELEASE_*</code>. Rattle has no flag for the processor and no <code>lto</code>: its package needs AVX2 and <code>-O3</code> optimizes the program with the library.</li>
<li>Rattle {html.escape(e["rattle_package_VERSION"].splitlines()[0].replace("version ", ""))}, the downloadable package, <code>rattle build --unproved</code> and with <code>-O3</code>. Nothing is proved in a timed build; the proof is timed on its own.</li>
<li>{html.escape(e["cpu"])}, a virtual machine of a cloud server, in a container that could use {cpus_text}, Linux {html.escape(e["kernel"].split("-")[0])}. {quiet}</li>
</ul>
<p>{INSTR}</p>
</div>
</div>

<div class="part">
<h2>What I did not measure</h2>
<div class="body">
<ul>
<li>Large programs. {small_programs} not a compiler’s test suite, and a build of a big crate may not behave like these.</li>
<li>Rust’s incremental builds, and Rattle’s. All builds here are cold.</li>
<li>Memory use.</li>
<li>Other processors, other operating systems, and more than one thread. Rattle’s package needs AVX2.</li>
<li>Proofs of larger programs. The programs above have {line_range}, and the verdict on them says only that they are safe. The two functions with contracts are small.</li>
<li>Programs written for speed in either language, or with inline assembly, and the ray tracer and zlib examples of the repository, which have their own benchmarks.</li>
</ul>
</div>
</div>

<div class="part">
<h2>Repeat it</h2>
<div class="body">
<p>One script, one container file. Unpack the Rattle package, then:</p>
<pre><code>tar -xf rattle-x86_64-linux.tar.xz
bash run.sh rattle-x86_64-linux out --runs 20</code></pre>
<p>It needs Docker and four processors that nothing else uses, and takes about half an hour. It writes <code>out/results.json</code> with every sample, <code>out/tables.txt</code>, and the tables of this page. The script, the programs and the container file are in <a href="{{{{repo}}}}/tree/main/rattle/benchmarks/rust">the repository</a>{raw_repeat}.</p>
</div>
</div>''')
    body = "\n\n".join(parts)
    return ("title: How fast is Rattle compared to Rust?\n"
            f"description: Rattle against Rust on {programs}: how long a build takes, how fast the program runs, how big it is and how long the proof takes, with the cases Rattle loses.\n\n" + body + "\n")


def chart(f):
    """A dot plot: Rattle's time divided by Rust's, on a log scale, one row per program. Ink and sand only.
    The values stand in a column at the right, so that nothing lies on a name or a stem."""
    progs = sorted(f["progs"], key=lambda p: f["run"][p]["ratio"])
    W, left, right, top, rowh = 440, 112, 52, 30, 32
    lo = min(0.5, min(f["run"][p]["ratio"] for p in progs) * 0.85)
    hi = max(2.5, max(f["run"][p]["ratio"] for p in progs) * 1.1)
    H = top + rowh * len(progs) + 36
    X = lambda v: left + (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo)) * (W - left - right)
    s = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-labelledby="speed-desc" class="chart">',
         '<desc id="speed-desc">Rattle’s run time divided by Rust’s, per program: ' + html.escape("; ".join(f"{p} {times(f['run'][p]['ratio'])}" for p in progs)) + '. Left of 1 Rattle is faster. The table below has the times.</desc>']
    for t in (0.25, 0.5, 0.75, 1, 1.5, 2, 2.5, 3, 4, 5):
        if not lo <= t <= hi:
            continue
        x = X(t)
        s.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{top - 8}" y2="{top + rowh * len(progs) - 8}" class="{"axis one" if t == 1 else "axis"}"/>')
        s.append(f'<text x="{x:.1f}" y="{top + rowh * len(progs) + 14}" text-anchor="middle" class="tick">{t:g}</text>')
    s.append(f'<text x="{left}" y="{H - 4}" class="label">Rattle faster</text>')
    s.append(f'<text x="{W - right}" y="{H - 4}" text-anchor="end" class="label">Rattle slower</text>')
    s.append(f'<text x="{W}" y="{top - 16}" text-anchor="end" class="label">÷</text>')
    for i, p in enumerate(progs):
        y = top + i * rowh
        v = f["run"][p]["ratio"]
        x = X(v)
        slower = p in f["lose"]
        s.append(f'<text x="{left - 14}" y="{y + 4}" text-anchor="end" class="name">{p}</text>')
        s.append(f'<line x1="{X(1):.1f}" x2="{x:.1f}" y1="{y}" y2="{y}" class="stem"/>')
        s.append(f'<circle cx="{x:.1f}" cy="{y}" r="6" class="{"dot slow" if slower else "dot"}"/>')
        s.append(f'<text x="{W}" y="{y + 4}" text-anchor="end" class="value">{times(v)}</text>')
    s.append("</svg>")
    return "\n".join(s)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("results")
    ap.add_argument("--page")
    ap.add_argument("--label", help="what the page calls the compiler; by default the release that the results file names")
    ap.add_argument("--quiet-run", action="store_true", help="the run was made on processors that nothing else used")
    ap.add_argument("--raw-results", help="path of the results file inside rattle/benchmarks/rust/, for the sentence that says where the raw samples are; leave out if they are not there")
    a = ap.parse_args()
    r = load(a.results)
    quiet = ("Nothing else ran on those processors during the measurement; the load average at the start and the end is in the results file."
             if a.quiet_run else QUIET)
    if a.page:
        open(a.page, "w", encoding="utf-8", newline="\n").write(render(r, a.label or release_label(r), a.raw_results, quiet))
        print("wrote", a.page)
    else:
        need(r, ("run",))
        print(text_tables(r))
