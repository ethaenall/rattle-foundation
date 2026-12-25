#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Builds each test program with no proofs, once with the checks at run time and once with `--unchecked`.

    both_modes.py --rattle RATTLE --std FOLDER [--jobs N] [--only PREFIX]... [--level=-O3] [--verbose]

The Bazel tests build their programs with proofs, so none of them sees what `rattle build --unproved` does to a
program. This compares the two unproved builds. The checks may stop a program that goes wrong, and nothing more:
one that compiles without them has to compile with them, and to end with the status and the output that its test
expects. FOLDER is what `bootstrap/release/make-std.sh` fills. No Bazel and no network.

It reads the BUILD.bazel files by running them as Python, which Starlark nearly is, with rules that only note their
arguments. What it can't build here (foreign code, generated sources) is counted and named, never passed.
"""

import argparse
import builtins
import collections
import concurrent.futures
import filecmp
import glob
import os
import subprocess
import sys
import tempfile

LIBRARIES = "core os access heap global alloc std".split()
PROGRAMS = {"program_test", "printing_test", "unit_tests"}
NOTED = PROGRAMS | {"rattle_library", "rattle_binary"}
RULES = {"//bazel:rules.bzl", "//compiler/test-harness:defs.bzl", "//tests:defs.bzl"}
# How much stack or table space a program has is for `link` to say, and `build` has no such option.
SIZES = ("stack_size", "table_space", "foreign_stack")


class Crates:
    """The crates and the test programs that the BUILD.bazel files below `top` declare."""

    def __init__(self, top):
        self.top, self.crates, self.programs, self.unread = top, {}, {}, []

    def read(self, package):
        folder = os.path.join(self.top, package)
        with open(os.path.join(folder, "BUILD.bazel"), encoding="utf-8") as file:
            text = file.read()
        try:
            exec(compile(text, package + "/BUILD.bazel", "exec"), Names(self, package))
        except Exception as error:
            self.unread.append((package, "%s: %s" % (type(error).__name__, error)))

    def note(self, package, rule, arguments):
        crate = dict(arguments, package=package, rule=rule, is_library=rule in ("rattle_library", "unit_tests"))
        label = "%s:%s" % (package, crate["name"])
        self.crates[label] = crate
        if rule == "unit_tests":
            # Its program lists the library's tests.
            deps = crate.get("deps", []) + [crate["name"], "//compiler/test-harness:test_harness"]
            label += "_main"
            self.crates[label] = crate = dict(crate, is_library=False, deps=deps)
        if rule in PROGRAMS:
            self.programs[label] = crate


class Names(dict):
    """What a BUILD.bazel file sees. A rule that it loads notes the call, and any other function does nothing."""

    def __init__(self, crates, package):
        super().__init__(
            load=self.load,
            glob=lambda *_, **__: [],
            select=lambda choices: choices.get("//conditions:default", []),
            Label=str,
            package_name=lambda: package,
            struct=lambda **named: type("struct", (), named),
        )
        self.crates, self.package = crates, package

    def load(self, file, *names, **_):
        # Another file's rule of the same name declares something else.
        if file not in RULES:
            self.update({name: lambda *_, **__: "" for name in names if name in NOTED})

    def __missing__(self, name):
        if hasattr(builtins, name):
            raise KeyError(name)
        if name.isupper():
            return {"PANICKED": 132, "OVERFLOWED": 133}.get(name, [])

        def note(*words, **named):
            if name in NOTED:
                self.crates.note(self.package, name, dict(zip(["name", "deps"], words)) | named)
            return ""

        return note


class Skipped(Exception):
    """Why a program can't be built here."""


def full_label(label, package):
    label = label.removeprefix("@rattle").removeprefix("//") if label.startswith(("//", "@")) else (
        "%s:%s" % (package, label.removeprefix(":")))
    return label if ":" in label else "%s:%s" % (label, label.rpartition("/")[2])


def root_of(crate, top):
    given = crate.get("root")
    folder = os.path.join(top, crate["package"])
    if given:
        found = os.path.join(folder, given.removeprefix(":"))
        if given.startswith("//") or not os.path.isfile(found):
            raise Skipped("its root is generated")
        return found
    for name in ("lib",) if crate["is_library"] else ("main",):
        for extension in ("rt", "rs"):
            found = os.path.join(folder, "src", "%s.%s" % (name, extension))
            if os.path.isfile(found):
                return found
    raise Skipped("it has no root")


def words_for(label, crates, top, std):
    """The options and the crates for `rattle build`, each crate after those below it."""
    options, listed, names = [], [], {}

    def visit(label):
        if label in names:
            return names[label]
        package, _, name = label.partition(":")
        if package.startswith("library/") and name in LIBRARIES and package == "library/" + name:
            names[label] = name
            return name
        crate = crates.get(label)
        if crate is None:
            raise Skipped("its sources are generated, or Bazel's alone: " + label)
        for key in ("cc_deps", "rust_deps"):
            if crate.get(key) is not None:
                raise Skipped("it has foreign code")
        below = ["core"] + [visit(full_label(it, package)) for it in crate.get("deps") or []]
        name = name.partition(".")[0]
        if name in names.values():
            raise Skipped("two crates have the name " + name)
        names[label] = name
        for feature in crate.get("crate_features") or []:
            options.extend(["--feature", "%s/%s" % (name, feature)])
        for variable, value in (crate.get("crate_env") or {}).items():
            options.extend(["--env", "%s/%s=%s" % (name, variable, value)])
        if crate.get("crate_edition"):
            options.extend(["--edition", "%s/%s" % (name, crate["crate_edition"])])
        if crate.get("debug_assertions") is False:
            options.extend(["--no-debug-assertions", name])
        listed.append("%s=%s,%s" % (name, root_of(crate, top), ",".join(dict.fromkeys(below))))
        return name

    program = visit(label)
    built = ["%s=%s/%s.rti" % (it, std, it) for it in LIBRARIES]
    return ["--crate-name", program, "--library-crates", ",".join(LIBRARIES)] + options + built + listed


