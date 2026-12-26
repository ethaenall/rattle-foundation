#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Find the pass of the MIR optimizer, and the function, that a fault in an `-O3` build needs.

    python3 tools/bisect/find_fault.py [--timeout SECONDS] CHECK [ARG...]

CHECK [ARG...] is a command. It builds the program with `rattle build -O3`, giving the compiler
the options that this script appends to the command, runs what was built, and exits 0 if the fault
shows or 1 if it doesn't. Any other status stops the search, so that a build that fails for a reason
of its own isn't taken for an answer. It has to let the compiler's notes through, and to bring its
own `timeout` if the fault is a hang. README.md has examples.

With `--timeout SECONDS`, a CHECK that takes longer is ended, with all that it started, and that
stops the search too.

Exit status: 0 found, 2 stopped. Standard library only.
"""
import argparse
import os
import re
import signal
import subprocess
import sys

# The compiler puts each function at one of this many hashes (`Budget::kinds_for`).
HASHES = 1 << 20

# By rank: inlining, then `Pass::rank` in compiler/backend/passes/optimize/src/worker.rt.
KINDS = [
    "inline",
    "separate",
    "propagate",
    "sweep",
    "pick",
    "promote",
    "split",
    "thread",
    "tidy",
    "devirtualize",
]

NOTE = re.compile(r"`([^`\n]*)` is simplified only in part \(--opt-functions: ")

# How the compiler says that a try failed and that it built the program with less. `loss` in
# compiler/cli/rattle/src/notes.rt has these.
RETRY = re.compile(
    r"^.*\b(?:a try|the first try|two tries|the specialized program|the optimized MIR) failed(?: a check)?, so .*$", re.M)


class Stop(Exception):
    pass


def options_for(functions, passes=None):
    options = ["--notes", "--opt-functions", str(functions)]
    if passes is not None:
        options += ["--opt-passes", str(passes)]
    return options


def end(process):
    """Ends CHECK and what it started, which could go on and keep its output open."""
    if hasattr(os, "killpg"):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        process.kill()
    process.wait()


def run_check(command, functions, passes=None, timeout=None):
    """Whether the fault shows, and what CHECK printed."""
    options = options_for(functions, passes)
    try:
        process = subprocess.Popen(
            command + options, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            errors="replace", start_new_session=True)
    except OSError as error:
        raise Stop(f"can't run CHECK: {error}") from error
    try:
        output, _ = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        end(process)
        raise Stop(f"CHECK took more than {timeout:g} seconds with {' '.join(options)}") from None
    except BaseException:  # Ctrl-C reaches only this script, since CHECK has a session of its own
        end(process)
        raise
    if process.returncode not in (0, 1):
        raise Stop(f"CHECK exited {process.returncode} with {' '.join(options)}:\n{output}")
    return process.returncode == 0, output


def first_that_shows(good, bad, shows):
    """The number after one without the fault, between `good`, which lacks it, and `bad`."""
    while bad - good > 1:
        middle = (good + bad) // 2
        if shows(middle):
            bad = middle
        else:
            good = middle
    return bad


def search(probe):
    """The limit on functions, the limit on kinds, and the names of the function."""
    # The names at each limit on functions, from every build there: with `--no-fallback`, a build that
    # fails prints no notes, but one with fewer kinds of step succeeds.
    named = {}

    def tried(functions, passes):
        shown, output = probe(functions, passes)
        named.setdefault(functions, set()).update(NOTE.findall(output))
        return shown

    shown, output = probe(HASHES)
    if not shown:
        retry = RETRY.search(output)
        raise Stop("the fault doesn't show with every function optimized" + (
            f". But the compiler didn't keep its first try: {retry[0].strip()}\nTo find what made "
            "that try fail, give `rattle build` `--no-fallback` too, and have CHECK exit 0 if the "
            "build fails." if retry else ""))
    if probe(0)[0]:
        raise Stop(
            "the fault shows with no function optimized, so no step that the limit holds back "
            "causes it. (Check too that CHECK gives its arguments to `rattle build`.)"
        )
    functions = first_that_shows(0, HASHES, lambda count: probe(count)[0])
    # With no kinds, the last function is as it is under a limit of one less, which lacks the fault.
    passes = first_that_shows(0, len(KINDS), lambda count: tried(functions, count))
    # Each side of both limits once more, since a fault that shows only now and then leads anywhere.
    steady = (
        tried(functions, passes)
        and not tried(functions, passes - 1)
        and probe(functions)[0]
        and not probe(functions - 1)[0]
    )
    if not steady:
        raise Stop("CHECK is not steady: it gave two answers for the same options, so nothing can be concluded")
    return functions, passes, sorted(named[functions])


def seconds(word):
    value = float(word)
    if not 0 < value < float("inf"):
        raise ValueError(word)
    return value


def main(words):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=seconds, metavar="SECONDS", help="for each run of CHECK")
    parser.add_argument("command", nargs=argparse.REMAINDER, metavar="CHECK [ARG...]")
    arguments = parser.parse_args(words)
    if not arguments.command:
        parser.error("CHECK is missing")
    tries = 0

    def probe(functions, passes=None):
        nonlocal tries
        tries += 1
        shown, output = run_check(arguments.command, functions, passes, arguments.timeout)
        answer = "shows" if shown else "does not show"
        if RETRY.search(output):
            answer += " (the compiler's first try failed, and it built with less)"
        print(f"try {tries}: {' '.join(options_for(functions, passes))}: {answer}", flush=True)
        return shown, output

    try:
        functions, passes, names = search(probe)
    except Stop as stop:
        print(f"find_fault: {stop}", file=sys.stderr)
        return 2

    print(f"pass: {KINDS[passes - 1]}")
    if names:
        print("the fault needs at least this function: " + " or ".join(f"`{name}`" for name in names))
    else:
        print(f"the fault needs at least the function with hash {functions - 1}, which no note names")
    print(f"the fault shows with:  --opt-functions {functions} --opt-passes {passes}")
    print(f"and does not show with: --opt-functions {functions} --opt-passes {passes - 1}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
