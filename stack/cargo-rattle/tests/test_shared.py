# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `build --lib --shared`: a library is linked into a shared object that other code loads,
as `rattle_exports` and `rattle_join` do under Bazel.

The compiler and the C compiler are stand-ins, as in test_libc_image.py. The real compiler runs the same
steps in rattle/examples/from-rust/test_from_rust.py.

Run: python3 -m unittest discover -s tests -v
"""

import os
import unittest
from pathlib import Path

from test_build import STD, Base, write
from test_libc_image import ForeignBase


class Shared(ForeignBase):
    def library(self, name="tiny"):
        code, _, err = self.run_in(self.work, "new", name, "--lib")
        self.assertEqual(code, 0, err)
        return self.work / name

    def test_a_library_is_linked_into_a_shared_object(self):
        folder = self.library()
        code, _, err = self.build(folder, "--lib", "--shared")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.tools(), ["interface", "bodies", "object", "imports", "cc", "link"])
        self.assertTrue((folder / "target/debug/libtiny.so").is_file())
        self.assertIn("Linking `tiny` as a shared object through cc", err)
        self.assertEqual(err.count("nothing was proved"), 1)
        self.assertIn("note: no verdict covers `target/debug/libtiny.so`", err)
        self.assertIn("a call that breaks a `requires` is not refused", err)

    def test_unchecked_and_checked_are_two_builds_and_the_note_says_which_one_it_is(self):
        folder = self.library()
        code, _, err = self.build(folder, "--lib", "--shared", "--unchecked")
        self.assertEqual(code, 0, err)
        self.assertNotIn("--checks", self.fake.commands("bodies")[-1])
        self.assertIn("no check of an index, a sum, a division or a shift", err)
        code, _, err = self.build(folder, "--lib", "--shared")  # the file of the build above is not this one
        self.assertEqual(code, 0, err)
        self.assertIn("--checks", self.fake.commands("bodies")[-1])
        self.assertEqual(self.fake.tools()[-3:], ["imports", "cc", "link"])
        self.assertIn("the library's code checks each index, sum, division and shift as it runs", err)
        self.assertNotIn("no check of", err)

    def test_the_c_compiler_makes_a_shared_object_that_stays_loaded(self):
        folder = self.library()
        self.build(folder, "--shared")
        (cc,) = [c for c, _ in self.fake.calls if Path(c[0]).name == "cc"]
        out = folder / "target/debug"
        self.assertEqual(cc, [str(self.bin / "cc"), "-shared", "-fPIC", "-Wl,-z,nodelete", "-o",
                              str(out / ".tiny.shared.image.so"), str(out / ".tiny.shared.imports.o"),
                              "-lc"])

    def test_link_takes_the_image_the_librarys_object_and_the_standard_librarys(self):
        folder = self.library()
        self.build(folder, "--shared")
        (link,) = self.fake.commands("link")
        out = folder / "target/debug"
        self.assertEqual(link[:3], [str(self.compiler / "rattle"), "link", "--unproved"])
        self.assertEqual(link[link.index("--image") + 1], str(out / ".tiny.shared.image.so"))
        self.assertEqual(link[link.index("--crate-name") + 1], "tiny")
        objects = link[link.index("--output") + 2:]
        self.assertEqual(objects, [str(out / "tiny.rto")] + [str(self.compiler / "std" / (lib + ".rts"))
                                                             for lib in STD])

    def test_nothing_but_the_shared_object_is_left_in_target(self):
        folder = self.library()
        self.build(folder, "--shared")
        left = sorted(p.name for p in (folder / "target/debug").iterdir())
        self.assertIn("libtiny.so", left)
        self.assertEqual([n for n in left if n.startswith(".") and n != ".fingerprint"], [])

    def test_without_shared_nothing_is_linked(self):
        folder = self.library()
        self.build(folder)
        self.assertEqual(self.fake.tools(), ["interface", "bodies", "object"])
        self.assertFalse((folder / "target/debug/libtiny.so").exists())

    def test_a_second_build_changes_nothing_and_runs_nothing(self):
        folder = self.library()
        self.build(folder, "--shared")
        self.fake.calls.clear()
        code, _, err = self.build(folder, "--shared")
        self.assertEqual((code, self.fake.calls), (0, []), err)

    def test_a_second_build_says_again_what_the_shared_object_does_not_promise(self):
        folder = self.library()
        for more in ((), ("--unchecked",)):
            with self.subTest(more):
                first, second = (self.build(folder, "--shared", *more)[2] for _ in range(2))
                note = next(line for line in first.splitlines() if line.startswith("note: no verdict covers"))
                self.assertIn(note, second.splitlines())

    def test_a_deleted_shared_object_is_made_again_and_a_changed_source_too(self):
        folder = self.library()
        self.build(folder, "--shared")
        (folder / "target/debug/libtiny.so").unlink()
        self.fake.calls.clear()
        code, _, err = self.build(folder, "--shared")
        self.assertEqual(code, 0, err)
        self.assertEqual(self.fake.tools()[-3:], ["imports", "cc", "link"])
        write(folder / "src/lib.rt", "pub fn f() {}\n")
        self.fake.calls.clear()
        self.build(folder, "--shared")
        self.assertEqual(self.fake.tools(), ["interface", "bodies", "object", "imports", "cc", "link"])

    def test_a_release_build_links_the_o3_objects(self):
        folder = self.library()
        code, _, err = self.build(folder, "--shared", "--release")
        self.assertEqual(code, 0, err)
        self.assertIn("-O3", self.fake.commands("object")[-1])
        self.assertTrue((folder / "target/release/libtiny.so").is_file())

    def test_a_package_with_no_library_is_refused_and_nothing_is_built(self):
        folder = self.project()
        code, _, err = self.build(folder, "--shared")
        self.assertEqual(code, 1)
        self.assertIn("--shared makes a shared object of a library, and this package has none", err)
        self.assertEqual(self.fake.calls, [])

    def test_without_a_c_compiler_the_message_says_what_is_missing(self):
        folder = self.library()
        os.environ["PATH"] = str(self.tmp / "empty")
        code, _, err = self.build(folder, "--shared")
        self.assertEqual(code, 101, err)
        self.assertIn("--shared needs a C compiler (`cc`, `gcc` or `clang`)", err)
        self.assertIn("apt install gcc", err)
        self.assertFalse((folder / "target/debug/libtiny.so").exists())

    def test_a_failing_link_leaves_no_half_file_and_says_which_library(self):
        folder = self.library()
        self.fake.cc_status, self.fake.cc_err = 1, "ld: cannot find -lc\n"
        code, _, err = self.build(folder, "--shared")
        self.assertEqual(code, 101, err)
        self.assertIn("could not make a shared object of `tiny` and libc", err)
        self.assertIn("could not compile `tiny`", err)
        left = sorted(p.name for p in (folder / "target/debug").iterdir())
        self.assertNotIn("libtiny.so", left)
        self.assertEqual([n for n in left if n.startswith(".") and n != ".fingerprint"], [])


class OnWindows(ForeignBase):
    windows = True

    def test_windows_is_refused_with_the_reason(self):
        code, _, err = self.run_in(self.work, "new", "tiny", "--lib")
        folder = self.work / "tiny"
        code, _, err = self.build(folder, "--shared")
        self.assertEqual(code, 101, err)
        self.assertIn("--shared needs an image, and `cargo rattle` makes none for Windows yet", err)


if __name__ == "__main__":
    unittest.main()
