#!/usr/bin/env python3
"""Runs the repository's own tests with a compiler that runs on macOS, as Bazel does on Linux.

    check_programs.py [--compiler FILE] [--jobs N] [--report FILE] [PACKAGE | PACKAGE:TEST | PACKAGE/...]...

It reads the BUILD.bazel files, so a new test is run here with no other change. Each program_test is built for
arm64-macos at the levels that Bazel builds it at, run, and compared with its expected status and output. Its MIR is
also interpreted, each errors_test is compiled, and each rattle_test runs every #[test] function in a process of its own.

What a program's verdict checks is not run here: every program is built with --unproved. A test that can't run on macOS
is in exceptions.json with the reason. One that is there and passes is an error, so the list can't go stale.
Where macOS's own numbers are in what a program writes, a file NAME.arm64-macos.stdout beside NAME.stdout has its output here.
An entry that is {"below": N, "reason": ...} holds only on a macOS before version N.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from itertools import zip_longest
from pathlib import Path
import argparse
import ast
import fnmatch
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

MACOS = Path(__file__).resolve().parent
RATTLE = MACOS.parents[1]
REPO = RATTLE.parent
TARGET = "arm64-macos"
DEFAULT_PACKAGES = ["compiler/...", "examples/...", "library/...", "tests/...", "tools/..."]
SECONDS = 60
BUILD_SECONDS = 600
# One step may not take more than this, since macOS enforces no such limit for us.
MEGABYTES = 12000

EXCEPTIONS = json.loads((MACOS / "exceptions.json").read_text()) if (MACOS / "exceptions.json").exists() else {}


@dataclass
class Crate:
    label: str
    root: str
    is_binary: bool
    attributes: dict
    sources: list = field(default_factory=list)

    @property
    def name(self):
        return self.label.rpartition(":")[2].partition(".")[0]

    @property
    def package(self):
        return self.label[2:].partition(":")[0]


@dataclass
class Test:
    label: str
    kind: str
    attributes: dict


class Unsupported(Exception):
    """Why a test has no meaning on macOS, or needs a tool that only Bazel gives."""


class Failure(Exception):
    pass


def run_limited(words, seconds, **options):
    """Like subprocess.run, but what runs past its time is ended with everything that it started."""
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE} | options
    with subprocess.Popen(words, start_new_session=True, **options) as process:
        try:
            output, errors = process.communicate(timeout=seconds)
        except BaseException:
            os.killpg(process.pid, signal.SIGKILL)
            raise
        return subprocess.CompletedProcess(words, process.returncode, output, errors)


def absolute(label, package):
    """A label with its package and its name, like //library/std:std."""
    label = str(label)
    if label.startswith("@"):
        raise Unsupported(f"needs {label}, which Bazel fetches")
    if label.startswith(":"):
        return f"//{package}{label}"
    if not label.startswith("//"):
        return f"//{package}:{label}"
    return label if ":" in label else f"{label}:{label.rpartition('/')[2]}"


def path_of(label):
    package, _, name = label[2:].partition(":")
    return RATTLE / package / name


class Graph:
    """The targets of the BUILD.bazel files, read as they are named."""

    def __init__(self):
        self.crates, self.tests, self.packages = {}, {}, {}
        self.outputs = {}

    def crate(self, label):
        self.read(label[2:].partition(":")[0])
        if label not in self.crates:
            raise Unsupported(f"needs {label}, which is no rattle crate")
        return self.crates[label]

    def read(self, package):
        if package in self.packages:
            return
        self.packages[package] = []
        folder = RATTLE / package
        scope = _Scope(self, package, folder)
        file = folder / "BUILD.bazel"
        if file.exists():
            # Starlark's syntax is a part of Python's.
            exec(compile(file.read_text(), str(file), "exec"), scope)


