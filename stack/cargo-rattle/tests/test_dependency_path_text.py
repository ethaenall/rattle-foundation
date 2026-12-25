# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A dependency whose `path` cannot be a path (a NUL byte in it) is listed as unreadable, with a message, and
does not end the command with a Python traceback.

Run: python3 -m unittest discover -s tests -v
"""

import tempfile
import unittest
from pathlib import Path

from test_cargo_rattle import cargo_rattle


class PathText(unittest.TestCase):
    def test_a_path_with_a_nul_byte_is_unreadable_not_a_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in ("a\u0000b", "\u0000", "dep/\u0000/x"):
                with self.subTest(path=path):
                    problems = []
                    info = cargo_rattle._load_dependency(
                        "dep", {"version": "1.0.0", "path": path}, Path(folder), None, problems)
                    self.assertEqual(info["status"], "unreadable")
                    self.assertEqual(len(problems), 1)
                    self.assertEqual(problems[0]["package"], "dep")

    def test_a_plain_path_is_read_as_before(self):
        with tempfile.TemporaryDirectory() as folder:
            problems = []
            info = cargo_rattle._load_dependency(
                "dep", {"version": "1.0.0", "path": "nowhere"}, Path(folder), None, problems)
            self.assertEqual(info["status"], "unreadable")
            self.assertEqual(len(problems), 1)


if __name__ == "__main__":
    unittest.main()
