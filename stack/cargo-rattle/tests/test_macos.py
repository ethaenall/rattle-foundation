# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle` on a Mac: the compiler package is `rattle-aarch64-macos`, a build is told
`--target arm64-macos`, nothing is proved there and `prove` and `doctor` say so, and a build never fails for want of a
proof. They run on any system: the Mac is the module's own globals, set for the test.

Run: python3 -m unittest discover -s tests -p 'test_macos.py' -v
"""

import os
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from test_cargo_rattle import _cwd, cargo_rattle as m, run_cargo_rattle


def _compiler(tmp, target="arm64-macos"):
    exe = Path(tmp) / "rattle"
    exe.write_bytes(b"#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    std = Path(tmp) / "library"
    for name in ("core", "alloc", "std", "os", "access", "heap", "global"):
        (std / name / "src").mkdir(parents=True)
        (std / name / "src" / "lib.rt").write_text("", encoding="utf-8")
    with mock.patch.object(m, "compiler_names", lambda: ("rattle", "rattle-aarch64-macos", target)):
        return m.Compiler(exe, std)


def on_a_mac():
    return mock.patch.multiple(m, IS_MAC=True, IS_WINDOWS=False)


@mock.patch.dict(os.environ, RATTLE_STD="")
class MacTests(unittest.TestCase):
    def test_the_package_names_a_mac_and_the_target_is_arm64_macos(self):
        with on_a_mac():
            self.assertEqual(m.compiler_names(), ("rattle", "rattle-aarch64-macos", "arm64-macos"))
        self.assertEqual(m.MACOS_PACKAGE, "rattle-aarch64-macos.tar.gz")

    def test_a_compiler_for_the_mac_is_foreign_and_not_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _compiler(tmp)
            self.assertTrue(compiler.foreign)
            self.assertFalse(compiler.windows)
            self.assertEqual(compiler.system, "macOS")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(_compiler(tmp, "x86_64-linux").foreign)

    def test_the_target_is_passed_for_a_mac_and_not_for_linux(self):
        for target, flags in (("arm64-macos", ["--target", "arm64-macos"]), ("x86_64-linux", [])):
            with tempfile.TemporaryDirectory() as tmp:
                job = mock.Mock()
                job.compiler = _compiler(tmp, target)
                owner = next(c for c in vars(m).values() if isinstance(c, type) and "target_flags" in vars(c))
                self.assertEqual(owner.target_flags(job), flags)

    def test_the_library_of_a_mac_is_its_sources(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            compiler = _compiler(tmp)
            self.assertEqual(compiler.libraries(), list(m._DOC_LIBRARIES))
            words = m._library_words(compiler.std, compiler.libraries(), Path(tmp))
            self.assertEqual([w.split("=")[0] for w in words], ["core", "os", "global", "access", "alloc", "heap", "std"])
            self.assertTrue(words[0].endswith("library/core/src/lib.rt") or words[0].endswith("library\\core\\src\\lib.rt"))
            self.assertEqual(words[-1].split(",")[1:], ["core", "os", "access", "heap", "global", "alloc"])
            self.assertEqual(m._std_name(), "library")

    def test_a_package_for_the_mac_is_found_by_its_library_folder(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            _compiler(tmp)
            self.assertIsNotNone(m._compiler_in(Path(tmp)))
            self.assertIsNone(m._compiler_problem(Path(tmp)))
            self.assertIsNone(m._compiler_in(Path(tmp) / "nowhere"))

    def test_what_needs_the_steps_one_by_one_says_so_on_a_mac(self):
        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            compiler = _compiler(tmp)
            with self.assertRaises(SystemExit):
                m.refuse_on_mac(compiler, "`cargo rattle check`")
        with tempfile.TemporaryDirectory() as tmp:
            m.refuse_on_mac(_compiler(tmp, "x86_64-linux"), "`cargo rattle check`")

    def test_a_build_on_a_mac_is_one_command_for_the_whole_program_and_says_not_proved(self):
        seen = []

        def run(job, command, *rest, **keywords):
            seen.append(command)
            out = command[command.index("--output") + 1]
            Path(out if Path(out).is_absolute() else Path.cwd() / out).write_bytes(b"x")
            return 0, "", "note: this build checks no proof\n"

        with tempfile.TemporaryDirectory() as tmp, on_a_mac():
            package = Path(tmp) / "package"
            package.mkdir()
            _compiler(package)
            with mock.patch.object(m, "compiler_names", lambda: ("rattle", "rattle-aarch64-macos", "arm64-macos")), \
                    mock.patch.object(m.Build, "run", run), _cwd(Path(tmp)):
                code, out, err = run_cargo_rattle("new", "hello")
                self.assertEqual(code, 0, out + err)
                with _cwd(Path(tmp) / "hello"):
                    code, out, err = run_cargo_rattle("build", "--compiler", str(package))
            self.assertEqual(code, 0, out + err)
        self.assertEqual(len(seen), 1)
        command = seen[0]
        self.assertEqual(command[1:3], ["build", "--unproved"])
        self.assertEqual(command[command.index("--target") + 1], "arm64-macos")
        self.assertNotIn("--baseline", command)
        self.assertEqual([w for w in command if w.startswith("std=")][0].count(","), 6)
        self.assertFalse(any(w.endswith(".rti") for w in command))
        self.assertIn("nothing was proved", err + out)

    def test_a_mac_has_no_proofs_and_prove_says_where(self):
        with on_a_mac(), self.assertRaises(SystemExit) as raised:
            m.Prove(mock.Mock())
        self.assertIn("Linux only", str(raised.exception))
        self.assertIn("macOS", str(raised.exception))

    def test_doctor_has_no_kit_and_says_that_nothing_on_a_mac_is_proved(self):
        with on_a_mac():
            status, label, detail, fix = m._doctor_check_prove_kit(None)
        self.assertEqual((status, label), ("skip", "Proof kit"))
        self.assertIn("nothing", fix)
        self.assertNotIn("wsl", fix)

    def test_doctor_names_the_mac_package_when_there_is_no_compiler(self):
        with mock.patch.object(m._platform, "system", lambda: "Darwin"):
            status, label, detail, fix = m._doctor_check_compiler(None)
        self.assertEqual(status, "error")
        self.assertIn("rattle-aarch64-macos.tar.gz", fix)

    def test_the_note_says_that_proofs_are_linux_only_on_a_mac(self):
        with on_a_mac():
            self.assertIn("on Linux only", m.not_checked_note())


if __name__ == "__main__":
    unittest.main()
