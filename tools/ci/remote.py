#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs the Bazel targets that a change reaches on BuildBuddy's remote executors, and says honestly how it went.

    python3 tools/ci/remote.py run --root . --shards shards.json --instance pr-123 [--compiler WORDS]

The job `rattle-remote` of ci.yml calls this. It never decides that something passed by itself: the answer is `pass` only
when Bazel exits with 0 for every target of the selection, and every other answer (`unavailable`, `failed`, `timeout`,
`skipped`) makes ci.yml run the jobs that run today, on the runners of GitHub. tools/ci/gate.py then lets those jobs be
skipped only after `pass`.

What it keeps, and test_remote.py keeps each:

* The key (`BUILDBUDDY_API_KEY`, in the environment) reaches Bazel through a credential helper, tools/ci/buildbuddy-helper.
  It is never in a command line, a file or a build event stream: Bazel writes every `--remote_header` into the build event
  files and into java.log of its output base, so none is used, and `--build_event_*` and `--bes_*` are refused.
* However the run ends, a timeout too, Bazel's server is shut down, java.log is removed and the output base is searched for
  the key. That works on the folders on disk, so it does not need an answer from Bazel. A run for which one of these can't be
  confirmed is not a pass.
* A selection that reaches a test that reads the source tree itself (NEEDS_TREE) is `skipped`: a machine that has only the
  declared files would check less of the tree and still pass.
* Only the `rattle` workspace goes: a selection that reaches another workspace (the proofs of `stack/`) is not covered, and
  the answer is `skipped`.
* No result comes from a cache, so a pass does not depend on who may write one (FRESH_FLAGS, FRESH_STARTUP; test_workflow_rules.py
  keeps them): Bazel asks for none, and every action says `no-remote-cache`, which makes BuildBuddy run it for this call instead
  of giving it the answer of an identical one that somebody else started. The cache name is new in every run as well
  (`pr-NUMBER-` and 128 random bits). A run that reports a cache hit all the same is not a pass.
* The compiler is not built here. rattle/build/rattle is the one that the job `rattle-compiler` built (the bootstrap, whose
  stages 4 and 5 are compared there) or the one of main's cache. Measured: Bazel on an older compiler cannot build a tree whose
  rules use an option the older one lacks (docs/ci.md, "BuildBuddy").

