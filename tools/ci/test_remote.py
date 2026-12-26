# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""remote.py: the answer is `pass` only for Bazel status 0, every other case leaves the GitHub jobs to run, and the key stays out of sight."""
import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import remote as R  # noqa: E402

KEY = "k3y-0123456789-abcdef"
BUILT = "bazel-out/k8-fastbuild/bin/compiler/cli/rattle/rattle"


def keep_work(test):
    """The work folder stays, so that a test can look at what the cleanup left in it."""
    return mock.patch.object(R.shutil, "rmtree", lambda *a, **k: None)


class Fake:
    """Stands for Bazel. `plan` maps the verb to (status, text); `commands` keeps every command it was given."""

    def __init__(self, folder, plan=None, builds=("same", "same"), leak=None):
        self.folder, self.plan, self.builds, self.leak = Path(folder), plan or {}, list(builds), leak
        self.commands = []

    def __call__(self, command):
        self.commands.append(list(command))
        verb = next(a for a in command[1:] if not a.startswith("--"))
        if verb in ("test", "build"):
            root = next(a for a in command if a.startswith("--output_user_root=")).split("=", 1)[1]
            self.base = Path(root) / "0123456789abcdef"
            (self.base / "server").mkdir(parents=True, exist_ok=True)
            (self.base / "java.log").write_text(f"header {self.leak}")
            if self.leak:
                (self.base / "other.log").write_text(f"header {self.leak}")
        if verb == "shutdown" and "shutdown" in self.plan:
            return self.plan["shutdown"]
        if verb == "test" and "test" in self.plan:
            return self.plan["test"]
        if verb == "build" and "build" in self.plan:
            return self.plan["build"]
        return 0, ""


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "rattle" / "build").mkdir(parents=True)
        (self.dir / "rattle" / "build" / "rattle").write_text("given")
        self.summary, self.out = self.dir / "summary.md", self.dir / "out.txt"
        self.env = mock.patch.dict(os.environ, {R.KEY_VARIABLE: KEY, "RUNNER_TEMP": str(self.dir)})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def shards(self, **more):
        data = {"tests": [{"ws": "rattle", "labels": ["//a:t", "//b:t"]}], "proofs": [{"ws": "rattle", "labels": ["//c:p"]}],
                "not_run": ["rattle://d:t"], "errors": []}
        data.update(more)
        path = self.dir / "shards.json"
        path.write_text(json.dumps(data))
        return path

    def go(self, fake, **more):
        a = argparse.Namespace(root=str(self.dir), shards=str(self.shards(**more)), instance="pr-7", compiler="artifact abc",
                               limit_minutes=1, bazel="bazel", summary=str(self.summary), github_output=str(self.out))
        outcome = R.run(a, bazel_call=fake)
        return outcome, dict(line.split("=", 1) for line in self.out.read_text().splitlines())


