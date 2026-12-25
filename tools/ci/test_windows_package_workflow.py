# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The workflow that builds and tests the Windows package (windows-package.yml): the shape that was decided for it stays.

It runs by hand and once a week, never on a pull request (the queue of pull requests is full, and it tests what a commit makes, not a change),
it reads the repository and nothing else, and its test job plants faults, so that a test that can no longer fail is seen. workflow_rules.py
keeps the rules that hold for every workflow; this keeps what is true of this one.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WINDOWS = ROOT / ".github/workflows/windows-package.yml"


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
        yield WINDOWS.name, text(WINDOWS)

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


class WindowsPackage(unittest.TestCase):
    def setUp(self):
        self.workflow = text(WINDOWS)
        self.jobs = jobs(self.workflow)

    def test_four_jobs_in_a_chain(self):
        self.assertEqual(list(self.jobs), ["compiler", "host", "package", "test"])
        self.assertIn("needs: [compiler]", self.jobs["host"])
        self.assertIn("needs: [compiler, host]", self.jobs["package"])
        self.assertIn("needs: [package]", self.jobs["test"])

    def test_the_two_windows_jobs_run_on_a_named_windows_and_check_out_nothing(self):
        for job in ("host", "test"):
            self.assertIn("runs-on: windows-2025", self.jobs[job], job)
            self.assertNotIn("actions/checkout", self.jobs[job], job)
        for job in ("compiler", "package"):
            self.assertIn("runs-on: ubuntu-24.04", self.jobs[job], job)

    def test_the_test_runs_the_compilers_own_windows_test_and_cargo_rattle(self):
        script = text(ROOT / ".github/scripts/windows_package_test.ps1")
        for needed in ("build_check.ps1", "cargo-rattle new hello", "cargo-rattle run", "cargo-rattle build --release"):
            self.assertIn(needed, script)

    def test_a_step_that_was_not_tried_is_said_on_the_last_line_and_never_fails_the_weekly_run(self):
        script = text(ROOT / ".github/scripts/windows_package_test.ps1")
        check = text(ROOT / "rattle/tests/windows/build/build_check.ps1")
        # step 10 needs a second package; without one it is skipped with its reason, and both scripts name what was not tried
        self.assertIn("return 'SKIP: needs -Other DIR", check)
        self.assertIn("skipped and has not been tried", check)
        self.assertIn("but not tried:", script)
        self.assertIn("-OtherZip", script)
        # the workflow hands in no second package, so the run it makes must not depend on step 10
        self.assertNotIn("OtherZip", self.jobs["test"])

    def test_the_test_plants_a_fault_for_each_thing_it_looks_at(self):
        test = self.jobs["test"]
        planted = test[test.index("Planted faults"):]
        self.assertIn("foreach ($plant in 'sums', 'greeting', 'broken')", planted)
        self.assertIn("-Plant $plant", planted)
        self.assertIn("if ($LASTEXITCODE -eq 0)", planted)
        script = text(ROOT / ".github/scripts/windows_package_test.ps1")
        for plant in ("sums", "greeting", "broken"):
            self.assertIn(f"'{plant}'", script)
            looked_for = re.search(rf"\b{plant} = '([^']+)'", planted)
            self.assertIsNotNone(looked_for, plant)
            self.assertIn(looked_for.group(1), script)

    def test_the_planted_faults_do_not_fail_the_step_that_plants_them(self):
        # PowerShell ends a step with the exit code of the last program, and a planted fault makes that one fail
        planted = self.jobs["test"].split("Planted faults")[1]
        self.assertRegex(planted, r"\n          }\n          exit 0\b")

    def test_the_zip_is_kept_with_its_sha256(self):
        package = self.jobs["package"]
        self.assertIn("rattle-x86_64-windows.zip.sha256", package)
        self.assertRegex(package, r"name: rattle-x86_64-windows\n          path: \|\n            \$\{\{ runner.temp \}\}/out/rattle-x86_64-windows.zip\n")

    def test_the_package_job_builds_with_the_version_and_the_commit_it_says(self):
        package = self.jobs["package"]
        self.assertIn("RATTLE_VERSION: ${{ env.PACKAGE_VERSION }}", package)
        self.assertIn("RATTLE_COMMIT: ${{ github.sha }}", package)




if __name__ == "__main__":
    unittest.main()
