# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for what keeps the floor of `prove` low: the seal of the proof kit (the kit is read and hashed whole
once, and the next runs take that as holding while the file system tells the same of each file), and the
threads that the compiler is started with (a container's CPU quota, not the machine's processors).

A seal may only make a run faster. Each test that tries to get a changed kit through has a control in
`Controls`: the fault planted in the check itself, and the test that then fails.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import SCRIPT, cargo_rattle
from test_prove import ProveBase, seal

POSIX = os.name != "nt"
AGE = 20_000_000  # ns: the stand-in's files are older than this when the first run lists them


@unittest.skipUnless(POSIX, "the seal is for Linux, where `prove` runs")
class SealBase(ProveBase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "seal-home"
        self.home.mkdir(mode=0o700)
        os.chmod(self.home, 0o700)
        for patcher in (mock.patch.dict(os.environ, {cargo_rattle.RECORD_HOME_ENV: str(self.home)}),
                        mock.patch.object(cargo_rattle, "_KIT_SEAL_AGE_NS", AGE)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.hashed = []
        real = cargo_rattle._hash_file

        def counting(path):
            self.hashed.append(str(path))
            return real(path)
        patcher = mock.patch.object(cargo_rattle, "_hash_file", counting)
        patcher.start()
        self.addCleanup(patcher.stop)
        time.sleep(AGE / 1e9 * 3)  # the kit and the compiler were written a moment ago

    def compiler_object(self):
        return cargo_rattle.locate_compiler(str(self.compiler))

    def load(self, **kw):
        self.hashed.clear()
        return cargo_rattle.Kit.load(self.compiler_object(), **kw)

    def file_count(self):
        return len(json.loads((self.kit / "KIT.json").read_text())["files"])

    def sealed(self):
        return sorted((self.home / cargo_rattle.KIT_SEAL_LEAF).glob("*.json"))

    def loads_whole(self):
        """Whether a load now read and hashed the kit's files."""
        self.load()
        return len(self.hashed) >= self.file_count()

    def die_text(self):
        with self.assertRaises(SystemExit) as raised:
            self.load()
        return str(raised.exception.code)

    def rewrite(self, rel, data, keep_times=True):
        """Writes another content over a file of the kit, and gives it back the size and modification time that
        it had: all that a program without the clock's help can do to hide it."""
        path = self.kit / rel
        st = os.stat(path)
        path.write_bytes(data)
        if keep_times:
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


class Sealing(SealBase):
    def test_the_first_load_hashes_everything_and_seals_and_the_second_hashes_nothing(self):
        self.assertTrue(self.loads_whole())
        self.assertEqual(len(self.sealed()), 1)
        self.assertFalse(self.loads_whole())
        self.assertEqual(self.hashed, [])  # not the compiler either

    def test_a_flipped_byte_with_the_old_size_and_time_is_found(self):
        self.load()
        self.load()
        self.rewrite("prebuilt/library/core/core.contracts", b"xxxxxxx"[:len("core contracts")] * 2)
        size = len("core contracts")
        self.rewrite("prebuilt/library/core/core.contracts", (b"Z" * size))
        self.assertIn("differs from the proof kit's hash", self.die_text())

    def test_a_file_replaced_by_another_with_the_same_size_and_time_is_found(self):
        self.load()
        path = self.kit / "prebuilt/library/core/core.rti"
        st = os.stat(path)
        size = st.st_size
        other = path.with_name("other")
        other.write_bytes(b"Q" * size)
        os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.replace(other, path)  # another inode
        self.assertIn("differs from the proof kit's hash", self.die_text())

    def test_a_file_that_is_added_or_taken_away_or_made_a_link_is_found(self):
        self.load()
        write(self.kit / "prebuilt/extra", "x")
        self.assertIn("does not list", self.die_text())
        os.remove(self.kit / "prebuilt/extra")
        self.assertFalse(self.loads_whole())  # as it was, the seal holds again
        os.remove(self.kit / "prebuilt/library/os/os.rtb")
        self.assertIn("missing", self.die_text())
        os.symlink(self.kit / "prebuilt/library/core/core.rtb", self.kit / "prebuilt/library/os/os.rtb")
        self.assertIn("missing", self.die_text())
        os.remove(self.kit / "prebuilt/library/os/os.rtb")
        shutil.copytree(self.kit / "prebuilt/library/heap", self.tmp / "heap-copy")
        shutil.rmtree(self.kit / "prebuilt/library/heap")
        os.symlink(self.tmp / "heap-copy", self.kit / "prebuilt/library/heap")
        self.assertIn("link where a folder should be", self.die_text())

    def test_a_file_replaced_by_a_hard_link_to_another_file_of_the_same_size_is_found(self):
        self.load()
        path = self.kit / "prebuilt/library/core/core.rti"
        st = os.stat(path)
        other = self.tmp / "elsewhere"
        other.write_bytes(b"Q" * st.st_size)
        os.utime(other, ns=(st.st_atime_ns, st.st_mtime_ns))
        os.remove(path)
        os.link(other, path)
        self.assertIn("differs from the proof kit's hash", self.die_text())

    def test_another_compiler_with_the_old_size_and_time_is_found(self):
        self.load()
        exe = self.compiler / cargo_rattle.compiler_names()[0]
        st = os.stat(exe)
        exe.write_bytes(b"X" * st.st_size)
        os.utime(exe, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn("another compiler", self.die_text())

    def test_another_kit_json_does_not_find_the_seal(self):
        self.load()
        data = json.loads((self.kit / "KIT.json").read_text())
        data["files"]["prebuilt/library/core/core.rti"] = [1, "0" * 64]
        (self.kit / "KIT.json").write_text(json.dumps(data))
        self.assertIn("core.rti", self.die_text())

    def test_a_kit_that_is_young_is_not_sealed(self):
        with mock.patch.object(cargo_rattle, "_KIT_SEAL_AGE_NS", 3600 * 10**9):
            self.assertTrue(self.loads_whole())
            self.assertEqual(self.sealed(), [])
            self.assertTrue(self.loads_whole())

    def test_a_file_of_the_kit_that_was_written_a_moment_ago_keeps_the_kit_from_being_sealed(self):
        path = self.kit / "prebuilt/library/core/core.contracts"
        path.write_bytes(path.read_bytes())  # same bytes, a new time: the compiler stays old
        with mock.patch.object(cargo_rattle, "_KIT_SEAL_AGE_NS", int(AGE * 2)):
            self.assertTrue(self.loads_whole())
            self.assertEqual(self.sealed(), [])

    def test_doctor_reads_every_file_and_does_not_trust_the_seal(self):
        """A seal that the file system's times cannot contradict (here: the change time is left out, as it would be
        by somebody who sets the clock) says yes to a damaged file; `doctor` reads the files and does not."""
        def key(st):
            return (st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev)
        with mock.patch.object(cargo_rattle, "_stat_key", key):
            self.load()
            self.load()  # sealed now: a load reads nothing
            self.assertEqual(self.hashed, [])
            status, _, detail, _ = cargo_rattle._doctor_check_prove_kit(self.compiler_object())
            self.assertEqual(status, "ok")
            self.assertIn("each read and hashed", detail)
            self.rewrite("prebuilt/library/core/core.contracts", b"x" * len("core contracts"))
            self.load()  # `prove` still says yes by size and time ...
            self.assertEqual(self.hashed, [])
            status, label, detail, _ = cargo_rattle._doctor_check_prove_kit(self.compiler_object())
            self.assertEqual((status, label), ("error", "Proof kit"), detail)  # ... doctor does not

    def test_doctor_quick_takes_the_seal_and_says_that_it_did_not_read_the_files(self):
        self.load()
        self.load()
        self.hashed.clear()
        status, _, detail, _ = cargo_rattle._doctor_check_prove_kit(self.compiler_object(), quick=True)
        self.assertEqual(status, "ok")
        self.assertEqual(self.hashed, [])
        self.assertIn("not read again", detail)
        self.assertNotIn("each read and hashed", detail)
        self.assertNotIn("as listed", detail)

    def test_a_seal_that_others_can_write_is_not_believed(self):
        self.load()
        os.chmod(self.sealed()[0], 0o666)
        self.assertTrue(self.loads_whole())

    def test_a_seal_that_is_not_json_or_is_another_format_is_not_believed(self):
        self.load()
        path = self.sealed()[0]
        for text in ("not json", "[]", json.dumps({"format": 99})):
            path.write_text(text)
            os.chmod(path, 0o600)
            self.assertTrue(self.loads_whole(), text)

    def test_no_cache_and_recheck_and_check_kit_read_everything(self):
        self.load()
        self.assertFalse(self.loads_whole())
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        for flag in ("--no-cache", "--check-kit"):
            self.hashed.clear()
            self.prove(pkg, flag)
            self.assertGreaterEqual(len(self.hashed), self.file_count(), flag)

    def test_without_those_options_the_kit_is_not_hashed_again(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        self.prove(pkg)
        self.hashed.clear()
        status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertFalse([h for h in self.hashed if "prove" in h and "KIT" not in h and "prebuilt" in h], self.hashed)

    def test_a_kit_that_changes_while_the_proof_runs_gets_no_yes(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        self.prove(pkg)  # sealed

        first = len(self.exec.calls)

        def change(number):
            if number == first + 2:
                self.rewrite("prebuilt/library/core/core.rti", b"changed meanwhile")
        self.exec.after = change
        status, out, err = self.prove(pkg)
        self.assertEqual(status, cargo_rattle._EXIT_EDITED, err)
        self.assertIn("changed while the proof ran", err)
        self.assertFalse((pkg / "target/prove/record.json").exists())

    def test_a_proof_that_ends_with_a_changed_kit_leaves_no_program(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        self.prove(pkg)
        first = len(self.exec.calls)
        self.exec.after = lambda n: self.rewrite("prebuilt/library/core/core.rti", b"changed") if n == first + 5 else None
        status, out, err = self.prove(pkg)
        self.assertEqual(status, cargo_rattle._EXIT_EDITED, err)
        self.assertFalse((pkg / "target/prove/bin/app").exists())

    def test_the_seal_can_be_turned_off(self):
        with mock.patch.dict(os.environ, {"CARGO_RATTLE_KIT_SEAL": "0"}):
            self.assertTrue(self.loads_whole())
            self.assertEqual(self.sealed(), [])
            self.assertTrue(self.loads_whole())


class Controls(SealBase):
    """The check with one fault planted, and the test of this file that then fails to refuse."""

    def test_without_the_listing_a_flipped_byte_would_get_through(self):
        self.load()
        with mock.patch.object(cargo_rattle, "_stat_digest", lambda rows: "same"):
            self.load()
            self.load()  # seals "same"
            self.rewrite("prebuilt/library/core/core.contracts", b"Z" * len("core contracts"))
            self.load()  # and takes it for the kit
            self.assertEqual(self.hashed, [])

    def test_without_the_change_time_a_file_with_the_old_modification_time_would_get_through(self):
        def key(st):
            return (st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev)
        with mock.patch.object(cargo_rattle, "_stat_key", key):
            self.load()
            self.load()
            self.rewrite("prebuilt/library/core/core.contracts", b"Z" * len("core contracts"))
            self.load()
            self.assertEqual(self.hashed, [])

    def test_without_the_check_after_the_run_a_kit_changed_meanwhile_would_get_a_yes(self):
        pkg = self.package(self.work / "p", {"app": ("bin", ["std"], {})})
        self.prove(pkg)
        first = len(self.exec.calls)
        self.exec.after = lambda n: self.rewrite("prebuilt/library/core/core.rti", b"changed") if n == first + 2 else None
        with mock.patch.object(cargo_rattle.Kit, "still_whole", lambda self: True):
            status, out, err = self.prove(pkg)
        self.assertEqual(status, 0, err)
        self.assertIn("Proved", err)


@unittest.skipUnless(sys.platform.startswith("linux"), "the step dies with its parent on Linux")
class StartedFromAThread(unittest.TestCase):
    """The signal that kills a step is tied to the thread that started it. `_prove_exec` waits in that same
    thread, so a step started from a pool thread lives to its end."""

    def test_a_step_started_from_a_pool_thread_lives_to_its_end(self):
        from concurrent.futures import ThreadPoolExecutor
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        code = "import time; time.sleep(0.8); print('finished')"
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(cargo_rattle._prove_exec, [sys.executable, "-c", code], tmp, None, "step")
                    for _ in range(2)]
            results = [job.result(timeout=30) for job in jobs]
        for status, out, err in results:
            self.assertEqual((status, out.strip()), (0, "finished"), err)


@unittest.skipUnless(sys.platform.startswith("linux"), "the step dies with its parent on Linux")
class KilledParent(unittest.TestCase):
    def test_a_step_does_not_outlive_a_prove_that_is_killed(self):
        self.assertTrue(self.step_is_gone_after_the_kill(planted=False),
                        "the step is still running after its parent was killed")

    def test_control_without_the_parent_death_signal_the_step_would_run_on(self):
        self.assertFalse(self.step_is_gone_after_the_kill(planted=True))

    def step_is_gone_after_the_kill(self, planted):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        pidfile = tmp / "step.pid"
        step = "import os, time; open(%r, 'w').write(str(os.getpid())); time.sleep(120)" % str(pidfile)
        driver = (
            "import importlib.machinery, importlib.util, sys\n"
            "l = importlib.machinery.SourceFileLoader('cr', %r)\n"
            "s = importlib.util.spec_from_loader('cr', l); m = importlib.util.module_from_spec(s); l.exec_module(m)\n"
            "%sm._prove_exec([sys.executable, '-c', %r], %r, {}, 'a step')\n" % (str(SCRIPT), "m._die_with_parent = lambda: None\n" if planted else "", step, str(tmp)))
        proc = subprocess.Popen([sys.executable, "-c", driver])
        deadline = time.monotonic() + 20
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.2)
        child = int(pidfile.read_text())
        os.kill(proc.pid, signal.SIGKILL)  # no chance to clean up
        proc.wait()
        gone = False
        for _ in range(100):
            try:
                os.kill(child, 0)
                state = Path("/proc/%d/stat" % child).read_text().split(") ")[1][0]
                gone = state == "Z"
            except (ProcessLookupError, FileNotFoundError):
                gone = True
            if gone:
                break
            time.sleep(0.05)
        if not gone:
            os.kill(child, signal.SIGKILL)
        return gone


class Threads(unittest.TestCase):
    def cgroup(self, files, own):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        for rel, text in files.items():
            write(root / rel, text)
        write(root / "own", own)
        return str(root), str(root / "own")

    def test_a_quota_of_a_cgroup_2_group_is_rounded_up(self):
        root, own = self.cgroup({"cpu.max": "250000 100000\n"}, "0::/\n")
        self.assertEqual(cargo_rattle._cpu_limit(root, own), 3)

    def test_no_quota_is_none(self):
        root, own = self.cgroup({"cpu.max": "max 100000\n"}, "0::/\n")
        self.assertIsNone(cargo_rattle._cpu_limit(root, own))
        self.assertIsNone(cargo_rattle._cpu_limit(root + "/nowhere", own))

    def test_the_smallest_quota_of_the_group_and_those_above_it_holds(self):
        root, own = self.cgroup({"cpu.max": "max 100000\n", "a/cpu.max": "200000 100000\n",
                                 "a/b/cpu.max": "800000 100000\n"}, "0::/a/b\n")
        self.assertEqual(cargo_rattle._cpu_limit(root, own), 2)

    def test_a_quota_of_cgroup_1(self):
        root, own = self.cgroup({"cpu/cpu.cfs_quota_us": "150000\n", "cpu/cpu.cfs_period_us": "100000\n"},
                                "4:cpu,cpuacct:/\n")
        self.assertEqual(cargo_rattle._cpu_limit(root, own), 2)
        root, own = self.cgroup({"cpu/cpu.cfs_quota_us": "-1\n", "cpu/cpu.cfs_period_us": "100000\n"},
                                "4:cpu,cpuacct:/\n")
        self.assertIsNone(cargo_rattle._cpu_limit(root, own))

    def test_the_default_is_never_above_the_quota_or_the_processors_or_below_one(self):
        with mock.patch.object(cargo_rattle, "_cpu_limit", lambda: 2):
            self.assertLessEqual(cargo_rattle._default_threads(), 2)
        with mock.patch.object(cargo_rattle, "_cpu_limit", lambda: None):
            self.assertGreaterEqual(cargo_rattle._default_threads(), 1)
        with mock.patch.object(cargo_rattle, "_cpu_limit", lambda: 10**6):
            self.assertLessEqual(cargo_rattle._default_threads(), os.cpu_count() or 1)

    def test_a_garbled_file_gives_none(self):
        root, own = self.cgroup({"cpu.max": "many few\n"}, "0::/\n")
        self.assertIsNone(cargo_rattle._cpu_limit(root, own))


if __name__ == "__main__":
    unittest.main()
