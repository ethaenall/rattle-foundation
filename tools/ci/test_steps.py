# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""steps.py and check.py: the first stage is written once, and the jobs of ci.yml run exactly its groups."""
import re
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "tools"))
import plan as P  # noqa: E402
import steps as S  # noqa: E402
import check as C  # noqa: E402

PLAN = P.build(["antt/Cargo.lock", "stack/log/a.rs", ".github/workflows/ci.yml"], "pull_request",
               {"core": ("antt/crates/core", set()), "cli": ("antt/crates/cli", {"core"})}, root=ROOT, timings={"antt": {"core": 1.0, "cli": 1.0}})


class Steps(unittest.TestCase):
    def test_every_step_has_a_unique_id(self):
        ids = [s.id for s in S.all_steps(PLAN, "BASE", "UP")]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_group_that_ci_runs_is_a_job_of_ci_yml(self):
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        called = set(re.findall(r"check\.py --ci --group ([a-z0-9-]+)", text))
        groups = {s.group for s in S.all_steps(PLAN, "BASE", "UP")}
        self.assertEqual(called, groups)

    def test_every_script_a_step_calls_exists(self):
        for s in S.all_steps(PLAN, "BASE", "UP"):
            for part in s.cmd:
                if part.startswith((".github/scripts/", "tools/ci/")) and part.endswith(".py"):
                    self.assertTrue((ROOT / part).is_file(), f"{s.id}: {part}")

    def test_a_folder_of_tests_that_nobody_runs_is_found(self):
        commands = [["python3", "-m", "unittest", "discover", "-s", "a/tests", "-p", "test_*.py"]]
        paths = ["a/tests/test_x.py", "b/test_y.py", "c/test_z.py", "c-more/test_z.py", "d/helper.py", "stack/ui-web/test_lazy.py"]
        self.assertEqual(S.forgotten_tests(paths, commands, "run: python3 c/test_z.py"), ["b", "c-more"])

    def test_a_workflow_that_only_names_the_folder_does_not_run_its_tests(self):
        # tools/proofs stood in a sparse checkout, and its 43 tests ran nowhere.
        checkout = "sparse-checkout: |\n  tools/ci\n  tools/proofs\n# see tools/proofs/README.md\npaths: [tools/proofs/**]\n"
        self.assertEqual(S.forgotten_tests(["tools/proofs/test_a.py"], [], checkout), ["tools/proofs"])
        self.assertEqual(S.forgotten_tests(["tools/proofs/test_a.py"], [], checkout + "run: python3 -B tools/proofs/test_a.py"), [])
        # a longer path excuses no parent folder, and a test at the root is seen too
        longer = "run: python3 tools/proofs/test_a.py"
        self.assertEqual(S.forgotten_tests(["tools/test_b.py", "proofs/test_a.py", "test_c.py"], [], longer), ["", "proofs", "tools"])

    @unittest.skipUnless((ROOT / ".git").exists(), "the files that Git tracks are needed")
    def test_every_folder_of_python_tests_is_run_or_says_why_not(self):
        out = subprocess.run(["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
        paths = out.decode("utf-8").split("\0")
        commands = [s.cmd for s in S.all_steps(PLAN, "BASE", "UP")]
        workflows = "\n".join(p.read_text(encoding="utf-8") for p in sorted((ROOT / ".github/workflows").glob("*.yml")))
        self.assertEqual(S.forgotten_tests(paths, commands, workflows), [],
                         "add a step to tools/ci/steps.py, or a line to BY_HAND there that says what the tests need")
        gone = [f for f in S.BY_HAND if not any(re.fullmatch(re.escape(f) + r"/test_[^/]*\.py", p) for p in paths)]
        self.assertEqual(gone, [], "no test is left in these folders: take them out of BY_HAND")

    def test_the_quick_set_needs_no_build(self):
        for s in S.all_steps(PLAN, "BASE", "UP"):
            if S.quick(s):
                self.assertNotIn("cargo", s.cmd[0], s.id)

    def test_a_missing_tool_is_not_run_here_and_a_failure_on_ci(self):
        step = S.Step("x", "g", "needs a tool", ["definitely-not-installed-tool"], need="definitely-not-installed-tool")
        failed, skipped, _ = C.report([step], runner=lambda s: (0, "", 0), say=lambda *_: None)
        self.assertEqual((failed, skipped), ([], [step]))
        failed, skipped, _ = C.report([step], runner=lambda s: (0, "", 0), say=lambda *_: None, strict=True)
        self.assertEqual((failed, skipped), ([step], []))

    def test_a_failing_step_is_reported_with_the_command_that_shows_it(self):
        step = S.Step("naming", "repo", "names", ["x"])
        said = []
        failed, _, results = C.report([step], runner=lambda s: (1, "boom\n", 0.1), say=said.append)
        self.assertEqual(failed, [step])
        self.assertTrue(any("python3 tools/check.py --only naming" in line for line in said))
        md = C.summary(results, "abc123", "repo")
        self.assertIn("python3 tools/check.py --only naming", md)
        self.assertIn("boom", md)

    def test_one_huge_line_or_many_lines_stay_far_below_the_size_github_takes(self):
        step = S.Step("naming", "repo", "names", ["x"])
        out = "".join(f"line {i}\n" for i in range(500)) + "p" * 4_000_000 + "\n" + "last\n"
        _, _, results = C.report([step], runner=lambda s: (1, out, 0.1), say=lambda *_: None)
        md = C.summary(results, "abc", "repo")
        self.assertLess(len(md.encode()), 64 * 1024)
        self.assertIn("last", md)
        self.assertIn("more characters", md)
        self.assertIn("earlier lines left out", md)
        self.assertNotIn("line 0\n", md)

    def test_steps_that_build_nothing_run_side_by_side_and_are_reported_in_order(self):
        started, said = threading.Event(), []

        def runner(step):
            if step.id == "b":
                started.set()
                return 1, "boom\n", 0.1
            return (0, "", 0.1) if started.wait(60) else (1, "b never started", 60)
        with mock.patch.object(C.os, "cpu_count", return_value=2):
            failed, _, results = C.report([S.Step(i, "repo", i, ["x"]) for i in "ab"], runner=runner, say=said.append)
        self.assertEqual([(s.id, state) for s, state, _, _ in results], [("a", "ok"), ("b", "failed")])
        self.assertEqual([s.id for s in failed], ["b"])
        self.assertTrue(said[0].startswith("ok") and said[1].startswith("FAILED"), said)

    def test_a_step_that_builds_starts_after_the_steps_before_it(self):
        started, early = {i: threading.Event() for i in ("a", "fmt", "clippy")}, []
        following = {"a": "fmt", "fmt": "clippy"}

        def runner(step):
            started[step.id].set()
            if step.id in following and started[following[step.id]].wait(0.5):
                early.append(following[step.id])
            return 0, "", 0.1
        with mock.patch.object(C.os, "cpu_count", return_value=3):
            C.report([S.Step("a", "repo", "a", ["x"]), S.Step("fmt", "rust", "fmt", ["x"]), S.Step("clippy", "rust", "clippy", ["x"])],
                     runner=runner, say=lambda *_: None)
        self.assertEqual(early, [])
        self.assertTrue(all(e.is_set() for e in started.values()))

    def test_a_green_run_has_no_failure_section(self):
        _, _, results = C.report([S.Step("a", "repo", "a", ["x"])], runner=lambda s: (0, "", 0.1), say=lambda *_: None)
        self.assertNotIn("What to run", C.summary(results, "abc", "repo"))

    def test_a_workflow_job_cannot_name_a_group_that_does_not_exist(self):
        text = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        for group in re.findall(r"--group ([a-z0-9-]+)", text):
            self.assertIn(group, {"repo", "workflows", "scripts", "ci-controls", "rust", "antt-fast", "stack-tests"})


if __name__ == "__main__":
    unittest.main()