class Answer(Case):
    def test_status_zero_is_a_pass_and_counts_every_target_with_the_ones_left_out(self):
        outcome, out = self.go(Fake(self.dir))
        self.assertEqual((outcome, out["outcome"], out["checked"]), ("pass", "pass", "4"))

    def test_a_failing_target_is_not_a_pass(self):
        outcome, out = self.go(Fake(self.dir, {"test": (3, "//a:t FAILED")}))
        self.assertEqual((outcome, out["outcome"], out["checked"]), ("failed", "failed", "none"))

    def test_proof_targets_with_no_test_among_them_are_decided_by_a_build(self):
        only = dict(tests=[], proofs=[{"ws": "rattle", "labels": ["//c:p"]}], not_run=[])
        for build, want in (((0, ""), "pass"), ((1, "//c:p did not build"), "failed"), ((None, ""), "timeout")):
            with self.subTest(build=build):
                fake = Fake(self.dir, {"test": (4, ""), "build": build})
                self.assertEqual(self.go(fake, **only)[0], want)
                verbs = [next(a for a in c[1:] if not a.startswith("--")) for c in fake.commands]
                self.assertEqual(verbs, ["test", "build", "shutdown"])

    def test_status_four_for_a_selection_with_tests_is_not_a_pass(self):
        fake = Fake(self.dir, {"test": (4, "")})
        self.assertEqual(self.go(fake)[0], "failed")
        self.assertFalse([c for c in fake.commands if "build" in c])

    def test_a_refusal_or_a_limit_is_unavailable_not_failed(self):
        for text in ("rpc error: RESOURCE_EXHAUSTED", "Invalid API key", "UNAUTHENTICATED", "exceeding your organization's limit"):
            with self.subTest(text=text):
                self.assertEqual(self.go(Fake(self.dir, {"test": (1, text)}))[0], "unavailable")
        self.assertEqual(self.go(Fake(self.dir, {"test": (34, "")}))[0], "unavailable")

    def test_exit_zero_after_a_warning_from_the_service_is_not_a_pass(self):
        text = 'WARNING: Remote Cache: UNAUTHENTICATED: Invalid API key "d***t"\nINFO: Build completed successfully'
        self.assertEqual(self.go(Fake(self.dir, {"test": (0, text)}))[0], "unavailable")
        self.assertEqual(self.go(Fake(self.dir, {"test": (0, "INFO: Build completed successfully")}))[0], "pass")
        self.assertEqual(R.classify(0, "WARNING: Remote Execution: x")[0], "unavailable")
        self.assertEqual(R.classify(0, "a test said: WARNING: Remote Cache is a phrase")[0], "pass")
        # The warning of a `test` that ended with status 4 counts for the `build` that follows it.
        only = dict(tests=[], proofs=[{"ws": "rattle", "labels": ["//c:p"]}], not_run=[])
        self.assertEqual(self.go(Fake(self.dir, {"test": (4, text)}), **only)[0], "unavailable")

    def test_a_result_from_a_cache_is_not_a_pass(self):
        for text in ("INFO: 3 processes: 2 remote cache hit, 1 internal.", "INFO: 12 processes: 10 disk cache hit, 2 remote."):
            with self.subTest(text=text):
                self.assertEqual(self.go(Fake(self.dir, {"test": (0, text)}))[0], "unavailable")
        self.assertEqual(R.classify(0, "INFO: 3 processes: 1 internal, 2 remote.")[0], "pass")

    def test_every_run_has_a_cache_name_of_its_own(self):
        names = []
        for _ in range(2):
            fake = Fake(self.dir)
            self.go(fake)
            names += [f for c in fake.commands for f in c if f.startswith("--remote_instance_name=")][:1]
        self.assertNotEqual(names[0], names[1])

    def test_a_timeout_is_a_timeout(self):
        self.assertEqual(self.go(Fake(self.dir, {"test": (None, "")}))[0], "timeout")

    def test_a_test_that_reads_the_whole_tree_is_never_run_or_counted_here(self):
        label = R.NEEDS_TREE[0]
        for where in (dict(tests=[{"ws": "rattle", "labels": ["//a:t", label]}]),
                      dict(proofs=[{"ws": "rattle", "labels": [label]}]),
                      dict(not_run=[f"rattle:{label}"])):
            with self.subTest(where=where):
                fake = Fake(self.dir)
                outcome, out = self.go(fake, **where)
                self.assertEqual((outcome, out["outcome"], out["checked"]), ("skipped", "skipped", "none"))
                self.assertEqual(fake.commands, [])
                self.assertIn("reads the whole source tree", self.summary.read_text())

    def test_every_test_that_needs_the_tree_is_a_test_of_this_tree(self):
        root = Path(R.__file__).resolve().parents[2] / "rattle"
        for label in R.NEEDS_TREE:
            package, name = label.lstrip("/").split(":")
            text = (root / package / "BUILD.bazel").read_text(encoding="utf-8")
            self.assertIn(f'name = "{name.removesuffix("_test")}"', text, label)

    def test_no_key_is_unavailable_and_runs_nothing(self):
        fake = Fake(self.dir)
        with mock.patch.dict(os.environ, {R.KEY_VARIABLE: ""}):
            outcome, out = self.go(fake)
        self.assertEqual((outcome, out["outcome"]), ("unavailable", "unavailable"))
        self.assertEqual(fake.commands, [])

    def test_a_selection_with_errors_or_in_other_workspaces_is_skipped_never_passed(self):
        self.assertEqual(self.go(Fake(self.dir), errors=["query failed"])[0], "skipped")
        self.assertEqual(self.go(Fake(self.dir), proofs=[{"ws": "stack", "labels": ["//x:p"]}])[0], "skipped")
        self.assertEqual(self.go(Fake(self.dir), not_run=["stack://x:p"])[0], "skipped")

    def test_a_crash_is_unavailable(self):
        def boom(*args):
            raise RuntimeError("no such file")
        a = ["run", "--root", str(self.dir), "--shards", str(self.shards()), "--instance", "pr-7", "--github-output", str(self.out)]
        with mock.patch.object(R, "Run", side_effect=boom):
            R.main(a)
        self.assertIn("outcome=unavailable", self.out.read_text())

    def test_skipped_and_unavailable_say_so_in_the_summary_and_that_github_gives_the_answer(self):
        self.go(Fake(self.dir, {"test": (34, "")}))
        text = self.summary.read_text()
        self.assertIn("could not be used", text)
        self.assertIn("jobs that run on GitHub give the answer", text)


