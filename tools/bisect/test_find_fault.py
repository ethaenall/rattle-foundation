# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Run find_fault.py against a fake compiler with a planted fault."""
import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import find_fault

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "rattle" / "compiler" / "backend"

# It stands for CHECK and the compiler in it. It reads the options as `Budget::kinds_for` does.
FAKE = """
import sys

FUNCTIONS = {functions!r}
FAULTY, RANK = {faulty!r}, {rank!r}

words = sys.argv[1:]
options = dict(zip(words, words[1:]))
below = int(options.get("--opt-functions", 2**64 - 1))
last_kinds = int(options.get("--opt-passes", 2**32 - 1))

kinds = {{}}
for name, hash in FUNCTIONS.items():
    if hash + 1 == below:
        kinds[name] = last_kinds
        if "--notes" in words:
            print(f"`{{name}}` is simplified only in part (--opt-functions: it is the last that "
                  "the limit lets the MIR optimizer treat)", file=sys.stderr)
    else:
        kinds[name] = 2**32 - 1 if hash < below else 0

if FAULTY is None:
    sys.exit({status})
sys.exit(0 if kinds[FAULTY] >= RANK else 1)
"""

FUNCTIONS = {"app::main": 9, "app::sum": 70_000, "app::sum#00ff": 500_000, "app::last": 1_048_575}


RETRIED = "note: the optimized MIR failed a check, so nothing is specialized or inlined: a cause"


class FindFault(unittest.TestCase):
    def run_script(self, script, *options):
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "check.py"
            fake.write_text(script, encoding="utf-8")
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = find_fault.main([*options, sys.executable, str(fake)])
        return code, out.getvalue(), err.getvalue()

    def run_on(self, faulty, rank, status=1, functions=FUNCTIONS):
        return self.run_script(FAKE.format(functions=functions, faulty=faulty, rank=rank, status=status))

    def test_finds_a_planted_pass_and_function(self):
        code, out, _ = self.run_on("app::sum", 6)
        self.assertEqual(code, 0)
        self.assertIn("pass: promote\n", out)
        self.assertIn("the fault needs at least this function: `app::sum`\n", out)
        self.assertIn("--opt-functions 70001 --opt-passes 6\n", out)
        self.assertLessEqual(out.count("try "), 2 + 20 + 4 + 4)

    def test_finds_the_ends_of_both_ranges(self):
        for name, rank in [("app::main", 1), ("app::last", len(find_fault.KINDS))]:
            code, out, _ = self.run_on(name, rank)
            self.assertEqual(code, 0)
            self.assertIn(f"pass: {find_fault.KINDS[rank - 1]}\n", out)
            self.assertIn(f"at least this function: `{name}`\n", out)

    def test_names_the_function_if_the_faulty_build_prints_no_note(self):
        # As with `--no-fallback`: a failed build stops before the notes.
        script = FAKE.format(functions=FUNCTIONS, faulty="app::sum", rank=6, status=1)
        note = 'if "--notes" in words:'
        self.assertIn(note, script)
        code, out, _ = self.run_script(script.replace(note, 'if "--notes" in words and last_kinds < RANK:'))
        self.assertEqual(code, 0)
        self.assertIn("the fault needs at least this function: `app::sum`\n", out)

    def test_names_all_the_functions_at_one_hash(self):
        code, out, _ = self.run_on("app::b", 3, functions={"app::a": 5, "app::b": 5})
        self.assertEqual(code, 0)
        self.assertIn("at least this function: `app::a` or `app::b`\n", out)

    def test_stops_if_the_fault_never_shows(self):
        code, _, err = self.run_on(None, 0, status=1)
        self.assertEqual(code, 2)
        self.assertIn("doesn't show", err)
        self.assertNotIn("--no-fallback", err)

    def test_says_so_if_the_compiler_built_with_less(self):
        code, out, err = self.run_script(f"import sys; print({RETRIED!r}); sys.exit(1)")
        self.assertEqual(code, 2)
        self.assertIn("built with less", out)
        self.assertIn(RETRIED, err)
        self.assertIn("give `rattle build` `--no-fallback` too", err)

    def test_stops_if_the_fault_shows_only_now_and_then(self):
        # One of the last four answers is wrong. The tries are counted in a file.
        flip = """
from pathlib import Path
count = Path(__file__).with_name("count")
tries = int(count.read_text()) + 1 if count.exists() else 1
count.write_text(str(tries))
"""
        script = FAKE.format(functions=FUNCTIONS, faulty="app::sum", rank=6, status=1)
        end = "sys.exit(0 if kinds[FAULTY] >= RANK else 1)"
        self.assertIn(end, script)
        whole = self.run_on("app::sum", 6)[1].count("try ")
        for wrong in range(whole - 3, whole + 1):
            changed = script.replace(end, flip + f"sys.exit((0 if kinds[FAULTY] >= RANK else 1) ^ (tries == {wrong}))")
            code, out, err = self.run_script(changed)
            self.assertEqual((code, out.count("try ")), (2, wrong))
            self.assertIn("CHECK is not steady", err)

    def test_a_check_that_hangs_is_ended_with_what_it_started(self):
        with tempfile.TemporaryDirectory() as folder:
            late = Path(folder) / "late"
            child = f"import time, pathlib; time.sleep(3); pathlib.Path({str(late)!r}).touch()"
            began = time.monotonic()
            code, _, err = self.run_script(
                f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])",
                "--timeout", "1")
            self.assertEqual(code, 2)
            self.assertIn("CHECK took more than 1 seconds with --notes", err)
            if hasattr(find_fault.os, "killpg"):
                self.assertLess(time.monotonic() - began, 3)
                time.sleep(max(0, began + 5 - time.monotonic()))
                self.assertFalse(late.exists(), "the program that CHECK started went on")

    def test_refuses_a_bad_command_line(self):
        for words in ([], ["--timeout", "0", "x"], ["--timeout", "nan", "x"], ["--timeout", "soon", "x"]):
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                find_fault.main(words)
            self.assertEqual(stop.exception.code, 2)

    def test_the_options_of_check_are_its_own(self):
        check = [sys.executable, "-c", "import sys; sys.exit(9 if '--timeout' in sys.argv else 1)"]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            find_fault.main(["--timeout", "60", *check])
        self.assertIn("doesn't show", err.getvalue())
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
            find_fault.main([*check, "--timeout", "3"])
        self.assertIn("CHECK exited 9", err.getvalue())

    def test_stops_if_the_fault_needs_no_step(self):
        code, _, err = self.run_on("app::sum", 0)
        self.assertEqual(code, 2)
        self.assertIn("no function optimized", err)

    def test_stops_if_check_fails_otherwise(self):
        code, _, err = self.run_on(None, 0, status=125)
        self.assertEqual(code, 2)
        self.assertIn("CHECK exited 125", err)


