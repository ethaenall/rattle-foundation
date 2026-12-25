#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Which Bazel targets a change reaches, split into shards of even time, and the run of one shard.

    python3 tools/ci/bazel_select.py select --root subject --base BASE --head HEAD --out DIR [--all]
    python3 tools/ci/bazel_select.py run --shards DIR/shards.json --kind tests --index 1 --root subject
    python3 tools/ci/bazel_select.py check-timings [--root REPO]

`select` asks Bazel (`bazel query`, nothing is built) for the test targets that the changed paths reach. The
paths-to-packages part is tools/proofs/reach.py, which has no Bazel in it. The targets are then split in two kinds,
run in this order: `tests` (what `bazel test //...` runs) and `proofs` (the members of `//compiler:proved`, the
compiler's own proofs, and the proofs of the stack workspaces). Each kind is cut into shards by measured time
(`bazel_timings.json`; a target that was never timed gets a default, never zero), at most MAX_SHARDS of
SHARD_SECONDS each. What does not fit is listed as NOT RUN in the summary and left to the nightly run: a shard
that would outlast its time limit is a worse answer than a plain list of what was left out.

`run` runs one shard with `bazel test`, in the workspace folder, and exits with Bazel's status. A shard with no
target says so and succeeds: that is a change that reaches no test, which the summary also says.

Standard library only (the Bazel binary is the only other thing it needs).
"""
import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "proofs"))
import unread  # noqa: E402
import reach  # noqa: E402  (tools/proofs/reach.py: git paths to workspaces and packages, no Bazel)

SHARD_SECONDS = 1800          # one shard should take about this long on a 4-CPU runner
MAX_SHARDS = {"tests": 6, "proofs": 6}
# Seconds per target when nothing was measured: a proof checks a whole library, a test runs one program.
DEFAULT_SECONDS = {"tests": 30.0, "proofs": 120.0}
VERDICTS = "//compiler:verdicts"
# A verdict (a target of the rule `_verdict_test`, or what `reach.built_not_tested` returns: `//compiler:verdicts`) whose dependencies
# reach at least this share of all the packages that the proofs of the selection reach "needs the proofs of the whole compiler": it
# needs the theorems of everything below it, where a theorem test asks for one crate. A shard starts without the results of the
# others, so such a target costs the whole closure again: it gets one shard of its own, with its own limit, first in the list. Found by
# the kind of rule and the dependency graph, never by name: a list by hand goes stale. The package graph alone does not tell a
# verdict from a theorem test (`driver_tests_test` reaches as many packages as `bootstrap_verdict_test`), hence the kind.
# Measured on GitHub (run 51236800267): a shard of 19 targets with one such target took 96 minutes and one with another was
# stopped at 120; the 14 shards without took 25 to 66.
HEAVY_SHARE = 1 / 3
HEAVY_MIN_PACKAGES = 50       # a closure of fewer packages is never "the whole compiler", whatever the share
HEAVY_SECONDS = 9000          # 150 minutes of work (the night's shard of 102 proofs with one of them took 134)
HEAVY_LIMIT_MINUTES = 300     # the time limit of that shard, in minutes
SHARD_LIMIT_MINUTES = 120     # the time limit of every other shard of a pull request, in minutes, or more when its weight asks for more
LIMIT_ROOM = 2                # a shard may take this many times its planned time (the weights are measured, but a new test has none)
MAX_LIMIT_MINUTES = 360       # what GitHub allows a job on its runners
WARN_AT = 0.8                 # a shard that has used this share of its limit says which targets are done and which are left
# Bazel's own limits for a 4-CPU, 16 GB runner; the repository cache is shared by the shards of one run only.
BAZEL_FLAGS = ["--jobs=4", "--local_resources=cpu=4", "--local_resources=memory=14000",
               "--noshow_progress", "--curses=no"]
BUILD_FLAGS = ["--define", "checked=off", "--keep_going"]
TEST_FLAGS = ["--define", "checked=off", "--keep_going", "--flaky_test_attempts=2", "--test_output=errors"]


def lockfile_flag(cwd):
    """`error` where the workspace has a MODULE.bazel.lock (a change that moves a dependency then fails instead of
    rewriting it), `update` where it has none: there is nothing to check against, and `error` would stop every query."""
    return "--lockfile_mode=error" if (Path(cwd) / "MODULE.bazel.lock").is_file() else "--lockfile_mode=update"


def load_timings(path=HERE / "bazel_timings.json"):
    """{'defaults': {...}, 'packages': {'tests/language': seconds per target}, 'targets': {'a/b:c': seconds}} or empty defaults."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def target_names(build_text):
    """The target names that a BUILD file gives, read without Bazel: every `name = "x"` (a macro such as `printing_test` adds
    `_test` to it, so `x_test` counts too), and the first word of each row `("x", ...)` of a list that a loop turns into
    `name + "_test"`. A name that a macro builds in another way is not found: the check says so, and the fix is a
    line here, not a silent pass."""
    found = set()
    for n in re.findall(r'\bname\s*=\s*"([^"\n]+)"', build_text):
        found.update((n, n + "_test"))
    suffixes = re.findall(r'\bname\s*\+\s*"([^"\n]*)"', build_text)
    if suffixes:
        for head in re.findall(r'^\s*\(\s*"([^"\n]+)"\s*,', build_text, re.M):
            found.update(head + suffix for suffix in suffixes)
    return found


def timed_targets_that_are_gone(root, timings=None):
    """The labels under 'targets' that name no target, as [(label, why)]. `root` is the repository; the labels are
    relative to `rattle/`. A label that no one reads any more is a weight that balances nothing, and it hides that a slow
    test was renamed (the renamed one then counts as a quick one and four of them meet in one shard)."""
    timings = load_timings() if timings is None else timings
    gone = []
    for label in sorted(timings.get("targets", {})):
        pkg, _, name = label.partition(":")
        folder = Path(root) / "rattle" / pkg
        for build in ("BUILD.bazel", "BUILD"):
            if (folder / build).is_file():
                text = (folder / build).read_text(encoding="utf-8")
                if name in target_names(text):
                    break
                gone.append((label, f"{pkg}/{build} gives no target named {name}"))
                break
        else:
            gone.append((label, f"{pkg} has no BUILD file"))
    return gone


def weight(label, kind, timings):
    """Seconds one target is expected to take: its own time, else the longest package prefix that was measured, else the default."""
    name = label.lstrip("@").replace("rattle//", "").lstrip("/")
    own = timings.get("targets", {}).get(name)
    if own is not None:
        return float(own)
    pkg = name.split(":")[0]
    best, per = "", None
    for prefix, sec in timings.get("packages", {}).items():
        if (pkg == prefix or pkg.startswith(prefix + "/")) and len(prefix) > len(best):
            best, per = prefix, sec
    if per is not None:
        return float(per)
    return float(timings.get("defaults", {}).get(kind, DEFAULT_SECONDS[kind]))


def shard(items, kind, timings, budget=SHARD_SECONDS, cap=None):
    """items: [(workspace, label)]. -> (shards, left_out): shards = [{"ws", "labels", "seconds"}], left_out = [(ws, label)].
    A shard holds one workspace, and as long as the cap allows it each workspace gets one: a large one must not take them all.
    Longest first, each on the emptiest shard (a greedy split, at most 4/3 of the best)."""
    cap = MAX_SHARDS[kind] if cap is None else cap
    by_ws = {}
    for ws, label in items:
        by_ws.setdefault(ws, []).append(label)
    out, left = [], []
    room = cap
    order = sorted(by_ws, key=lambda w: (w != reach.RATTLE, w))
    for at, ws in enumerate(order):
        later = len(order) - at - 1         # one shard is kept for each workspace that is still to come
        labels = sorted(set(by_ws[ws]))
        w = {l: weight(l, kind, timings) for l in labels}
        total = sum(w.values())
        n = max(1, min(room - later, math.ceil(total / budget))) if room > 0 else 0
        if n == 0:
            left += [(ws, l) for l in labels]
            continue
        keep, used = [], 0.0
        for l in labels:                    # what does not fit in n shards of `budget` (with 1/3 slack) is left out
            if used + w[l] <= n * budget * 4 / 3 or not keep:
                keep.append(l)
                used += w[l]
            else:
                left.append((ws, l))
        load, groups = [0.0] * n, [[] for _ in range(n)]
        for l in sorted(keep, key=lambda k: (-w[k], k)):
            i = min(range(n), key=lambda j: (load[j], j))
            groups[i].append(l)
            load[i] += w[l]
        out += [{"ws": ws, "labels": sorted(g), "seconds": round(s)} for g, s in zip(groups, load) if g]
        room -= n
    return out, left


# ---- asking Bazel

def bazel_query(expr, cwd, bazel="bazel"):
    """Labels of a query. A package that does not load is an error of the tree, not an empty answer."""
    done = subprocess.run([bazel, "query", expr, lockfile_flag(cwd), "--keep_going", "--noshow_progress"], cwd=cwd,
                          capture_output=True, text=True)
    if done.returncode not in (0, 3):
        raise RuntimeError(f"bazel query failed in {cwd} (exit {done.returncode}): {done.stderr[-600:]}")
    errors = [l[:300] for l in done.stderr.splitlines() if l.startswith("ERROR:")][:5] if done.returncode == 3 else []
    return {l for l in done.stdout.splitlines() if l.strip() and not l.startswith(("INFO", "WARNING"))}, errors


def graph_query(expr, cwd, bazel="bazel"):
    """The edges of the dependency graph under `expr` as text (`"a" -> "b"` lines): the only thing the heavy-target rule reads."""
    done = subprocess.run([bazel, "query", expr, lockfile_flag(cwd), "--noshow_progress", "--noimplicit_deps",
                           "--output=graph", "--nograph:factored"], cwd=cwd, capture_output=True, text=True)
    if done.returncode != 0 or "digraph" not in done.stdout:
        raise RuntimeError(f"bazel query (graph) failed in {cwd} (exit {done.returncode}, no graph is not 'nothing is heavy'): "
                           f"{done.stderr[-600:]}")
    return done.stdout


EDGE = re.compile(r'^\s*"([^"]+)"\s*->\s*"([^"]+)"')


def package_closures(graph_text, labels):
    """{label: number of packages that its dependencies reach (itself included)}, from the text of a `--output=graph` query."""
    edges = {}
    for line in graph_text.splitlines():
        m = EDGE.match(line)
        if m and m.group(1).startswith("//") and m.group(2).startswith("//"):
            edges.setdefault(m.group(1), set()).add(m.group(2))
    memo = {}

    def reach(label):
        if label not in memo:
            seen, todo = set(), [label]
            while todo:
                n = todo.pop()
                if n not in seen:
                    seen.add(n)
                    todo.extend(edges.get(n, ()))
            memo[label] = {n.split(":")[0] for n in seen}
        return memo[label]
    return {l: len(reach(l)) for l in labels}, len(set().union(*[reach(l) for l in labels])) if labels else 0


def heavy_targets(graph_text, labels, share=HEAVY_SHARE, candidates=None):
    """-> (heavy labels, {label: packages reached}, packages reached by all): the `candidates` (all labels when None) that need
    `share` of everything."""
    sizes, whole = package_closures(graph_text, labels)
    pool = set(labels if candidates is None else candidates)
    return sorted(l for l, n in sizes.items() if l in pool and whole and n >= share * whole and n >= HEAVY_MIN_PACKAGES), sizes, whole


# Both listings use -z: without it git quotes a path with a non-ASCII byte ("a/\\303\\251"), which is then in no workspace.
def changed_paths(root, base, head):
    done = subprocess.run(["git", "diff", "--name-only", "-z", "--no-renames", base, head], cwd=root, capture_output=True,
                          encoding="utf-8", errors="replace")
    if done.returncode:
        return None
    return [p for p in done.stdout.split("\0") if p]


def tree_files(root):
    done = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, encoding="utf-8", errors="replace", check=True)
    return [p for p in done.stdout.split("\0") if p]


