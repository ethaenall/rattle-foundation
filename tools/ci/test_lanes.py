# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""lanes.py: a lane runs when something changed, and a red lane has exactly one issue."""
import json
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lanes as L  # noqa: E402

SHA = "a" * 40
OTHER = "b" * 40


class Fake:
    """A stand-in for subprocess.run that answers like `gh` and records what it was asked."""

    def __init__(self, green=OTHER, issues=(), fail=()):
        self.green, self.issues, self.fail, self.calls = green, list(issues), set(fail), []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[1:])
        a = cmd[1:]
        key = a[0] if a[0] != "issue" else "issue " + a[1]
        if key in self.fail:
            return types.SimpleNamespace(returncode=1, stdout="", stderr="boom")
        if a[0] == "api":
            return types.SimpleNamespace(returncode=0, stdout=(self.green or "") + "\n", stderr="")
        if key == "issue list":
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(self.issues), stderr="")
        if key == "issue create":
            return types.SimpleNamespace(returncode=0, stdout="https://github.com/o/r/issues/9\n", stderr="")
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def verbs(self):
        return [" ".join(c[:2]) if c[0] == "issue" else c[0] for c in self.calls]


class Changed(unittest.TestCase):
    def test_the_commit_of_the_last_green_run_is_not_a_change(self):
        self.assertFalse(L.changed("o/r", "p.yml", SHA, Fake(green=SHA)))

    def test_another_commit_is_a_change(self):
        self.assertTrue(L.changed("o/r", "p.yml", SHA, Fake(green=OTHER)))

    def test_a_lane_that_was_never_green_runs(self):
        self.assertTrue(L.changed("o/r", "p.yml", SHA, Fake(green="")))

    def test_an_answer_that_is_not_a_commit_runs_the_lane(self):
        self.assertTrue(L.changed("o/r", "p.yml", SHA, Fake(green="null")))

    def test_a_failing_question_runs_the_lane(self):
        self.assertTrue(L.changed("o/r", "p.yml", SHA, Fake(green=SHA, fail=["api"])))

    def test_only_runs_on_main_are_asked_for(self):
        f = Fake()
        L.changed("o/r", "p.yml", SHA, f)
        self.assertIn("branch=main", f.calls[0][1])
        self.assertIn("status=success", f.calls[0][1])


class Report(unittest.TestCase):
    def test_red_with_no_issue_opens_exactly_one(self):
        f = Fake()
        self.assertIn("opened", L.report("o/r", "lane is red", "red", "u", SHA, f))
        self.assertEqual(f.verbs().count("issue create"), 1)

    def test_red_with_an_open_issue_comments_and_opens_nothing(self):
        f = Fake(issues=[{"number": 4, "title": "lane is red"}])
        L.report("o/r", "lane is red", "red", "u", SHA, f)
        self.assertEqual(f.verbs().count("issue create"), 0)
        self.assertEqual(f.verbs().count("issue comment"), 1)

    def test_an_issue_with_another_title_is_not_ours(self):
        f = Fake(issues=[{"number": 4, "title": "lane is red, a bit"}])
        L.report("o/r", "lane is red", "red", "u", SHA, f)
        self.assertEqual(f.verbs().count("issue create"), 1)

    def test_green_closes_the_open_issue_and_says_so(self):
        f = Fake(issues=[{"number": 4, "title": "lane is red"}])
        self.assertIn("closed", L.report("o/r", "lane is red", "green", "u", SHA, f))
        self.assertEqual(f.verbs().count("issue close"), 1)

    def test_green_with_no_issue_writes_nothing(self):
        f = Fake()
        L.report("o/r", "lane is red", "green", "u", SHA, f)
        self.assertEqual(f.verbs(), ["issue list"])

    def test_a_failed_listing_is_an_error_not_a_second_issue(self):
        with self.assertRaises(RuntimeError):
            L.report("o/r", "t", "red", "u", SHA, Fake(fail=["issue list"]))

    def test_a_failed_comment_on_a_red_lane_is_an_error_not_a_report(self):
        run = Fake(issues=[{"number": 4, "title": "T"}], fail=["issue comment"])
        with self.assertRaises(RuntimeError):
            L.report("o/r", "T", "red", "u", SHA, runner=run)

    def test_a_failed_close_is_an_error_not_a_report(self):
        run = Fake(issues=[{"number": 4, "title": "T"}], fail=["issue close"])
        with self.assertRaises(RuntimeError):
            L.report("o/r", "T", "green", "u", SHA, runner=run)

    def test_a_failed_comment_on_a_green_lane_is_an_error_and_closes_nothing(self):
        run = Fake(issues=[{"number": 4, "title": "T"}], fail=["issue comment"])
        with self.assertRaises(RuntimeError):
            L.report("o/r", "T", "green", "u", SHA, runner=run)
        self.assertFalse(any(c[:2] == ["issue", "close"] for c in run.calls))

    def test_a_failed_creation_is_an_error(self):
        with self.assertRaises(RuntimeError):
            L.report("o/r", "t", "red", "u", SHA, Fake(fail=["issue create"]))

    def test_the_issue_is_found_by_its_label(self):
        f = Fake()
        L.find_issue("o/r", "t", f)
        self.assertIn(L.LABEL, f.calls[0])


