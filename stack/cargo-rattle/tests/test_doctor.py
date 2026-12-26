# Copyright 2026 Rattle Foundation
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle doctor`.

Each check is tested in isolation with mocks, then the full command is run
through ``run_cargo_rattle`` for text output, JSON output, the error exit
code, and the success path.

Run: python3 -m unittest discover -s tests -p 'test_doctor.py' -v
"""

import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from test_cargo_rattle import cargo_rattle, interface_package, run_cargo_rattle

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fake_compiler(tmp, *, with_std=True, crates=("core", "alloc", "std"),
                   with_prove_kit=False):
    """Create a fake compiler tree under *tmp* and return a Compiler."""
    exe = Path(tmp) / ("rattle.exe" if cargo_rattle.IS_WINDOWS else "rattle")
    exe.write_bytes(b"#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    std = Path(tmp) / "std"
    std.mkdir(exist_ok=True)
    if with_std:
        for name in crates:
            (std / (name + ".rti")).write_text("", encoding="utf-8")
    if with_prove_kit:
        prove = Path(tmp) / "prove"
        prove.mkdir(exist_ok=True)
        (prove / "KIT.json").write_text("{}", encoding="utf-8")
    return cargo_rattle.Compiler(exe, std)


def _doctor_results(**overrides):
    """Return a list of 15 (status, label, detail, remedy) tuples that look
    like an all-ok run, with any *overrides* patched in by label name.

    Use ``_doctor_results(Python=("error", "Python", "3.9", "install 3.11+"))``
    to override a single check.
    """
    defaults = [
        ("ok", "Python", "3.12.0", None),
        ("ok", "macOS", "15.2", None),
        ("ok", "Architecture", "x86_64", None),
        ("ok", "Compiler", "/usr/local/bin/rattle", None),
        ("ok", "Compiler runs", "exit 0", None),
        ("ok", "Standard library", "3 crates in /usr/local/std", None),
        ("ok", "Proof kit", "/usr/local/prove", None),
        ("ok", "Memory", "5.0GiB free of 8.0GiB", None),
        ("skip", "AVX2", "not Linux", None),
        ("ok", "C compiler", "clang 16.0", None),
        ("ok", "AnTT", "/usr/local/bin/antt", None),
        ("ok", "Toolchain", "stable (default)", None),
        ("ok", "Home directory", "/Users/x/.rattle", None),
        ("ok", "Trial build", "a new package built and ran", None),
        ("ok", "Trial proof", "a new package was proved in 12 s", None),
    ]
    result = []
    for status, label, detail, remedy in defaults:
        if label in overrides:
            result.append(overrides[label])
        else:
            result.append((status, label, detail, remedy))
    return result


def _can_chmod_restrict():
    """Return False if chmod 0o444 would not actually restrict writes
    (running as root, or on Windows where POSIX bits don't apply)."""
    if os.name == "nt":
        return False
    return os.getuid() != 0


# ---------------------------------------------------------------------------
# Individual check tests
# ---------------------------------------------------------------------------

class DoctorCheckPythonTests(unittest.TestCase):
    """_doctor_check_python: always ok (old Python never reaches doctor)."""

    def test_current_python_is_ok(self):
        status, label, detail, remedy = cargo_rattle._doctor_check_python()
        self.assertEqual(status, "ok")
        self.assertEqual(label, "Python")
        self.assertIn(str(sys.version_info.major), detail)
        self.assertIsNone(remedy)


class DoctorCheckOsTests(unittest.TestCase):
    """_doctor_check_os: reports the platform."""

    def test_darwin(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            with mock.patch.object(cargo_rattle._platform, "mac_ver",
                                   return_value=("15.2", ("", "", ""), "")):
                status, label, detail, _ = cargo_rattle._doctor_check_os()
        self.assertEqual(status, "ok")
        self.assertEqual(label, "macOS")
        self.assertIn("15.2", detail)

    def test_linux(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            with mock.patch.object(cargo_rattle._platform, "freedesktop_os_release",
                                   return_value={"NAME": "Ubuntu", "VERSION_ID": "24.04"}):
                status, label, detail, _ = cargo_rattle._doctor_check_os()
        self.assertEqual(status, "ok")
        self.assertEqual(label, "Linux")
        self.assertIn("Ubuntu", detail)

    def test_linux_no_os_release(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(cargo_rattle._platform, "freedesktop_os_release",
                               side_effect=OSError("not available")), \
             mock.patch.object(cargo_rattle._platform, "release", return_value="6.8.0-50-generic"):
            status, label, detail, _ = cargo_rattle._doctor_check_os()
        self.assertEqual(status, "ok")
        self.assertEqual(label, "Linux")
        self.assertIn("6.8.0", detail)

    def test_windows(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Windows"):
            with mock.patch.object(cargo_rattle._platform, "version", return_value="10.0.22631"):
                status, label, detail, _ = cargo_rattle._doctor_check_os()
        self.assertEqual(status, "ok")
        self.assertEqual(label, "Windows")
        self.assertIn("10.0", detail)

    def test_unknown_os(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="FreeBSD"):
            status, label, detail, _ = cargo_rattle._doctor_check_os()
        self.assertEqual(status, "warning")
        self.assertIn("untested", detail)


class DoctorCheckArchTests(unittest.TestCase):
    """_doctor_check_arch: normalises the CPU name."""

    def test_x86_64(self):
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            status, _, detail, remedy = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "ok")
        self.assertEqual(detail, "x86_64")
        self.assertIsNone(remedy)

    def test_amd64_normalised(self):
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="AMD64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Windows"):
            status, _, detail, _ = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "ok")
        self.assertEqual(detail, "x86_64")

    def test_arm64_macos(self):
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="arm64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            status, _, detail, remedy = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "ok")
        self.assertEqual(detail, "arm64")
        self.assertIsNone(remedy)

    def test_arm64_linux_warns(self):
        """arm64 Linux has no compiler package — this should be a warning."""
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="aarch64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            status, _, detail, remedy = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "warning")
        self.assertEqual(detail, "arm64")
        self.assertIn("#31", remedy)

    def test_aarch64_normalised(self):
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="aarch64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            status, _, detail, _ = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "ok")
        self.assertEqual(detail, "arm64")

    def test_unknown_arch(self):
        with mock.patch.object(cargo_rattle._platform, "machine", return_value="riscv64"):
            status, _, detail, _ = cargo_rattle._doctor_check_arch()
        self.assertEqual(status, "warning")
        self.assertIn("untested", detail)


class DoctorCheckCompilerTests(unittest.TestCase):
    """_doctor_check_compiler: reports a Compiler or its absence."""

    def test_compiler_found(self):
        fake = cargo_rattle.Compiler(Path("/usr/local/bin/rattle"), Path("/usr/local/std"))
        status, _, detail, remedy = cargo_rattle._doctor_check_compiler(fake)
        self.assertEqual(status, "ok")
        self.assertIn("rattle", detail)
        self.assertIsNone(remedy)

    def test_compiler_not_found(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"):
            status, _, detail, remedy = cargo_rattle._doctor_check_compiler(None)
        self.assertEqual(status, "error")
        self.assertIn("not found", detail)
        self.assertIn(cargo_rattle._INSTALL_URL, remedy)

    def test_compiler_not_found_on_mac(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            status, _, detail, remedy = cargo_rattle._doctor_check_compiler(None)
        self.assertEqual(status, "error")
        self.assertIn("rattle-aarch64-macos.tar.gz", remedy)
        self.assertIn(cargo_rattle._INSTALL_URL, remedy)

    def test_compiler_not_found_on_arm64_linux(self):
        """arm64 Linux gets a specific message, not 'download the compiler'."""
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="aarch64"):
            status, _, detail, remedy = cargo_rattle._doctor_check_compiler(None)
        self.assertEqual(status, "error")
        self.assertIn("#31", remedy)
        self.assertNotIn("download the compiler", remedy)

    def test_compiler_error_from_die(self):
        """When locate_compiler die()s, the message is shown."""
        msg = "cargo rattle: the toolchain nightly is not installed"
        status, _, detail, remedy = cargo_rattle._doctor_check_compiler(None, msg)
        self.assertEqual(status, "error")
        self.assertEqual(detail, "configuration error")
        self.assertEqual(remedy, msg)


# The answer to --help is not also the answer to xattr (tested in test_macos_check.py).
@mock.patch.object(cargo_rattle, "_quarantined", lambda path: False)
class DoctorCheckCompilerRunsTests(unittest.TestCase):
    """_doctor_check_compiler_runs: runs --help on the compiler."""

    def test_no_compiler_skips(self):
        status, _, detail, _ = cargo_rattle._doctor_check_compiler_runs(None)
        self.assertEqual(status, "skip")

    def test_compiler_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp)
            done = subprocess.CompletedProcess([], 0, stdout="usage: rattle STEP\n", stderr="")
            with mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
                status, _, detail, remedy = cargo_rattle._doctor_check_compiler_runs(compiler)
        self.assertEqual(status, "ok")
        self.assertIn("exit 0", detail)
        self.assertIsNone(remedy)

    def test_compiler_bad_exit(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp)
            done = subprocess.CompletedProcess([], 42, stdout="", stderr="")
            with mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
                status, _, detail, _ = cargo_rattle._doctor_check_compiler_runs(compiler)
        self.assertEqual(status, "error")
        self.assertIn("42", detail)

    def test_compiler_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp)
            with mock.patch.object(cargo_rattle.subprocess, "run",
                                   side_effect=subprocess.TimeoutExpired("rattle", 10)):
                status, _, detail, _ = cargo_rattle._doctor_check_compiler_runs(compiler)
        self.assertEqual(status, "error")


@interface_package()
class DoctorCheckStdlibTests(unittest.TestCase):
    """_doctor_check_stdlib: looks for core.rti, alloc.rti, std.rti."""

    def test_no_compiler_skips(self):
        status, _, _, _ = cargo_rattle._doctor_check_stdlib(None)
        self.assertEqual(status, "skip")

    def test_full_stdlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_std=True)
            status, _, detail, _ = cargo_rattle._doctor_check_stdlib(compiler)
        self.assertEqual(status, "ok")
        self.assertIn("3 crates", detail)

    def test_missing_crate(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_std=True, crates=("core",))
            status, _, detail, _ = cargo_rattle._doctor_check_stdlib(compiler)
        self.assertEqual(status, "error")
        self.assertIn("alloc", detail)
        self.assertIn("std", detail)

    def test_no_stdlib_at_all(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_std=False)
            status, _, detail, _ = cargo_rattle._doctor_check_stdlib(compiler)
        self.assertEqual(status, "error")
        self.assertIn("core", detail)

    def test_stdlib_permission_denied_returns_error_not_crash(self):
        """On Python 3.13 and before, a folder that cannot be searched makes Path.is_file() raise PermissionError."""
        _real = Path.is_file

        def locked(self):
            if "std" in self.parts[-2:]:
                raise PermissionError(13, "Permission denied", str(self))
            return _real(self)
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_std=True)
            with mock.patch.object(Path, "is_file", locked):
                status, _, detail, remedy = cargo_rattle._doctor_check_stdlib(compiler)
        self.assertEqual(status, "error")
        self.assertIn("Permission denied", detail)
        self.assertIsNotNone(remedy)

    def test_stdlib_listdir_oserror_uses_fallback_count(self):
        """When os.listdir raises OSError, the crate count falls back to 3."""
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_std=True)
            with mock.patch("os.listdir", side_effect=OSError("Permission denied")):
                status, _, detail, _ = cargo_rattle._doctor_check_stdlib(compiler)
        self.assertEqual(status, "ok")
        self.assertIn("3 crates", detail)


class DoctorCheckProveKitTests(unittest.TestCase):
    """_doctor_check_prove_kit: prove/KIT.json beside the compiler."""

    def test_no_compiler_skips(self):
        status, _, _, _ = cargo_rattle._doctor_check_prove_kit(None)
        self.assertEqual(status, "skip")

    def test_kit_present(self):
        """A kit that Kit.load accepts (its own tests are in test_prove.py)."""
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_prove_kit=True)
            kit = mock.Mock(data={"files": {"a": 1, "b": 2}}, folder=Path(tmp) / "prove")
            with interface_package(), \
                 mock.patch.object(cargo_rattle.Kit, "load", return_value=kit):
                status, _, detail, _ = cargo_rattle._doctor_check_prove_kit(compiler)
        self.assertEqual(status, "ok")
        self.assertIn("prove", detail)

    def test_kit_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_prove_kit=False)
            with interface_package():
                status, _, detail, remedy = cargo_rattle._doctor_check_prove_kit(compiler)
        self.assertEqual(status, "error")  # a machine that cannot prove has not passed
        self.assertIn("no proof kit", detail)
        self.assertIsNotNone(remedy)

    def test_windows_skips(self):
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp)
            with interface_package(windows=True):
                status, _, detail, _ = cargo_rattle._doctor_check_prove_kit(compiler)
        self.assertEqual(status, "skip")
        self.assertIn("Linux", detail)

    def test_kit_permission_denied_returns_error_not_crash(self):
        _real = Path.is_file

        def locked(self):
            if "prove" in self.parts:
                raise PermissionError(13, "Permission denied", str(self))
            return _real(self)
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_prove_kit=True)
            with interface_package(), mock.patch.object(Path, "is_file", locked):
                status, _, detail, remedy = cargo_rattle._doctor_check_prove_kit(compiler)
        self.assertEqual(status, "error")
        self.assertIn("Permission denied", detail)
        self.assertIsNotNone(remedy)


@mock.patch.object(cargo_rattle._platform, "machine", lambda: "x86_64")
class DoctorCheckAvx2Tests(unittest.TestCase):
    """_doctor_check_avx2: AVX2 on Linux."""

    def test_not_linux_skips(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            status, _, _, _ = cargo_rattle._doctor_check_avx2()
        self.assertEqual(status, "skip")

    def test_avx2_present(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            with mock.patch.object(Path, "read_text",
                                   return_value="flags : fpu vme de avx avx2 bmi1\n"):
                status, _, detail, _ = cargo_rattle._doctor_check_avx2()
        self.assertEqual(status, "ok")
        self.assertIn("supported", detail)

    def test_avx2_missing(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            with mock.patch.object(Path, "read_text",
                                   return_value="flags : fpu vme de sse sse2\n"):
                status, _, detail, remedy = cargo_rattle._doctor_check_avx2()
        self.assertEqual(status, "error")
        self.assertIn("not found", detail)
        self.assertIsNotNone(remedy)

    def test_cpuinfo_unreadable(self):
        with mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            with mock.patch.object(Path, "read_text", side_effect=OSError("gone")):
                status, _, _, _ = cargo_rattle._doctor_check_avx2()
        self.assertEqual(status, "skip")


class DoctorCheckCCompilerTests(unittest.TestCase):
    """_doctor_check_c_compiler: finds cc/gcc/clang."""

    def test_cc_found(self):
        done = subprocess.CompletedProcess([], 0, stdout="Apple clang 16.0\n")
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
            status, _, detail, _ = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "ok")
        self.assertIn("clang", detail)

    def test_cc_not_found_darwin(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler", return_value=None), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Darwin"):
            status, _, _, remedy = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "warning")
        self.assertIn("xcode-select", remedy)

    def test_cc_not_found_linux(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler", return_value=None), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"):
            status, _, _, remedy = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "warning")
        self.assertIn("gcc", remedy)

    def test_cc_skips_on_windows(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", True):
            status, _, detail, _ = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "skip")
        self.assertIn("Windows", detail)

    def test_cc_version_timeout(self):
        """A C compiler that times out is a warning, not ok."""
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("cc", 5)):
            status, _, detail, remedy = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "warning")
        self.assertIn("cannot run", detail)
        self.assertIsNotNone(remedy)

    def test_cc_oserror_warns(self):
        """A C compiler that cannot be started is a warning."""
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               side_effect=OSError("permission denied")):
            status, _, detail, remedy = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "warning")
        self.assertIn("cannot run", detail)
        self.assertIsNotNone(remedy)

    def test_cc_bad_exit_warns(self):
        """A failed --version is a warning, not ok."""
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="error\n")
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
            status, _, detail, remedy = cargo_rattle._doctor_check_c_compiler()
        self.assertEqual(status, "warning")
        self.assertIn("exits 1", detail)
        self.assertIsNotNone(remedy)


class DoctorCheckAnttTests(unittest.TestCase):
    """_doctor_check_antt: optional proof checker, looks beside compiler first."""

    def test_antt_on_path(self):
        done = subprocess.CompletedProcess([], 0, stdout="antt 0.5.0\n")
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "which_on_path",
                               return_value=Path("/usr/local/bin/antt")), \
             mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
            status, _, detail, _ = cargo_rattle._doctor_check_antt(None)
        self.assertEqual(status, "ok")
        self.assertIn("0.5.0", detail)

    def test_antt_beside_compiler(self):
        done = subprocess.CompletedProcess([], 0, stdout="antt 0.5.0\n")
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp)
            antt_exe = Path(tmp) / ("antt.exe" if cargo_rattle.IS_WINDOWS else "antt")
            antt_exe.write_bytes(b"#!/bin/sh\nexit 0\n")
            antt_exe.chmod(0o755)
            with mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
                status, _, detail, _ = cargo_rattle._doctor_check_antt(compiler)
        self.assertEqual(status, "ok")
        self.assertIn("0.5.0", detail)

    def test_antt_not_found(self):
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None):
            status, _, detail, remedy = cargo_rattle._doctor_check_antt(None)
        self.assertEqual(status, "skip")
        self.assertIn("optional", detail)
        self.assertIsNone(remedy)

    def test_antt_version_fails_oserror(self):
        """AnTT that cannot be started is a warning."""
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "which_on_path",
                               return_value=Path("/usr/local/bin/antt")), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               side_effect=OSError("permission denied")):
            status, _, detail, remedy = cargo_rattle._doctor_check_antt(None)
        self.assertEqual(status, "warning")
        self.assertIn("cannot run", detail)
        self.assertIsNotNone(remedy)

    def test_antt_bad_exit_warns(self):
        """A failed --version is a warning, not ok."""
        done = subprocess.CompletedProcess([], 1, stdout="", stderr="error\n")
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "which_on_path",
                               return_value=Path("/usr/local/bin/antt")), \
             mock.patch.object(cargo_rattle.subprocess, "run", return_value=done):
            status, _, detail, remedy = cargo_rattle._doctor_check_antt(None)
        self.assertEqual(status, "warning")
        self.assertIn("exits 1", detail)
        self.assertIsNotNone(remedy)

    def test_antt_timeout_warns(self):
        """AnTT that times out is a warning."""
        with mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle, "which_on_path",
                               return_value=Path("/usr/local/bin/antt")), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               side_effect=subprocess.TimeoutExpired("antt", 5)):
            status, _, detail, _ = cargo_rattle._doctor_check_antt(None)
        self.assertEqual(status, "warning")
        self.assertIn("cannot run", detail)


class DoctorCheckToolchainTests(unittest.TestCase):
    """_doctor_check_toolchain: active toolchain from rattle-toolchain.toml."""

    def test_toolchain_active(self):
        with mock.patch.object(cargo_rattle, "active_toolchain",
                               return_value=("stable", Path("/x"), "default")):
            status, _, detail, _ = cargo_rattle._doctor_check_toolchain(None)
        self.assertEqual(status, "ok")
        self.assertIn("stable", detail)
        self.assertIn("default", detail)

    def test_no_toolchain(self):
        with mock.patch.object(cargo_rattle, "active_toolchain", return_value=None):
            status, _, detail, _ = cargo_rattle._doctor_check_toolchain(None)
        self.assertEqual(status, "skip")
        self.assertIn("none", detail)

    def test_active_toolchain_raises_shows_error(self):
        """SystemExit from die() is shown as an error, not skip."""
        with mock.patch.object(cargo_rattle, "active_toolchain",
                               side_effect=SystemExit("the toolchain nightly is not installed")):
            status, _, detail, remedy = cargo_rattle._doctor_check_toolchain(None)
        self.assertEqual(status, "error")
        self.assertEqual(detail, "configuration error")
        self.assertIn("nightly", remedy)

    def test_rattle_compiler_env_shows_path(self):
        """$RATTLE_COMPILER shows the path, not 'None'."""
        with mock.patch.object(cargo_rattle, "active_toolchain",
                               return_value=(None, Path("/opt/rattle"), "$RATTLE_COMPILER")):
            status, _, detail, _ = cargo_rattle._doctor_check_toolchain(None)
        self.assertEqual(status, "ok")
        self.assertIn(str(Path("/opt/rattle")), detail)
        self.assertIn("$RATTLE_COMPILER", detail)
        self.assertNotIn("None", detail)

    def test_compiler_error_skips_toolchain(self):
        """When compiler_error is set, the Compiler line has the error."""
        status, _, detail, _ = cargo_rattle._doctor_check_toolchain("some error")
        self.assertEqual(status, "skip")
        self.assertIn("Compiler", detail)


class DoctorCheckHomeDirTests(unittest.TestCase):
    """_doctor_check_home_dir: ~/.rattle writable."""

    def test_home_dir_exists_and_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            rattle_dir = Path(tmp) / ".rattle"
            rattle_dir.mkdir()
            with mock.patch.object(cargo_rattle, "_home", return_value=Path(tmp)):
                status, _, detail, _ = cargo_rattle._doctor_check_home_dir()
        self.assertEqual(status, "ok")
        self.assertIn(".rattle", detail)

    def test_home_dir_will_be_created(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cargo_rattle, "_home", return_value=Path(tmp)):
                status, _, detail, _ = cargo_rattle._doctor_check_home_dir()
        self.assertEqual(status, "ok")
        self.assertIn("will be created", detail)

    def test_home_unknown(self):
        with mock.patch.object(cargo_rattle, "_home", return_value=None):
            status, _, detail, _ = cargo_rattle._doctor_check_home_dir()
        self.assertEqual(status, "warning")
        self.assertIn("cannot determine", detail)

    @unittest.skipUnless(_can_chmod_restrict(), "chmod 0o444 does not restrict on this system")
    def test_home_dir_not_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            rattle_dir = Path(tmp) / ".rattle"
            rattle_dir.mkdir()
            rattle_dir.chmod(0o444)
            try:
                with mock.patch.object(cargo_rattle, "_home", return_value=Path(tmp)):
                    status, _, detail, remedy = cargo_rattle._doctor_check_home_dir()
            finally:
                rattle_dir.chmod(0o755)
            self.assertEqual(status, "error")
            self.assertIn("not writable", detail)
            self.assertIn("chmod", remedy)

    @unittest.skipUnless(_can_chmod_restrict(), "chmod 0o444 does not restrict on this system")
    def test_home_parent_not_writable(self):
        """A parent with 0o444 must not raise PermissionError."""
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp) / "locked"
            parent.mkdir()
            parent.chmod(0o444)
            try:
                with mock.patch.object(cargo_rattle, "_home", return_value=parent):
                    status, _, detail, _ = cargo_rattle._doctor_check_home_dir()
            finally:
                parent.chmod(0o755)
            self.assertEqual(status, "warning")
            self.assertIn("not writable", detail)


# ---------------------------------------------------------------------------
# Formatter tests
# ---------------------------------------------------------------------------

class DoctorTextOutputTests(unittest.TestCase):
    """_doctor_text: human-readable table."""

    def test_all_ok(self):
        results = _doctor_results()
        text = cargo_rattle._doctor_text(results)
        self.assertIn("All checks passed", text)
        for _, label, _, _ in results:
            self.assertIn(label, text)

    def test_a_quick_run_says_that_the_trial_was_left_out(self):
        results = _doctor_results(
            **{"Trial build": ("skip", "Trial build", "left out by --quick", None),
               "Trial proof": ("skip", "Trial proof", "left out by --quick", None)})
        text = cargo_rattle._doctor_text(results)
        self.assertIn("All checks passed", text)
        self.assertIn("The trial was left out", text)
        self.assertNotIn("The trial was left out", cargo_rattle._doctor_text(_doctor_results()))

    def test_one_error_shows_remedy(self):
        results = _doctor_results(
            Compiler=("error", "Compiler", "not found", "download the compiler"))
        text = cargo_rattle._doctor_text(results)
        self.assertIn("1 error found", text)
        self.assertIn("fix: download the compiler", text)

    def test_ok_remedy_not_shown(self):
        """Remedies for ok checks must not appear in the output."""
        results = [("ok", "Python", "3.12.0", "needs 3.11+")]
        text = cargo_rattle._doctor_text(results)
        self.assertNotIn("fix:", text)
        self.assertNotIn("needs 3.11+", text)

    def test_warnings_no_errors(self):
        results = _doctor_results(
            Architecture=("warning", "Architecture", "riscv64 (untested)", None))
        text = cargo_rattle._doctor_text(results)
        self.assertIn("1 warning", text)
        self.assertIn("no errors", text)

    def test_skip_shows_dash(self):
        results = _doctor_results(
            AnTT=("skip", "AnTT", "not found (optional)", None))
        text = cargo_rattle._doctor_text(results)
        # The dash must appear as the status tag for the AnTT line, not just
        # anywhere in the output (paths contain dashes too).
        self.assertRegex(text, r"AnTT\s+-\s+")

    def test_multiple_errors_plural(self):
        results = _doctor_results(
            Compiler=("error", "Compiler", "not found", "download"),
            AVX2=("error", "AVX2", "not found", "need avx2"))
        text = cargo_rattle._doctor_text(results)
        self.assertIn("2 errors found", text)

    def test_warning_remedy_shown(self):
        results = _doctor_results(
            **{"C compiler": ("warning", "C compiler", "not found", "install gcc")})
        text = cargo_rattle._doctor_text(results)
        self.assertIn("fix: install gcc", text)


class DoctorJsonOutputTests(unittest.TestCase):
    """_doctor_json: machine-readable output."""

    def test_all_ok_json(self):
        results = _doctor_results()
        data = cargo_rattle._doctor_json(results)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["errors"], 0)
        self.assertEqual(len(data["checks"]), 15)
        for check in data["checks"]:
            self.assertIn("name", check)
            self.assertIn("status", check)
            self.assertIn("detail", check)

    def test_error_json(self):
        results = _doctor_results(
            Compiler=("error", "Compiler", "not found", "download from releases"))
        data = cargo_rattle._doctor_json(results)
        self.assertFalse(data["ok"])
        self.assertEqual(data["errors"], 1)
        compiler_check = [c for c in data["checks"] if c["name"] == "Compiler"][0]
        self.assertEqual(compiler_check["status"], "error")
        self.assertEqual(compiler_check["remedy"], "download from releases")

    def test_no_remedy_key_for_ok(self):
        """An ok check has no 'remedy' key in JSON, even if the internal tuple has one;
        a skip keeps its note (`proofs need Linux` says how to get there)."""
        results = [("ok", "Python", "3.12.0", "needs 3.11+"),
                   ("skip", "Proof kit", "proofs need Linux", "use WSL")]
        data = cargo_rattle._doctor_json(results)
        self.assertNotIn("remedy", data["checks"][0])
        self.assertEqual(data["checks"][1]["remedy"], "use WSL")

    def test_warning_has_remedy_key(self):
        results = [("warning", "C compiler", "not found", "install gcc")]
        data = cargo_rattle._doctor_json(results)
        self.assertEqual(data["checks"][0]["remedy"], "install gcc")


# ---------------------------------------------------------------------------
# Full command tests via run_cargo_rattle
# ---------------------------------------------------------------------------

class DoctorCommandTests(unittest.TestCase):
    """cargo rattle doctor: end-to-end through argparse and cmd_doctor."""

    @contextlib.contextmanager
    def _mock_all_ok(self):
        """A context manager that patches all external calls so every check passes."""
        with tempfile.TemporaryDirectory() as tmp:
            compiler = _fake_compiler(tmp, with_prove_kit=True)
            patches = contextlib.ExitStack()
            patches.enter_context(
                mock.patch.object(cargo_rattle, "locate_compiler", return_value=compiler))
            patches.enter_context(
                mock.patch.object(cargo_rattle, "find_c_compiler",
                                  return_value=Path("/usr/bin/cc")))
            patches.enter_context(
                mock.patch.object(cargo_rattle, "which_on_path",
                                  return_value=Path("/usr/local/bin/antt")))
            patches.enter_context(
                mock.patch.object(cargo_rattle, "active_toolchain",
                                  return_value=("stable", Path("/x"), "default")))
            patches.enter_context(
                mock.patch.object(cargo_rattle, "_home", return_value=Path(tmp)))
            # Mock architecture to x86_64 and system to Linux so arch is ok (not warning).
            patches.enter_context(
                mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"))
            patches.enter_context(
                mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"))
            # Mock AVX2 on Linux.
            patches.enter_context(
                mock.patch.object(Path, "read_text",
                                  return_value="flags : avx2\n"))
            patches.enter_context(interface_package())
            kit = mock.Mock(data={"files": {}}, folder=Path(tmp) / "prove")
            patches.enter_context(mock.patch.object(cargo_rattle.Kit, "load", return_value=kit))
            patches.enter_context(  # the trial runs this script again: test_doctor_real.py does that
                mock.patch.object(cargo_rattle, "_doctor_trial", return_value=[
                    ("ok", "Trial build", "a new package built and ran", None),
                    ("ok", "Trial proof", "a new package was proved in 1 s", None)]))
            done = subprocess.CompletedProcess([], 0, stdout="ok\n", stderr="")
            patches.enter_context(
                mock.patch.object(cargo_rattle.subprocess, "run", return_value=done))
            (Path(tmp) / ".rattle").mkdir(exist_ok=True)
            with patches:
                yield

    def test_doctor_text_exit_zero(self):
        with self._mock_all_ok():
            code, out, err = run_cargo_rattle("doctor")
        self.assertEqual(code, 0, out + err)
        self.assertIn("All checks passed", out)

    def test_doctor_json_exit_zero(self):
        with self._mock_all_ok():
            code, out, err = run_cargo_rattle("doctor", "--json")
        self.assertEqual(code, 0, out + err)
        data = json.loads(out)
        self.assertEqual(data["schema_version"], 1)
        self.assertTrue(data["ok"])
        self.assertEqual(data["errors"], 0)
        self.assertEqual(len(data["checks"]), 15)

    def test_doctor_no_fix_line_when_all_ok(self):
        """When all checks pass, no 'fix:' line must appear."""
        with self._mock_all_ok():
            code, out, _ = run_cargo_rattle("doctor")
        self.assertEqual(code, 0)
        self.assertNotIn("fix:", out)

    def test_doctor_exits_101_on_error(self):
        with mock.patch.object(cargo_rattle, "locate_compiler", return_value=None), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None), \
             mock.patch.object(cargo_rattle, "active_toolchain", return_value=None), \
             mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(Path, "read_text", return_value="flags : avx2\n"), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="ok\n")):
            code, out, err = run_cargo_rattle("doctor")
        self.assertEqual(code, cargo_rattle.FAILED)
        self.assertIn("ERROR", out)

    def test_doctor_json_on_error(self):
        with mock.patch.object(cargo_rattle, "locate_compiler", return_value=None), \
             mock.patch.object(cargo_rattle, "find_c_compiler", return_value=None), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None), \
             mock.patch.object(cargo_rattle, "active_toolchain", return_value=None), \
             mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(Path, "read_text", return_value="flags : avx2\n"), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="ok\n")):
            code, out, err = run_cargo_rattle("doctor", "--json")
        self.assertEqual(code, cargo_rattle.FAILED)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertGreater(data["errors"], 0)

    def test_doctor_by_hand(self):
        """Running as `cargo-rattle doctor` (without the `rattle` word) works too."""
        with self._mock_all_ok():
            code, out, _ = run_cargo_rattle("doctor", by_cargo=False)
        self.assertEqual(code, 0, out)
        self.assertIn("All checks passed", out)

    def test_doctor_locate_compiler_dies(self):
        """End-to-end: locate_compiler raises SystemExit, doctor shows the reason."""
        with mock.patch.object(cargo_rattle, "locate_compiler",
                               side_effect=SystemExit("the toolchain nightly is not installed")), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None), \
             mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(Path, "read_text", return_value="flags : avx2\n"), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="ok\n")):
            code, out, err = run_cargo_rattle("doctor")
        self.assertEqual(code, cargo_rattle.FAILED)
        self.assertIn("configuration error", out)
        self.assertIn("nightly", out)
        # Toolchain line should say "see Compiler above", not repeat the error.
        self.assertIn("see Compiler above", out)

    def test_doctor_locate_compiler_oserror(self):
        """End-to-end: locate_compiler raises OSError (e.g. PermissionError on
        a locked ~/.rattle on Python 3.13+). Doctor must not crash."""
        with mock.patch.object(cargo_rattle, "locate_compiler",
                               side_effect=OSError("Permission denied: '/home/x/.rattle'")), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None), \
             mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(Path, "read_text", return_value="flags : avx2\n"), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="ok\n")):
            code, out, err = run_cargo_rattle("doctor")
        self.assertEqual(code, cargo_rattle.FAILED)
        self.assertIn("configuration error", out)
        self.assertIn("Permission denied", out)

    def test_doctor_locate_compiler_oserror_json(self):
        """OSError from locate_compiler appears in JSON output too."""
        with mock.patch.object(cargo_rattle, "locate_compiler",
                               side_effect=PermissionError("[Errno 13] Permission denied")), \
             mock.patch.object(cargo_rattle, "find_c_compiler",
                               return_value=Path("/usr/bin/cc")), \
             mock.patch.object(cargo_rattle, "which_on_path", return_value=None), \
             mock.patch.object(cargo_rattle, "IS_WINDOWS", False), \
             mock.patch.object(cargo_rattle._platform, "machine", return_value="x86_64"), \
             mock.patch.object(cargo_rattle._platform, "system", return_value="Linux"), \
             mock.patch.object(Path, "read_text", return_value="flags : avx2\n"), \
             mock.patch.object(cargo_rattle.subprocess, "run",
                               return_value=subprocess.CompletedProcess([], 0, stdout="ok\n")):
            code, out, err = run_cargo_rattle("doctor", "--json")
        self.assertEqual(code, cargo_rattle.FAILED)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        compiler_check = [c for c in data["checks"] if c["name"] == "Compiler"][0]
        self.assertEqual(compiler_check["status"], "error")
        self.assertIn("Permission denied", compiler_check["remedy"])


if __name__ == "__main__":
    unittest.main()