def select(root, base, head, everything=False, bazel="bazel", query=bazel_query, timings=None, graph=graph_query):
    """The whole selection: {"tests": [...], "proofs": [...], "left_out": [...], "notes": [...], "errors": [...]}."""
    root = Path(root)
    timings = timings if timings is not None else load_timings()
    changed = [] if everything else changed_paths(root, base, head)
    notes, errors = [], []
    reason = "everything is selected (a full run)" if everything else None
    if changed is None:
        changed, reason = [], "the changed paths could not be read, so everything is selected"
    files = tree_files(root)
    fileset = set(files)
    has_build = lambda d: (f"{d}/BUILD.bazel" in fileset) or (f"{d}/BUILD" in fileset) if d else ("BUILD.bazel" in fileset)  # noqa: E731
    # A file in a folder with no BUILD file is a file of the root package only if its BUILD file reads it (unread.py).
    try:
        root_build = (root / "rattle/BUILD.bazel").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        root_build = None
    unread_by_all, labelled, tree = [], unread.Labels(root), unread.Tree(root, base)
    tree.config_changed = any(unread.BAZEL_FILE.search(p) for p in changed)    # see plan.build
    for path in list(changed):
        pkg = reach.package_of(path, reach.RATTLE, has_build) if path.startswith("rattle/") else None
        why = unread.reason(path, root_build, "rattle" if pkg == "" else "elsewhere", labelled, tree)
        if why:
            unread_by_all.append((path, why))
            changed.remove(path)
    plan = reach.make_plan(changed, files, has_build, full_reason=reason)
    for path, why in unread_by_all + plan.left_out:
        notes.append(f"{path}: {why}")
    tests, proofs, left, heavy, closures = [], [], [], [], {}
    for ws in plan.workspaces:
        reach_q, all_q = reach.selection_queries(plan, ws)
        if reach_q is None:
            continue
        cwd = root / ws
        try:
            everything_set, errs = query(all_q, cwd, bazel)
            errors += [f"{ws}: {e}" for e in errs]
            labels = (query(reach_q, cwd, bazel)[0] & everything_set) if reach_q != all_q else everything_set
            if ws == reach.RATTLE:
                proved, _ = query("tests(//compiler:proved)", cwd, bazel)
                tests += [(ws, l) for l in labels if l not in proved]
                mine = sorted({l for l in labels if l in proved} | set(reach.built_not_tested(plan, ws)))
                proofs += [(ws, l) for l in mine]
                if mine:
                    verdicts, _ = query('kind("_verdict_test rule", set(' + " ".join(mine) + "))", cwd, bazel)
                    candidates = set(verdicts) | set(reach.built_not_tested(plan, ws))
                    h, sizes, whole = heavy_targets(graph("deps(set(" + " ".join(mine) + "))", cwd, bazel), mine, candidates=candidates)
                    heavy += [(ws, l) for l in h]
                    closures.update({l: n for l, n in sizes.items()})
                    notes.append(f"the proofs of {ws} reach {whole} packages together; {len(h)} verdict(s) reach at least a third of them"
                                 + (": " + ", ".join(f"`{l}` ({sizes[l]})" for l in h[:12]) if h else ""))
            else:
                proofs += [(ws, l) for l in labels]
        except RuntimeError as e:
            errors.append(str(e))
    return {"tests": tests, "proofs": proofs, "heavy": heavy, "notes": notes, "errors": errors, "reason": reason or "",
            "workspaces": {w: sorted(plan.packages[w]) for w in plan.workspaces}, "full": dict(plan.full)}


