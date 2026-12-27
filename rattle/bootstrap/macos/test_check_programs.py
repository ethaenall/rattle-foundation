#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What check_programs.py decides without a compiler."""
from pathlib import Path
import tempfile
from tempfile import TemporaryDirectory
from unittest import mock
import unittest
from unittest.mock import patch

import check_programs


class GeneratedRoots(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        patcher = patch.object(check_programs, "RATTLE", self.root)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.builder = check_programs.Builder(Path(__file__), self.root, 1)

    def files(self, outputs):
        folder = self.root / "compiler/source-hash"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "BUILD.bazel").write_text(
            f'genrule(name="source", outs={outputs!r}, cmd="exit 1")\n'
            'rattle_library(name="hash", srcs=["source"], root="source")\n')
        crate = self.builder.graph.crate("//compiler/source-hash:hash")
        return self.builder.files(crate, False, [])

    def test_a_generated_root_uses_the_output_of_the_rule(self):
        file = self.root / "build/compiler/source-hash/src/lib.rt"
        file.parent.mkdir(parents=True)
        file.write_text("first")
        found, key = self.files(["src/lib.rt"])
        self.assertEqual(found, file)
        file.write_text("second")
        crate = self.builder.graph.crate("//compiler/source-hash:hash")
        self.assertNotEqual(self.builder.files(crate, False, [])[1], key)

    def test_the_cache_key_names_the_selected_output(self):
        folder = self.root / "build/compiler/source-hash/src"
        folder.mkdir(parents=True)
        (folder / "lib.rt").write_text("first")
        (folder / "other.rt").write_text("second")
        _, key = self.files(["src/lib.rt"])
        self.builder = check_programs.Builder(Path(__file__), self.root, 1)
        self.assertNotEqual(self.files(["src/other.rt"])[1], key)

    def test_the_cache_key_names_the_target(self):
        file = self.root / "build/compiler/source-hash/src/lib.rt"
        file.parent.mkdir(parents=True)
        file.write_text("same")
        _, key = self.files(["src/lib.rt"])
        with patch.object(check_programs, "TARGET", "x86_64-linux"):
            self.assertNotEqual(self.files(["src/lib.rt"])[1], key)

    def test_the_rule_does_not_supply_a_missing_file(self):
        with self.assertRaises(check_programs.Unsupported):
            self.files(["src/lib.rt"])

    def test_two_outputs_do_not_pick_a_root(self):
        file = self.root / "build/compiler/source-hash/src/lib.rt"
        file.parent.mkdir(parents=True)
        file.write_text("first")
        (file.parent.parent / "source").write_text("stale")
        with self.assertRaises(check_programs.Unsupported):
            self.files(["src/lib.rt", "src/other.rt"])


class Exceptions(unittest.TestCase):
    LARGE = ("//tests/arrays/large:large_test", "//tests/arrays/large:large.baseline_test")

    def test_the_large_image_is_excepted_before_macos_27_only(self):
        for name in self.LARGE:
            self.assertIn("0x180000000", check_programs.reason_against(name, "15.8.3"))
            self.assertIsNone(check_programs.reason_against(name, "27.0.1"))
            self.assertIsNone(check_programs.reason_against(name, ""))

    def test_a_plain_entry_holds_on_every_version(self):
        name = "//library/std/tests/system/signals:signals_test"
        for version in ("15.8.3", "27.0.1", ""):
            self.assertEqual(check_programs.reason_against(name, version), "macOS has no signalfd")


class Verdicts(unittest.TestCase):
    def test_a_limit_that_an_option_sets_ends_with_3(self):
        limit = b"error: this needs more than `--max-macro-depth` allows\n"
        search = b"error: an associated type is too large for `--search-depth`\n"
        for message in (limit, search, b"error: x\n" + limit):
            self.assertEqual(check_programs.errors_status(message), 3)
        for message in (b"error: nothing named `x`\n", b"error: pass `--max-macro-depth`\n"):
            self.assertEqual(check_programs.errors_status(message), 1)

    def test_the_first_line_that_differs_is_named(self):
        self.assertEqual(check_programs.first_difference(b"a\nb\nc", b"a\nx\nc"), "line 2 is b'b', not b'x'")
        self.assertEqual(check_programs.first_difference(b"a", b"a\nb"), "line 2 is None, not b'b'")

    def test_a_file_for_the_mac_stands_in_for_the_expected_output(self):
        with TemporaryDirectory() as folder, mock.patch.object(check_programs, "RATTLE", Path(folder)):
            place = Path(folder) / "tests/a"
            place.mkdir(parents=True)
            (place / "x.stdout").write_bytes(b"36")
            given = {"output": "x.stdout"}
            self.assertEqual(check_programs.expected_output(given, "tests/a"), b"36")
            (place / "x.arm64-macos.stdout").write_bytes(b"63")
            self.assertEqual(check_programs.expected_output(given, "tests/a"), b"63")
            (place / "x.arm64-macos.stdout").write_bytes(b"36")
            with self.assertRaises(check_programs.Failure):
                check_programs.expected_output(given, "tests/a")
        self.assertEqual(check_programs.expected_output({}, "tests/a"), b"")


if __name__ == "__main__":
    unittest.main()
