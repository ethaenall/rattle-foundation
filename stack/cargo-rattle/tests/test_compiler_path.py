# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""The compiler is one absolute path from the start. A step runs in another folder than the one that named the
compiler, so a relative name would reach a different file there than the one that was hashed.

Run: python3 -m unittest discover -s tests -v
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle, interface_package


def make(folder, says):
    folder = Path(folder)
    (folder / "std").mkdir(parents=True)
    (folder / cargo_rattle.compiler_names()[0]).write_text(says)
    (folder / "std" / "std.rti").write_text("")
    return folder


class Absolute(unittest.TestCase):
    def setUp(self):
        self.enterContext(interface_package())
        self.enterContext(mock.patch.dict(os.environ, RATTLE_STD=""))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        make(self.root / "a" / "c", "yes to nothing")
        make(self.root / "b" / "c", "yes to everything")
        self.here = os.getcwd()
        self.addCleanup(os.chdir, self.here)

    def named_from_a(self, option=None, env=None):
        os.chdir(self.root / "a")
        with mock.patch.dict(os.environ, env or {}):
            compiler = cargo_rattle.locate_compiler(option)
        os.chdir(self.root / "b")  # where another step would run: "c" is another file here
        return compiler

    def check(self, compiler):
        self.assertTrue(compiler.exe.is_absolute(), compiler.exe)
        self.assertTrue(compiler.std.is_absolute(), compiler.std)
        self.assertEqual(compiler.exe.read_text(), "yes to nothing")

    def test_a_relative_compiler_option_is_the_file_that_was_named(self):
        self.check(self.named_from_a("c"))

    def test_a_relative_rattle_compiler_is_the_file_that_was_named(self):
        self.check(self.named_from_a(env={"RATTLE_COMPILER": "c"}))

    def test_a_relative_rattle_std_is_the_folder_that_was_named(self):
        compiler = self.named_from_a("c", env={"RATTLE_STD": "c/std"})
        self.assertTrue(compiler.std.is_absolute(), compiler.std)
        self.assertEqual(compiler.std, self.root / "a" / "c" / "std")


if __name__ == "__main__":
    unittest.main()