class Busy(unittest.TestCase):
    """A night by hand does not take the slots of a pull request that touches the compiler."""

    def run_with(self, runs, files):
        def fake(cmd, **kw):
            url = cmd[2]
            if "/actions/workflows/" in url:
                self.assertIn("/actions/workflows/ci.yml/runs?event=pull_request", url)
                status = url.split("status=")[1].split("&")[0]
                return types.SimpleNamespace(returncode=0, stdout=json.dumps(runs.get(status, [])), stderr="")
            number = url.split("/pulls/")[1].split("/")[0]
            return types.SimpleNamespace(returncode=0, stdout="\n".join(files.get(int(number), [])) + "\n", stderr="")
        return L.busy("o/r", "ci.yml", ["rattle/", "antt/"], runner=fake)

    def test_a_pull_request_that_touches_rattle_and_runs_makes_the_night_wait(self):
        self.assertEqual(self.run_with({"in_progress": [[191]]}, {191: ["rattle/compiler/a.rt", "docs/x.md"]}), [191])

    def test_a_queued_run_counts_too(self):
        self.assertEqual(self.run_with({"queued": [[7]]}, {7: ["antt/crates/a.rs"]}), [7])

    def test_a_pull_request_that_touches_only_other_things_does_not(self):
        self.assertEqual(self.run_with({"in_progress": [[5]]}, {5: ["docs/ci.md", "stack/http/a.rs"]}), [])

    def test_a_run_that_names_no_pull_request_counts(self):
        self.assertEqual(self.run_with({"in_progress": [[]]}, {}), [0])

    def test_nothing_running_is_not_busy(self):
        self.assertEqual(self.run_with({}, {}), [])

    def test_an_answer_that_is_not_json_counts_as_busy_and_is_said(self):
        garbled = lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout="<html>rate limited</html>", stderr="")  # noqa: E731
        self.assertIn(-1, L.busy("o/r", "ci.yml", ["rattle/"], runner=garbled))

    def test_a_question_that_github_cannot_answer_counts_as_busy_and_is_said(self):
        down = lambda cmd, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="boom")  # noqa: E731
        self.assertIn(-1, L.busy("o/r", "ci.yml", ["rattle/"], runner=down))

    def test_a_token_that_may_not_read_the_files_of_a_pull_request_counts_as_busy(self):
        def fake(cmd, **kw):
            if "/actions/workflows/" in cmd[2]:
                out = json.dumps([[9]] if "status=queued" in cmd[2] else [])
                return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
            return types.SimpleNamespace(returncode=1, stdout="", stderr="HTTP 403")
        self.assertEqual(L.busy("o/r", "ci.yml", ["rattle/"], runner=fake), [-1])


