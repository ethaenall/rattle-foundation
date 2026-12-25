# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""What rattle_macos_verdict.py must call red. Run: python3 -m unittest test_rattle_macos_verdict"""

import subprocess
import types
import unittest
from unittest import mock

import rattle_macos_verdict as v

BUILD = subprocess.CalledProcessError(1, ["rattle", "build", "x"])
RAN = SystemExit("smoke ['--baseline']: exit=1")


def stand_in(failing):
    """A check_native whose checks fail as `failing` says."""
    module = types.ModuleType("check_native")
    ran = []

    def check(compiler, folder, suite, args):
        ran.append(suite)
        if suite in failing:
            raise failing[suite]

    def check_casts(compiler, folder, args):
        ran.append("casts")

    def main():
        for suite in ("smoke", "features"):
            module.check(None, None, suite, ["--baseline"])
        module.check_casts(None, None, ["--baseline"])

    module.check, module.check_casts, module.main = check, check_casts, main
    return module, ran


class Native(unittest.TestCase):
    def run_it(self, failing):
        module, ran = stand_in(failing)
        with mock.patch("builtins.print"):
            failures = v.run_native(module, "rattle")
        self.assertEqual(ran, ["smoke", "features", "casts"])  # it goes on after a failure
        return v.judge_native(failures)

    def test_no_native_check_is_excepted(self):
        new, known = self.run_it({"smoke": BUILD})
        self.assertEqual((len(new), known), (1, []))

    @mock.patch.object(v, "KNOWN_NATIVE", {("smoke", "--baseline")})
    def test_a_known_refusal_is_known_and_anything_else_is_red(self):
        new, known = self.run_it({"smoke": BUILD})
        self.assertEqual((new, len(known)), ([], 1))
        self.assertTrue(self.run_it({"smoke": RAN})[0])  # it was built and did the wrong thing
        module, _ = stand_in({})
        module.check_casts = lambda *a: (_ for _ in ()).throw(BUILD)
        with mock.patch("builtins.print"):
            self.assertTrue(v.judge_native(v.run_native(module, "rattle"))[0])


def result(name, what="FAILED"):
    return {"name": name, "result": what, "note": "x"}


class Programs(unittest.TestCase):
    def judge(self, results, checks=None):
        return v.judge_programs(results, "%d checks of 3 tests, 3 at a time\n" % (checks or len(results)))

    def test_no_program_check_is_excepted(self):
        new, known, _ = self.judge([result("//a:b", "ok"), result("//library/std/tests/deque_edits:deque_edits_test")])
        self.assertEqual((len(new), known), (1, []))

    @mock.patch.object(v, "KNOWN_PROGRAMS", (("why", 2, ("//a/known:*",)),))
    def test_known_names_up_to_their_number(self):
        fine = result("//a:b", "ok")
        new, known, _ = self.judge([fine, result("//a/known:a_test"), result("//a/known:a.baseline_test")])
        self.assertEqual((new, len(known)), ([], 2))
        three = [result("//a/known:%d" % i) for i in range(3)]
        self.assertEqual(len(self.judge([fine] + three)[0]), 1)

    def test_a_new_name_a_stale_exception_and_a_short_report_are_red(self):
        fine = result("//a:b", "ok")
        self.assertTrue(self.judge([fine, result("//a:c")])[0])
        self.assertTrue(self.judge([fine, result("//a/known:x", "stale")])[0])
        self.assertTrue(self.judge([fine], checks=9)[0])
        self.assertTrue(self.judge([])[0])


class Logs(unittest.TestCase):
    def test_ten_failed_is_not_zero_failed(self):
        log = "test result: ok. 3 passed; 10 failed; 0 ignored; 1 test target\n"
        self.assertEqual(v.doctest(log)[0], ["10 failed"])

    def test_no_summary_and_nothing_run_are_red(self):
        self.assertTrue(v.doctest("cargo rattle: no doc tests\n")[0])
        self.assertTrue(v.doctest("test result: ok. 0 passed; 0 failed; 0 ignored\n")[0])
        self.assertEqual(v.doctest("test result: ok. 1 passed; 0 failed; 0 ignored\n")[0], [])

    def test_the_incremental_log_needs_its_last_line_and_no_fail(self):
        good = "  [PASS] R1: ok\n" + v.INCREMENTAL_LAST + "\n"
        self.assertEqual(v.incremental(good)[0], [])
        self.assertTrue(v.incremental("  [PASS] R1: ok\n")[0])
        self.assertTrue(v.incremental("  [FAIL] R2\n" + good)[0])

    def test_hello(self):
        self.assertEqual(v.hello("Compiling\nHello, Rattle! Twice 21 is 42.\n")[0], [])
        self.assertTrue(v.hello("Compiling\n")[0])


if __name__ == "__main__":
    unittest.main()
