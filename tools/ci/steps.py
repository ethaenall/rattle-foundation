#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The first stage, written once: every step that CI's first stage runs.

tools/check.py runs these on a contributor's machine, and each first-stage job of
ci.yml runs one group of them through the same file, so what CI says and what
`python3 tools/check.py` says cannot drift apart (test_steps.py checks the jobs).

A step is a command with a stable id. `python3 tools/check.py --only ID` runs just
that one, which is what the failure summary on GitHub tells you to do.
"""
import os
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ".github/scripts"
PY = [sys.executable, "-B"]
UPSTREAM = "https://github.com/anthropics/rattle.git"


class Step:
    """id: stable name; group: the CI job that runs it; need: a program that must exist, if any."""

    def __init__(self, id, group, name, cmd, cwd=".", need=None, hint=None, env=None, skip=None):
        self.id, self.group, self.name, self.cmd, self.cwd = id, group, name, cmd, cwd
        self.need, self.hint, self.env, self.skip = need, hint, env or {}, skip

    @property
    def missing(self):
        if self.skip:
            return self.skip
        if self.need and not shutil.which(self.need):
            return self.hint or f"{self.need} is not installed"
        return None

    def shell(self):
        return " ".join(c if re.fullmatch(r"[\w./:=@+,-]+", c) else repr(c) for c in self.cmd)


def script(name, *args):
    return PY + [f"{SCRIPTS}/{name}", *args]


def repo_steps(base, upstream):
    """Checks of the files in the repository: names, links, paths, secrets, the project's own rules."""
    s = []
    add = lambda *a, **k: s.append(Step(*a, **k))  # noqa: E731
    add("whitespace", "repo", "no whitespace error in the change", ["git", "diff", "--check", base, "HEAD"])
    add("windows-paths", "repo", "every path can be checked out on Windows", script("windows_paths.py"))
    add("test-ports", "repo", "no test picks a port by dropping its listener", script("free_ports.py"))
    add("codeowners", "repo", "CODEOWNERS matches MAINTAINERS", script("codeowners.py", "--check"))
    add("naming", "repo", "names follow Rust, none is invented", script("naming.py", "--check"))
    add("project-yaml", "repo", "project YAML templates agree", script("project_yaml.py", "--check"))
    add("skills", "repo", "shipped skills", script("skill_models.py"))
    add("checklist", "repo", "functionality checklist is honest", script("functionality_checklist.py", "--check", "--base", base))
    add("md-links", "repo", "relative Markdown links resolve", script("md_links.py"))
    add("language-reference", "repo", "every statement of the language reference has a test", PY + ["rattle/docs/language/check.py"])
    add("fork-changes", "repo", "FORK-CHANGES lists every edited upstream file", script("fork_changes.py", upstream or "-"),
        skip=None if upstream else f"{UPSTREAM} could not be fetched")
    add("floor-docs", "repo", "every rule in the floor documents names a check", script("floor_docs.py"))
    add("mistakes", "repo", "every lesson in MISTAKES has a guard", script("mistakes.py", "--commits", f"{base}..HEAD"))
    add("secrets", "repo", "no key or token in a commit", script("no_secrets.py", base, "HEAD"))
    add("binaries", "repo", "no build output or large binary is tracked", script("tracked_binaries.py"))
    add("layout", "repo", "root folder and stack/ stay within their lists", script("repo_layout.py"))
    add("library-contracts", "repo", "a new library function says what it gives back", PY + ["tools/contracts/library.py", "--check"])
    return s


def workflow_steps():
    s = []
    add = lambda *a, **k: s.append(Step(*a, **k))  # noqa: E731
    add("actionlint", "workflows", "workflow syntax and shell (actionlint)", ["actionlint", "-color"], need="actionlint",
        hint="install actionlint: github.com/rhysd/actionlint")
    add("zizmor", "workflows", "workflow security (zizmor)", ["zizmor", "--offline", "--min-severity", "low", ".github"], need="zizmor",
        hint="install zizmor: pip install zizmor")
    add("workflow-rules", "workflows", "pins, permissions, triggers and time limits", PY + ["tools/ci/workflow_rules.py"])
    return s


