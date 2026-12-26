# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`cargo rattle check`, `watch`, `test` and `doctor` for a Mac, on any system. The Mac is the module's own globals, set
for the test, and the compiler is a stand-in that writes a file: what only a Mac can show (that the real compiler
builds, that macOS lets the program start, that `xattr` says what these tests suppose) is
checked by the workflow rattle-macos-ci on a Mac, not here.

Run: python3 -m unittest discover -s tests -p 'test_macos_check.py' -v
"""

import argparse
import io
import os
import subprocess
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from test_cargo_rattle import _cwd, cargo_rattle as m, run_cargo_rattle
from test_macos import _compiler, on_a_mac

NAMES = ("rattle", "rattle-aarch64-macos", "arm64-macos")


def fake_build(seen):
    def run(job, command, *rest, **keywords):
        seen.append(command)
        out = command[command.index("--output") + 1]
        Path(out if Path(out).is_absolute() else Path.cwd() / out).write_bytes(b"x")
        return 0, "", "note: this build checks no proof\n"
    return run


class Project(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, RATTLE_STD=""))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.package = self.tmp / "package"
        self.package.mkdir()
        _compiler(self.package)
        for patch in (on_a_mac(), mock.patch.object(m, "compiler_names", lambda: NAMES)):
            patch.start()
            self.addCleanup(patch.stop)
        with _cwd(self.tmp):
            code, out, err = run_cargo_rattle("new", "hello")
        self.assertEqual(code, 0, out + err)
        self.folder = self.tmp / "hello"

    def namespace(self, **more):
        args = dict(manifest_path=None, compiler=str(self.package), features=[], all_features=False,
                    no_default_features=False, offline=False, locked=False, release=False, jobs=None, bin=None,
                    lib=False, target_dir=None, quiet=False, verbose=False, message_format="human", run=False,
                    test=False, prove=False, errors=3, color="never", poll=50, prove_after=None)
        args.update(more)
        return argparse.Namespace(**args)


class CheckTests(Project):
    def test_check_on_a_mac_is_one_build_of_the_program_that_says_nothing_was_proved(self):
        seen = []
        with mock.patch.object(m.Build, "run", fake_build(seen)), _cwd(self.folder):
            code, out, err = run_cargo_rattle("check", "--compiler", str(self.package))
        self.assertEqual(code, 0, out + err)
        builds = [c for c in seen if c[1] == "build"]
        self.assertEqual(len(builds), 1)
        # the warnings, as on Linux; the compiler takes an ARM64 target only for a step that makes code
        self.assertEqual([c[1] for c in seen if c[1] != "build"], ["lint"])
        self.assertNotIn("--target", seen[-1])
        command = builds[0]
        self.assertEqual(command[1:3], ["build", "--unproved"])
        self.assertEqual(command[command.index("--target") + 1], "arm64-macos")
        self.assertNotIn(self.folder.joinpath("target", "debug").as_posix(), command[command.index("--output") + 1])
        self.assertTrue((self.folder / "target" / "check").is_dir())
        self.assertNotIn("only Linux", out + err)

    def test_check_names_the_error_that_the_compiler_found_and_fails(self):
        def run(job, command, *rest, **keywords):
            return 1, "", "error: cannot find value `x` in this scope\n --> src/main.rt:2:5\n"
        with mock.patch.object(m.Build, "run", run), _cwd(self.folder):
            code, out, err = run_cargo_rattle("check", "--compiler", str(self.package))
        self.assertNotEqual(code, 0)
        self.assertIn("cannot find value", out + err)

    def test_check_of_a_library_alone_says_why_not(self):
        with _cwd(self.tmp):
            code, out, err = run_cargo_rattle("new", "--lib", "tools")
        self.assertEqual(code, 0, out + err)
        seen = []
        with mock.patch.object(m.Build, "run", fake_build(seen)), _cwd(self.tmp / "tools"):
            code, out, err = run_cargo_rattle("check", "--compiler", str(self.package))
        self.assertNotEqual(code, 0)
        self.assertEqual(seen, [])
        self.assertIn("only together with a program", out + err)

    def test_the_build_of_a_library_is_still_refused_in_words(self):
        with _cwd(self.tmp):
            code, out, err = run_cargo_rattle("new", "--lib", "tools")
        with mock.patch.object(m.Build, "run", fake_build([])), _cwd(self.tmp / "tools"):
            code, out, err = run_cargo_rattle("build", "--compiler", str(self.package))
        self.assertNotEqual(code, 0)
        self.assertIn("a Mac", out + err)

    def test_watch_checks_as_check_does_and_says_nothing_is_proved(self):
        seen = []
        shown = io.StringIO()
        with mock.patch.object(m.Build, "run", fake_build(seen)), _cwd(self.folder):
            watch = m.Watch(self.namespace(), shown)
            watch.cycle()
        builds = [c for c in seen if c[1] == "build"]
        self.assertEqual(len(builds), 1)
        self.assertEqual(builds[0][1:3], ["build", "--unproved"])
        self.assertTrue(watch.result.ok, watch.result.problem)
        self.assertIsNone(watch.result.problem)
        self.assertNotIn("proved by", shown.getvalue())

    def test_the_note_after_a_check_says_where_proofs_are(self):
        self.assertIn("on Linux only", m.not_checked_note())


class OneStepCommandTests(Project):
    def test_contracts_and_try_say_that_they_are_not_on_a_mac_yet_and_run_no_compiler(self):
        (self.folder / "Cargo.toml").write_text('[package]\nname = "hello"\nversion = "0.1.0"\n', encoding="utf-8")
        for name in ("contracts", "try"):
            seen = []
            with self.subTest(name), mock.patch.object(m.Build, "run", fake_build(seen)), _cwd(self.folder):
                code, out, err = run_cargo_rattle(name, "--compiler", str(self.package))
                self.assertNotEqual(code, 0)
                self.assertIn("`cargo rattle %s` is not there on a Mac yet" % name, out + err)
                self.assertEqual(seen, [])


class TestTests(Project):
    def test_test_on_a_mac_without_a_bazel_module_names_what_works_there(self):
        with _cwd(self.folder):
            code, out, err = run_cargo_rattle("test", "--compiler", str(self.package))
        self.assertNotEqual(code, 0)
        self.assertIn("test --doc", err)
        self.assertIn("nothing that is built on a Mac is proved", err)


class DocTestCommand(unittest.TestCase):
    def test_a_doc_test_on_a_mac_is_built_from_the_library_sources_for_arm64_macos(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac(), mock.patch.object(m, "compiler_names", lambda: NAMES):
            compiler = Path(tmp) / "package"
            compiler.mkdir()
            _compiler(compiler)
            crates = {"tools": ("src/lib.rt", [])}
            command = m.build_command(compiler, crates, mock.Mock(crate="tools"), Path("example.rt"), Path("out"))
        self.assertEqual(command[1:6], ["build", "--unproved", "--target", "arm64-macos", "--crate-name"])
        self.assertNotIn("--baseline", command)
        std = [w for w in command if w.startswith("std=")][0]
        self.assertIn("library", std)
        self.assertEqual(std.count(","), 6)
        self.assertFalse(any(".rti" in w for w in command))

    def test_bench_on_a_mac_builds_the_program_and_not_a_linux_one(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac(), mock.patch.object(m, "compiler_names", lambda: NAMES):
            package = Path(tmp)
            (package / "package" / "library" / "std" / "src").mkdir(parents=True)
            (package / "package" / "library" / "std" / "src" / "lib.rt").write_text("", encoding="utf-8")
            args = mock.Mock(locked=False, sample_size=100, warm_up_time=0, bench=[], filter=None, no_run=True,
                             compiler=None)
            ran = []
            with mock.patch.object(m, "package_root", lambda _: package), \
                    mock.patch.object(m, "bench_targets", lambda _: [("sort", package / "benches" / "sort.rt")]), \
                    mock.patch.object(m, "doc_crates", lambda _: []), \
                    mock.patch.object(m, "find_compiler", lambda _: package / "package"), \
                    mock.patch.object(m.subprocess, "run",
                                      lambda command, **kw: ran.append(command) or mock.Mock(returncode=0, stdout="")), \
                    mock.patch("builtins.print"):
                m.cmd_bench(args)
        self.assertEqual(ran[0][1:5], ["build", "--unproved", "--target", "arm64-macos"])

    def test_fuzz_still_says_no_on_a_mac(self):
        with on_a_mac(), self.assertRaises(SystemExit):
            m.app_command(Path("x"), {}, [], Path("e.rt"), Path("o"))


class DoctorTests(unittest.TestCase):
    def test_macos_14_is_an_error_that_names_macos_15(self):
        with mock.patch.object(m._platform, "system", return_value="Darwin"), \
                mock.patch.object(m._platform, "mac_ver", return_value=("14.6.1", ("", "", ""), "arm64")):
            status, label, detail, fix = m._doctor_check_os()
        self.assertEqual((status, label, detail), ("error", "macOS", "14.6.1"))
        self.assertIn("macOS 15", fix)

    def test_macos_15_and_27_are_fine(self):
        for version in ("15.0", "26.2", "27.0.1"):
            with mock.patch.object(m._platform, "system", return_value="Darwin"), \
                    mock.patch.object(m._platform, "mac_ver", return_value=(version, ("", "", ""), "arm64")):
                self.assertEqual(m._doctor_check_os()[0], "ok", version)

    def test_a_python_that_says_10_16_is_asked_again_and_is_not_blamed(self):
        done = subprocess.CompletedProcess([], 0, stdout="15.4\n", stderr="")
        with mock.patch.object(m._platform, "system", return_value="Darwin"), \
                mock.patch.object(m._platform, "mac_ver", return_value=("10.16", ("", "", ""), "arm64")), \
                mock.patch.object(m.subprocess, "run", return_value=done):
            self.assertEqual(m._doctor_check_os()[:3], ("ok", "macOS", "15.4"))
        with mock.patch.object(m._platform, "system", return_value="Darwin"), \
                mock.patch.object(m._platform, "mac_ver", return_value=("10.16", ("", "", ""), "arm64")), \
                mock.patch.object(m.subprocess, "run", side_effect=OSError("no sw_vers")):
            self.assertEqual(m._doctor_check_os()[0], "warning")

    def test_an_intel_mac_is_an_error_and_a_python_under_rosetta_is_told_apart(self):
        for translated, words in (("0", "Intel Mac"), ("1", "Rosetta")):
            done = subprocess.CompletedProcess([], 0, stdout=translated + "\n", stderr="")
            with mock.patch.object(m._platform, "machine", return_value="x86_64"), \
                    mock.patch.object(m._platform, "system", return_value="Darwin"), \
                    mock.patch.object(m.subprocess, "run", return_value=done):
                status, label, detail, fix = m._doctor_check_arch()
            self.assertEqual(status, "error")
            self.assertIn(words, detail + fix)

    def test_the_other_systems_are_unchanged(self):
        with mock.patch.object(m._platform, "machine", return_value="x86_64"), \
                mock.patch.object(m._platform, "system", return_value="Linux"):
            self.assertEqual(m._doctor_check_arch()[0], "ok")
        with mock.patch.object(m._platform, "system", return_value="Linux"):
            self.assertIsNone(m._doctor_check_mac_package(mock.Mock()))
            self.assertFalse(m._quarantined("/x"))

    def _mac_package(self, tmp, dylib=True):
        compiler = _compiler(tmp)
        if dylib:
            (Path(tmp) / "libantt_facade.dylib").write_bytes(b"x")
        return compiler

    def test_a_quarantined_compiler_is_an_error_with_the_one_line_that_mends_it(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(m._platform, "system", return_value="Darwin"):
            compiler = self._mac_package(tmp)
            marked = subprocess.CompletedProcess([], 0, stdout=b"0083;x;Safari;", stderr=b"")
            with mock.patch.object(m.subprocess, "run", return_value=marked) as run:
                status, label, detail, fix = m._doctor_check_mac_package(compiler)
                self.assertEqual(m._doctor_check_compiler_runs(compiler)[0], "skip")
            self.assertEqual(run.call_args[0][0][:3], ["/usr/bin/xattr", "-p", "com.apple.quarantine"])
            self.assertEqual((status, label), ("error", "Mac package"))
            self.assertIn("xattr -dr com.apple.quarantine %s" % tmp, fix)

    def test_a_clean_package_is_ok_and_a_missing_library_is_an_error(self):
        clean = subprocess.CompletedProcess([], 1, stdout=b"", stderr=b"No such xattr")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(m._platform, "system", return_value="Darwin"), \
                mock.patch.object(m.subprocess, "run", return_value=clean):
            compiler = self._mac_package(tmp)
            self.assertEqual(m._doctor_check_mac_package(compiler)[0], "ok")
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(m._platform, "system", return_value="Darwin"), \
                mock.patch.object(m.subprocess, "run", return_value=clean):
            compiler = self._mac_package(tmp, dylib=False)
            status, label, detail, fix = m._doctor_check_mac_package(compiler)
            self.assertEqual(status, "error")
            self.assertIn("libantt_facade.dylib", detail)


if __name__ == "__main__":
    unittest.main()