def run(program, crate, top, scratch):
    """How the program ends, in the words of its test: a signal as a shell reports it."""
    folder = os.path.join(top, crate["package"])
    arguments, place = crate.get("arguments") or [], scratch
    if crate["rule"] == "program_test":
        if not arguments:
            arguments = [os.path.join(scratch, "given")]
            os.mkdir(arguments[0])
    elif crate.get("in_source"):
        arguments, place = [scratch] + arguments, folder
    output = "stdout" if crate["rule"] == "printing_test" else crate.get("output")

    def path(name):
        return os.path.join(folder, name.removeprefix(":"))

    script = "".join("ulimit %s || exit\n" % it for it in crate.get("ulimits", ["-s 8192"]) + ["-c 0"]) + 'exec "$0" "$@"'
    # A program may find a file by its path from here, or look at where it is in its input and its output.
    for name in os.listdir(top):
        os.symlink(os.path.join(top, name), os.path.join(scratch, name))
    printed = scratch + ".stdout"
    with open(path(crate["input"]) if crate.get("input") else os.devnull, "rb") as given, open(printed, "wb") as out:
        try:
            done = subprocess.run(
                ["sh", "-c", script, program] + arguments, stdin=given, stdout=out, stderr=subprocess.PIPE, timeout=120,
                cwd=place, env=dict(crate.get("variables") or {}, TEST_TMPDIR=scratch))
        except subprocess.TimeoutExpired:
            return "no end within two minutes"
    status = done.returncode if done.returncode >= 0 else 128 - done.returncode
    want = crate.get("status") or 0
    if status != want:
        lines = done.stderr.decode(errors="replace").strip().splitlines()
        return "status %d, not %d%s" % (status, want, ": " + lines[0] if lines else "")
    if crate["rule"] == "unit_tests":
        return "as expected"  # its harness prints how many tests ran
    is_same = filecmp.cmp(path(output), printed, shallow=False) if output else not os.path.getsize(printed)
    return "as expected" if is_same else "another output than the test's"


def try_both(label, crates, top, options):
    """What the build with checks and the one without them come to."""
    crate, results = crates[label], {}
    needs_more = any(crate.get(it) for it in ("loopback", "processor", "signal") + SIZES)
    try:
        if "manual" in (crate.get("tags") or []):
            raise Skipped("it runs only when named, as it needs too much")
        for name in filter(None, (crate.get("input"), crate.get("output"))):
            if not os.path.isfile(os.path.join(top, crate["package"], name.removeprefix(":"))):
                raise Skipped("its input or its output is generated")
        words = words_for(label, crates, top, options.std)
    except Skipped as reason:
        return label, "skipped", str(reason), ""
    with tempfile.TemporaryDirectory(prefix="both-modes-") as scratch:
        for mode in ("checks", "--unchecked"):
            # Its test may look for its own name in its path.
            program = os.path.join(scratch, mode.strip("-"), label.partition(":")[2])
            os.mkdir(os.path.dirname(program))
            extra = ([mode] if mode != "checks" else []) + ([options.level] if options.level else [])
            done = subprocess.run(
                [options.rattle, "build", "--unproved", "--threads", "1", "--output", program] + extra + words,
                capture_output=True, text=True, timeout=1200)
            if done.returncode:
                lines = [it for it in done.stderr.splitlines() if it.startswith("error")] or [done.stderr[-200:]]
                results[mode] = "doesn't build: " + " / ".join(lines[:2])
            elif needs_more:
                results[mode] = "builds"
            else:
                here = os.path.join(scratch, "for-" + mode.strip("-"))
                os.mkdir(here)
                results[mode] = run(program, crate, top, here)
    return label, "same" if results["checks"] == results["--unchecked"] else "differs", results["checks"], results["--unchecked"]


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rattle", required=True, type=os.path.abspath)
    parser.add_argument("--std", required=True, type=os.path.abspath)
    parser.add_argument("--jobs", type=int, default=os.cpu_count())
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--level", choices=["-O3", "--baseline"])
    parser.add_argument("--verbose", action="store_true")
    options = parser.parse_args()

    top = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    found = Crates(top)
    for path in sorted(glob.glob(os.path.join(top, "**", "BUILD.bazel"), recursive=True)):
        found.read(os.path.relpath(os.path.dirname(path), top))

    labels = [it for it in found.programs if not options.only or it.startswith(tuple(options.only))]
    counts = collections.Counter()
    with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
        for label, verdict, checked, unchecked in pool.map(lambda it: try_both(it, found.crates, top, options), labels):
            if verdict == "differs":
                counts[verdict] += 1
                print("DIFFERS //%s\n    with checks:  %s\n    without them: %s" % (label, checked, unchecked), flush=True)
                continue
            counts["%s: %s" % (verdict, checked)] += 1
            if options.verbose or verdict == "same" and checked not in ("as expected", "builds"):
                print("%s //%s: %s" % (verdict, label, checked), flush=True)
    for package, error in found.unread:
        print("UNREAD //%s: %s" % (package, error))
    print("%d programs" % len(labels))
    for what, count in counts.most_common():
        print("%6d %s" % (count, what))
    if counts["same: as expected"] == 0:
        print("no program ran, so this says nothing")
        return 1
    return 1 if counts["differs"] or found.unread else 0


if __name__ == "__main__":
    sys.exit(main())