def script_steps():
    s = []
    add = lambda *a, **k: s.append(Step(*a, **k))  # noqa: E731
    add("tests-repo-scripts", "scripts", "unit tests of the repo checks", PY + ["-m", "unittest", "discover", "-s", SCRIPTS, "-p", "test_*.py"])
    add("tests-language-reference", "scripts", "unit tests of the language reference check",
        PY + ["-m", "unittest", "discover", "-s", "rattle/docs/language", "-p", "test_*.py"])
    add("tests-ci", "scripts", "unit tests of the CI tools", PY + ["-m", "unittest", "discover", "-s", "tools/ci", "-p", "test_*.py"])
    add("tests-tasks", "scripts", "unit tests of the task bot", PY + ["-m", "unittest", "discover", "-s", "tools/tasks", "-p", "test_*.py"])
    add("tests-bench", "scripts", "unit tests of the benchmark scripts", PY + ["-m", "unittest", "discover", "-s", "tools/bench", "-p", "test_*.py"])
    add("tests-partners", "scripts", "unit tests of the partner check", PY + ["-m", "unittest", "discover", "-s", "tools/partners", "-p", "test_*.py"])
    add("tests-release", "scripts", "unit tests of the release scoreboard", PY + ["-m", "unittest", "discover", "-s", "tools/release", "-p", "test_*.py"])
    add("tests-release-sh", "scripts", "unit tests of the script that packs a release",
        PY + ["-m", "unittest", "discover", "-s", "rattle/bootstrap/release", "-p", "test_release_sh.py"])
    add("tests-proofs", "scripts", "unit tests of the proof tools", PY + ["-m", "unittest", "discover", "-s", "tools/proofs", "-p", "test_*.py"])
    add("tests-fuzz", "scripts", "unit tests of the random program fuzzer", PY + ["-m", "unittest", "discover", "-s", "tools/fuzz", "-p", "test_*.py"])
    add("tests-contracts", "scripts", "unit tests of the list of library contracts",
        PY + ["-m", "unittest", "discover", "-s", "tools/contracts", "-p", "test_*.py"])
    add("tests-packages", "scripts", "unit tests of the package runner and the weekly summary",
        PY + ["-m", "unittest", "discover", "-s", "tools/packages", "-p", "test_*.py"])
    add("tests-library", "scripts", "unit tests of the comparison with Rust's library", PY + ["-m", "unittest", "discover", "-s", "tools/library", "-p", "test_*.py"])
    add("tests-bazel-words", "scripts", "unit tests of the words that Starlark and Python read alike",
        PY + ["-m", "unittest", "discover", "-s", "rattle/bazel", "-p", "test_*.py"])
    add("tests-bisect", "scripts", "unit tests of the search for a faulty pass", PY + ["-m", "unittest", "discover", "-s", "tools/bisect", "-p", "test_*.py"])
    add("tests-a64check", "scripts", "unit tests of the ARM64 branch and call comparison",
        PY + ["-m", "unittest", "discover", "-s", "arm64-model/oracle/a64check", "-t", "arm64-model/oracle"])
    add("tests-cargo-rattle", "scripts", "unit tests of cargo-rattle",
        PY + ["-m", "unittest", "discover", "-s", "stack/cargo-rattle/tests", "-p", "test_*.py"])
    add("tests-learn", "scripts", "ten small proofs: the pages are true (and the proofs too, with a compiler)",
        PY + ["-m", "unittest", "discover", "-s", "rattle/examples/learn", "-p", "test_*.py"])

    add("tests-rust-bench", "scripts", "unit tests of the comparison with Rust",
        PY + ["-m", "unittest", "discover", "-s", "rattle/benchmarks/rust", "-p", "test_*.py"])
    add("tests-everyday", "scripts", "ten everyday functions: the files are as the page says, and the count is right",
        PY + ["-m", "unittest", "discover", "-s", "rattle/benchmarks/everyday", "-p", "test_*.py"])

    add("tests-from-rust", "scripts", "a Rust program that calls a proved Rattle function: the page is true (and the example too, with a compiler)",
        PY + ["-m", "unittest", "discover", "-s", "rattle/examples/from-rust", "-p", "test_*.py"])
    add("tests-antt-bench", "scripts", "unit tests of AnTT's proof benchmark",
        PY + ["-m", "unittest", "discover", "-s", "antt/bench/proofs", "-p", "test_*.py"])
    add("tests-windows-std", "scripts", "unit tests of the comparison with Rust on Windows",
        PY + ["-m", "unittest", "discover", "-s", "rattle/tests/windows/std", "-p", "test_*.py"])
    add("tests-mathlib-workers", "scripts", "unit tests of the worker processes of Mathlib's scripts",
        PY + ["-m", "unittest", "discover", "-s", "antt/mathlib/tools/port", "-p", "test_*.py"])
    add("tests-known-faults", "scripts", "unit tests of the check of the known faults",
        PY + ["-m", "unittest", "discover", "-s", "rattle/tests/known_faults", "-p", "test_*.py"])
    add("tests-winget", "scripts", "unit tests of the winget manifest writer",
        PY + ["-m", "unittest", "discover", "-s", "rattle/bootstrap/release", "-p", "test_winget.py"])
    add("tests-release-files", "scripts", "unit tests of the check of a published release",
        PY + ["-m", "unittest", "discover", "-s", "rattle/bootstrap/release", "-p", "test_release_files.py"])
    add("tests-build-name", "scripts", "which crate name the release's build.sh gives a program",
        ["bash", "rattle/bootstrap/release/test-build-name.sh"], need="bash", hint="bash is not installed")
    add("tasks-controls", "scripts", "planted bugs in the task bot are caught", PY + ["tools/tasks/controls.py"])
    return s