class Key(Case):
    def test_the_key_is_in_no_command_and_no_stream_is_opened(self):
        fake = Fake(self.dir)
        self.go(fake)
        self.assertTrue(fake.commands)
        for command in fake.commands:
            self.assertFalse([a for a in command if KEY in a], command)
            self.assertFalse([a for a in command if a.startswith(R.FORBIDDEN_FLAGS)], command)
        built = [c for c in fake.commands if "--target_pattern_file" in " ".join(c)]
        self.assertTrue(all(any(a.startswith("--credential_helper=remote.buildbuddy.io=") for a in c) for c in built))
        names = {f for c in built for f in c if f.startswith("--remote_instance_name=")}
        self.assertEqual(len(names), 1)
        self.assertRegex(names.pop(), r"^--remote_instance_name=pr-7-[0-9a-f]{32}$")

    def test_the_flags_that_write_the_key_into_a_file_are_refused(self):
        for flag in ("--build_event_json_file=x", "--bes_backend=y", f"--remote_header=x-buildbuddy-api-key={KEY}",
                     "--remote_cache_header=a=b", "--execution_log_json_file=z"):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                R.check_arguments(["bazel", "build", flag])
        with self.assertRaises(ValueError):
            R.check_arguments(["bazel", "build", f"--x={KEY}"], KEY)

    def test_java_log_is_removed_and_a_file_that_still_has_the_key_makes_the_run_fail(self):
        fake = Fake(self.dir, leak=KEY)
        with keep_work(self):
            outcome, out = self.go(fake)
        self.assertEqual(outcome, "failed")
        self.assertFalse((fake.base / "java.log").exists())
        self.assertIn("other.log", self.summary.read_text())
        self.assertNotIn(KEY, self.summary.read_text() + self.out.read_text())

    def test_a_cleanup_that_can_not_be_confirmed_is_not_a_pass(self):
        # `shutdown` that fails or does not finish, and a run that left no output base to search
        for plan in ((1, ""), (None, "")):
            with self.subTest(plan=plan):
                outcome, out = self.go(Fake(self.dir, {"shutdown": plan}))
                self.assertEqual((outcome, out["outcome"], out["checked"]), ("unavailable", "unavailable", "none"))
                self.assertIn("could not be confirmed", self.summary.read_text())

        def no_base(command):
            return 0, ""
        self.assertEqual(self.go(no_base)[0], "unavailable")

    def test_a_file_that_can_not_be_removed_or_read_is_not_a_pass(self):
        base = self.dir / "root" / "hash"
        (base / "server").mkdir(parents=True)
        for name in ("unlink", "read_bytes"):
            (base / "java.log").write_bytes(b"x")
            (base / "command.log").write_bytes(b"x")
            with self.subTest(name=name), mock.patch.object(R.Path, name, side_effect=OSError("no")):
                self.assertTrue(R.clean_output(self.dir / "root", KEY)[1])
        self.assertEqual(R.clean_output(self.dir / "root", KEY), ([], []))

    @unittest.skipIf(os.name == "nt", "the stand-in for bazel is a script with a `#!` line")
    def test_after_a_timeout_the_server_is_stopped_and_the_log_removed_and_searched(self):
        # The real Run, with a stand-in for the bazel program: `test` writes java.log and command.log and hangs.
        bazel = self.dir / "bazel"
        marker = self.dir / "shut-down"
        bazel.write_text(f"""#!{sys.executable}
import os, sys, time
from pathlib import Path
base = Path(next(a for a in sys.argv if a.startswith("--output_user_root=")).split("=", 1)[1]) / "abc"
if sys.argv[-1] == "shutdown":
    Path({str(marker)!r}).write_text("yes")
    sys.exit(0)
(base / "server").mkdir(parents=True, exist_ok=True)
(base / "java.log").write_text(os.environ["{R.KEY_VARIABLE}"])
(base / "command.log").write_text(os.environ["{R.KEY_VARIABLE}"])
print("Loading: still here", flush=True)
time.sleep(60)
""")
        bazel.chmod(0o755)
        a = argparse.Namespace(root=str(self.dir), shards=str(self.shards()), instance="pr-7", compiler="artifact abc",
                               limit_minutes=0.05, bazel=str(bazel), summary=str(self.summary), github_output=str(self.out))
        printed = io.StringIO()
        with keep_work(self), contextlib.redirect_stdout(printed), mock.patch.dict(os.environ, {"RUNNER_TEMP": str(self.dir)}):
            outcome = R.run(a)
        self.assertEqual(outcome, "failed")          # the key was in command.log: that outweighs the timeout
        self.assertTrue(marker.exists(), "shutdown did not run")
        self.assertEqual(list(self.dir.glob("remote-*/out/abc/java.log")), [])
        self.assertIn("command.log", self.summary.read_text())
        self.assertIn("Loading: still here", printed.getvalue())
        self.assertNotIn(KEY, self.summary.read_text() + self.out.read_text())

    def test_the_instance_of_a_pull_request_is_its_own_and_nothing_else_has_one(self):
        self.assertEqual(R.instance_name("pull_request", "42"), "pr-42")
        for event, number in (("push", "42"), ("merge_group", ""), ("pull_request", "x y"), ("pull_request", "")):
            with self.subTest(event=event), self.assertRaises(ValueError):
                R.instance_name(event, number)

    def test_the_helper_prints_the_key_as_a_header_and_nothing_else_and_stops_without_one(self):
        helper = str(Path(R.__file__).parent / "buildbuddy-helper")
        done = subprocess.run([sys.executable, helper, "get"], input="{}", capture_output=True, text=True,
                              env={**os.environ, R.KEY_VARIABLE: KEY})
        self.assertEqual(json.loads(done.stdout), {"headers": {"x-buildbuddy-api-key": [KEY]}})
        self.assertEqual(done.stderr, "")
        env = {k: v for k, v in os.environ.items() if k != R.KEY_VARIABLE}
        done = subprocess.run([sys.executable, helper, "get"], input="{}", capture_output=True, text=True, env=env)
        self.assertEqual((done.returncode, done.stdout), (1, ""))
        self.assertNotEqual(subprocess.run([sys.executable, helper, "store"], capture_output=True, text=True).returncode, 0)

    def test_the_rc_file_for_bazel_holds_no_key_and_no_header(self):
        text = (Path(R.__file__).parent / "buildbuddy.bazelrc").read_text()
        self.assertNotIn("header", text)
        self.assertNotIn("api", text.lower().replace("remote_executor", ""))
        self.assertIn("--remote_download_minimal", text)
        self.assertIn("build:buildbuddy --noremote_upload_local_results", text.splitlines())


if __name__ == "__main__":
    unittest.main()