class _Scope(dict):
    """The names that a BUILD.bazel file can use. A rule that this script doesn't know is a test that it can't run."""

    def __init__(self, graph, package, folder):
        super().__init__()
        self.graph, self.package, self.folder = graph, package, folder
        self["__builtins__"] = {name: getattr(__import__("builtins"), name) for name in (
            "True", "False", "None", "dict", "enumerate", "len", "list", "max", "min", "range", "repr", "sorted", "str",
            "tuple", "zip")}
        self["load"] = self.load
        self["glob"] = self.glob
        self["package"] = self["exports_files"] = lambda *_, **__: None
        self["package_name"] = lambda: package
        self["select"] = _usual
        for name in ("genrule", "rattle_library", "rattle_binary", "printed_crate", "program_test", "errors_test", "rattle_test"):
            self[name] = getattr(self, name)

    def __missing__(self, name):
        if name.startswith("__") or name in self["__builtins__"]:
            raise KeyError(name)
        return lambda *_, **attributes: self.test(name, attributes) or ""

    def load(self, file, *names, **renamed):
        """Binds the constants that a .bzl file gives. Its functions are the rules below, or none that this script has."""
        for name, original in {**{it: it for it in names}, **renamed}.items():
            if original.isupper():
                self[name] = _constant(path_of(absolute(file, self.package)), original)

    def glob(self, include, exclude=(), **_):
        found = []
        for file in sorted(self.folder.rglob("*")):
            path = file.relative_to(self.folder).as_posix()
            if file.is_file() and any(_matches(path, it) for it in include) and not any(_matches(path, it) for it in exclude):
                found.append(path)
        return found

    def label(self, name):
        return f"//{self.package}:{name}"

    def genrule(self, name, outs, **_):
        """A crate root can name a rule with one output. generate_sources.py makes the file."""
        self.graph.outputs[self.label(name)] = [self.label(output) for output in outs]

    def test(self, kind, attributes):
        name = attributes.get("name")
        if name and kind.endswith("_test"):
            self.graph.tests[self.label(name)] = Test(self.label(name), kind, attributes)
            self.graph.packages[self.package].append(self.label(name))

    def crate(self, stem, attributes):
        name = attributes["name"]
        root = attributes.get("root")
        if not root:
            root = next((stem + end for end in (".rs", ".rt") if (self.folder / (stem + end)).exists()), stem + ".rt")
        crate = Crate(self.label(name), absolute(root, self.package) if not str(root).startswith("@") else root,
                      stem == "src/main", attributes)
        self.graph.crates[crate.label] = crate

    def rattle_library(self, **attributes):
        self.crate("src/lib", attributes)

    def printed_crate(self, **attributes):
        """Its source is one that generate_sources.py makes."""
        self.crate("src/lib", attributes | {"const_eval": True})

    def rattle_binary(self, **attributes):
        self.crate("src/main", attributes)

    def program_test(self, **attributes):
        self.crate("src/main", attributes)
        self.test("program_test", attributes)

    def errors_test(self, **attributes):
        self.test("errors_test", attributes)

    def rattle_test(self, **attributes):
        self.test("rattle_test", attributes)


def _constant(file, name):
    for statement in ast.parse(file.read_text()).body:
        if isinstance(statement, ast.Assign) and statement.targets[0].id == name:
            return eval(ast.unparse(statement.value), {"__builtins__": {}, "select": _usual})
    raise KeyError(f"{file} has no constant {name}")


def _usual(choices):
    return choices["//conditions:default"]


def _matches(path, pattern):
    """Whether a glob has the path. ** is any number of folders, and * is a part of one name."""
    parts = re.split(r"(\*\*/|\*\*|\*)", pattern)
    regex = "".join({"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*"}.get(it, re.escape(it)) for it in parts)
    return re.fullmatch(regex, path) is not None


def crate_words(crate, library, is_tested=False):
    given, name = crate.attributes, crate.name
    words = ["--library-crates", ",".join(library)] if library else []
    for feature in given.get("crate_features", []):
        words += ["--feature", f"{name}/{feature}"]
    if not given.get("debug_assertions", True):
        words += ["--no-debug-assertions", name]
    # As in bazel/proofs.bzl: with no proof that the number of an `as` fits, it keeps the low bits.
    if not given.get("proved", True):
        words += ["--lossy-casts", name]
    if given.get("crate_edition"):
        words += ["--edition", f"{name}/{given['crate_edition']}"]
    for variable, value in given.get("crate_env", {}).items():
        words += ["--env", f"{name}/{variable}={value}"]
    return words + (["--tests"] if is_tested else [])


def is_library(crate):
    return crate.package == f"library/{crate.name}"


@dataclass
class Built:
    """A crate with its files, and every crate below it, with dependencies first."""
    crate: Crate
    stem: Path
    key: str
    direct: list
    below: list
    is_tested: bool = False
    lists_tests: bool = False

    @property
    def all(self):
        return self.below + [self]