# Folders with a test_*.py that no job runs, and what each needs that the machines of CI don't have.
BY_HAND = {
    "rattle/bootstrap/release": "a published release, and up to 4 GB of disk for it",
    "rattle/examples/ptx": "an NVIDIA GPU",
    "rattle/examples/pytorch": "PyTorch and NumPy",
    "stack/ui-web": "Chrome, and rustc with its wasm target",
}


def forgotten_tests(paths, commands, workflows=""):
    """The folders with a test_*.py that no step discovers, BY_HAND doesn't excuse, and of which no workflow names a test file. That a
    workflow names the folder is not enough: it may only check it out, or start when something in it changes."""
    folders = {p.rpartition("/")[0] for p in paths if re.fullmatch(r"test_.*\.py", p.rpartition("/")[2])}
    run = {cmd[i + 1] for cmd in commands for i, part in enumerate(cmd[:-1]) if part == "-s"}
    left = folders - run - set(BY_HAND)
    names = lambda f: re.search(r"(?<![\w./-])" + re.escape(f + "/" if f else "") + r"test_[\w-]*\.py", workflows)  # noqa: E731
    return sorted(f for f in left if not names(f))


def ci_control_steps():
    return [Step("ci-controls", "ci-controls", "planted bugs in CI's own tools are caught", PY + ["tools/ci/controls.py"])]


def rust_steps(plan):
    """cargo fmt for all of antt, clippy for the affected crates. The tests are a job of their own."""
    a = plan["antt"]
    cargo = dict(need="cargo", hint="cargo is not installed (rustup.rs)")
    s = [Step("fmt", "rust", "cargo fmt", ["cargo", "fmt", "--all", "--check"], "antt", **cargo)]
    if a["run"]:
        pk = ["--workspace"] if a["all"] or not a["crates"] else [x for c in a["crates"] for x in ("-p", c)]
        s.append(Step("clippy", "rust", "cargo clippy", ["cargo", "clippy", "--locked", "--all-targets", *pk, "--", "-D", "warnings"], "antt", **cargo))
    return s


def antt_fast_steps(plan):
    fast = plan["antt"]["fast"]
    if not fast:
        return []
    # Two steps, so a slow first stage says whether the build or the tests took the time.
    pk = [x for c in fast for x in ("-p", c)]
    return [Step("antt-fast-build", "antt-fast", "build the tests of " + ", ".join(fast),
                 ["cargo", "test", "--locked", "--no-run", *pk], "antt", need="cargo", hint="cargo is not installed (rustup.rs)"),
            Step("antt-fast", "antt-fast", "tests of " + ", ".join(fast),
                 PY + ["tools/ci/shards.py", "run", "--crates", ",".join(fast), "--shard", "1/1"],
                 need="cargo", hint="cargo is not installed (rustup.rs)")]


def stack_steps(plan):
    st = plan["stack"]
    if not st["run"]:
        return []
    tests = [] if st["all"] else st["tests"]
    return [Step("stack-tests", "stack-tests", "stack crate tests" + ("" if st["all"] else ": " + " ".join(tests)),
                 ["bash", "stack/test.sh", *tests], need="rustc", hint="rustc is not installed (rustup.rs)")]


def all_steps(plan, base, upstream):
    return (repo_steps(base, upstream) + workflow_steps() + script_steps() + (ci_control_steps() if plan["ci"] else [])
            + rust_steps(plan) + antt_fast_steps(plan) + stack_steps(plan))


def quick(step):
    """Steps that need nothing built: what `check.py --quick` runs."""
    return step.group in ("repo", "workflows", "scripts", "ci-controls")


def env_for(step):
    return {**os.environ, **step.env}
