# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""A word on the command line of controls.py that picks no row is an error, never "0 of 0 caught"."""
import contextlib
import io
import unittest

import controls


class Choice(unittest.TestCase):
    def test_a_word_that_picks_no_row_is_an_error(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = controls.main(["no_such_module_anywhere"])
        self.assertEqual(code, 2)
        self.assertIn("no control matches", err.getvalue())

    def test_a_word_that_picks_rows_lists_them(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = controls.main(["--list", "test_plan"])
        self.assertEqual(code, 0)
        self.assertIn("test_plan", out.getvalue())

    def test_a_skipped_test_is_a_miss_everywhere_but_on_windows_and_is_told_apart_there(self):
        want, skipped = {"test_a"}, {"test_a": "'needs bash'"}
        self.assertEqual(controls.verdict(want, {"test_a"}, set(), {}, "linux")[0], "caught")
        self.assertEqual(controls.verdict(want, set(), set(), skipped, "linux")[0], "missed")
        self.assertEqual(controls.verdict(want, set(), set(), skipped, "win32"), ("skipped", "'needs bash'"))
        # a test that ran and did not fail is a miss, also on Windows; so is a failure of another test
        self.assertEqual(controls.verdict(want, set(), set(), {}, "win32")[0], "missed")
        self.assertEqual(controls.verdict(want, {"test_b"}, set(), skipped, "win32")[0], "missed")
        self.assertEqual(controls.verdict(want, set(), {"test_a"}, {}, "win32")[0], "missed")


if __name__ == "__main__":
    unittest.main()
