#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the checks on a Mac said, for .github/workflows/rattle-macos-ci.yml. A failure that is in the lists below is
printed as "known" and does not make the job red; anything else does.

  rattle_macos_verdict.py native COMPILER     runs rattle/bootstrap/macos/check_native.py, every check even after a failure
  rattle_macos_verdict.py programs REPORT LOG the --report file and the log of check_programs.py
  rattle_macos_verdict.py incremental LOG     the log of tests/arm64_incremental/run_tests.py --target arm64-macos
  rattle_macos_verdict.py doctest LOG         the log of `cargo rattle test --doc`: at least one passed and none failed
  rattle_macos_verdict.py hello LOG           the log of `cargo rattle run` in a new package: the program printed its answer

The exit status of a check itself is the shell's business (`set -o pipefail`). The lists come from a run by hand on an
M5 Pro (issue #192, 24 Dec 2026) and from the runs of the workflow: take a line out as soon as its fault is mended."""
import fnmatch
import json
import re
import subprocess
import sys
from pathlib import Path

# check_native.py: (suite, level) of the builds that the compiler is known to refuse. A program that is built and then
# does the wrong thing is red all the same.
KNOWN_NATIVE = set()
# check_programs.py: (why, how many at most, the names of the checks).
KNOWN_PROGRAMS = (
    ("deque_edits does not compile with the run-time checks", 2, ("//library/std/tests/deque_edits:*",)),
)
INCREMENTAL_LAST = "ALL arm64-macos ARM64 INCREMENTAL TESTS PASSED!"
SUMMARY = re.compile(r"^test result: (\w+)\. (\d+) passed; (\d+) failed;", re.M)


def run_native(module, compiler):
    """Runs `module.main()` with each of its `check...` functions made to go on after a failure. Returns the
    failures as (suite, level, error)."""
    failures = []

    def goes_on(name, function):
        def run(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except (Exception, SystemExit) as error:
                suite = args[2] if name == "check" else name[len("check_"):]
                level = next((a[0] for a in args if isinstance(a, list)), "")
                failures.append((suite, level, error))
                print("failed: %s %s: %s" % (suite, level, error), flush=True)
        return run

    for name, value in list(vars(module).items()):
        if (name == "check" or name.startswith("check_")) and callable(value):
            setattr(module, name, goes_on(name, value))
    argv, sys.argv = sys.argv, ["check_native.py", str(compiler)]
    try:
        module.main()
    finally:
        sys.argv = argv
    return failures


def judge_native(failures):
    """(new problems, known ones)."""
    new, known = [], []
    for suite, level, error in failures:
        refused = isinstance(error, subprocess.CalledProcessError) and "build" in [str(w) for w in error.cmd]
        line = "%s %s" % (suite, level)
        if (suite, level) in KNOWN_NATIVE and refused:
            known.append(line + " (the compiler refuses to build it)")
        else:
            new.append("%s: %s" % (line, error))
    return new, known


def judge_programs(results, log):
    """(new problems, known ones, what was seen) from the report of check_programs.py."""
    new, known, counts = [], [], [0] * len(KNOWN_PROGRAMS)
    said = re.search(r"^(\d+) checks of \d+ tests", log, re.M)
    if not said or int(said.group(1)) != len(results):
        new.append("the report holds %d results, and the run said %s checks"
                   % (len(results), said.group(1) if said else "no number of"))
    for result in results:
        if result["result"] not in ("FAILED", "stale"):
            continue
        name = result["name"]
        group = next((i for i, (_, _, patterns) in enumerate(KNOWN_PROGRAMS)
                      if any(fnmatch.fnmatchcase(name, p) for p in patterns)), None)
        if result["result"] == "FAILED" and group is not None and counts[group] < KNOWN_PROGRAMS[group][1]:
            counts[group] += 1
            known.append("%s (%s)" % (name, KNOWN_PROGRAMS[group][0]))
        else:
            new.append("%s %s: %s" % (result["result"], name, result["note"][:300]))
    passed = sum(1 for r in results if r["result"] == "ok")
    if not passed:
        new.append("no check passed")
    return new, known, "%d of %d checks passed" % (passed, len(results))


def incremental(text):
    passed = len(re.findall(r"^\s*\[PASS\] ", text, re.M))
    problems = ["a round said FAIL: %s" % line.strip() for line in text.splitlines() if line.lstrip().startswith("[FAIL]")]
    if INCREMENTAL_LAST not in text.splitlines():
        problems.append("it did not say %r" % INCREMENTAL_LAST)
    if not passed:
        problems.append("no round said PASS")
    return problems, "%d rounds passed" % passed


def doctest(text):
    found = SUMMARY.findall(text)
    if not found:
        return ["no `test result:` line"], "no summary"
    passed = sum(int(p) for _, p, _ in found)
    failed = sum(int(f) for _, _, f in found)
    problems = ["%d failed" % failed] if failed else []
    problems += ["a summary says %s" % word for word, _, _ in found if word != "ok"]
    if not passed:
        problems.append("no doc test ran")
    return problems, "%d passed, %d failed" % (passed, failed)


def hello(text):
    wanted = "Hello, Rattle! Twice 21 is 42."
    return ([] if wanted in text.splitlines() else ["the program did not print %r" % wanted]), "the program's answer"


LOGS = {"incremental": incremental, "doctest": doctest, "hello": hello}


def read(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def main(args):
    known = []
    if len(args) == 2 and args[0] == "native":
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "rattle/bootstrap/macos"))
        import check_native
        new, known = judge_native(run_native(check_native, Path(args[1]).resolve()))
        seen = "check_native.py ran to its end"
    elif len(args) == 3 and args[0] == "programs":
        new, known, seen = judge_programs(json.loads(read(args[1])), read(args[2]))
    elif len(args) == 2 and args[0] in LOGS:
        new, seen = LOGS[args[0]](read(args[1]))
    else:
        sys.exit(__doc__)
    for line in known:
        print("known  %s: %s" % (args[0], line))
    for line in new:
        print("FAILED %s: %s" % (args[0], line))
    print("%s %s: %s, %d known, %d new" % ("FAILED" if new else "ok    ", args[0], seen, len(known), len(new)))
    return 1 if new else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
