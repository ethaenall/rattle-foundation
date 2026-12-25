# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The workflow that runs `cargo-rattle prove` from the published package (prove-package.yml): the shape that was decided for it stays.

It runs by hand and once a week, never on a pull request (it tests what was published, not a change), it reads the repository and nothing
else, and it plants a fault for each of the three packages, so that a check that can no longer fail is seen. workflow_rules.py keeps the
rules that hold for every workflow; this keeps what is true of this one.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PROVE = ROOT / ".github/workflows/prove-package.yml"


def text(path):
    if not path.is_file():
        raise unittest.SkipTest(f"{path.name} is not in this tree")
    return path.read_text(encoding="utf-8")


def triggers(workflow):
    block = re.search(r"^on:\n((?:  .*\n|\n)+)", workflow, re.M).group(1)
    return set(re.findall(r"^  ([a-z_]+):", block, re.M))


def jobs(workflow):
    """{job id: its text}, from the `jobs:` key to the end."""
    body = workflow[workflow.index("\njobs:\n") + 1:]
    parts = re.split(r"^  ([A-Za-z0-9_-]+):\n", body, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts) - 1, 2)}


class Shape(unittest.TestCase):
    def each(self):
        yield PROVE.name, text(PROVE)

    def test_it_runs_by_hand_and_once_a_week_and_for_nothing_else(self):
        for name, workflow in self.each():
            self.assertEqual(triggers(workflow), {"workflow_dispatch", "schedule"}, name)
            crons = re.findall(r'cron:\s*"([^"]+)"', workflow)
            self.assertEqual(len(crons), 1, name)
            minute, hour, day, month, week = crons[0].split()
            self.assertTrue(minute.isdigit() and hour.isdigit() and day == "*" and month == "*" and week.isdigit(), f"{name}: once a week: {crons[0]}")

    def test_it_starts_with_no_permission_and_each_job_reads_the_repository_only(self):
        for name, workflow in self.each():
            self.assertRegex(workflow, r"(?m)^permissions: \{\}$", name)
            for job, body in jobs(workflow).items():
                self.assertEqual(re.findall(r"(?m)^    permissions:\n((?:      .*\n)+)", body), ["      contents: read\n"], f"{name} {job}")

    def test_it_uses_no_secret(self):
        for name, workflow in self.each():
            self.assertNotIn("secrets.", workflow, name)

    def test_one_run_at_a_time_and_none_is_cancelled_for_a_newer_one(self):
        for name, workflow in self.each():
            self.assertRegex(workflow, r"(?m)^concurrency:\n  group: [\w-]+\n  cancel-in-progress: false$", name)


class ProvePackage(unittest.TestCase):
    def setUp(self):
        self.workflow = text(PROVE)

    def test_it_takes_nothing_but_the_script_from_the_repository(self):
        self.assertIn("sparse-checkout: .github/scripts", self.workflow)
        self.assertIn("rm -rf .github", self.workflow)

    def test_it_runs_the_real_check_and_then_each_planted_fault(self):
        self.assertIn("run package/rattle-x86_64-linux\n", self.workflow)
        self.assertIn("for plant in true-refused false-accepted hole-closed; do", self.workflow)
        self.assertIn('--plant "$plant"', self.workflow)
        self.assertIn("the check did not notice the planted fault", self.workflow)

    def test_the_planted_faults_are_the_ones_the_script_knows(self):
        script = text(ROOT / ".github/scripts/prove_package.py")
        plants = re.search(r"PLANTS = \(([^)]*)\)", script).group(1)
        self.assertEqual(re.findall(r'"([\w-]+)"', plants), ["true-refused", "false-accepted", "hole-closed"])




if __name__ == "__main__":
    unittest.main()