class Builder:
    def __init__(self, compiler, cache, threads, seconds=BUILD_SECONDS):
        self.compiler, self.cache, self.threads, self.seconds = compiler, cache, threads, seconds
        self.graph = Graph()
        self.identity = hashlib.sha256(compiler.read_bytes()).hexdigest()
        self.lock, self.done = threading.Lock(), {}

    def once(self, key, make):
        """What make() returns or raises, from the first of the threads that ask."""
        with self.lock:
            event = self.done.get(key)
            is_first = event is None
            if is_first:
                event = self.done[key] = [threading.Event(), None, None]
        if is_first:
            try:
                event[1] = make()
            except Exception as error:
                event[2] = error
            event[0].set()
        event[0].wait()
        if event[2]:
            raise event[2]
        return event[1]

    def step(self, words, output):
        """Runs the compiler. Its output appears whole or not at all."""
        partial, seconds = output.with_name(output.name + ".partial"), self.seconds
        run = subprocess.Popen([str(self.compiler), *map(str, words), "--output", str(partial)], cwd=RATTLE,
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        start = time.monotonic()
        while True:
            try:
                said, _ = run.communicate(timeout=2)
                break
            except subprocess.TimeoutExpired:
                used = subprocess.run(["ps", "-o", "rss=", "-p", str(run.pid)], capture_output=True, text=True).stdout.strip()
                too_much = f"for {seconds} seconds" if time.monotonic() - start > seconds else f"out of its {MEGABYTES} MB" if int(used or 0) > MEGABYTES << 10 else ""
                if too_much:
                    run.kill()
                    run.communicate()
                    raise Failure(f"the {words[0]} step ran {too_much}")
        if run.returncode:
            raise Failure(f"the {words[0]} step ended with {run.returncode}: {shown(said)}")
        partial.rename(output)

    def files(self, crate, is_tested, deps):
        root = path_of(crate.root)
        outputs = self.graph.outputs.get(crate.root)
        if outputs is not None:
            if len(outputs) != 1:
                raise Unsupported(f"{crate.root} does not have exactly one output")
            root = path_of(outputs[0])
        if outputs is not None or not root.exists():
            generated = RATTLE / "build" / root.relative_to(RATTLE)
            if not generated.is_file():
                raise Unsupported(f"its source {crate.root} is generated by Bazel")
            root = generated
        digest = hashlib.sha256(f"{self.identity} {TARGET} {crate.label} {is_tested} {sorted(crate.attributes.items(), key=str)} {crate_words(crate, [])}".encode())
        if outputs is not None:
            digest.update(outputs[0].encode() + b"\0")
        for dep in deps:
            digest.update(dep.key.encode())
        folder = root.parent
        for file in sorted(it for it in folder.rglob("*") if it.is_file()):
            digest.update(str(file.relative_to(folder)).encode() + b"\0" + hashlib.sha256(file.read_bytes()).digest())
        return root, digest.hexdigest()

    def crate(self, label, is_tested=False):
        return self.once(("crate", label, is_tested), lambda: self._crate(label, is_tested))

    def _crate(self, label, is_tested):
        crate = self.graph.crate(label)
        given = crate.attributes
        if given.get("cc_deps") is not None or given.get("rust_deps") is not None:
            raise Unsupported(f"{crate.name} calls foreign code, which Bazel links")
        labels = [absolute(it, crate.package) for it in list(given.get("deps", [])) + (given.get("test_deps", []) if is_tested else [])]
        if given.get("uses_core", True):
            labels.insert(0, "//library/core:core")
        return self.make(crate, [self.crate(it) for it in dict.fromkeys(labels)], is_tested)

    def make(self, crate, direct, is_tested=False, lists_tests=False):
        below = list({id(it): it for dep in direct for it in dep.all}.values())
        names = {}
        for it in below:
            if names.setdefault(it.crate.name, it) is not it:
                raise Failure(f"two crates are named {it.crate.name}")
        root, key = self.files(crate, is_tested, direct)
        built = Built(crate, self.cache / f"{crate.name}-{key[:24]}" / crate.name, key, direct, below, is_tested, lists_tests)
        built.root = root
        built.stem.parent.mkdir(parents=True, exist_ok=True)
        self.source_step(built, "interface", ".rti")
        # `build` can't list the tests of a crate's dependencies, so it is given the harness as these steps leave it.
        if not crate.is_binary or is_tested or lists_tests:
            self.source_step(built, "bodies", ".rtb")
        return built

    def source_step(self, built, step, extension, options=()):
        output = Path(f"{built.stem}{extension}")

        def make():
            if output.exists():
                return
            library = [built.crate.name] if is_library(built.crate) else []
            words = [step, "--target", TARGET, "--crate-name", built.crate.name, "--threads", self.threads, *crate_words(built.crate, library, built.is_tested), *options]
            for dep in built.direct:
                words += ["--interface", f"{dep.stem}.rti"]
                if step in ("interface", "bodies", "test-list") or built.crate.attributes.get("const_eval"):
                    words += ["--codegen-interface", f"{dep.stem}.rtc"]
            if step == "interface":
                words += ["--codegen-output", f"{built.stem}.rtc"]
            self.step([*words, built.root], output)

        self.once((str(built.stem), step), make)
        return output

    def program(self, built, level):
        """An executable for macOS. The crates below are already built, and each has its files beside its .rti."""
        name = "-".join(it.strip("-") for it in level) or "dev"
        output = Path(f"{built.stem}.{name}")

        def make():
            if output.exists():
                return
            given = built.crate.attributes
            library = [it.crate.name for it in built.all if is_library(it.crate)]
            words = ["build", "--unproved", "--target", TARGET, *level, "--crate-name", built.crate.name,
                     "--threads", self.threads, *crate_words(built.crate, library, built.is_tested)]
            for option in ("foreign_stack", "stack_size", "table_space"):
                if given.get(option):
                    words += ["--" + option.replace("_", "-"), given[option]]
            for it in built.all:
                root = built.root if it is built and not built.lists_tests else f"{it.stem}.rti"
                words.append(",".join([f"{it.crate.name}={root}", *(dep.crate.name for dep in it.direct)]))
            self.step(words, output)

        self.once((str(built.stem), name), make)
        return output


def first_difference(output, expected):
    """The first line that is not as expected, for a long output whose middle `shown` leaves out."""
    pairs = zip_longest(output.split(b"\n"), expected.split(b"\n"))
    number, (found, wanted) = next((n, pair) for n, pair in enumerate(pairs, 1) if pair[0] != pair[1])
    return f"line {number} is {found!r}, not {wanted!r}"


def shown(data, most=1500):
    text = data.decode(errors="replace").strip()
    return text if len(text) <= most else text[:most // 2] + "\n...\n" + text[-most // 2:]


def level_words(given):
    if given.get("baseline"):
        return ["--baseline"]
    if given.get("o3"):
        return ["-O3", *(["--whole-program"] if given.get("whole_program") else []),
                *([] if given.get("fallback", False) else ["--no-fallback"])]
    return ["--fuel", str(given["fuel"])] if given.get("fuel", -1) != -1 else []


def run_program(executable, test, scratch):
    """The script of _run_test in tests/defs.bzl. The program gets the path and the folder that it has under Bazel."""
    given, package = test.attributes, test.label[2:].partition(":")[0]
    here, temporary = scratch / "runfiles", scratch / "tmp"
    program = here / package / given["name"]
    program.parent.mkdir(parents=True)
    temporary.mkdir()
    shutil.copy(executable, program)
    for it in (given.get("input"), given.get("output")):
        if it and not path_of(absolute(it, package)).exists():
            raise Unsupported(f"its {it} is generated by Bazel")
    for it in [given.get("input"), given.get("output"), *given.get("data", [])]:
        file = path_of(absolute(it, package)) if it else None
        if file and file.is_file():
            place = here / file.relative_to(RATTLE)
            place.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(file, place)
    find = lambda it: path_of(absolute(it, package)) if it else Path("/dev/null")
    quoted = " ".join(f"'{it}'" for it in given.get("arguments", [])) or '"$TEST_TMPDIR"'
    if test.label == "//library/std/tests/system/process:process":
        # Like check_native.py, pass the child that lists its open descriptors with fcntl.
        child = run_limited(["cc", "-O1", "-o", temporary / "child", MACOS / "tests/process/child.c"], SECONDS)
        if child.returncode:
            raise Failure(f"building child.c failed: {shown(child.stderr)}")
        quoted = '"$TEST_TMPDIR/child"'
    limits = "".join(f"ulimit {it} || exit 99\n" for it in given.get("ulimits", ["-s 8192"]))
    variables = "".join(f"{name}='{value}' " for name, value in given.get("variables", {}).items())
    script = f"{limits}{variables}{program.relative_to(here)} {quoted} < {find(given.get('input'))} > \"$TEST_TMPDIR/output\""
    if given.get("signal"):
        script += f""" &
while [ ! -s "$TEST_TMPDIR/output" ] && kill -0 $!; do sleep 0.01; done
kill -{given['signal']} $!
wait $!"""
    environment = {"PATH": "/usr/bin:/bin", "TEST_TMPDIR": str(temporary), "HOME": str(temporary), "LC_ALL": "C"}
    try:
        run = run_limited(["/bin/sh", "-c", script + "\nexit $?"], SECONDS, cwd=here, env=environment)
    except subprocess.TimeoutExpired:
        raise Failure(f"ran for {SECONDS} seconds")
    output, status = (temporary / "output").read_bytes() if (temporary / "output").exists() else b"", given.get("status", 0)
    if run.returncode != status:
        raise Failure(f"exited with {run.returncode}, not {status}: {shown(output, 300)}\n{shown(run.stderr, 600)}")
    expected = expected_output(given, package)
    if output != expected:
        raise Failure(f"{first_difference(output, expected)}; wrote {shown(output, 600)!r}, not {shown(expected, 600)!r}")


def expected_output(given, package):
    """What the program writes on a Mac: `NAME.arm64-macos.EXT` beside the file that Bazel compares with, if it is there."""
    if not given.get("output"):
        return b""
    plain = path_of(absolute(given["output"], package))
    own = plain.with_name(f"{plain.stem}.arm64-macos{plain.suffix}")
    if not own.exists():
        return plain.read_bytes()
    if own.read_bytes() == plain.read_bytes():
        raise Failure(f"{own.name} is the same as {plain.name}, so it has to go")
    return own.read_bytes()


def check_interpreter(builder, built, test, scratch):
    given = test.attributes
    files = [builder.source_step(it, "mir", ".rtm") for it in built.all]
    try:
        run = run_limited([str(builder.compiler), "interpret", "--crate-name", built.crate.name, "--output", str(scratch / "outcome"),
                           *map(str, files)], 300, cwd=RATTLE)
    except subprocess.TimeoutExpired:
        raise Failure("the interpreter ran for 300 seconds")
    if run.returncode:
        raise Failure(f"the interpreter ended with {run.returncode}: {shown(run.stderr)}")
    outcome, status = (scratch / "outcome").read_text().partition("\n")[0], given.get("status", 0)
    if not (outcome.startswith("aborted") if status in (132, 133) else outcome == f"returned {status}"):
        raise Failure(f"the interpreter says {outcome!r}, not status {status}")
    expected = expected_output(given, built.crate.package)
    if run.stdout != expected:
        raise Failure(f"interpreted, it wrote {shown(run.stdout, 600)!r}, not {shown(expected, 600)!r}")


def check_errors(builder, test):
    """The script of errors_test in tests/defs.bzl."""
    given, package = test.attributes, test.label[2:].partition(":")[0]
    source, const_eval = path_of(absolute(given["src"], package)), given.get("const_eval", True)
    deps = [builder.crate(absolute(it, package)) for it in given.get("deps", [])]
    # It has no `--target`, since `object` can't take an ARM64 one. So these are made for x86_64-linux, above crates made for arm64-macos.
    words = [*(["object", "--baseline"] if const_eval else ["interface"]), "--crate-name", "app", "--output", "/dev/null"]
    words += [] if deps else ["--library-crates", "app"]
    for dep in deps:
        words += ["--interface", f"{dep.stem}.rti"]
    for dep in deps if const_eval else []:
        words += ["--codegen-interface", f"{dep.stem}.rtc"]
    run = subprocess.run([str(builder.compiler), *words, source.name], cwd=source.parent, stdin=subprocess.DEVNULL, capture_output=True, timeout=SECONDS)
    expected = path_of(absolute(given["expected"], package)).read_bytes()
    want = errors_status(expected)
    if run.returncode != want or run.stderr != expected:
        raise Failure(f"ended with {run.returncode} and {shown(run.stderr)!r}, not {want} and {shown(expected)!r}")


def errors_status(expected):
    """The status that errors_test in tests/defs.bzl wants: a limit that an option sets ends a step with 3 and not with 1,
    which is a refusal."""
    limit = (b"`--max-" in expected and b"` allows" in expected) or b"for `--search-depth`" in expected
    return 3 if limit else 1


def has_message(errors, text):
    """Whether the panic's message has the text, as in bazel/run_tests.sh."""
    if not text:
        return True
    starts = list(re.finditer(rb"(?:^|\n)panicked(?:: | at [^\n]*:\n)", errors)) or list(re.finditer(rb"panicked(?:: | at [^\n]*:\n)", errors))[:1]
    return bool(starts) and text in errors[starts[-1].end():]


def check_unit_tests(builder, test, scratch):
    """The script bazel/run_tests.sh, with the harnesses of rattle_test in bazel/rules.bzl."""
    given, package = test.attributes, test.label[2:].partition(":")[0]
    tested = builder.crate(absolute(given["crate"], package), is_tested=True)
    std = builder.crate("//library/std:std")
    core = builder.crate("//library/core:core")
    listed = builder.source_step(tested, "test-list", ".test-list").read_text().splitlines()
    if not listed:
        raise Failure("there are no tests")
    rest = {key: it for key, it in given.items() if key not in ("name", "crate", "args", "flaky", "size", "timeout")}
    executables = []
    for kind, root in (("harness", "plain.rt"), ("io_harness", "with_io.rt")):
        name = re.sub(r"\W", "_", given["name"]) + "_" + kind
        harness = Crate(f"//{package}:{name}", f"//bazel/harness:{root}", True, rest | {"name": name})
        built = builder.make(harness, list({id(it): it for it in (core, tested, std)}.values()), lists_tests=True)
        executables.append(builder.program(built, level_words(rest)))
    reasons = {50: "didn't panic", 51: "returned an error", 132: "panicked", 133: "ran out of room"}
    failed, passed = [], 0
    seconds = int((given.get("args") or [SECONDS])[0])
    for line in listed:
        ident, name, expected, text = (line.split(" ", 3) + ["", "", ""])[:4]
        if expected == "ignored":
            continue
        for executable in executables:
            try:
                run = run_limited([str(executable), ident], seconds, cwd=scratch)
            except subprocess.TimeoutExpired:
                failed.append(f"{name}: timed out")
                break
            status = run.returncode if run.returncode >= 0 else 128 - run.returncode
            if status == 52:
                continue
            if expected == "panics" and status == 132:
                if not has_message(run.stderr, bytes.fromhex(text)):
                    failed.append(f"{name}: panicked without the expected message: {shown(run.stderr, 300)}")
            elif expected or status != 50:
                failed.append(f"{name}: {reasons.get(status, f'status {status}')} {shown(run.stderr, 300)}")
            break
        else:
            failed.append(f"{name}: neither harness has it")
        passed += 1
    if failed:
        raise Failure(f"{len(failed)} of {passed} tests failed\n  " + "\n  ".join(failed))
    return f"{passed} tests"


def checks_of(builder, test):
    """The names of what a test checks, each with a function that takes a scratch folder."""
    given, label = test.attributes, test.label
    if test.kind == "errors_test":
        return {label: lambda scratch: check_errors(builder, test)}
    if test.kind == "rattle_test":
        return {label: lambda scratch: check_unit_tests(builder, test, scratch)}
    if test.kind != "program_test":
        return {label: None}

    levels = {"": level_words(given)}
    if not given.get("o3") and not given.get("baseline"):
        levels[".baseline"] = ["--baseline"]
    if given.get("optimize_too"):
        levels |= {".o3": ["-O3", "--whole-program", "--no-fallback"], ".o3_crates": ["-O3", "--no-fallback"]}
    found = {}
    for suffix, level in levels.items():
        def run(scratch, level=level):
            if given.get("processor"):
                raise Unsupported(f"needs an x86-64 processor with {given['processor']}")
            run_program(builder.program(builder.crate(label), level), test, scratch)
        found[f"{label}{suffix}_test"] = run
    if given.get("interpret", True) and not given.get("input"):
        found[f"{label}_interpreter_test"] = lambda scratch: check_interpreter(builder, builder.crate(label), test, scratch)
    return found


def packages_of(pattern):
    folder = pattern.removesuffix("...").strip("/")
    if not pattern.endswith("..."):
        return [folder]
    return sorted(it.parent.relative_to(RATTLE).as_posix() for it in (RATTLE / folder).rglob("BUILD.bazel"))


def reason_against(name, macos=platform.mac_ver()[0]):
    """Why `name` can't pass on this macOS, or None. `macos` is its version, as "15.8.3", or empty off a Mac."""
    for pattern, entry in EXCEPTIONS.items():
        if not fnmatch.fnmatchcase(name, pattern):
            continue
        if isinstance(entry, str):
            return entry
        if macos and int(macos.split(".")[0]) < entry["below"]:
            return entry["reason"]
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--compiler", type=Path, default=REPO / "build/rattle")
    parser.add_argument("--cache", type=Path, default=REPO / "build/programs")
    parser.add_argument("--jobs", type=int, default=3)
    parser.add_argument("--threads", type=int, default=1, help="for each step of the compiler")
    parser.add_argument("--seconds", type=int, default=BUILD_SECONDS, help="for each step of the compiler")
    parser.add_argument("--report", type=Path, help="write every result here, as JSON")
    parser.add_argument("--kind", action="append", help="only tests of this rule, like program_test")
    parser.add_argument("--without", action="append", default=[], help="leave out the tests that this pattern matches")
    parser.add_argument("--shard", default="0/1", help="only one part of the tests, like 0/4")
    parser.add_argument("tests", nargs="*", default=DEFAULT_PACKAGES)
    args = parser.parse_args()

    builder = Builder(args.compiler.resolve(), args.cache.resolve(), args.threads, args.seconds)
    tests = []
    for pattern in args.tests:
        package, _, name = pattern.removeprefix("//").partition(":")
        for it in packages_of(package):
            builder.graph.read(it)
            tests += [label for label in builder.graph.packages[it] if not name or label.endswith(":" + name)]
    tests = [it for it in tests if not any(fnmatch.fnmatchcase(it, pattern) for pattern in args.without)]
    part, parts = map(int, args.shard.split("/"))
    tests = [builder.graph.tests[it] for it in dict.fromkeys(tests)][part::parts]
    checks = [(name, test, check) for test in tests if not args.kind or test.kind in args.kind for name, check in checks_of(builder, test).items()]
    if not checks:
        sys.exit("there are no tests")
    print(f"{len(checks)} checks of {len(tests)} tests, {args.jobs} at a time", flush=True)

    def run(item):
        name, test, check = item
        start, note, reason = time.monotonic(), "", reason_against(name)
        with tempfile.TemporaryDirectory(prefix="rattle-check-") as scratch:
            try:
                if check is None:
                    raise Unsupported(f"{test.kind} needs Bazel")
                if set(test.attributes.get("tags", [])) & {"manual"} or test.attributes.get("loopback"):
                    raise Unsupported("Bazel runs it only when it is named")
                note = check(Path(scratch).resolve()) or ""
                result = "stale" if reason else "ok"
            except Unsupported as error:
                result, note = "skipped", str(error)
            except (Failure, subprocess.TimeoutExpired) as error:
                result, note = ("excepted", reason) if reason else ("FAILED", str(error))
        seconds = time.monotonic() - start
        if result in ("FAILED", "stale"):
            print(f"{result:8} {name} ({seconds:.1f}s): {note}", flush=True)
        return {"name": name, "kind": test.kind, "result": result, "note": note, "seconds": round(seconds, 2)}

    results = []
    with ThreadPoolExecutor(args.jobs) as pool:
        for result in pool.map(run, checks):
            results.append(result)
            # A run that is stopped leaves what it found until then.
            if args.report and (len(results) % 50 == 0 or len(results) == len(checks)):
                args.report.write_text(json.dumps(results, indent=1) + "\n")
    counts = {}
    for it in results:
        counts[it["result"]] = counts.get(it["result"], 0) + 1
    skipped = {}
    for it in results:
        if it["result"] in ("skipped", "excepted"):
            skipped.setdefault(it["note"], []).append(it["name"])
    for note, names in sorted(skipped.items(), key=lambda it: -len(it[1])):
        print(f"not run  {len(names)}: {note} (as {names[0]})")
    print(", ".join(f"{count} {result}" for result, count in sorted(counts.items())))
    sys.exit(1 if counts.get("FAILED") or counts.get("stale") else 0)


if __name__ == "__main__":
    main()