def limit_of(seconds, shard_limit=SHARD_LIMIT_MINUTES):
    """The time limit of a shard in minutes: the usual one, or room for LIMIT_ROOM times its planned time when that is more (a group
    planned at 60 minutes must not end at 119 of 120), never more than GitHub allows."""
    return min(MAX_LIMIT_MINUTES, max(shard_limit, math.ceil(LIMIT_ROOM * seconds / 60)))


def split(selection, timings=None, budget=SHARD_SECONDS, cap=None, shard_limit=SHARD_LIMIT_MINUTES):
    """Cuts a selection into shards. -> the file that `run` reads. The proofs that need the whole compiler's proofs
    (`selection["heavy"]`) are one shard of their own, first, with a limit of its own."""
    timings = timings if timings is not None else load_timings()
    out = {"tests": [], "proofs": [], "not_run": [], "notes": selection["notes"], "errors": selection["errors"],
           "reason": selection["reason"], "full": selection["full"], "shard_limit": shard_limit}
    heavy = set(selection.get("heavy", []))
    for kind in ("tests", "proofs"):
        items = [i for i in selection[kind] if i not in heavy]
        cap_kind = MAX_SHARDS[kind] if cap is None else cap
        first = []
        if kind == "proofs" and heavy:
            for ws in sorted({w for w, _ in heavy}):
                first.append({"ws": ws, "labels": sorted(l for w, l in heavy if w == ws), "seconds": HEAVY_SECONDS,
                              "heavy": True, "limit": max(HEAVY_LIMIT_MINUTES, shard_limit)})
        shards_, left = shard(items, kind, timings, budget, max(0, cap_kind - len(first)))
        out[kind] = first + [dict(s, limit=limit_of(s["seconds"], shard_limit)) for s in shards_]
        out["not_run"] += [f"{ws}:{l}" for ws, l in left]
    return out


