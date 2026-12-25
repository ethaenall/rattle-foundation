#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Run here what CI's first stage runs on your pull request, before you open it.

    python3 tools/check.py                # everything your change needs
    python3 tools/check.py --quick        # only the repo checks: no build, a few minutes
    python3 tools/check.py --list         # name the steps, run nothing
    python3 tools/check.py --only naming  # one step, by the id that a CI failure names
    python3 tools/check.py --plan         # what your change selects (crates, packages, models)

It compares your last commit with main, works out which crates and packages the
change can affect (tools/ci/plan.py), and runs the checks that the first stage of
CI runs for those, all of them in one go. Commit first: CI sees commits, not your
working tree. A step that cannot run on this machine (a tool is not installed) is
printed as NOT RUN with the reason; CI runs it. Exit status: 0 passed, 1 failed,
2 could not start.

CI uses the same file: each first-stage job runs one group with
`tools/check.py --ci --group NAME --base SHA --plan-file plan.json`.

Standard library only; Python 3.10 or newer on Linux, macOS or Windows (on 3.9 the tests of the scripts fail). Windows has no `python3`: write `py -3`.
Use a full clone: in a `--depth 1` clone the history that the fork-changes step compares with is missing.
"""
import argparse
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import plan as planner  # noqa: E402
import steps as S  # noqa: E402

OURS = "https://github.com/rattle-foundation/rattle.git"


def git(*args, check=True):
    return subprocess.run(["git", *args], cwd=ROOT, check=check, capture_output=True, text=True)


def fetch(url, ref):
    """Fetch main of url as ref, and return ref; None when there is no network."""
    done = git("fetch", "--quiet", "--no-tags", url, f"+refs/heads/main:{ref}", check=False)
    return ref if done.returncode == 0 else None


def run(step):
    start = time.time()
    try:
        done = subprocess.run(step.cmd, cwd=ROOT / step.cwd, env=S.env_for(step), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        code, out = done.returncode, done.stdout.decode("utf-8", "replace")
    except OSError as e:
        code, out = 1, str(e)
    return code, out, time.time() - start


def tail(out, lines=60, width=400):
    """The last lines of a step's output, each cut to a width, with a note when anything was left out.
    GitHub takes 1,024 KB of summary and drops all of it past that, so a step that prints one huge line must not."""
    rows = out.rstrip().splitlines()
    kept = [r if len(r) <= width else r[:width] + f" ... ({len(r) - width} more characters)" for r in rows[-lines:]]
    cut = len(rows) - len(kept)
    if cut > 0:
        kept.insert(0, f"... ({cut} earlier lines left out)")
    return kept or [""]


def report(steps, runner=None, say=None, strict=False):
    """Run each step. Returns (failed, not_run, results); a missing tool is a failure when strict (CI).
    The steps that build nothing run side by side, one for each processor; the report keeps the order of the list."""
    runner, say = runner or run, say or print
    failed, skipped, results = [], [], []
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        early = pool.map(runner, [step for step in steps if S.quick(step) and not step.missing])
        for step in steps:
            if step.missing:
                say(f"NOT RUN  {step.id}: {step.missing}")
                (failed if strict else skipped).append(step)
                results.append((step, "not-run", step.missing, 0))
                continue
            code, out, took = next(early) if S.quick(step) else runner(step)
            say(f"{'ok     ' if code == 0 else 'FAILED '}  {step.id} ({took:.0f} s)")
            results.append((step, "ok" if code == 0 else "failed", out, took))
            if code:
                failed.append(step)
                say("    " + "\n    ".join(tail(out)))
                say(f"    run it alone: python3 tools/check.py --only {step.id}")
    return failed, skipped, results


def summary(results, head, group=None):
    """Markdown for the job summary: a line for each step, and for each failure the command that shows it."""
    lines = [f"## First stage{' - ' + group if group else ''}", "", "| step | result | seconds |", "|---|---|---|"]
    for step, state, _, took in results:
        lines.append(f"| {step.name} | {state} | {took:.0f} |")
    bad = [(s, o) for s, state, o, _ in results if state != "ok"]
    if bad:
        lines += ["", "### What to run on your machine", ""]
        for s, out in bad:
            lines += [f"**{s.name}**: `python3 tools/check.py --only {s.id}`", "",
                      "```", *tail(out), "```", ""]
        lines.append(f"The whole first stage: `python3 tools/check.py` (commit {head}).")
    return "\n".join(lines) + "\n"


def local_plan(main_ref):
    tree = git("merge-tree", "--write-tree", "--no-messages", main_ref, "HEAD", check=False)
    if tree.returncode:
        return None, None
    files = [f for f in git("diff", "--name-only", "--no-renames", main_ref, tree.stdout.split()[0]).stdout.splitlines() if f]
    return files, planner.build(files, "pull_request", planner.load_graph(ROOT / "antt"))


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="only the repo checks")
    ap.add_argument("--list", action="store_true", help="name the steps, run nothing")
    ap.add_argument("--only", metavar="ID", help="run one step")
    ap.add_argument("--plan", action="store_true", help="print what the change selects, run nothing")
    ap.add_argument("--ci", action="store_true", help="on CI: no fetching, a missing tool is a failure")
    ap.add_argument("--group", help="CI: run the steps of one group")
    ap.add_argument("--base", help="CI: the commit the change is judged against")
    ap.add_argument("--plan-file", help="CI: the plan that the plan job wrote")
    ap.add_argument("--summary", help="append a Markdown report to this file")
    args = ap.parse_args(argv)
    if args.ci:
        base, upstream = args.base or "HEAD^1", None
        plan = json.loads(Path(args.plan_file).read_text(encoding="utf-8")) if args.plan_file else \
            planner.build(["<ci>"], "pull_request", planner.load_graph(ROOT / "antt"))
        if args.group in ("repo",) and not os.environ.get("NO_UPSTREAM"):
            fetch(S.UPSTREAM, "refs/check/upstream")
            upstream = "refs/check/upstream" if git("rev-parse", "-q", "--verify", "refs/check/upstream", check=False).returncode == 0 else None
    else:
        if git("status", "--porcelain", "--untracked-files=no").stdout.strip():
            print("check: commit your changes first; CI sees commits, not your working tree", file=sys.stderr)
            return 2
        main_ref = fetch(OURS, "refs/check/main")
        if main_ref is None:
            print("check: could not fetch main from GitHub, so what your change is compared with is unknown", file=sys.stderr)
            return 2
        base = git("merge-base", main_ref, "HEAD", check=False).stdout.strip()
        files, plan = local_plan(main_ref)
        if not base or plan is None:
            print("check: your branch does not merge cleanly into main; merge main into it first", file=sys.stderr)
            return 1
        upstream = fetch(S.UPSTREAM, "refs/check/upstream")
        if args.plan:
            print(json.dumps({k: v for k, v in plan.items() if k != "areas"}, indent=2))
            return 0
    steps = S.all_steps(plan, base, upstream)
    if args.only:
        steps = [s for s in steps if s.id == args.only]
        if not steps:
            print(f"check: no step has the id {args.only}; `--list` names them", file=sys.stderr)
            return 2
    elif args.group:
        steps = [s for s in steps if s.group == args.group]
    elif args.quick:
        steps = [s for s in steps if S.quick(s)]
    if args.list:
        for s in steps:
            print(f"{s.id:18} {s.group:12} {s.missing or s.shell()}")
        return 0
    head = git("rev-parse", "--short=12", "HEAD").stdout.strip()
    failed, skipped, results = report(steps, strict=args.ci)
    if args.summary:
        with open(args.summary, "a", encoding="utf-8") as fh:
            fh.write(summary(results, head, args.group))
    if failed:
        print(f"check: FAILED at {head}: {', '.join(s.id for s in failed)}")
        return 1
    if args.quick or args.only or args.group:
        print(f"check: passed at {head}" + ("; run it without --quick before you open the pull request" if args.quick else ""))
        return 0
    print(f"check: passed at {head}\n\nPut this line under Checklist in the pull request's description:\n")
    print(f"- [x] My checks are green: `tools/check.py` passed at `{head}`")
    if skipped:
        print(f"\nand this under What I could not check:\n\nNot run here: {', '.join(s.id for s in skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
