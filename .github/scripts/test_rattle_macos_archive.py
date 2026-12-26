# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Run on Linux too. Only the Mac job executes the downloaded compiler."""
import copy
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import rattle_macos_archive as a
import rattle_macos_cases as cases
import rattle_macos_package as pack
from test_rattle_macos_package import COMMIT, fake_root


class Download(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / (a.NAME + ".tar.gz")
        self.destination = self.root / "Installation Ω"
        self.destination.mkdir()

    def make(self):
        # Keep the real release texts, but avoid needing a compiler, Rust or a checkout of the sources.
        source = self.root / "source"
        fake_root(source)
        for name in ("rattle", "libantt_facade.dylib", "notes"):
            (self.root / name).write_bytes(b"fixture\n")

        def licenses(folder):
            path = folder / "licenses/rust-crates"
            path.mkdir(parents=True)
            (path / "README.md").write_bytes(b"fixture\n")
            return 0

        with mock.patch.object(pack, "ROOT", source), mock.patch.object(pack, "facade_licenses", licenses), \
                mock.patch.dict(os.environ, COMMIT=COMMIT, VERSION="0.1.0-ci", NOTES=str(self.root / "notes")), \
                mock.patch("builtins.print"):
            pack.pack(self.root, self.root)
        return a.unpack(self.archive, self.destination, a.sha(self.archive))

    def test_release_inputs_and_commit(self):
        package = self.make()
        identity = a.inspect_package(package, COMMIT)
        self.assertEqual(identity["commit"], COMMIT)
        self.assertEqual(identity["compiler_sha256"], a.sha(package / "rattle"))
        with self.assertRaisesRegex(ValueError, "commit"):
            a.inspect_package(package, "1" * 40)

    def test_outer_checksum_and_report_before_execution(self):
        self.make()
        path = self.root / "failed.json"
        args = [str(self.archive), "--report", str(path), "--sha256", a.sha(self.archive)]
        sidecar = Path(str(self.archive) + ".sha256")
        original = sidecar.read_bytes()
        with mock.patch("sys.stdout"), mock.patch("sys.stderr"):
            for wrong in (b"", original.replace(b".tar.gz", b".zip"), b"0" * 64 + original[64:]):
                sidecar.write_bytes(wrong)
                self.assertEqual(a.main(args), 1)
                self.assertIn("checksum", json.loads(path.read_bytes())["error"])
            sidecar.write_bytes(original)
            self.archive.write_bytes(b"truncated")
            self.assertEqual(a.main(args), 1)
        report = json.loads(path.read_bytes())
        self.assertIn("SHA-256 mismatch", report["error"])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["commands"], [])

    def test_browser_download_requires_the_mark_and_the_specific_refusal(self):
        self.make()
        digest = a.sha(self.archive)
        for fault in ("lost mark", "wrong response", "wrong status", None):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as root:
                report = {"archive_sha256": digest, "commit": COMMIT, "commands": []}
                mark = None

                def run(name, argv, **kwargs):
                    nonlocal mark
                    if name == "browser-mark":
                        mark = argv[-2]
                    if name == "browser-unpack":
                        a.unpack(self.archive, Path(root) / "Browser download", digest)
                    if name == "browser-doctor":
                        text = str(Path(root) / "Browser download" / a.NAME / "rattle")
                        if fault != "wrong response":
                            text += " macOS has marked the compiler as downloaded from the internet"
                            text += " not tried: macOS holds the compiler back"
                        return subprocess.CompletedProcess(argv, 1 if fault == "wrong status" else 101, text, "")
                    value = "" if name == "browser-mark-rattle" and fault == "lost mark" else mark
                    return subprocess.CompletedProcess(argv, 0, value, "")

                with mock.patch.object(a, "runner", return_value=run):
                    if fault:
                        with self.assertRaisesRegex(ValueError, "quarantine|doctor"):
                            a.browser_download(self.archive, Path(root), report, {})
                        self.assertNotIn("browser", report)
                    else:
                        a.browser_download(self.archive, Path(root), report, {})
                        self.assertTrue(report["browser"]["doctor_refused"])
                self.assertEqual(a.sha(self.archive), digest)

    def test_manifest_is_complete_and_exact(self):
        package = self.make()
        extra = package / "unexpected"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "file set"):
            a.inspect_package(package, COMMIT)
        extra.unlink()
        manifest = package / "SHA256SUMS"
        original = manifest.read_bytes()
        manifest.write_bytes(original + original)
        with self.assertRaisesRegex(ValueError, "checksum entry"):
            a.inspect_package(package, COMMIT)
        manifest.write_bytes(original)
        lib = package / "library/core/src/lib.rt"
        lib.write_bytes(b"wrong crate")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            a.inspect_package(package, COMMIT)
        lib.unlink()
        with self.assertRaisesRegex(ValueError, "file set"):
            a.inspect_package(package, COMMIT)

    def test_refreshed_sums_do_not_hide_bad_build_info(self):
        package = self.make()
        info = package / "BUILD-INFO.md"
        manifest = package / "SHA256SUMS"
        previous = a.sha(info)
        info.write_bytes(b"Build information omitted.\n")
        manifest.write_bytes(manifest.read_bytes().replace(previous.encode(), a.sha(info).encode()))
        with self.assertRaisesRegex(ValueError, "BUILD-INFO"):
            a.inspect_package(package, COMMIT)

    def test_reject_unusable_and_ambiguous_members(self):
        for i, (name, kind, mode) in enumerate([
                ("../outside", tarfile.REGTYPE, 0o644), ("/unexpected", tarfile.REGTYPE, 0o644),
                ("alias", tarfile.SYMTYPE, 0o777), ("link", tarfile.LNKTYPE, 0o644),
                ("pipe", tarfile.FIFOTYPE, 0o644), ("folder", tarfile.DIRTYPE, 0),
                ("rattle", tarfile.REGTYPE, 0o644), ("RATTLE", tarfile.REGTYPE, 0o644),
                ("cafe\u0301", tarfile.REGTYPE, 0o644)]):
            with self.subTest(name=name):
                dest = self.destination / str(i)
                dest.mkdir()
                with tarfile.open(self.archive, "w:gz") as tar:
                    def add(path, entry_kind, permissions):
                        item = tarfile.TarInfo(path)
                        item.type, item.mode = entry_kind, permissions
                        tar.addfile(item, io.BytesIO())
                    add(a.NAME, tarfile.DIRTYPE, 0o755)
                    if name == "RATTLE":
                        add(a.NAME + "/rattle", tarfile.REGTYPE, 0o755)
                    if name.startswith("cafe"):
                        add(a.NAME + "/café", tarfile.REGTYPE, 0o644)
                    add(a.NAME + "/" + name, kind, mode)
                with self.assertRaises(ValueError):
                    a.unpack(self.archive, dest, a.sha(self.archive))
                self.assertFalse((dest / "outside").exists())