@unittest.skipIf(os.name == "nt", "runs the script of README.md with sh")
class Example(unittest.TestCase):
    """The first check.sh of README.md, with a stand-in for the compiler."""

    def status(self, program, rattle="exit 0"):
        readme = Path(__file__).with_name("README.md").read_text(encoding="utf-8")
        script = re.search(r"^```sh\n(.*?)^```$", readme, re.M | re.S).group(1)
        with tempfile.TemporaryDirectory() as folder:
            for name, body in [("rattle", rattle), ("app", program), ("check.sh", script)]:
                file = Path(folder) / name
                file.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="\n")
                file.chmod(0o755)
            (Path(folder) / "expected.txt").write_text("42\n", encoding="utf-8", newline="\n")
            path = folder + os.pathsep + os.environ["PATH"]
            return subprocess.run(["sh", "./check.sh"], cwd=folder, env=dict(os.environ, PATH=path),
                                  capture_output=True, timeout=60).returncode

    def test_says_whether_the_fault_shows(self):
        self.assertEqual(self.status("echo 42"), 1)
        self.assertEqual(self.status("echo 41"), 0)
        self.assertEqual(self.status("echo 42; exit 139"), 0, "a crash after the right output")
        self.assertEqual(self.status("echo 42", rattle="exit 1"), 125)


class AgreesWithTheCompiler(unittest.TestCase):
    """The compiler can't be run here, so these read what the script takes from its source."""

    def test_kinds_are_the_ranks_of_the_passes(self):
        source = (BACKEND / "passes/optimize/src/worker.rt").read_text(encoding="utf-8")
        ranks = {
            int(rank): name.lower()
            for name, rank in re.findall(r"Pass::(\w+)(?:\(_\))? => (\d+),", source)
        }
        self.assertEqual(ranks, dict(enumerate(find_fault.KINDS[1:], start=2)))

    def test_hashes_are_as_many(self):
        source = (BACKEND / "passes/optimize/src/heuristics/budget.rt").read_text(encoding="utf-8")
        shifts = re.findall(r"to_bits\(\) >> (\d+)", source)
        self.assertEqual({1 << (64 - int(shift)) for shift in shifts}, {find_fault.HASHES})

    def test_the_note_is_worded_as_the_script_reads_it(self):
        fallbacks = (BACKEND / "build/src/fallbacks.rt").read_text(encoding="utf-8")
        self.assertIn('pass: "--opt-functions",', fallbacks)
        self.assertIn("add(named.name(), Loss::PartlySimplified, LAST_UNDER_LIMIT, out);", fallbacks)
        notes = (BACKEND / "fallback/src/lib.rt").read_text(encoding="utf-8")
        self.assertIn('Loss::PartlySimplified => String::from("is simplified only in part"),', notes)
        self.assertIn('"`{}` {loss} ({}: {})",', notes)

    def test_each_note_on_a_second_try_is_known(self):
        source = (ROOT / "rattle/compiler/cli/rattle/src/notes.rt").read_text(encoding="utf-8")
        body = source[source.index("fn loss("):]
        notes = re.findall(r'GivenUp::\w+ =>\s*"([^"]+)"', body)
        self.assertEqual(len(notes), body.count("GivenUp::"))
        for note in notes:
            self.assertRegex(f"note: {note}: a cause", find_fault.RETRY)
        # `--no-fallback` fails with a message of its own, and built nothing with less.
        self.assertNotRegex("error: the first try failed, and `--no-fallback` allows no other: x", find_fault.RETRY)


if __name__ == "__main__":
    unittest.main()
