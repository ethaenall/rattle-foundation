# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""What a build takes the compiler to be: its content, not its path, size and time.

A compiler package is reproducible, so its files have fixed times, and an install that keeps the path of
the last one keeps its size too. The key of a build holds the SHA-256 of `rattle` and of `std/std.rti` and the
line that `rattle --version` prints (version and commit), and the sums are kept in the user's folder, so that a
start does not read the compiler again.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle
from test_build import Base, POSIX, write


def same_size_and_time(path, data):
    """PATH holds DATA (of the length that it had), with the modification time that it had."""
    was = Path(path).stat()
    assert len(data) == was.st_size, (len(data), was.st_size)
    Path(path).write_bytes(data)
    os.utime(path, ns=(was.st_atime_ns, was.st_mtime_ns))
    assert Path(path).stat().st_mtime_ns == was.st_mtime_ns


class Identity(Base):
    def setUp(self):
        super().setUp()
        self.exe = self.compiler / cargo_rattle.compiler_names()[0]
        self.rti = self.compiler / "std" / "std.rti"
        self.folder = self.project()

    def built(self):
        return len(self.fake.commands("build"))

    def test_a_compiler_of_the_same_path_size_and_time_but_other_bytes_builds_again(self):
        self.build(self.folder)
        self.build(self.folder)
        self.assertEqual(self.built(), 1)
        same_size_and_time(self.exe, b"not a compilex")
        self.build(self.folder)
        self.assertEqual(self.built(), 2)
        same_size_and_time(self.exe, b"not a compiler")  # and back: the first one again
        self.build(self.folder)
        self.assertEqual(self.built(), 3)

    def test_a_library_of_the_same_path_size_and_time_but_other_bytes_builds_again(self):
        self.build(self.folder)
        same_size_and_time(self.rti, b"y")
        self.build(self.folder)
        self.assertEqual(self.built(), 2)

    @unittest.skipUnless(POSIX, "the stand-in compiler is a shell script")
    def test_a_compiler_that_tells_another_version_or_commit_builds_again(self):
        self.exe.write_text('#!/bin/sh\nread line < "${0%/*}/said"\necho "$line"\n', encoding="utf-8")
        self.exe.chmod(0o755)
        said = self.compiler / "said"
        said.write_text("rattle 0.1.0 (commit aaaa, target x86_64-linux)\n", encoding="utf-8")
        self.build(self.folder)
        self.build(self.folder)
        self.assertEqual(self.built(), 1)
        said.write_text("rattle 0.1.0 (commit bbbb, target x86_64-linux)\n", encoding="utf-8")
        self.build(self.folder)  # the same bytes of `rattle` and of `std.rti`, and another commit
        self.assertEqual(self.built(), 2)

    def test_the_sums_are_kept_for_an_old_compiler_and_read_anew_when_it_changes(self):
        old = mock.patch.object(cargo_rattle, "_COMPILER_FACTS_AGE_NS", -10**9)  # every file is old
        old.start()
        self.addCleanup(old.stop)
        cargo_rattle._compiler_facts_memory.clear()
        hashed = []
        real = cargo_rattle._hash_file
        with mock.patch.object(cargo_rattle, "_hash_file", lambda p: hashed.append(str(p)) or real(p)):
            self.build(self.folder)
            first = len(hashed)
            self.assertEqual(first, 2, hashed)  # `rattle` and `std.rti`, once
            cargo_rattle._compiler_facts_memory.clear()  # another process
            self.build(self.folder, "--release")
            self.assertEqual(len(hashed), first, "the second start read the compiler again")
            kept = list((Path.home() / ".cache" / "cargo-rattle" / cargo_rattle.COMPILER_FACTS_LEAF).glob("*.json"))
            self.assertEqual(len(kept), 1)
            self.assertEqual(set(json.loads(kept[0].read_text(encoding="utf-8"))["facts"]),
                             {"version", "exe", "std"})
            cargo_rattle._compiler_facts_memory.clear()
            same_size_and_time(self.exe, b"not a compilex")  # its change time moves
            self.build(self.folder, "--release")
            self.assertEqual(len(hashed), first + 2)

    def test_a_young_compiler_is_not_kept(self):
        cargo_rattle._compiler_facts_memory.clear()
        self.build(self.folder)
        self.assertFalse((Path.home() / ".cache" / "cargo-rattle" / cargo_rattle.COMPILER_FACTS_LEAF).exists())
        self.assertEqual(cargo_rattle._compiler_facts_memory, {})


if __name__ == "__main__":
    unittest.main()
