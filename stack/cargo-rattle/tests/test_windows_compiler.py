# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""What doc tests, `bench` and `fuzz` have to know about Windows: the compiler is `rattle.exe`,
and a panic ends a program with the exception code of an illegal instruction.

The system and the runs are stood in for, so these run everywhere.

Run: python3 -m unittest discover -s tests -v
"""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle, interface_package

PANIC = 0xC000001D  # STATUS_ILLEGAL_INSTRUCTION, as `subprocess` reports it on Windows


class Compiler(unittest.TestCase):
    def test_a_windows_compiler_package_is_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp).resolve()
            (folder / "std").mkdir()
            (folder / "std" / "std.rti").write_bytes(b"")
            (folder / "rattle.exe").write_bytes(b"")
            with interface_package(windows=True):
                self.assertEqual(cargo_rattle.find_compiler(str(folder)), folder)


    def test_a_build_for_windows_names_the_target_and_the_baseline_generator(self):
        with interface_package(windows=True):
            command = cargo_rattle.app_command(Path("c"), {}, [], Path("main.rt"), Path("a.bin"))
        self.assertEqual(command[1:6],
                         ["build", "--unproved", "--baseline", "--target", "x86_64-windows"])


class Panic(unittest.TestCase):
    def test_fuzz_calls_it_a_panic(self):
        self.assertEqual(cargo_rattle.fuzz_kind(PANIC), "panic")

    def test_bench_says_that_the_benchmark_panicked(self):
        self.assertIn("panicked", cargo_rattle._run_failure("speed", PANIC, ""))

    def test_a_should_panic_doc_test_passes(self):
        test = mock.Mock(crate="tiny", flags={"should_panic"}, code="panic!();")
        crates = {"tiny": (Path("lib.rt"), [])}
        done = [subprocess.CompletedProcess([], 0, ""), subprocess.CompletedProcess([], PANIC, "")]
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cargo_rattle.subprocess, "run", side_effect=done):
                verdict = cargo_rattle.run_doc_test(test, Path(tmp), crates, Path(tmp), 0)
        self.assertEqual(verdict, ("ok", ""))


if __name__ == "__main__":
    unittest.main()
