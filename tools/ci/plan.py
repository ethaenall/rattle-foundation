#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What a change touches, and so which jobs CI has to run.

    python3 tools/ci/plan.py --event pull_request [--out plan.json]
    git diff --name-only A B | python3 tools/ci/plan.py --event merge_group --stdin

Reads the changed paths, sorts each into an area, and prints a JSON plan:
which antt crates and stack crates are affected (the dependency graph, with
dev-dependencies, walked to the crates built on them), which Bazel packages and
Lean models, and the list of jobs that MUST run (`required`). The last job of
the workflow, gate.py, is green only when every job in `required` passed.

Safe by construction: a path that no rule knows, a graph that cannot be read,
a merge that conflicts, or a change to the build's own inputs makes the plan
`full`, which selects everything. A rule can only ever widen a plan.

Standard library only, so a contributor's machine can run it too.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import compiler  # noqa: E402
import stack_scope  # noqa: E402
import shards  # noqa: E402
import unread  # noqa: E402

# The antt tests that a pull request runs in its first stage: crates whose tests
# together take about this long on one runner. The rest wait for stage 2, in shards.
FAST_SECONDS = 240
MODELS = ("x86-model", "arm64-model", "ptx-model", "win-model")

# Paths that change nothing a test can see.
INERT = re.compile(
    r"^(LICENSE|NOTICE|MAINTAINERS|CODE_OF_CONDUCT\.md|\.gitattributes|\.gitignore|\.github/(CODEOWNERS|ISSUE_TEMPLATE/|pull_request_template\.md|dependabot\.yml))")
DOCS = re.compile(r"(^docs/|^rfcs/|^reviews/|^skills/|^[A-Z0-9_-]+\.(md|yaml)$|\.md$)")
# Inputs of every antt build: a change here selects every antt crate.
ANTT_BUILD = re.compile(r"^antt/(Cargo\.(toml|lock)|rust-toolchain\.toml|\.cargo/|\.config/|tools/cfg/|devloop\.sh|clippy\.toml|rustfmt\.toml|deny\.toml)")
# antt data that its tests and `antt check lib` read, and its helper tools.
ANTT_DATA = re.compile(r"^antt/(lib|mathlib|fixtures|tools|third_party)/")
ANTT_DOCS = re.compile(r"^antt/(docs|editors|bench)/|^antt/[^/]*\.md$|^antt/LICENSE")
# Inputs of every Bazel package.
BAZEL_BUILD = re.compile(r"^rattle/(MODULE\.bazel(\.lock)?|\.bazelrc|\.bazelversion|REPO\.bazel|BUILD\.bazel|bazel/|third_party/|bootstrap(\.sh|/)|antt/)|\.bzl$")
# Rattle sources that the AnTT job also checks: the reference mounts are generated from the compiler's
# source, and `antt check` reads them.
ANTT_MOUNTS = re.compile(r"^rattle/(reference/mounts/|compiler/[^/]+/(.*/)?src/)")
# The PostgreSQL crate: the AnTT job also checks its proof about the first message in a buffer (src/framing), which is written
# after the decoder by hand, so a change to either selects it. Prose does not.
ANTT_POSTGRES = re.compile(r"^stack/postgres/(?!.*\.md$)")
# Paths that reach proofs (tools/proofs/reach.py: antt builds the checker that every proof runs, the models are read by a
# repository rule, and every file of a stack workspace belongs to one of its Bazel packages, whose proofs are then reached)
# and for which no Bazel job is selected: said in `not_run`. test_plan.py compares this with reach.py on the files of the tree.
LEFT_OUT = re.compile(r"^(antt/|x86-model/|stack/(http|crypto)/)")
RATTLE_DOCS = re.compile(r"^rattle/(docs/|[^/]*\.md$|LICENSE|NOTICE)")
# What the compiler's executable is made of is decided by compiler.is_input (the same rule stamps main's compiler): a change
# to it needs a compiler built from the change (job `rattle-compiler`, 35 to 48 minutes on a runner, beside the shards),
# because the one that main built would be of other sources. That includes antt/ except what no Cargo target compiles.


