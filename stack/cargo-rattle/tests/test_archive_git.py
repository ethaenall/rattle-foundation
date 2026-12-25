# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A folder of an archive that Git would take as a repository is refused, however its parts are spread.

Run: python3 -m unittest discover -s tests -v
"""

import io
import json
import unittest
import zipfile

from test_cargo_rattle import cargo_rattle

TOP = "tiny-0.1.0"
MANIFEST = json.dumps({"name": "tiny", "version": "0.1.0", "crates": {"tiny": {"path": "."}}})


def archive(*names):
    """An archive of `tiny` that also has a one-byte file, or a folder, for each of NAMES."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(TOP + "/Rattle.json", MANIFEST)
        for name in names:
            z.writestr(TOP + "/" + name, "" if name.endswith("/") else "x")
    return buffer.getvalue()


class ArchiveGitTests(unittest.TestCase):
    def test_a_folder_that_git_takes_as_a_repository_is_refused(self):
        for names in (("d/HEAD", "d/objects/k", "d/refs/k"),
                      ("d/HEAD", "d/commondir"),  # objects and refs are in the folder that `commondir` names
                      ("d/head", "d/CommonDir"),
                      ("HEAD", "commondir"),
                      ("d/HEAD", "d/objects", "d/refs"),  # Git on Windows asks only whether both are there
                      ("d/HEAD", "d/objects/", "d/refs/")):
            with self.subTest(names):
                with self.assertRaises(cargo_rattle.Refusal) as caught:
                    cargo_rattle.read_archive(archive(*names))
                self.assertEqual(caught.exception.code, "zip-name-git")

    def test_the_short_names_of_git_files_are_refused(self):
        for name in ("gitmod~1", "GITMOD~2", "d/gitmod~1/x", "git~1", "d/GIT~3"):
            with self.subTest(name):
                with self.assertRaises(cargo_rattle.Refusal) as caught:
                    cargo_rattle.read_archive(archive(name))
                self.assertEqual(caught.exception.code, "zip-name-git")

    def test_files_with_one_of_these_names_are_taken(self):
        for names in (("d/HEAD",), ("d/commondir",), ("d/HEAD", "d/refs"), ("d/HEAD", "commondir"),
                      ("d/HEAD.txt", "d/commondir"), ("d/HEAD", "d/objects-old/k", "d/refs/k")):
            with self.subTest(names):
                self.assertEqual(len(cargo_rattle.read_archive(archive(*names))[1]), 1 + len(names))


if __name__ == "__main__":
    unittest.main()