def matrix(shards_file, kind):
    """The GitHub matrix of one kind: always at least one entry, so a job that the plan required never vanishes.
    `limit` is the time limit of that shard in minutes (the job's timeout-minutes)."""
    group = shards_file[kind]
    n = max(1, len(group))
    default = shards_file.get("shard_limit", SHARD_LIMIT_MINUTES)
    return {"include": [{"index": i + 1, "of": n, "limit": group[i].get("limit", default) if i < len(group) else default} for i in range(n)]}


def render(shards_file):
    """Markdown for the job summary."""
    t, p, n = shards_file["tests"], shards_file["proofs"], shards_file["not_run"]
    heavy = [s for s in p if s.get("heavy")]
    rows = [f"| tests | {sum(len(s['labels']) for s in t)} | {len(t)} | {sum(s['seconds'] for s in t) // 60} min of work |",
            f"| proofs | {sum(len(s['labels']) for s in p)} | {len(p)} | {sum(s['seconds'] for s in p) // 60} min of work |"]
    out = ["## Bazel targets this change reaches", "", "| kind | targets | shards | expected |", "|---|---|---|---|", *rows, ""]
    if shards_file.get("reason"):
        out += [f"Everything of a workspace is selected: {shards_file['reason']}.", ""]
    for ws, why in sorted(shards_file.get("full", {}).items()):
        out += [f"- `{ws}`: all of it, because {why}"]
    if n:
        out += ["", f"**NOT RUN here: {len(n)} target(s)** did not fit the shards of one pull request. The nightly run takes them.", "",
                "<details><summary>the targets that were left out</summary>", "", *[f"- `{x}`" for x in n[:200]]]
        out += ([f"- and {len(n) - 200} more"] if len(n) > 200 else []) + ["", "</details>"]
    for s in heavy:
        out += ["", f"**One shard of its own, first, limit {s['limit']} minutes:** these {len(s['labels'])} proof target(s) need the proofs of the "
                "whole compiler, which a shard has to build again: " + ", ".join(f"`{l}`" for l in s["labels"][:12])]
    for note in shards_file.get("notes", []):
        out += ["", note]
    for e in shards_file["errors"]:
        out += ["", f"**Bazel could not load part of the tree:** {e}"]
    return "\n".join(out) + "\n"


