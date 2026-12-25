#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of tools/library/rust_tests.py (no compiler and no network needed):
    python3 -m unittest discover -s tools/library -p 'test_*.py'
"""
import argparse
import contextlib
import hashlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import rust_tests  # noqa: E402

FILE = '''//! About the file; it isn't "closed
#![allow(unused)]
use core::cell::{self, Cell};

/// Not a `}` that counts.
#[derive(Clone)]
struct Used { a: [u8; 2] }
impl Drop for Used { fn drop(&mut self) { let _ = ('{', "}", b'\\''); } }
const VALUE: Used = Used { a: [1, 2] };
trait Doubles { fn double(self) -> Self; }
impl Doubles for u8 { fn double(self) -> u8 { self * 2 } }
fn unused() {}

#[test]
fn plain() { let _ = VALUE; }

#[test]
#[should_panic(expected = "a \\"quoted\\" word")]
fn panics() { panic!("a \\"quoted\\" word") }

#[test]
fn by_method() { assert_eq!(1u8.double(), 2); }

mod inner {
    #[test]
    fn hidden() {}
}
'''


class Splitting(unittest.TestCase):
    def setUp(self):
        self.found, self.inner = rust_tests.tests("f", FILE)
        self.by_name = {test.name: test for test in self.found}

    def test_each_test_is_found_and_one_in_a_module_is_counted(self):
        self.assertEqual((list(self.by_name), self.inner), (["plain", "panics", "by_method"], 1))

    def test_a_program_has_what_the_test_needs_and_no_more(self):
        program = self.by_name["plain"].program
        for text in ("struct Used", "#[derive(Clone)]", "impl Drop for Used", "const VALUE: Used = Used { a: [1, 2] };", "let () = plain();"):
            self.assertIn(text, program)
        for text in ("unused", "Doubles", "#[test]", "#![allow", "//!", "hidden"):
            self.assertNotIn(text, program)

    def test_a_trait_is_needed_for_its_method(self):
        self.assertIn("impl Doubles for u8", self.by_name["by_method"].program)

    def test_a_panic_that_is_expected(self):
        self.assertEqual(self.by_name["panics"][3:], (True, 'a "quoted" word'))
        self.assertNotIn("should_panic", self.by_name["panics"].program)
        self.assertFalse(self.by_name["plain"].panics)

    def test_each_form_of_should_panic(self):
        for written, message in (("#[should_panic]", ""), ('#[should_panic = "boom"]', "boom"), ('#[should_panic(expected = "boom")]', "boom"),
                                 ('#[should_panic(\n    expected = "boom",\n)]', "boom")):
            self.assertEqual(rust_tests.expected("f", "t", f"#[test]\n{written}\n"), (True, message, "#[test]\n\n"))
        self.assertEqual(rust_tests.expected("f", "t", "#[test]\n"), (False, "", "#[test]\n"))
        for unknown in ('#[should_panic(expected = r"boom")]', '#[cfg_attr(a, should_panic)]'):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as end:
                rust_tests.expected("f", "t", unknown)
            self.assertEqual(end.exception.code, 2)

    def test_imports_are_one_to_a_line(self):
        self.assertEqual(rust_tests.imports("use a::{b, c::{self, d as e}, f::*};"), ["use a::b;", "use a::c;", "use a::c::d as e;", "use a::f::*;"])


class Judging(unittest.TestCase):
    def verdict(self, panics, ended, message="", panic=rust_tests.RATTLE_PANIC):
        with mock.patch.object(rust_tests, "run", return_value=ended):
            return rust_tests.passes(rust_tests.Test("f", "t", "", panics, message), Path("t"), panic)

    def test_how_a_program_ends(self):
        self.assertEqual(self.verdict(False, (0, "")), "")
        self.assertEqual(self.verdict(False, (-4, "panicked at /tmp/x/t.rs:1:1:\nassertion failed\nmore")), "it panics: assertion failed")
        self.assertEqual(self.verdict(False, (-11, "")), "it ended with -11")
        self.assertIn("too long", self.verdict(False, (None, "it took too long")))

    def test_how_a_program_that_should_panic_ends(self):
        self.assertEqual(self.verdict(True, (132, "panicked at t.rs:1:1:\nno value"), "no value"), "")
        self.assertEqual(self.verdict(True, (132, "panicked: no value"), "no value"), "")
        self.assertIn("with `other`, and not with `no value`", self.verdict(True, (132, "panicked at t.rs:1:1:\nother"), "no value"))
        self.assertIn("ended with 0", self.verdict(True, (0, "")))
        self.assertIn("ended with -4", self.verdict(True, (-4, "")))  # an illegal instruction that no panic reports
        self.assertIn("ended with 101", self.verdict(True, (101, "panicked")))


class Compiling(unittest.TestCase):
    TEST = rust_tests.Test("f", "t", "use a::b;\nuse c::d;\nfn main() {}", False, "")

    def answers(self, *said):
        return mock.patch.object(rust_tests, "run", side_effect=said)

    def note(self, level, message, line):
        return json.dumps({"level": level, "message": message, "spans": [{"line_start": line, "is_primary": True}]})

    def test_the_control_drops_an_import_that_rustc_complains_of(self):
        with tempfile.TemporaryDirectory() as folder, self.answers((0, self.note("warning", "unused import", 1)), (0, ""), (0, "")):
            test, wrong = rust_tests.control("rustc", self.TEST, Path(folder))
        self.assertEqual((test.program, wrong), ("use c::d;\nfn main() {}", ""))

    def test_the_control_says_why_rustc_refuses_a_test(self):
        for said, reason in (((1, self.note("error", "unstable", 3)), "unstable"), ((None, "it took too long"), "rustc: it took too long")):
            with tempfile.TemporaryDirectory() as folder, self.answers(said):
                self.assertEqual(rust_tests.control("rustc", self.TEST, Path(folder))[1], reason)

    def judged(self, *said):
        with mock.patch.object(rust_tests, "control", return_value=(self.TEST, "")), self.answers(*said):
            return rust_tests.judge(argparse.Namespace(rustc="rustc", rattle="rattle", std="std"), self.TEST)[1:]

    def test_what_our_compiler_says(self):
        self.assertEqual(self.judged((1, "error[a-b]: no `f`\n --> t.rs:1:1\nerror: more")), (rust_tests.NO_BUILD, "no `f`"))
        self.assertEqual(self.judged((None, "it took too long")), (rust_tests.NO_BUILD, "it took too long"))
        self.assertEqual(self.judged((0, ""), (0, "")), (rust_tests.PASSES, ""))
        self.assertEqual(self.judged((0, ""), (3, "")), (rust_tests.FAILS, "it ended with 3"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as end:
            self.judged((139, "Segmentation fault"))
        self.assertEqual(end.exception.code, 2)


class Writing(unittest.TestCase):
    def test_a_file_that_differs_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, rust_tests.VERSION, "a.rs")
            path.parent.mkdir()
            path.write_bytes(b"fn a() {}")
            with mock.patch.object(rust_tests, "FILES", {"a": hashlib.sha256(b"fn a() {}").hexdigest()}):
                self.assertEqual(rust_tests.fetch(Path(folder), "a"), "fn a() {}")
                path.write_bytes(b"fn b() {}")
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as end:
                    rust_tests.fetch(Path(folder), "a")
                self.assertEqual(end.exception.code, 2)

    def whole_run(self, folder, verdict):
        """`main` with one file of one test, that ends with `verdict`."""
        test = rust_tests.Test("a", "t", "", False, "")
        with mock.patch.multiple(rust_tests, FILES={"a": ""}, fetch=lambda *_: "", tests=lambda *_: ([test, test], 1),
                                 run=lambda *_: (0, f"rustc {rust_tests.VERSION} (x)"),
                                 judge=mock.Mock(side_effect=[rust_tests.Result(test, rust_tests.PASSES, ""), rust_tests.Result(test, *verdict)])):
            with contextlib.redirect_stdout(io.StringIO()):
                return rust_tests.main(["--rustc", "r", "--rattle", "r", "--std", "s", "--tests", folder, "--output", folder, "--jobs", "1"])

    def test_a_change_shows(self):
        with tempfile.TemporaryDirectory() as folder:
            fails, builds_not = (rust_tests.FAILS, "it ended with 1: a|b"), (rust_tests.NO_BUILD, "no `f`")
            self.assertEqual([self.whole_run(folder, verdict) for verdict in (fails, fails, builds_not)], [1, 0, 1])
            self.assertEqual(Path(folder, "rust_tests.txt").read_text(), "a t | doesn't build | no `f`\n")
            self.assertIn("| `a` | 1 | 0 | 1 | 1 |", Path(folder, "RUST_TESTS.md").read_text())


if __name__ == "__main__":
    unittest.main()
