# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for what a Rust programmer meets in the first hour and that needs one more sentence: a build in plain
Rattle that does not check overflow or indexes, a program that ends by a panic or a division by zero, `test`
in a package, a folder with a Cargo.toml and no Rattle.json, a crate from crates.io, and an `overflow_` goal.

Run: python3 -m unittest discover -s tests -v
"""

import json
import unittest
from unittest import mock

from test_build import Base, write
from test_cargo_rattle import cargo_rattle
from test_prove import ProveBase


class SourceDialect(Base):
    def test_a_package_from_new_is_plain(self):
        folder = self.project()
        self.assertEqual(cargo_rattle.source_dialect(folder), "plain")

    def test_the_rust_dialect_attribute_or_a_rs_file_makes_it_rust(self):
        folder = self.project()
        write(folder / "src" / "main.rt", "#![dialect(Rust)]\nfn main() {}\n")
        self.assertEqual(cargo_rattle.source_dialect(folder), "rust")
        other = self.project("other")
        write(other / "src" / "extra.rs", "pub fn f() {}\n")
        self.assertEqual(cargo_rattle.source_dialect(other), "rust")

    def test_no_source_is_neither(self):
        self.assertIsNone(cargo_rattle.source_dialect(self.work / "nothing"))

    def test_the_build_note_comes_for_plain_and_not_for_the_rust_dialect_or_quiet_or_check(self):
        folder = self.project()
        self.assertIn(cargo_rattle.PLAIN_DIALECT_NOTE, self.build(folder)[2])
        self.assertNotIn(cargo_rattle.PLAIN_DIALECT_NOTE, self.build(folder, "-q")[2])
        code, _, err = self.run_in(folder, "check", "--compiler", str(self.compiler))
        self.assertNotIn(cargo_rattle.PLAIN_DIALECT_NOTE, err)
        write(folder / "src" / "main.rt", "#![dialect(Rust)]\nfn main() {}\n")
        self.assertNotIn(cargo_rattle.PLAIN_DIALECT_NOTE, self.build(folder)[2])


class ExitHint(unittest.TestCase):
    def test_a_panic_a_zero_divisor_and_a_wild_index_each_get_a_sentence(self):
        self.assertIn("panics", cargo_rattle.exit_hint(-4))
        self.assertIn("division or remainder by zero", cargo_rattle.exit_hint(-8))
        self.assertIn("index", cargo_rattle.exit_hint(-11))
        self.assertIn("panics", cargo_rattle.exit_hint(0xC000001D))
        self.assertIn("by zero", cargo_rattle.exit_hint(0xC0000094))

    def test_an_ordinary_end_gets_none(self):
        for code in (1, 2, 101, -9, -15, 0xC00000FD):
            self.assertIsNone(cargo_rattle.exit_hint(code), code)


class RunEnd(Base):
    def test_run_explains_a_signal(self):
        folder = self.project()
        self.build(folder)

        class Done:
            def wait(self):
                return -4

        real = cargo_rattle.subprocess.Popen

        def start(argv, **options):
            """The program (started without options) ends by the signal; the compiler, asked for its version, runs."""
            return real(argv, **options) if options else Done()

        # No age is old enough here, so that the version is asked for in each run and not only on a slow machine.
        with mock.patch.object(cargo_rattle, "_COMPILER_FACTS_AGE_NS", 1 << 62), \
                mock.patch.object(cargo_rattle.subprocess, "Popen", start):
            code, _, err = self.run_in(folder, "run", "--compiler", str(self.compiler))
        self.assertIn("(signal: 4, SIGILL)", err)
        self.assertIn("starts with `panicked`", err)
        self.assertGreater(err.index("starts with `panicked`"), err.index("didn't exit successfully"))


class TestCommand(Base):
    def test_in_a_package_it_says_what_is_missing_and_what_to_do_instead(self):
        folder = self.project()
        code, _, err = self.run_in(folder, "test")
        self.assertEqual(code, 1)
        self.assertIn("runs the tests of a Bazel module, and this package has none", err)
        self.assertIn("`cargo rattle prove` proves them", err)
        self.assertIn("`cargo rattle run`", err)

    def test_outside_a_package_the_old_sentence_stays(self):
        code, _, err = self.run_in(self.work, "test")
        self.assertEqual(code, 1)
        self.assertIn("no MODULE.bazel in", err)
        self.assertNotIn("this package has none", err)


class CargoFolder(Base):
    def test_a_folder_with_a_cargo_toml_is_sent_to_init(self):
        write(self.work / "app" / "Cargo.toml", '[package]\nname = "app"\n')
        for command in ("run", "build", "check", "prove"):
            with self.subTest(command=command):
                code, _, err = self.run_in(self.work / "app", command)
                self.assertEqual(code, 1)
                self.assertIn("has a Cargo.toml", err)
                self.assertIn("cargo rattle init", err)

    def test_a_folder_with_neither_keeps_the_old_sentence(self):
        (self.work / "plain").mkdir()
        code, _, err = self.run_in(self.work / "plain", "run")
        self.assertEqual(code, 1)
        self.assertIn("`cargo rattle new NAME` starts a package", err)
        self.assertNotIn("Cargo.toml", err)

    def test_init_says_what_it_does_not_take_over(self):
        write(self.work / "app" / "Cargo.toml", '[package]\nname = "calc"\nedition = "2021"\n')
        write(self.work / "app" / "src" / "main.rs", "fn main() {}\n")
        code, _, err = self.run_in(self.work / "app", "init")
        self.assertEqual(code, 0, err)
        self.assertIn("Cargo.toml is not read: the package is named `app` after its folder", err)
        self.assertIn("cargo-rattle search NAME --index maraca", err)
        self.assertNotIn("there is no package index", err)
        self.assertIn("crates.io", err)

    def test_init_in_a_folder_without_one_says_nothing_of_it(self):
        (self.work / "bare").mkdir()
        code, _, err = self.run_in(self.work / "bare", "init")
        self.assertEqual(code, 0, err)
        self.assertNotIn("Cargo.toml", err)


class CratesIo(Base):
    def refuse(self, folder):
        def compiler(cmd, cwd, *rest):
            if cmd[1] in ("bodies", "build", "interface"):
                return 1, "", "error: nothing named `rand` is in scope\n --> src/main.rt:1:5\n"
            return self.fake(cmd, cwd, *rest)
        with mock.patch.object(cargo_rattle, "run_compiler", compiler):
            return self.build(folder)

    def test_a_listed_dependency_that_is_not_in_scope_gets_one_line(self):
        folder = self.project()
        write(folder / "Cargo.toml", '[package]\nname = "x"\n[dependencies]\nrand = "0.8"\nserde-json = "1"\n')
        code, _, err = self.refuse(folder)
        self.assertEqual(code, 101)
        self.assertIn("help: `rand` is listed in Cargo.toml, which Rattle does not read", err)
        self.assertIn("cargo-rattle search NAME --index maraca", err)
        self.assertNotIn("there is no package index", err)
        self.assertGreater(err.index("help: `rand`"), err.index("could not compile"))

    def test_a_name_that_is_not_a_dependency_gets_none(self):
        folder = self.project()
        write(folder / "Cargo.toml", '[package]\nname = "x"\n[dependencies]\nserde = "1"\n')
        self.assertNotIn("help:", self.refuse(folder)[2])
        other = self.project("none")
        self.assertNotIn("help:", self.refuse(other)[2])

    def test_dependency_names_read_dashes_as_underscores_and_every_table(self):
        write(self.work / "Cargo.toml",
              '[dependencies]\nserde-json = "1"\n[dev-dependencies.tempfile]\nversion = "3"\n[build-dependencies]\ncc = "1"\n')
        self.assertEqual(cargo_rattle.cargo_dependency_names(self.work), {"serde_json", "tempfile", "cc"})
        write(self.work / "Cargo.toml", "this is not toml [")
        self.assertEqual(cargo_rattle.cargo_dependency_names(self.work), set())


class OverflowGoal(ProveBase):
    LINES = ("error: `double` has goals that its tactic doesn't prove\n"
             "    goal overflow_mul-result, line 1 : (args.x * 2) < (2 ^ 32)\n")

    def refused(self, source):
        folder = self.package(self.work / "p", {"sift": ("lib", ["std"], {})})
        write(folder / "src" / "lib.rt", source)

        def fail(command, cwd, env, what):
            if command[1] == "theorem":
                return 1, "", self.LINES
            self.exec(command, cwd, env, what)
            return 0, "", ""
        with mock.patch.object(cargo_rattle, "_prove_exec", fail):
            return self.prove(folder)

    def test_plain_rattle_is_told_about_requires_and_the_rust_dialect(self):
        code, _, err = self.refused("fn double(x: u32) -> u32 { x * 2 }\n")
        self.assertEqual(code, 101, err)
        self.assertIn("help: a goal that starts `overflow_` or `in_bounds-`", err)
        self.assertIn("#![dialect(Rust)]", err)

    def test_the_rust_dialect_gets_no_such_line(self):
        code, _, err = self.refused("#![dialect(Rust)]\nfn double(x: u32) -> u32 { x * 2 }\n")
        self.assertNotIn("starts `overflow_`", err)


if __name__ == "__main__":
    unittest.main()
