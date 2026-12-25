#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Runs step_cache_test.sh where the scripts are tested: python3 -B rattle/bazel/test_step_cache.py"""
import os
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(os.name == "posix", "step_cache.sh runs under Bazel on Linux and macOS")
class StepCache(unittest.TestCase):
    def test_the_cases_of_step_cache(self):
        done = subprocess.run(["bash", os.path.join(HERE, "step_cache_test.sh")], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