# ---- running one shard

FLOOR_GB = 6
# With this much free disk a shard runs in one Bazel call (a call has a start-up cost of seconds); with less, a package at a time.
WHOLE_ABOVE_GB = 30


def by_package(labels):
    """The labels of a shard in groups of one package each, in the order of the first label of each package."""
    groups = {}
    for label in labels:
        groups.setdefault(label.split(":")[0], []).append(label)
    return list(groups.values())


def free_gb(path):
    return shutil.disk_usage(path).free / 2**30


def finished_targets(bep_files, keys=("testSummary", "targetCompleted")):
    """The labels whose result is in the build event files so far (a file may end in the middle of a line). For tests only
    `testSummary` is a result: `targetCompleted` comes when the test is built, before it runs."""
    done = set()
    for path in bep_files:
        try:
            lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                ident = json.loads(line).get("id", {})
            except ValueError:
                continue
            for key in keys:
                label = (ident.get(key) or {}).get("label")
                if label:
                    done.add(label)
    return done


def warning_text(labels, done, limit_minutes):
    """What the summary says when a shard has used WARN_AT of its limit: which targets are done and which are left."""
    left = [l for l in labels if l not in done]
    shown = lambda ls: ", ".join(f"`{l}`" for l in ls[:30]) + (f" and {len(ls) - 30} more" if len(ls) > 30 else "")  # noqa: E731
    return (f"**This shard has used {int(WARN_AT * 100)} percent of its limit of {limit_minutes:g} minutes.** "
            f"{len(labels) - len(left)} of {len(labels)} target(s) have a result; {len(left)} are left"
            + (f": {shown(left)}." if left else ".") + (f" Done: {shown([l for l in labels if l in done])}." if done else ""))