class Workflows(unittest.TestCase):
    """The jobs that call lanes.py report only for main, and count a lane that ran out of time as red."""
    ROOT = Path(__file__).resolve().parents[2]

    def reports(self):
        found = []
        for name in ("platforms.yml", "stack-cloud.yml", "nightly.yml"):
            path = self.ROOT / ".github/workflows" / name
            if path.is_file():
                text = path.read_text(encoding="utf-8")
                job = text[text.index("\n  report:\n"):]
                found.append((name, job[:job.index("steps:")], job))
        return found

    def nightly(self):
        path = self.ROOT / ".github/workflows/nightly.yml"
        if not path.is_file():
            self.skipTest("this tree has no nightly.yml")
        return path.read_text(encoding="utf-8")

    def test_a_night_with_a_skipped_job_is_red_when_a_compiler_is_pinned(self):
        text = self.nightly()
        job = text[text.index("\n  report:\n"):]
        self.assertIn("PINNED: ${{ needs.changed.outputs.pinned }}", job)
        self.assertIn('if [ "$PINNED" = true ]; then case " $RESULTS " in *" skipped "*) state=red;; esac; fi', job)

    def test_a_red_night_makes_the_run_red_too(self):
        text = self.nightly()
        job = text[text.index("\n  report:\n"):]
        self.assertIn('if [ "$state" = red ]; then exit 1; fi', job)
        self.assertLess(job.index("lanes.py report"), job.index('if [ "$state" = red ]; then exit 1; fi'))

    def test_a_program_that_only_the_checks_at_run_time_break_makes_the_night_red(self):
        text = self.nightly()
        job = text[text.index("\n  unproved:\n"):text.index("\n  select:\n")]
        self.assertIn('both_modes.py --rattle "$RATTLE" --std "$RUNNER_TEMP/std" > "$RUNNER_TEMP/both" || status=$?\n', job)
        self.assertIn('          exit "$status"\n', job)
        report = text[text.index("\n  report:\n"):]
        self.assertIn(" unproved,", report[:report.index("steps:")])

    def test_the_night_looks_for_a_pull_request_first_and_takes_at_most_eight_slots(self):
        text = self.nightly()
        self.assertIn("tools/ci/lanes.py busy", text)
        self.assertIn("--workflow ci.yml --prefix rattle/ --prefix antt/", text)
        self.assertIn("--budget 5400 --max-shards 10 --shard-limit 350", text)    # the night's shards run to 146 minutes, not 120
        self.assertNotIn("pull-requests", text)    # not needed: a run showed the files of a pull request are readable with actions and contents
        for name in ("tests", "proofs"):
            job = text[text.index(f"\n  {name}:\n"):]
            self.assertIn("max-parallel: 4", job[:job.index("steps:")], name)

    def test_busy_comes_before_ask_so_that_a_night_that_waits_has_no_changed_output_and_opens_no_issue(self):
        text = self.nightly()
        self.assertLess(text.index("      - id: busy\n"), text.index("      - id: ask\n"))
        job = text[text.index("\n  report:\n"):]
        self.assertIn("needs.changed.outputs.changed == 'true'", job[:job.index("steps:")])
        self.assertNotIn("changed != ''", job)

    def test_a_night_by_hand_that_waits_ends_red_and_the_scheduled_night_never_waits(self):
        text = self.nightly()
        step = text[text.index("      - id: busy\n"):text.index("      - id: pin\n")]
        self.assertIn("if: ${{ github.event_name == 'workflow_dispatch' }}", step)
        self.assertIn("exit 1;;", step)    # a green run would count as the night of this commit
        self.assertLess(step.index("busy=true*)"), step.index("exit 1;;"))
        self.assertIn("changed: ${{ steps.ask.outputs.changed }}", text)

    def test_the_shards_of_the_night_run_whenever_their_targets_were_selected(self):
        text = self.nightly()
        for name in ("tests", "proofs"):
            job = text[text.index(f"\n  {name}:\n"):]
            head = job[:job.index("steps:")]
            self.assertIn("needs.select.result == 'success'", head, name)
            self.assertNotIn("if: false", head, name)

    def test_there_is_a_report_job_to_look_at(self):
        self.assertTrue(self.reports())

    def test_a_report_job_runs_only_for_main(self):
        for name, head, _ in self.reports():
            self.assertIn("github.ref == 'refs/heads/main'", head, name)

    def test_a_report_job_runs_when_the_lane_was_cancelled_and_says_what_to_do_then(self):
        for name, head, job in self.reports():
            if name == "nightly.yml":  # it joins the results of all its jobs and reads them in the script
                self.assertIn('"$EVENT" = schedule', job, name)
                self.assertIn('*" cancelled "*', job, name)
            else:
                self.assertIn("cancelled", head, name)
                self.assertIn('"$EVENT" != schedule', job, name)


if __name__ == "__main__":
    unittest.main()
