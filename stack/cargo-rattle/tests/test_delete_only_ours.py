# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`clean` and `prove` delete only what cargo rattle made. A folder that the person names with --target-dir is
theirs: if it holds anything of another kind, nothing is deleted and the command says which entry is not ours.

Run: python3 -m unittest discover -s tests -v
"""

import shutil
import unittest

import test_prove
from test_build import write


class Only(test_prove.ProveBase):
    def setUp(self):
        super().setUp()
        self.folder = self.package(self.work / "p", {"p": ("bin", ["std"], {})}, name="p")
        self.mine = self.tmp / "mine"
        write(self.mine / "precious.txt", "mine")
        write(self.mine / "sub/p2.txt", "mine too")

    def untouched(self, err):
        self.assertEqual((self.mine / "precious.txt").read_text(), "mine", err)
        self.assertEqual((self.mine / "sub/p2.txt").read_text(), "mine too", err)

    def test_clean_of_a_named_folder_with_a_file_of_the_person_deletes_nothing(self):
        status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
        self.assertEqual(status, 1, out + err)
        self.assertIn("precious.txt", err)
        self.assertNotIn("Traceback", err)
        self.untouched(err)

    def test_clean_of_a_named_folder_with_only_our_entries_still_cleans_it(self):
        (self.mine / "precious.txt").unlink()
        (self.mine / "sub/p2.txt").unlink()
        (self.mine / "sub").rmdir()
        write(self.mine / "debug/.fingerprint/x", "1")
        write(self.mine / "prove/record.json", "{}")
        write(self.mine / "prove.lock", "")
        (self.mine / "release").mkdir()  # an empty folder may go
        status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
        self.assertEqual(status, 0, out + err)
        self.assertFalse((self.mine / "debug").exists())

    def test_a_debug_folder_of_the_person_without_our_sign_is_not_deleted(self):
        for name in ("(only)", "(beside ours)"):
            with self.subTest(name):
                (self.mine / "precious.txt").unlink(missing_ok=True)
                write(self.mine / "debug/mine.txt", "mine")
                if name == "(beside ours)":
                    write(self.mine / "release/.fingerprint/x", "1")
                status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
                self.assertEqual(status, 1, out + err)
                self.assertIn("debug", err)
                self.assertEqual((self.mine / "debug/mine.txt").read_text(), "mine", err)
                self.assertTrue((self.mine / "release/.fingerprint/x").exists() or name == "(only)", err)

    def test_what_every_release_writes_has_the_sign(self):
        """preview 1 to 3 write `.fingerprint` in check, debug and release, and record.json in prove."""
        for name in ("check", "debug", "release"):
            write(self.mine / name / ".fingerprint/a", "1")
            write(self.mine / name / "a", "1")
        write(self.mine / "prove/in/a/x", "1")
        write(self.mine / "prove/crates/a/x", "1")
        (self.mine / "precious.txt").unlink()
        (self.mine / "sub/p2.txt").unlink()
        (self.mine / "sub").rmdir()
        status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
        self.assertEqual(status, 0, out + err)

    def test_clean_release_of_a_named_folder_with_a_release_folder_of_the_person_deletes_nothing(self):
        write(self.mine / "release/precious.txt", "mine")
        status, out, err = self.run_in(self.folder, "clean", "--release", "--target-dir", str(self.mine))
        self.assertEqual(status, 1, out + err)
        self.assertEqual((self.mine / "release/precious.txt").read_text(), "mine", err)

    def test_prove_with_a_prove_folder_of_the_person_deletes_nothing(self):
        write(self.mine / "prove/precious.txt", "mine")
        status, out, err = self.run_in(self.folder, "prove", "--compiler", str(self.compiler),
                                       "--target-dir", str(self.mine))
        self.assertEqual(status, 1, out + err)
        self.assertIn("precious.txt", err)
        self.assertEqual((self.mine / "prove/precious.txt").read_text(), "mine", err)
        self.assertEqual(self.exec.calls, [])

    def test_a_refused_prove_deletes_nothing_from_a_bin_folder_of_the_person_either(self):
        for name in ("(beside another file)", "(alone)"):
            with self.subTest(name):
                write(self.mine / "prove/bin/mine.sh", "mine")
                if name == "(beside another file)":
                    write(self.mine / "prove/precious.txt", "mine")
                else:
                    (self.mine / "prove/precious.txt").unlink()
                status, out, err = self.run_in(self.folder, "prove", "--compiler", str(self.compiler),
                                               "--target-dir", str(self.mine))
                self.assertEqual(status, 1, out + err)
                self.assertIn("that cargo-rattle did not make", err)
                self.assertTrue((self.mine / "prove/bin/mine.sh").is_file(), err)

    def only_ours(self):
        for rel in ("precious.txt", "sub/p2.txt"):
            (self.mine / rel).unlink()
        (self.mine / "sub").rmdir()

    def test_clean_takes_the_packages_and_the_copies_that_cargo_rattle_put_there(self):
        self.only_ours()
        write(self.mine / "debug/.fingerprint/x", "1")
        write(self.mine / "packages/http-1.2.0/src/lib.rt", "1")
        write(self.mine / "packages/http-1.2.0.zip", "1")
        write(self.mine / "rattle-try/01-my-demo-lib-my_demo/src/lib.rs", "1")
        write(self.mine / "prove/recheck/a", "1")  # a `prove --recheck` that was stopped leaves only this
        status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
        self.assertEqual(status, 0, out + err)
        self.assertFalse(self.mine.exists())

    def test_folders_of_those_names_with_anything_else_in_them_stay(self):
        self.only_ours()
        for rel in ("packages/mine.txt", "packages/http/a", "rattle-try/notes/a", "rattle-try/01-demo.txt"):
            with self.subTest(rel):
                write(self.mine / rel, "mine")
                status, out, err = self.run_in(self.folder, "clean", "--target-dir", str(self.mine))
                self.assertEqual(status, 1, out + err)
                self.assertEqual((self.mine / rel).read_text(), "mine", err)
                shutil.rmtree(self.mine / rel.split("/")[0])

    def test_a_release_folder_that_cargo_made_is_not_deleted(self):
        write(self.mine / "release/.fingerprint/demo-0123/lib-demo", "1")
        write(self.mine / "release/.cargo-lock", "")
        status, out, err = self.run_in(self.folder, "clean", "--release", "--target-dir", str(self.mine))
        self.assertEqual(status, 1, out + err)
        self.assertTrue((self.mine / "release/.cargo-lock").exists(), err)


if __name__ == "__main__":
    unittest.main()
