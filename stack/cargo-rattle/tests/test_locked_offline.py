# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `--locked` and `--offline` across every lock-reading command:
`build`, `check`, `run`, `prove`, `test`, `tree`, `metadata`, `bench`, `install`, `lock`, and
`vendor`.

No test opens a network connection or runs the real compiler or Bazel.

Run: python3 -B -m unittest discover -s stack/cargo-rattle/tests -v
"""

import json
import os
import socket
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from test_build import Fake as FakeCompiler, POSIX, make_compiler
from test_cargo_rattle import _cwd, cargo_rattle, interface_package, run_cargo_rattle
from test_metadata import no_network, write_program
from test_prove import ProveBase
from test_test_command import FakeBazel, TARGETS, log_text
from test_vendor import make_archive


def _no_network_patches():
    return (
        mock.patch.object(urllib.request, "urlopen", no_network),
        mock.patch.object(urllib.request, "urlretrieve", no_network),
        mock.patch.object(socket, "create_connection", no_network),
    )


class MetadataAndTreeTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name).resolve()
        self.prog = self.dir / "prog"
        self.prog.mkdir()
        self.cache = self.dir / "cache"
        self.cache.mkdir()

    def file_entry(self, name, version="0.1.0", **kw):
        path, digest = make_archive(self.cache, name, version, **kw)
        return {"version": version, "url": path.as_uri(), "sha256": digest}

    def https_entry(self, name, version="0.1.0", **kw):
        _, digest = make_archive(self.cache, name, version, **kw)
        return {"version": version, "sha256": digest,
                "url": "https://example.org/%s-%s.zip" % (name, version)}

    def run_cmd(self, folder, *argv, code=0):
        p1, p2, p3 = _no_network_patches()
        with p1, p2, p3, _cwd(folder):
            got, out, err = run_cargo_rattle(*argv)
        self.assertEqual(got, code, err)
        return out, err

    def test_metadata_locked_missing_stale_and_current(self):
        core = self.file_entry("core")
        write_program(self.prog, {"core": core})

        out, err = self.run_cmd(self.prog, "metadata", "--locked", code=1)
        self.assertEqual(out, "")
        self.assertIn("--locked needs Rattle.lock.json", err)

        self.run_cmd(self.prog, "lock")
        out, _ = self.run_cmd(self.prog, "metadata", "--locked", "--offline")
        data = json.loads(out)
        self.assertEqual([p["name"] for p in data["packages"]], ["core"])

        # Out of date after adding a package without re-locking.
        write_program(self.prog, {"core": core, "extra": self.file_entry("extra")})
        out, err = self.run_cmd(self.prog, "metadata", "--locked", code=1)
        self.assertEqual(out, "")
        self.assertIn("extra is in Rattle.json and not in the lock", err)

    def test_metadata_offline_never_opens_network(self):
        write_program(self.prog, {"http": self.https_entry("http")})
        out, _ = self.run_cmd(self.prog, "metadata", "--offline")
        data = json.loads(out)
        self.assertEqual(data["packages"][0]["status"], "not-fetched")

    def test_tree_locked_missing_stale_and_current(self):
        core = self.file_entry("core")
        http = self.file_entry("http", requires={"core": "0.1.0"})
        write_program(self.prog, {"http": http, "core": core})

        out, err = self.run_cmd(self.prog, "tree", "--locked", code=1)
        self.assertEqual(out, "")
        self.assertIn("--locked needs Rattle.lock.json", err)

        self.run_cmd(self.prog, "lock")
        out, _ = self.run_cmd(self.prog, "tree", "--locked", "--offline")
        self.assertIn("http v0.1.0", out)
        self.assertIn("core v0.1.0", out)

        write_program(self.prog, {"core": core})
        out, err = self.run_cmd(self.prog, "tree", "--locked", code=1)
        self.assertEqual(out, "")
        self.assertIn("http is in the lock and not in Rattle.json", err)

    def test_tree_locked_and_offline_in_workspace(self):
        ws = self.dir / "ws"
        app = ws / "app"
        app.mkdir(parents=True)
        (ws / "Rattle.json").write_text(
            json.dumps({"workspace": {"members": ["app"]}}), encoding="utf-8")
        core = self.file_entry("core")
        write_program(app, {"core": core}, name="app", version="0.1.0")

        _, err = self.run_cmd(ws, "tree", "--workspace", "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)

        self.run_cmd(ws, "lock")
        out, _ = self.run_cmd(ws, "tree", "--workspace", "--locked", "--offline")
        self.assertIn("core v0.1.0", out)

        write_program(app, {"core": core, "extra": self.file_entry("extra")},
                      name="app", version="0.1.0")
        _, err = self.run_cmd(ws, "tree", "--workspace", "--locked", code=1)
        self.assertIn("extra is in Rattle.json and not in the lock", err)


class BuildCheckRunTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(interface_package())
        self._tmp = tempfile.TemporaryDirectory(prefix="cargo-rattle-lo-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.compiler = make_compiler(self.tmp / "compiler")
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        self.pkg = self.tmp / "app"
        (self.pkg / "src").mkdir(parents=True)
        (self.pkg / "src" / "main.rt").write_text("fn main() {}\n", encoding="utf-8")
        self.fake = FakeCompiler()
        p = mock.patch.object(cargo_rattle, "run_compiler", self.fake)
        p.start()
        self.addCleanup(p.stop)
        home = mock.patch.object(Path, "home", return_value=self.tmp / "home")
        home.start()
        self.addCleanup(home.stop)
        env = mock.patch.dict(os.environ, {"PATH": str(self.tmp / "empty")}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for name in ("RATTLE_COMPILER", "RATTLE_STD"):
            os.environ.pop(name, None)

    def write_manifest(self, packages=None):
        data = {"name": "app", "version": "0.1.0",
                "crates": {"app": {"path": ".", "deps": ["std"]}}}
        if packages is not None:
            data["packages"] = packages
        (self.pkg / "Rattle.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def https_entry(self, name, version="0.1.0"):
        _, digest = make_archive(self.cache, name, version)
        return {"version": version, "sha256": digest,
                "url": "https://example.org/%s-%s.zip" % (name, version)}

    def file_entry(self, name, version="0.1.0"):
        path, digest = make_archive(self.cache, name, version)
        return {"version": version, "url": path.as_uri(), "sha256": digest}

    def run_cmd(self, *argv, code=0):
        p1, p2, p3 = _no_network_patches()
        with p1, p2, p3, _cwd(self.pkg):
            got, out, err = run_cargo_rattle(*argv)
        self.assertEqual(got, code, err)
        return out, err

    def test_build_check_run_locked_refuses_missing_and_stale_lock(self):
        dep = self.file_entry("dep")
        self.write_manifest({"dep": dep})

        for cmd in ("build", "check", "run"):
            self.fake.calls.clear()
            _, err = self.run_cmd(cmd, "--compiler", str(self.compiler), "--locked", code=1)
            self.assertIn("--locked needs Rattle.lock.json", err)
            self.assertEqual(self.fake.calls, [], "%s invoked compiler despite --locked" % cmd)

        self.run_cmd("lock")
        self.run_cmd("build", "--compiler", str(self.compiler), "--locked", "--offline")
        self.run_cmd("check", "--compiler", str(self.compiler), "--locked", "--offline")
        if POSIX:
            self.run_cmd("run", "--compiler", str(self.compiler), "--locked", "--offline")

        # Stale lock after adding another package.
        self.write_manifest({"dep": dep, "other": self.file_entry("other")})
        for cmd in ("build", "check", "run"):
            self.fake.calls.clear()
            _, err = self.run_cmd(cmd, "--compiler", str(self.compiler), "--locked", code=1)
            self.assertIn("other is in Rattle.json and not in the lock", err)
            self.assertEqual(self.fake.calls, [], "%s invoked compiler despite stale lock" % cmd)

    def test_build_check_run_offline_fails_instead_of_downloading(self):
        self.write_manifest({"dep": self.https_entry("dep")})
        for cmd in ("build", "check", "run"):
            self.fake.calls.clear()
            _, err = self.run_cmd(cmd, "--compiler", str(self.compiler), "--offline", code=1)
            self.assertIn("--offline allows no download", err)
            self.assertEqual(self.fake.calls, [])

    def test_build_locked_refuses_before_downloading(self):
        self.write_manifest({"dep": self.https_entry("dep")})
        # Even without --offline, --locked must fail before attempting any download.
        _, err = self.run_cmd("build", "--compiler", str(self.compiler), "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)


class ProveTests(ProveBase):
    def setUp(self):
        super().setUp()
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        self.pkg = self.package(self.work / "app", {"app": ("lib", ["std", "dep"], {})})
        self.archive, digest = make_archive(self.cache, "dep", "0.1.0")
        self.file_dep = {"version": "0.1.0", "url": self.archive.as_uri(), "sha256": digest}
        self.https_dep = dict(self.file_dep, url="https://example.org/dep-0.1.0.zip")

    def write_packages(self, packages):
        manifest = json.loads((self.pkg / "Rattle.json").read_text(encoding="utf-8"))
        manifest["packages"] = packages
        (self.pkg / "Rattle.json").write_text(json.dumps(manifest), encoding="utf-8")

    def run_cmd(self, *argv, code=0):
        p1, p2, p3 = _no_network_patches()
        with p1, p2, p3:
            got, out, err = self.run_in(self.pkg, *argv)
        self.assertEqual(got, code, err)
        return out, err

    def prove_cmd(self, *argv, code=0):
        return self.run_cmd("prove", "--compiler", str(self.compiler), *argv, code=code)

    def refused_as_build_is(self, text):
        """`prove --locked` stops with the message of `build --locked`, and has done nothing."""
        _, build = self.run_cmd("build", "--compiler", str(self.compiler), "--locked", code=1)
        _, prove = self.prove_cmd("--locked", code=1)
        self.assertIn(text, prove)
        self.assertEqual(prove, build)
        self.assertEqual(self.exec.calls, [])
        self.assertFalse((self.pkg / "target").exists())

    def test_prove_locked_refuses_missing_and_stale_lock_as_build_does(self):
        self.write_packages({"dep": self.file_dep})
        self.refused_as_build_is("--locked needs Rattle.lock.json")

        self.run_cmd("lock")
        other, digest = make_archive(self.cache, "other", "0.1.0")
        self.write_packages({"dep": self.file_dep, "other": {
            "version": "0.1.0", "url": other.as_uri(), "sha256": digest}})
        self.refused_as_build_is("other is in Rattle.json and not in the lock")

        self.write_packages({"dep": self.file_dep})
        _, err = self.prove_cmd("--locked", "--offline")
        self.assertIn("Proved `dep`, `app`", err)

    def test_prove_offline_fails_instead_of_downloading(self):
        self.write_packages({"dep": self.https_dep})
        _, err = self.prove_cmd("--offline", code=1)
        self.assertIn("--offline allows no download", err)
        self.assertEqual(self.exec.calls, [])
        # Without the flag the same package is fetched, so it is the flag that stops it.
        with self.assertRaisesRegex(AssertionError, "opened a connection"):
            self.prove_cmd()

    def test_prove_offline_takes_the_archive_that_an_earlier_command_fetched(self):
        self.write_packages({"dep": self.https_dep})
        kept = self.pkg / "target" / "packages" / "dep-0.1.0.zip"
        kept.parent.mkdir(parents=True)
        kept.write_bytes(self.archive.read_bytes())
        _, err = self.prove_cmd("--offline")
        self.assertIn("Proved `dep`, `app`", err)


class TestCommandTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.tmp = Path(self._dir.name).resolve()
        self.root = self.tmp / "module"
        (self.root / "lib" / "json").mkdir(parents=True)
        (self.root / "MODULE.bazel").write_text('module(name = "demo")\n', encoding="utf-8")
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        self._run_bazel = cargo_rattle.run_bazel
        self.addCleanup(setattr, cargo_rattle, "run_bazel", self._run_bazel)

    def fake(self, **kwargs):
        fake = FakeBazel(self.tmp, **kwargs)
        cargo_rattle.run_bazel = fake
        return fake

    def run_cmd(self, folder, *argv, code=0):
        p1, p2, p3 = _no_network_patches()
        with p1, p2, p3, _cwd(folder):
            got, out, err = run_cargo_rattle(*argv)
        self.assertEqual(got, code, err)
        return out, err

    def test_test_locked_checks_lock_before_invoking_bazel(self):
        path, digest = make_archive(self.cache, "core", "0.1.0")
        entry = {"version": "0.1.0", "url": path.as_uri(), "sha256": digest}
        write_program(self.root, {"core": entry})
        fake = self.fake(logs={t: log_text(1, 0) for t in TARGETS})

        _, err = self.run_cmd(self.root, "test", "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)
        self.assertEqual(fake.calls, [])

        self.run_cmd(self.root, "lock")
        out, _ = self.run_cmd(self.root, "test", "--locked", "--no-doc")
        self.assertIn("test result: ok.", out)

        write_program(self.root, {})
        fake.calls.clear()
        _, err = self.run_cmd(self.root, "test", "--locked", code=1)
        self.assertIn("core is in the lock and not in Rattle.json", err)
        self.assertEqual(fake.calls, [])

    def test_test_offline_passes_nofetch_to_bazel(self):
        fake = self.fake(logs={t: log_text(1, 0) for t in TARGETS})
        self.run_cmd(self.root, "test", "--offline", "--no-doc")
        query_args = next(c[0] for c in fake.calls if c[0][0] == "query")
        test_args = next(c[0] for c in fake.calls if c[0][0] == "test")
        info_args = next(c[0] for c in fake.calls if c[0][0] == "info")
        self.assertIn("--nofetch", query_args)
        self.assertIn("--nofetch", test_args)
        self.assertNotIn("--nofetch", info_args)

        fake.calls.clear()
        self.run_cmd(self.root, "test", "--offline", "--no-run")
        build_args = next(c[0] for c in fake.calls if c[0][0] == "build")
        self.assertIn("--nofetch", build_args)

    def test_test_doc_locked_and_offline(self):
        pkg = self.tmp / "docpkg"
        (pkg / "src").mkdir(parents=True)
        (pkg / "src" / "lib.rt").write_text("pub fn f() {}\n", encoding="utf-8")
        (pkg / "Rattle.json").write_text(json.dumps({
            "name": "docpkg", "version": "0.1.0",
            "crates": {"docpkg": {"path": ".", "deps": ["std"]}}
        }), encoding="utf-8")

        _, err = self.run_cmd(pkg, "test", "--doc", "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)

        self.run_cmd(pkg, "lock")
        out, _ = self.run_cmd(pkg, "test", "--doc", "--locked", "--offline")
        self.assertIn("no doc tests", out)


class BenchAndInstallTests(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.tmp = Path(self._dir.name).resolve()
        self._run_bazel = cargo_rattle.run_bazel
        self.addCleanup(setattr, cargo_rattle, "run_bazel", self._run_bazel)

    def run_cmd(self, folder, *argv, code=0):
        p1, p2, p3 = _no_network_patches()
        with p1, p2, p3, _cwd(folder):
            got, out, err = run_cargo_rattle(*argv)
        self.assertEqual(got, code, err)
        return out, err

    def test_bench_locked_and_offline(self):
        pkg = self.tmp / "benchpkg"
        (pkg / "src").mkdir(parents=True)
        (pkg / "src" / "lib.rt").write_text("pub fn f() {}\n", encoding="utf-8")
        (pkg / "Rattle.json").write_text(json.dumps({
            "name": "benchpkg", "version": "0.1.0",
            "crates": {"benchpkg": {"path": ".", "deps": ["std"]}}
        }), encoding="utf-8")

        _, err = self.run_cmd(pkg, "bench", "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)

        self.run_cmd(pkg, "lock")
        out, _ = self.run_cmd(pkg, "bench", "--locked", "--offline")
        self.assertIn("no benchmarks", out)

    def test_install_locked_and_offline(self):
        mod = self.tmp / "binmod"
        mod.mkdir()
        (mod / "MODULE.bazel").write_text('module(name = "binmod")\n', encoding="utf-8")
        write_program(mod, {})
        fake = FakeBazel(self.tmp, listed=["//cmd:hello"], build_status=1)
        cargo_rattle.run_bazel = fake

        _, err = self.run_cmd(mod, "install", "--path", str(mod),
                              "--root", str(self.tmp / "root"), "--locked", code=1)
        self.assertIn("--locked needs Rattle.lock.json", err)
        self.assertEqual(fake.calls, [])

        self.run_cmd(mod, "lock")
        _, err = self.run_cmd(mod, "install", "--path", str(mod),
                              "--root", str(self.tmp / "root"),
                              "--locked", "--offline", code=1)
        self.assertIn("bazel build //cmd:hello failed", err)
        query_args = next(c[0] for c in fake.calls if c[0][0] == "query")
        build_args = next(c[0] for c in fake.calls if c[0][0] == "build")
        self.assertIn("--nofetch", query_args)
        self.assertIn("--nofetch", build_args)


class OfflineGuardTests(unittest.TestCase):
    def test_fetch_refuses_when_offline_and_resets_after_command(self):
        self.assertFalse(cargo_rattle._offline)
        with mock.patch.object(cargo_rattle, "_offline", True):
            with self.assertRaises(cargo_rattle.Refusal) as ctx:
                cargo_rattle.fetch("https://example.org/pkg-0.1.0.zip", 1024)
            self.assertEqual(ctx.exception.code, "offline")
            self.assertIn("--offline", ctx.exception.detail)
        self.assertFalse(cargo_rattle._offline)


if __name__ == "__main__":
    unittest.main()