Standard library only; Bazel is the one other thing it needs.
"""
import argparse
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEY_VARIABLE = "BUILDBUDDY_API_KEY"
HOST = "remote.buildbuddy.io"
WORKSPACE = "rattle"
OUTCOMES = ("pass", "failed", "unavailable", "timeout", "skipped")
# Tests whose result depends on files that they can't declare: they walk the whole source tree when they run. Only a runner that
# has the checkout can run them, so a change that reaches one runs on GitHub. The list is here, in the base's tools, so that a
# change can't take itself off it.
NEEDS_TREE = ("//compiler/syntax/tests/roundtrip:roundtrip_test",)
# The time for `shutdown` after the run, which the limit of the run doesn't cover: after a timeout nothing is left of that.
CLEANUP_SECONDS = 120
# Bazel's own words for a refusal of the service, as they appear in its output (the first group), and its exit codes for an
# error of the remote side (34, 32) or of the machine (36, 37). Anything else that is not 0 is a failure of a target.
REFUSED = re.compile(r"UNAUTHENTICATED|PERMISSION_DENIED|RESOURCE_EXHAUSTED|UNAVAILABLE|DEADLINE_EXCEEDED|exceeding your organization"
                     r"|Invalid API key|quota|rate limit|Connection refused|Unable to connect|Failed to connect|No route to host", re.I)
WARNED = re.compile(r"^WARNING: Remote (Cache|Execution)", re.M)
# The counts of Bazel's line "N processes: ...". With FRESH_FLAGS there is no such hit.
CACHED = re.compile(r"\b[1-9][0-9]* (remote|disk) cache hit")
UNAVAILABLE_CODES = {32, 34, 36, 37}
NO_TESTS = 4  # Bazel's status when the build passed and no target was a test
FORBIDDEN_FLAGS = ("--build_event", "--bes_", "--remote_header", "--remote_cache_header", "--remote_exec_header",
                   "--remote_downloader_header", "--experimental_build_event", "--execution_log")
BAZEL_FLAGS = ["--config=buildbuddy"]
# What keeps an answer that somebody else wrote or started out of the verdict (docs/ci.md, "BuildBuddy"). They come after the
# rc files and --config, so these win. Tests are actions too (mnemonic TestRunner), as are those that build their inputs.
FRESH_FLAGS = ["--noremote_accept_cached", "--modify_execution_info=.*=+no-remote-cache", "--disk_cache="]
FRESH_STARTUP = ["--noexperimental_remote_repo_contents_cache"]
TEST_FLAGS = ["--define", "checked=off", "--keep_going", "--flaky_test_attempts=2", "--test_output=errors"]
BUILD_FLAGS = ["--define", "checked=off", "--keep_going", "--norun_validations"]


def labels_of(shards):
    """(labels of the rattle workspace, the other workspaces that the selection reaches), from the file that `select` wrote."""
    labels, others = [], set()
    for kind in ("tests", "proofs"):
        for shard in shards.get(kind, []):
            if shard.get("ws") == WORKSPACE:
                labels += shard.get("labels", [])
            else:
                others.add(shard.get("ws"))
    # What `select` could not fit into a shard is still a target that the change reaches: it runs here too.
    for item in shards.get("not_run", []):
        ws, _, label = str(item).partition(":")
        if ws == WORKSPACE and label:
            labels.append(label)
        elif ws != WORKSPACE:
            others.add(ws)
    return sorted(set(labels)), sorted(o for o in others if o)


def instance_name(event, number, ref=""):
    """The front of the cache name of a run. Only a pull request has one; run() adds a part that is new in every run."""
    if event == "pull_request" and str(number).isdigit():
        return f"pr-{number}"
    raise ValueError("a run that is not for a pull request has no cache of its own to name here")


def check_arguments(args, key=""):
    """Refuses a command line that would carry the key or open a stream that does. -> the list, for the call."""
    for a in args:
        if any(a.startswith(f) for f in FORBIDDEN_FLAGS):
            raise ValueError(f"{a.split('=')[0]} is not allowed: Bazel would write the key into a file with it")
        if key and key in a:
            raise ValueError("the key is in the command line")
    return args


def bazel_command(bazel, verb, root_flags, instance, helper, targets_file, key=""):
    """The command of one Bazel call. The helper is a path; the key is not in it."""
    return check_arguments([bazel, verb, *(TEST_FLAGS if verb == "test" else BUILD_FLAGS), *BAZEL_FLAGS, *FRESH_FLAGS,
                            f"--remote_instance_name={instance}", f"--credential_helper={HOST}={helper}",
                            *root_flags, f"--target_pattern_file={targets_file}"], key)


def classify(status, output, timed_out=False):
    """-> (outcome, reason). Only status 0 is a pass; the rest is why the run was not one."""
    if timed_out:
        return "timeout", "Bazel did not finish in the time that this job allows"
    if status == 0 and WARNED.search(output or ""):
        # Measured: with a key that BuildBuddy refuses, Bazel prints this warning and builds on the client with exit 0.
        # That run may be real, but it is not the run that was asked for and its time is not bounded here.
        return "unavailable", "Bazel warned about the remote service and may have run everything on the client"
    if status == 0 and CACHED.search(output or ""):
        return "unavailable", "Bazel took a result from a cache although it was told to take none"
    if status == 0:
        return "pass", "every target of the selection passed"
    if status in UNAVAILABLE_CODES or REFUSED.search(output or ""):
        return "unavailable", f"the service or the machine refused (Bazel status {status})"
    return "failed", f"Bazel status {status}: a target did not pass, or did not build"


def lockfile_flag(cwd):
    return "--lockfile_mode=error" if (Path(cwd) / "MODULE.bazel.lock").is_file() else "--lockfile_mode=update"


def output_bases(output_user_root):
    """The output bases that Bazel made under its output user root: each has a folder `server/`."""
    return sorted(p for p in Path(output_user_root).glob("*") if (p / "server").is_dir())


def clean_output(output_user_root, key):
    """Removes java.log* and searches what is left for the key, on disk: it works when Bazel was stopped or hangs.

    -> (files that hold the key, what could not be confirmed). The key is where Bazel puts it: in java.log, in another file of
    the output base or in `server/`."""
    found, unsure = [], []
    bases = output_bases(output_user_root)
    if not bases:
        unsure.append("Bazel left no output base to search")
    for base in [Path(output_user_root), *bases]:
        for path in base.glob("java.log*"):
            try:
                path.unlink()
            except OSError:
                unsure.append(f"{path} could not be removed")
        for path in [*base.glob("*"), *base.glob("server/*")]:
            try:
                if path.is_file() and key and key.encode() in path.read_bytes():
                    found.append(str(path))
            except OSError:
                unsure.append(f"{path} could not be read")
    return found, unsure


def stop_server(output_user_root):
    """Kills the servers that did not answer `shutdown`, by the process numbers that Bazel wrote down."""
    for base in output_bases(output_user_root):
        try:
            os.kill(int((base / "server" / "server.pid.txt").read_text().strip()), signal.SIGKILL)
        except (OSError, ValueError, AttributeError):
            pass


def write_outputs(path, **values):
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            for k, v in values.items():
                fh.write(f"{k}={v}\n")


def summary_text(outcome, reason, instance, checked, compiler, seconds, notes=()):
    head = {"pass": "**Passed on BuildBuddy.**", "skipped": "Not run on BuildBuddy.",
            "failed": "**Failed on BuildBuddy** (the jobs that run on GitHub give the answer).",
            "unavailable": "BuildBuddy could not be used (the jobs that run on GitHub give the answer).",
            "timeout": "BuildBuddy took too long (the jobs that run on GitHub give the answer)."}[outcome]
    lines = ["## Rattle on BuildBuddy", "", head, "", reason, ""]
    lines += [f"- cache name of this run: `{instance}-` and a random part", f"- targets: {checked}", f"- compiler: {compiler}", f"- seconds: {seconds}"]
    lines += [f"- {n}" for n in notes]
    lines += ["", "A result computed on somebody else's machines. The merge queue and a release do not rely on it."]
    return "\n".join(lines) + "\n"


class Run:
    """One call of Bazel, with its output kept for `classify` and echoed to the log."""

    def __init__(self, cwd, env, timeout):
        self.cwd, self.env, self.deadline = cwd, env, time.monotonic() + timeout

    def __call__(self, command):
        # `shutdown` has a time of its own: it has to run when the run used up all of the limit.
        left = CLEANUP_SECONDS if command[-1] == "shutdown" else self.deadline - time.monotonic()
        if left <= 0:
            return None, ""
        try:
            done = subprocess.run(command, cwd=self.cwd, env=self.env, capture_output=True, text=True, timeout=left, errors="replace")
        except subprocess.TimeoutExpired as e:
            # What it printed until then, which says where it hung. It comes as bytes, whatever `text` says.
            text = "".join(p.decode("utf-8", "replace") if isinstance(p, bytes) else p or "" for p in (e.stdout, e.stderr))
            print(text[-5000000:])
            return None, text
        text = done.stdout + done.stderr
        print(text[-5000000:])
        return done.returncode, text


def run(a, bazel_call=None, now=time.monotonic):
    """The whole job. -> the outcome. `bazel_call(command) -> (status or None for a timeout, text)` is replaceable for tests."""
    key = os.environ.get(KEY_VARIABLE, "")
    started = now()
    root = Path(a.root)
    cwd = root / WORKSPACE
    shards = json.loads(Path(a.shards).read_text(encoding="utf-8"))
    labels, others = labels_of(shards)
    state = {"outcome": "skipped", "reason": "", "checked": len(labels), "compiler": a.compiler or "the one in rattle/build/rattle", "notes": []}

    def finish():
        seconds = int(now() - started)
        text = summary_text(state["outcome"], state["reason"], a.instance, state["checked"], state["compiler"], seconds, state["notes"])
        print(text)
        if a.summary:
            with open(a.summary, "a", encoding="utf-8") as fh:
                fh.write(text)
        write_outputs(a.github_output, outcome=state["outcome"], checked=state["checked"] if state["outcome"] == "pass" else "none",
                      compiler=state["compiler"].split(" ")[0])
        return state["outcome"]

    if shards.get("errors"):
        state["reason"] = "the selection of targets had errors, so it is not known what this change reaches"
        return finish()
    if others:
        state["reason"] = f"the change also reaches the workspace(s) {', '.join(others)}, which are not run here"
        return finish()
    whole = sorted(set(labels) & set(NEEDS_TREE))
    if whole:
        state["reason"] = f"the change reaches {', '.join(whole)}, which reads the whole source tree: only the jobs on GitHub have it"
        return finish()
    if not key:
        state["outcome"], state["reason"] = "unavailable", f"{KEY_VARIABLE} is empty: no key for this run (a fork, or the secret is not set)"
        return finish()
    if not labels:
        state.update(outcome="pass", reason="the change reaches no test or proof in this workspace: nothing to run")
        return finish()
    helper = (HERE / "buildbuddy-helper").resolve()
    work = Path(tempfile.mkdtemp(prefix="remote-", dir=os.environ.get("RUNNER_TEMP") or None))
    output_user_root = work / "out"
    env = dict(os.environ, **{KEY_VARIABLE: key})
    call = bazel_call or Run(cwd, env, a.limit_minutes * 60)
    root_flags = [lockfile_flag(cwd)]
    startup = [f"--output_user_root={output_user_root}", f"--bazelrc={HERE / 'buildbuddy.bazelrc'}", *FRESH_STARTUP]
    instance = f"{a.instance}-{secrets.token_hex(16)}"

    def go(verb, targets, label, extra=()):
        file = work / f"{label}.targets"
        file.write_text("\n".join(targets) + "\n", encoding="utf-8")
        cmd = bazel_command(a.bazel, verb, [*root_flags, *extra], instance, helper, file, key)
        return call([cmd[0], *startup, *cmd[1:]])

    def verdict(status, text):
        return classify(status if status is not None else 1, text, timed_out=status is None)

    def body():
        status, text = go("test", labels, "tests")
        if status == NO_TESTS and not any(s.get("labels") for s in shards.get("tests", []) if s.get("ws") == WORKSPACE):
            # A proof target can be a library or a filegroup, whose proofs run when it is built. The build gives the answer,
            # and what the first call printed still counts (a warning about the service).
            status, more = go("build", labels, "build")
            text += more
        outcome, why = verdict(status, text)
        state.update(outcome=outcome, reason=why)

    try:
        body()
    finally:
        # The server goes first: it writes java.log as long as it runs, and after a timeout it is still running.
        status, _ = call([a.bazel, *startup, "shutdown"])
        unsure = []
        if status != 0:
            stop_server(output_user_root)
            unsure.append("Bazel's server did not confirm that it shut down")
        found, more = clean_output(output_user_root, key)
        unsure += more
        if found:
            state["notes"].append("the key was found in a file of the output base, so the run is not counted: " + ", ".join(found))
            state["outcome"], state["reason"] = "failed", "the key of the service was found in a file that this run left behind"
        if unsure:
            state["notes"].append("the cleanup could not be confirmed: " + "; ".join(unsure))
            if state["outcome"] == "pass":
                state["outcome"], state["reason"] = "unavailable", "it could not be confirmed that no file of this run keeps the key"
        shutil.rmtree(work, ignore_errors=True)
    return finish()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--root", required=True)
    r.add_argument("--shards", required=True)
    r.add_argument("--instance", required=True)
    r.add_argument("--compiler", default="", help="words for the summary: where the compiler of this run came from and its sha256")
    r.add_argument("--limit-minutes", type=float, default=50)
    r.add_argument("--bazel", default="bazel")
    r.add_argument("--summary")
    r.add_argument("--github-output")
    a = ap.parse_args(argv)
    try:
        outcome = run(a)
    except Exception as e:  # noqa: BLE001  whatever went wrong, the answer is "not available" and the GitHub jobs run
        print(f"remote.py: {type(e).__name__}: {e}")
        write_outputs(a.github_output, outcome="unavailable", checked="none", compiler="none")
        outcome = "unavailable"
    return 0 if outcome in OUTCOMES else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