def run_shard(shards_file, kind, index, root, bazel="bazel", runner=subprocess.call, free=free_gb, floor=FLOOR_GB,
              whole_above=WHOLE_ABOVE_GB, limit_minutes=None, summary=None):
    """Runs one shard in one Bazel call when `whole_above` GB are free, else one package at a time. A runner has 14 GB, a proof run writes far more, so when the free disk falls
    below `floor` GB after a package, `bazel clean` gives the outputs back before the next one (the next package builds
    what it needs again). The result is the first failing status, and every package runs either way."""
    group = shards_file[kind]
    if not group:
        print(f"no {kind} target is reached by this change: nothing to run (that is the answer, not a skipped job)")
        return 0
    if not 1 <= index <= len(group):
        print(f"shard {index} of {len(group)} does not exist: the matrix and the shards file disagree")
        return 1
    s = group[index - 1]
    print(f"{kind} shard {index}/{len(group)}: {len(s['labels'])} target(s) of {s['ws']}, about {s['seconds'] // 60} min expected")
    cwd = Path(root) / s["ws"]
    tmp = Path(tempfile.gettempdir() if "RUNNER_TEMP" not in os.environ else os.environ["RUNNER_TEMP"])
    status = 0
    if limit_minutes is None:
        limit_minutes = s.get("limit")
    seen = []          # the build event files of this shard

    def warn():
        text = warning_text(s["labels"], finished_targets(seen, ("testSummary",) if kind == "tests" else ("testSummary", "targetCompleted")),
                            limit_minutes)
        print(text)
        if summary:
            with open(summary, "a", encoding="utf-8") as fh:
                fh.write(f"\n{text}\n")
    timer = None
    if limit_minutes:
        timer = threading.Timer(WARN_AT * limit_minutes * 60, warn)
        timer.daemon = True
        timer.start()
    start = free(cwd if cwd.exists() else ".")
    groups = [s["labels"]] if start > whole_above else by_package(s["labels"])
    for n, labels_of in enumerate(groups, 1):
        labels = tmp / f"bazel-{kind}-{index}-{n}.targets"
        labels.write_text("\n".join(labels_of) + "\n", encoding="utf-8")
        before = free(cwd if cwd.exists() else ".")
        # `rattle` holds the tests. The other workspaces hold only libraries and aliases, whose proofs run when they are built;
        # `bazel test` there would end with status 4 (no test targets), which is no answer.
        verb = ["test", *TEST_FLAGS] if s["ws"] == "rattle" else ["build", *BUILD_FLAGS]
        bep = tmp / f"bep-{kind}-{index}-{n}.json"
        seen.append(bep)
        rc = runner([bazel, *verb, *BAZEL_FLAGS, lockfile_flag(cwd), f"--build_event_json_file={bep}", f"--target_pattern_file={labels}"], cwd=cwd)
        status = status or rc
        left = free(cwd if cwd.exists() else ".")
        # the written size per package is what tools/ci/bazel_timings.json and docs/ci.md should be refreshed from
        print(f"{labels_of[0].split(':')[0]}{' and ' + str(len(labels_of) - 1) + ' more' if len(groups) == 1 and len(labels_of) > 1 else ''}: status {rc}, wrote {before - left:.1f} GB, {left:.1f} GB of disk free")
        if left < floor:
            print(f"less than {floor} GB free: bazel clean")
            runner([bazel, "clean"], cwd=cwd)
    if timer:
        timer.cancel()
    return status


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--root", required=True)
    s.add_argument("--base")
    s.add_argument("--head", default="HEAD")
    s.add_argument("--all", action="store_true")
    s.add_argument("--budget", type=int, default=SHARD_SECONDS, help="seconds of work one shard should hold")
    s.add_argument("--max-shards", type=int, help="shards per kind")
    s.add_argument("--shard-limit", type=int, default=SHARD_LIMIT_MINUTES, help="minutes: the time limit of a shard (the job's timeout)")
    s.add_argument("--out", required=True)
    s.add_argument("--bazel", default="bazel")
    s.add_argument("--github-output")
    s.add_argument("--summary")
    r = sub.add_parser("run")
    r.add_argument("--shards", required=True)
    r.add_argument("--kind", required=True, choices=["tests", "proofs"])
    r.add_argument("--index", type=int, required=True)
    r.add_argument("--root", required=True)
    r.add_argument("--limit-minutes", type=float, help="the time limit of this shard; at 80 percent of it the summary says what is left")
    r.add_argument("--summary", help="append the warning to this file ($GITHUB_STEP_SUMMARY)")
    r.add_argument("--bazel", default="bazel")
    r.add_argument("--floor-gb", type=float, default=FLOOR_GB, help="run bazel clean when less than this is free")
    r.add_argument("--whole-above-gb", type=float, default=WHOLE_ABOVE_GB, help="run a shard in one call above this much free disk")
    c = sub.add_parser("check-timings", help="every label under 'targets' in bazel_timings.json still names a target")
    c.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    if a.cmd == "check-timings":
        gone = timed_targets_that_are_gone(a.root)
        for label, why in gone:
            print(f"{label}: {why}")
        print(f"{len(gone)} of {len(load_timings().get('targets', {}))} timed targets name nothing")
        return 1 if gone else 0
    if a.cmd == "select":
        if not a.all and not a.base:
            ap.error("select needs --base, or --all")
        sel = select(a.root, a.base, a.head, a.all, a.bazel)
        sh = split(sel, budget=a.budget, cap=a.max_shards, shard_limit=a.shard_limit)
        Path(a.out).mkdir(parents=True, exist_ok=True)
        (Path(a.out) / "shards.json").write_text(json.dumps(sh), encoding="utf-8")
        if a.github_output:
            with open(a.github_output, "a", encoding="utf-8") as fh:
                for kind in ("tests", "proofs"):
                    fh.write(f"{kind}=" + json.dumps(matrix(sh, kind), separators=(",", ":")) + "\n")
                fh.write("not_run=" + str(len(sh["not_run"])) + "\n")
        text = render(sh)
        if a.summary:
            with open(a.summary, "a", encoding="utf-8") as fh:
                fh.write(text)
        print(text)
        return 1 if sh["errors"] else 0
    sh = json.loads(Path(a.shards).read_text(encoding="utf-8"))
    return run_shard(sh, a.kind, a.index, a.root, a.bazel, floor=a.floor_gb, whole_above=a.whole_above_gb,
                     limit_minutes=a.limit_minutes, summary=a.summary)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