def load_graph(antt_dir):
    """{package: (manifest dir relative to the repo, {workspace packages it uses})} or None."""
    try:
        done = subprocess.run(["cargo", "metadata", "--no-deps", "--offline", "--format-version", "1"],
                              cwd=antt_dir, capture_output=True, text=True, check=True, timeout=120)
        meta = json.loads(done.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return graph_from_metadata(meta, antt_dir)


def graph_from_metadata(meta, antt_dir):
    names = {p["name"] for p in meta["packages"]}
    out = {}
    for p in meta["packages"]:
        manifest_dir = Path(p["manifest_path"]).parent.resolve()
        try:
            rel = manifest_dir.relative_to(Path(antt_dir).resolve().parent).as_posix()
        except ValueError:
            return None
        # every kind of dependency counts: a dev-dependency's change can break the user's tests
        out[p["name"]] = (rel, {d["name"] for d in p["dependencies"] if d["name"] in names})
    return out


def affected_crates(changed, graph):
    """The crates a change to `changed` can break: themselves and everything built on them."""
    reach = set(changed)
    grew = True
    while grew:
        grew = False
        for name, (_, deps) in graph.items():
            if name not in reach and deps & reach:
                reach.add(name)
                grew = True
    return reach


def crate_of(path, graph):
    """The package whose folder holds `path` (the deepest one: antt-proved holds antt-proved-kernel)."""
    best = None
    for name, (rel, _) in graph.items():
        if path.startswith(rel + "/") and (best is None or len(rel) > len(graph[best][0])):
            best = name
    return best


def bazel_package(path, root=ROOT):
    """The nearest folder at or above `path` that has a BUILD.bazel, or None."""
    d = Path(path).parent
    while str(d) not in (".", ""):
        if (root / d / "BUILD.bazel").is_file():
            return d.as_posix()
        d = d.parent
    return None


class Plan:
    """Collects what the changed paths select."""

    def __init__(self, graph, stack_graph, per_crate, timings, root=ROOT, pinned=False, base=None, stack_quiet=None, controls_rows=None):
        self.graph, self.stack_graph, self.per_crate = graph, stack_graph, per_crate
        # The crates of the rows that a change to stack/controls.py adds or alters; None when that cannot be told
        # (then the file is a shared one and every control runs).
        self.controls_rows = controls_rows
        self.rows_changed = False
        self.stack_quiet = stack_quiet or (lambda path: False)
        self.timings, self.root, self.pinned, self.base = timings, root, pinned, base
        self.full = []                 # reasons that select everything
        self.antt_changed = set()
        self.antt_all = False
        self.antt_lib = False          # `antt check lib` and the tutorial must run
        self.left_out = []             # changed paths whose Rattle proofs no job here runs
        self.mounts = False            # the reference mounts, and what they are generated from, changed
        self.postgres = False          # the PostgreSQL crate, and so its framing proof, changed
        self.antt_any = False
        self.stack_files = []
        self.bazel_pkgs = set()
        self.bazel_all = False
        self.compiler_inputs = False
        self.lean = set()
        self.x86run = False
        self.scripts = False
        self.ci = False
        self.docs = False
        self.unknown = []
        self.areas = {}                # path -> area, for the summary

    def note(self, path, area):
        self.areas[path] = area

    def add(self, path):
        if INERT.match(path):
            return self.note(path, "inert")
        if compiler.is_input(path):
            self.compiler_inputs = True
        if LEFT_OUT.match(path) and not ANTT_DOCS.match(path):
            self.left_out.append(path)
        if path.startswith(".github/") or path.startswith("tools/ci/") or path == "tools/check.py":
            self.ci = self.scripts = True
            if path.startswith("tools/ci/stack_scope.py") or path == ".github/workflows/ci.yml":
                self.stack_files.append(path)
            return self.note(path, "ci")
        if path.startswith("tools/"):
            self.scripts = True
            return self.note(path, "scripts")
        if path.startswith("antt/"):
            return self.add_antt(path)
        if path.startswith("stack/"):
            if path == "stack/controls.py" and self.controls_rows is not None:
                self.rows_changed = bool(self.controls_rows)
                return self.note(path, "stack, rows of the controls: " + (", ".join(sorted(self.controls_rows)) or "none added"))
            if self.stack_quiet(path):
                return self.note(path, "stack, outside every crate and control (its own tests run in the first stage)")
            self.stack_files.append(path)
            if ANTT_POSTGRES.match(path):
                self.postgres = True
            return self.note(path, "stack")
        if path.startswith("rattle/"):
            # their unit tests are in the scripts job (`tests-winget`, `tests-release-sh`)
            if path.startswith(("rattle/bootstrap/release/", "rattle/bootstrap/release.sh")):
                self.scripts = True
            # (`tests-prove-macos`; its test imports the scripts beside prove_macos.py)
            if path.startswith("rattle/bootstrap/macos/") and path.endswith(".py"):
                self.scripts = True
            return self.add_rattle(path)
        for m in MODELS:
            if path.startswith(m + "/"):
                return self.add_model(path, m)
        if DOCS.search(path):
            self.docs = True
            return self.note(path, "docs")
        self.unknown.append(path)
        self.full.append(f"no rule for {path}")
        self.note(path, "unknown")

    def add_antt(self, path):
        if ANTT_BUILD.match(path):
            self.antt_all = self.antt_lib = True
            return self.note(path, "antt build input")
        if ANTT_DOCS.match(path):
            self.docs = True
            return self.note(path, "antt docs")
        if ANTT_DATA.match(path) and not path.startswith("antt/tools/agda2antt/"):
            self.antt_all = self.antt_lib = True
            return self.note(path, "antt data")
        crate = crate_of(path, self.graph) if self.graph else None
        if crate:
            self.antt_changed.add(crate)
            self.antt_lib = True
            return self.note(path, f"antt crate {crate}")
        self.antt_all = self.antt_lib = True
        self.note(path, "antt, no crate found")

    @property
    def tree(self):
        if not hasattr(self, "_tree"):
            self._tree = unread.Tree(self.root, self.base)
        return self._tree

    @property
    def labels(self):
        if not hasattr(self, "_labels"):
            self._labels = unread.Labels(self.root)
        return self._labels

    def root_build(self):
        """The text of rattle/BUILD.bazel, or None when it cannot be read."""
        if not hasattr(self, "_root_build"):
            try:
                self._root_build = (self.root / "rattle/BUILD.bazel").read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                self._root_build = None
        return self._root_build

    def add_rattle(self, path):
        if RATTLE_DOCS.match(path):
            self.docs = True
            return self.note(path, "rattle docs")
        if ANTT_MOUNTS.match(path):
            self.mounts = True
        pkg = bazel_package(path, self.root)
        why = unread.reason(path, self.root_build(), pkg, self.labels, self.tree)
        if why:
            self.docs = True
            return self.note(path, "rattle, " + why)
        if BAZEL_BUILD.search(path):
            self.bazel_all = True
            return self.note(path, "bazel build input")
        if pkg is None:
            self.bazel_all = True
            return self.note(path, "rattle, no Bazel package found")
        self.bazel_pkgs.add(pkg)
        self.note(path, f"bazel package {pkg}")

    def add_model(self, path, model):
        name = path.split("/", 2)[1] if path.count("/") else ""
        if path.startswith("x86-model/x86-run/") and path.endswith((".c", ".h")) or path.startswith("x86-model/x86-run/tests/"):
            self.x86run = True
        if re.search(r"\.md$|/README", path):
            self.docs = True
            return self.note(path, "model docs")
        self.lean.add(model)
        self.note(path, f"lean model {model}" + (f" ({name})" if name else ""))

    # --- results

    def antt(self):
        if not self.graph:
            self.antt_all = self.antt_all or bool(self.antt_changed)
        everything = sorted(self.graph) if self.graph else []
        crates = everything if self.antt_all or self.full else sorted(affected_crates(self.antt_changed, self.graph or {}))
        measured = self.timings.get("antt", {})
        # a crate that was never timed is assumed to take a little, so a new crate cannot hide behind a zero;
        # with no timings at all nothing is known to be quick, so nothing joins the first stage
        sec = lambda c: measured.get(c, shards.DEFAULT_SECONDS if measured else FAST_SECONDS + 1.0)  # noqa: E731
        fast, used = [], 0.0
        for c in sorted(crates, key=sec):
            if used + sec(c) <= FAST_SECONDS:
                fast.append(c)
                used += sec(c)
        slow = [c for c in crates if c not in fast]
        run = bool(crates) or self.antt_any or self.antt_lib or bool(self.full)
        return {"run": run, "all": bool(self.antt_all or self.full), "crates": crates, "fast": sorted(fast), "slow": sorted(slow),
                "lib": bool(self.antt_lib or self.mounts or self.postgres or self.full), "seconds": round(sum(sec(c) for c in crates))}

    def stack(self, everything):
        """Which stack crates to test, whether controls run, on how many parts."""
        touched = bool(self.stack_files) or self.rows_changed or everything
        if not touched:
            return {"run": False, "all": False, "tests": [], "crates": [], "controls": False, "parts": [1]}
        sec = self.timings.get("stack", {}).get("seconds_per_control", stack_scope.SECONDS_PER_CONTROL)
        per_part = max(1, int(stack_scope.PART_SECONDS / sec))
        extra = self.controls_rows or ()
        reach = None if everything else stack_scope.scope(self.stack_files, self.stack_graph, extra)
        names, run, parts = stack_scope.plan(self.stack_files, self.stack_graph, self.per_crate,
                                             everything=everything, per_part=per_part, extra=extra)
        return {"run": True, "all": reach is None, "tests": [] if reach is None else sorted(reach),
                "crates": names, "controls": bool(run), "parts": parts}

    def result(self, event):
        everything = bool(self.full)
        stack = self.stack(everything or self.stack_all_for(event))
        return {
            "event": event,
            "full": everything,
            "reasons": self.full,
            "antt": self.antt(),
            "stack": stack,
            "bazel": {"run": bool(self.bazel_pkgs or self.bazel_all or everything), "all": bool(self.bazel_all or everything),
                      "packages": sorted(self.bazel_pkgs), "enabled": self.pinned, "compiler": bool(self.compiler_inputs or everything),
                      "left_out": sorted(self.left_out)},
            "lean": sorted(set(MODELS) if everything else self.lean),
            "x86run": bool(self.x86run or everything),
            "scripts": bool(self.scripts or everything),
            "ci": bool(self.ci or everything),
            "docs": self.docs,
        }

    def stack_all_for(self, event):
        """In the merge queue every planted bug runs, whenever stack/ changed at all."""
        return event == "merge_group" and bool(self.stack_files or self.rows_changed)


# The jobs of ci.yml, by the plan that needs them. A job named here must exist in
# ci.yml (test_plan.py checks), and gate.py refuses a run in which one of them did not pass.
ALWAYS = ["plan", "stage1-repo", "stage1-workflows", "stage1-scripts"]


# Needed only once a pull request is ready for review: a draft cannot be merged anyway.
HEAVY = {"antt-shards", "antt-proofs", "stack-controls", "x86-run", "rattle-select", "rattle-compiler", "rattle-tests", "rattle-proofs", "lean"}


def required_jobs(plan, event, draft=False):
    jobs = list(ALWAYS)
    a, s = plan["antt"], plan["stack"]
    if a["run"]:
        jobs += ["stage1-rust"]
    # The merge queue's landing gate runs every test of antt, so the queue skips the pull request's shards.
    if a["fast"] and event != "merge_group":
        jobs += ["antt-fast"]
    if a["slow"] and event != "merge_group":
        jobs += ["antt-shards"]
    if a["lib"]:
        jobs += ["antt-proofs"]
    if s["run"]:
        jobs += ["stack-tests"]
    if s["controls"]:
        jobs += ["stack-controls"]
    if plan["x86run"]:
        jobs += ["x86-run"]
    if plan["ci"]:
        jobs += ["ci-controls"]
    # Rattle's own tests and proofs need a compiler. Until one is pinned (tools/ci/compiler.json) these jobs are not
    # required, and the plan says so in `not_run`, which the summary and ci-ok print: a job is never green for doing nothing.
    if plan["bazel"]["run"] and plan["bazel"]["enabled"] and event != "merge_group":
        jobs += ["rattle-select", "rattle-tests", "rattle-proofs"]
    if plan["bazel"]["compiler"] and plan["bazel"]["enabled"] and event != "merge_group":
        jobs += ["rattle-compiler"]    # also for a change that selects no Bazel target: antt/ is linked into the compiler
    if plan["lean"] and event != "merge_group":
        jobs += ["lean"]
    if event == "merge_group":
        if a["run"]:
            jobs += ["landing", "macos"]
    return [j for j in jobs if not (draft and j in HEAVY)]


def not_run(plan, event):
    """What the change reaches and this run does not check, in plain words. Printed by the plan and by ci-ok."""
    out = []
    b = plan["bazel"]
    if b["run"] and not b["enabled"]:
        out.append("Rattle's own tests and proofs: no compiler is pinned yet (tools/ci/compiler.json), so no job can run them")
    if b.get("left_out"):
        out.append(f"Rattle's proofs that {b['left_out'][0]}" + (f" and {len(b['left_out']) - 1} more path(s)" if len(b["left_out"]) > 1 else "")
                   + " reach (antt/ and x86-model/ reach all of them, a file of stack/http or stack/crypto the proofs of its workspace) are left to the nightly run")
    if (b["run"] or plan["lean"]) and event == "merge_group":
        out.append("Rattle's tests and proofs and the Lean models are not run in the merge queue; the pull request and the nightly run do")
    return out


def build(files, event, graph, root=ROOT, timings=None, draft=False, pinned=None, controls_before=None, base=None):
    """The whole plan for the changed `files`. `controls_before` is the base's stack/controls.py: with it, a change that
    only adds or alters rows of CONTROLS runs the controls of those rows' crates, not all of them."""
    timings = timings if timings is not None else shards.load_timings(HERE / "timings.json")
    test_sh = (root / "stack/test.sh")
    stack_graph, per_crate, stack_quiet, rows = {}, {}, None, None
    if test_sh.is_file():
        test_text = test_sh.read_text(encoding="utf-8")
        stack_graph = stack_scope.crates(test_text)
        controls = stack_scope.load_controls(root / "stack/controls.py")
        per_crate = stack_scope.counts(controls)
        planted, inc = stack_scope.planted(controls), stack_scope.included(root)
        stack_quiet = lambda path: stack_scope.quiet(path, stack_graph, planted, test_text, inc)  # noqa: E731
        if controls_before is not None and "stack/controls.py" in files:
            rows = stack_scope.changed_rows(controls_before, (root / "stack/controls.py").read_text(encoding="utf-8"), stack_graph)
    if pinned is None:
        pinned = compiler.pinned(compiler.load(HERE / "compiler.json"))
    p = Plan(graph, stack_graph, per_crate, timings, root, pinned, base, stack_quiet, rows)
    # A change that edits a file Bazel loads (a BUILD, .bzl or MODULE file, .bazelrc) may change what is read: no file is skipped then.
    p.tree.config_changed = any(unread.BAZEL_FILE.search(f) for f in files)
    if graph is None:
        p.full.append("the antt dependency graph could not be read")
    for f in sorted(set(files)):
        p.add(f)
    out = p.result(event)
    if graph is None:
        out["antt"]["all"] = True
    out["draft"] = draft
    out["required"] = required_jobs(out, event, draft)
    out["not_run"] = not_run(out, event)
    out["areas"] = p.areas
    return out


def render_summary(plan):
    """Markdown for the job summary: what the change selects and why, in a few lines."""
    a, s = plan["antt"], plan["stack"]
    rows = [("antt crates", f"{len(a['crates'])} ({'all' if a['all'] else 'affected'}); quick tier {len(a['fast'])}, shards {len(a['slow'])}"),
            ("stack", "everything" if s["all"] else (", ".join(s["tests"]) or "nothing") if s["run"] else "nothing"),
            ("stack controls", f"{'yes' if s['controls'] else 'no'}, {len(s['parts'])} part(s)"),
            ("Bazel proofs", ("everything" if plan["bazel"]["all"] else ", ".join(plan["bazel"]["packages"]) or "nothing")
             + ("" if not plan["bazel"]["run"] else " (checked by rattle-tests and rattle-proofs)" if plan["bazel"]["enabled"]
                else " (**NOT RUN**: no compiler is pinned yet)")
             + (", with a compiler built from the change" if plan["bazel"]["run"] and plan["bazel"]["compiler"] and plan["bazel"]["enabled"] else "")),
            ("Compiler", ("built from this change (`rattle-compiler`, 35 to 48 minutes beside the shards, once per push): it touches what "
                          "the compiler is made of" if plan["bazel"]["compiler"] else "main's, if it was built from the same trees as the base "
                          "(`rattle-stamp` says which); otherwise built in this run") if plan["bazel"]["enabled"] and (plan["bazel"]["run"] or plan["bazel"]["compiler"]) else "not needed"),
            ("Lean models", (", ".join(plan["lean"]) or "nothing") + (" (checked by lean)" if plan["lean"] else ""))]
    out = ["## What this change selects", "", "| | |", "|---|---|", *[f"| {k} | {v} |" for k, v in rows], ""]
    if plan["full"]:
        out += ["**Everything is selected**, because:", "", *[f"- {r}" for r in plan["reasons"][:10]], ""]
    out += ["Jobs that must pass: " + ", ".join(f"`{j}`" for j in plan["required"]), ""]
    areas = plan.get("areas", {})
    if areas:
        out += ["<details><summary>Where each changed path went</summary>", ""]
        out += [f"- `{p}`: {a_}" for p, a_ in sorted(areas.items())[:80]]
        if len(areas) > 80:
            out.append(f"- and {len(areas) - 80} more")
        out += ["", "</details>", ""]
    return "\n".join(out)


def git(*args, check=True, cwd=ROOT):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def changed_files(event, base, head, root=ROOT):
    """The paths this run's change touches, or None when that cannot be told (the plan is then full).

    pull_request: GitHub checks out the merge of the head into the base's tip, so the merge
    commit's first parent is the base. merge_group: base_sha..head_sha, the whole batch."""
    if event == "pull_request" and not base:
        done = git("rev-parse", "--verify", "-q", "HEAD^2", check=False, cwd=root)
        if done.returncode != 0:
            return None
        base = "HEAD^1"
    if not base:
        return None
    done = git("diff", "--name-only", "--no-renames", base, head or "HEAD", check=False, cwd=root)
    return None if done.returncode else [f for f in done.stdout.splitlines() if f]


def controls_before(event, base, root=ROOT):
    """The text of stack/controls.py in the base of a pull request (the first parent of the merge), or None."""
    if event != "pull_request":
        return None
    done = git("show", f"{base or 'HEAD^1'}:stack/controls.py", check=False, cwd=root)
    return None if done.returncode else done.stdout


def github_output(plan, fh):
    """Lines for $GITHUB_OUTPUT: the plan as one JSON value plus the few matrices a job reads."""
    a = plan["antt"]
    ids = shards.shard_matrix(a["slow"], shards.load_timings(HERE / "timings.json"))
    small = {k: v for k, v in plan.items() if k != "areas"}
    fh.write("plan=" + json.dumps(small, separators=(",", ":"), sort_keys=True) + "\n")
    fh.write("antt_shards=" + json.dumps(ids) + "\n")
    fh.write("stack_parts=" + json.dumps(plan["stack"]["parts"]) + "\n")
    fh.write("antt_fast=" + " ".join(a["fast"]) + "\n")


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--event", default="pull_request", choices=["pull_request", "merge_group", "push", "workflow_dispatch", "schedule"])
    ap.add_argument("--base")
    ap.add_argument("--head")
    ap.add_argument("--stdin", action="store_true", help="read the changed paths from standard input")
    ap.add_argument("--root", help="the tree to judge (default: the one this file is in); the plan's code stays the one that runs")
    ap.add_argument("--draft", action="store_true", help="a draft pull request: the heavy stage is not required")
    ap.add_argument("--out", help="write the JSON plan here")
    ap.add_argument("--summary", help="append a Markdown summary to this file")
    ap.add_argument("--github-output", help="append the outputs for $GITHUB_OUTPUT to this file")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve() if args.root else ROOT
    graph = load_graph(root / "antt")
    files = [l for l in sys.stdin.read().splitlines() if l] if args.stdin else changed_files(args.event, args.base, args.head, root)
    if args.event in ("push", "workflow_dispatch", "schedule") and not args.stdin:
        files = None  # main and manual runs test everything
    if files is None:
        plan = build(["<unknown change>"], args.event, graph, root, draft=args.draft)
        plan["reasons"].append("the changed paths could not be read")
    else:
        before = None if args.stdin else controls_before(args.event, args.base, root)
        plan = build(files, args.event, graph, root, draft=args.draft, controls_before=before,
                     base=(args.base or "HEAD^1") if args.event == "pull_request" else None)
    text = json.dumps(plan, indent=2, sort_keys=True)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(render_summary(plan))
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as fh:
            github_output(plan, fh)
    if not args.out and not args.github_output:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