class Verdict(unittest.TestCase):
    def setUp(self):
        self.report = {"status": "passed", "schema": a.SCHEMA, "source_sha256": "abc", "machine": {"cpu": "M"},
                       "timings": {key: {"samples_ms": [100, 90, 300], "median_ms": 100} for key in a.BUDGETS}}

    def test_median_with_noise_allowance_and_absolute_ceiling(self):
        old = copy.deepcopy(self.report)
        self.report["timings"]["startup"]["median_ms"] = 150
        self.report["timings"]["compile"]["median_ms"] = 600
        a.compare(self.report, old)
        self.report["timings"]["startup"]["median_ms"] += 1
        with self.assertRaisesRegex(ValueError, "startup"):
            a.compare(self.report, old)
        self.report["timings"]["compile"]["median_ms"] = 60001
        with self.assertRaisesRegex(ValueError, "compile"):
            a.compare(self.report, None)

    def test_incompatible_or_invalid_baselines_fail(self):
        for bad in ({"status": "failed"}, {"schema": 0}, {"machine": {}}, {"source_sha256": "other"},
                    {"timings": {}}, {"timings": {"startup": {"samples_ms": [1, 1, float("nan")]}}}):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "baseline"):
                a.compare(self.report, {**self.report, **bad})

    def test_target_must_be_macos_15_or_earlier(self):
        def probe(text):
            result = subprocess.CompletedProcess([], 0, stdout=text)
            return cases.deployment(lambda *args: result, "binary", "hello")
        command = "  cmd LC_BUILD_VERSION\n platform 1\n minos 15.0\n sdk 16.0\n"
        self.assertEqual(probe(command), "15.0")
        for bad in (command.replace("15.0", "15.0.1"), command.replace("platform 1", "platform 2"),
                    command * 2, command.replace(" minos", " cmd LC_OTHER\n minos")):
            with self.assertRaises(ValueError):
                probe(bad)

    def test_error_location_belongs_to_that_diagnostic(self):
        errors = "error: bad type\n  --> file.rt:1:2\nerror: syntax\n  --> file.rt:2:3\n"
        cases.diagnostic(errors, "bad type", "file.rt:1:2")
        with self.assertRaises(ValueError):
            cases.diagnostic(errors, "syntax", "file.rt:1:2")

    @unittest.skipUnless(os.name == "posix", "Mac runner uses POSIX process groups")
    def test_incremental_rejects_two_replies_in_one_write(self):
        # Match the first four builds. Deliver both final replies together so
        # readline can buffer the extra line before the compiler closes stdout.
        program = """
import os, sys
from pathlib import Path
exe = Path("edited program")
for i in range(5):
    if i and not sys.stdin.readline():
        sys.exit(2)
    if i in (2, 3):
        exe.unlink(missing_ok=True)
        os.write(1, b"failed\\n")
    else:
        exe.write_bytes(b"program")
        os.write(1, b"ok\\nok\\n" if i == 4 else b"ok\\n")
"""
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            command = a.runner(work, a.clean_environment(work), [])

            def run(name, argv, *, interact):
                result = command(name, [sys.executable, "-c", program], timeout=8, interact=interact)
                self.fail(f"accepted duplicate status: {result.stdout!r}")

            with self.assertRaisesRegex(ValueError, "extra incremental replies"):
                cases.compiler(work, work, run)

    @unittest.skipUnless(os.name == "posix", "Mac runner uses POSIX process groups")
    def test_timeout_or_crash_cannot_pass_as_a_diagnostic(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = a.clean_environment(root)
            self.assertEqual(set(env), {"PATH", "LC_ALL", "HOME", "TMPDIR", "CARGO_HOME"})
            run = a.runner(root, env, [])
            with self.assertRaisesRegex(ValueError, "timed out"):
                run("hang", [sys.executable, "-c", "import time; time.sleep(10)"],
                    fail=True, timeout=0.1, interact=lambda p: p.communicate())
            with self.assertRaisesRegex(ValueError, "exited -"):
                run("killed", [sys.executable, "-c", f"import os; os.kill(os.getpid(), {int(signal.SIGTERM)})"],
                    fail=True)
            with self.assertRaisesRegex(ValueError, "exited 0"):
                run("accepted", [sys.executable, "-c", "pass"], fail=True)


if __name__ == "__main__":
    unittest.main()
