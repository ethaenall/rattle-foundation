# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""nightly-packages.yml: the shape that keeps other people's code away from everything that matters. Read from its text."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import workflow_rules as W  # noqa: E402
from test_free_night import NightShape  # noqa: E402


class PackagesWorkflow(NightShape, unittest.TestCase):
    FILE, QUEUE_JOB, CRON = "nightly-packages.yml", "plan", r"\d+ \d+ \* \* [0-6]"

    def test_foreign_code_runs_only_in_the_part_jobs_and_they_hold_no_permission_no_token_and_no_artifact_of_another_run(self):
        jobs = W.jobs(self.text)
        part = "\n".join(jobs["part"])
        self.assertRegex(part, r"(?m)^    permissions: \{\}$")
        for word in ("github.token", "GH_TOKEN", "run-id", "github-token"):
            self.assertNotIn(word, part)
        self.assertEqual([n for n, b in jobs.items() if "crater.py run" in "\n".join(b)], ["part"])

    def test_the_packages_are_cut_into_twenty_jobs_that_agree_with_their_shard_argument(self):
        part = "\n".join(W.jobs(self.text)["part"])
        self.assertEqual(len(re.search(r"index: \[([^\]]*)\]", part).group(1).split(",")), 20)
        self.assertIn('--shard "$INDEX/20"', part)

    def test_the_rows_of_every_part_reach_the_report_under_a_name_of_their_own(self):
        # `merge-multiple` puts the files of all twenty artifacts into one folder: of files with one name only one is left
        jobs = W.jobs(self.text)
        part, report = "\n".join(jobs["part"]), "\n".join(jobs["report"])
        self.assertIn('--out "$RUNNER_TEMP/rows-$INDEX.jsonl"', part)
        self.assertIn("path: ${{ runner.temp }}/rows-${{ matrix.index }}.jsonl\n", part)
        self.assertIn("merge-multiple: true", report)
        self.assertIn('"$RUNNER_TEMP"/rows/*.jsonl', report)

    def test_the_image_is_pinned_by_its_digest(self):
        self.assertRegex(self.text, r"IMAGE: \S+@sha256:[0-9a-f]{64}")

    def test_the_index_is_asked_once_and_only_in_the_plan_job_with_a_pause(self):
        jobs = W.jobs(self.text)
        self.assertEqual([n for n, b in jobs.items() if "crater.py fetch" in "\n".join(b)], ["plan"])
        self.assertIn("--pause 1", self.text)

    def test_the_release_is_checked_against_its_published_sum_before_it_is_unpacked(self):
        self.assertIn("free_night.py install", self.text)
        self.assertIn("SHA256", self.text)

    def test_the_week_compares_with_the_last_run_and_keeps_numbers_only_of_a_whole_run(self):
        self.assertIn("weekly.py summary --current", self.text)
        self.assertIn("--name packages-merged", self.text)
        for line in self.text.splitlines():
            if "gh run list" in line:  # a run of a pull request, or one by hand with a few names, is no baseline
                self.assertIn("--workflow nightly-packages.yml --event schedule ", line)
        self.assertIn("env.flag != 'red'", self.text)


if __name__ == "__main__":
    unittest.main()
