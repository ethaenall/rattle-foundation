# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of windows_package.py: the package it lays out, what its check refuses, and the sources it copies for the DLL."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import windows_package as wp  # noqa: E402

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def fake_build(folder):
    """What bootstrap/windows.sh writes: two programs and the 28 files of std/ under their first names."""
    folder = Path(folder)
    (folder / "std").mkdir(parents=True)
    (folder / "rattle.exe").write_bytes(b"MZ rattle")
    (folder / "rattle_host.dll").write_bytes(b"MZ host")
    for crate in wp.CRATES:
        for old, _ in wp.STD_NAMES:
            (folder / "std" / f"{crate}.{old}").write_bytes(f"{crate} {old}".encode())
    (folder.parent / "launcher.exe").write_bytes(b"MZ launcher")
    return folder


def fake_root(folder):
    """The few files of the repository that `pack` reads, with a version line in the script of cargo-rattle."""
    root = Path(folder)
    files = {
        "rattle/bootstrap/release/build.cmd": b"@echo off\nrem build\n",
        "rattle/bootstrap/release/hello-windows.rt": b"fn main() {}\n",
        "rattle/bootstrap/release/examples-windows/files.rt": b"fn main() {}\n",
        "stack/cargo-rattle/cargo-rattle": b'#!/usr/bin/env python3\nVERSION = "0.1.0"\n',
        "stack/cargo-rattle/cargo-rattle.cmd": b"@echo off\n",
        "stack/cargo-rattle/starter.py": b"#!/usr/bin/env python3\nstarts it\n",
        "LICENSE": b"license\n",
        "NOTICE": b"notice\n",
    }
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)
    return root


class Run:
    def __init__(self, work):
        self.work = Path(work)
        self.root = fake_root(self.work / "root")
        patcher = mock.patch.object(wp, "ROOT", self.root)
        patcher.start()
        self.stop = patcher.stop
        self.build = fake_build(self.work / "build")
        self.out = self.work / "out"
        self.out.mkdir()

    def pack(self, epoch=1_700_000_000):
        argv = ["pack", "--build", str(self.build), "--launcher", str(self.work / "launcher.exe"), "--version", "0.1.0-ci",
                "--commit", COMMIT, "--out", str(self.out), "--epoch", str(epoch), "--note", "Run=https://example.test/1"]
        with mock_argv(argv), contextlib.redirect_stdout(io.StringIO()):
            wp.main()
        return self.out / f"{wp.NAME}.zip"


@contextlib.contextmanager
def mock_argv(argv):
    old = sys.argv
    sys.argv = ["windows_package.py", *argv]
    try:
        yield
    finally:
        sys.argv = old


def rewrite(zip_path, change):
    """A copy of the zip in which `change(members)` has altered the {name: bytes} table."""
    with zipfile.ZipFile(zip_path) as z:
        members = {n: z.read(n) for n in z.namelist()}
    change(members)
    with zipfile.ZipFile(zip_path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)


def stops(call):
    """What the call stops with (the text of its SystemExit), or "" if it did not stop. Any other exception is a failure of the test."""
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            call()
    except SystemExit as stop:
        return str(stop)
    except Exception as error:  # a planted bug can make the code die in another way than it says
        raise AssertionError(f"it died with {error!r} and not with a message") from error
    return ""


def check_says(zip_path):
    return stops(lambda: wp.check(zip_path))


class Package(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.run_ = Run(self.tmp.name)
        self.addCleanup(self.run_.stop)
        self.zip = self.run_.pack()

    def test_a_package_is_laid_out_and_passes_its_own_check(self):
        self.assertEqual(check_says(self.zip), "")
        with zipfile.ZipFile(self.zip) as z:
            names = set(z.namelist())
        for name in ("rattle.exe", "rattle_host.dll", "cargo-rattle.exe", "std/core.rti", "std/std.rtb", "std/os.rtc", "std/heap.rto", "std/core.rts", "std/std.rts"):
            self.assertIn(f"{wp.NAME}/{name}", names)
        self.assertFalse(any("prove" in n for n in names), "the Windows package has no prove/")

    def test_the_same_input_gives_the_same_bytes(self):
        first = self.zip.read_bytes()
        again = self.run_.pack()
        self.assertEqual(first, again.read_bytes())

    def test_the_sum_file_names_the_zip(self):
        line = Path(f"{self.zip}.sha256").read_text(encoding="utf-8")
        self.assertEqual(line, f"{wp.sha256(self.zip.read_bytes())} *{wp.NAME}.zip\n")

    def test_version_and_cargo_rattle_carry_the_commit(self):
        with zipfile.ZipFile(self.zip) as z:
            version = z.read(f"{wp.NAME}/VERSION").decode().splitlines()
            script = z.read(f"{wp.NAME}/cargo_rattle.py").decode()
            starter = z.read(f"{wp.NAME}/cargo-rattle").decode()
        self.assertEqual(version[:2], ["version 0.1.0-ci", f"commit {COMMIT}"])
        self.assertIn('VERSION = "0.1.0-ci+0123456789ab"\n', script)
        self.assertEqual(starter, "#!/usr/bin/env python3\nstarts it\n")

    def test_build_cmd_has_windows_line_ends(self):
        with zipfile.ZipFile(self.zip) as z:
            data = z.read(f"{wp.NAME}/build.cmd")
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    def test_the_build_info_says_it_is_not_a_release(self):
        with zipfile.ZipFile(self.zip) as z:
            info = z.read(f"{wp.NAME}/BUILD-INFO.md").decode()
        self.assertIn("Not a release", info)
        self.assertIn("| Run | https://example.test/1 |", info)

    def test_a_package_without_the_objects_at_o3_is_refused(self):
        # std/NAME.rts is what makes `build --release` fast: a package that lacks it works, and nobody would see
        rewrite(self.zip, lambda m: m.pop(f"{wp.NAME}/std/core.rts", None))
        self.assertIn("std/core.rts is missing", check_says(self.zip))

    def test_a_missing_standard_library_file_stops_the_pack(self):
        (self.run_.build / "std" / "core.bodies").unlink()
        self.assertIn("core.bodies", stops(self.run_.pack))

    def test_a_commit_that_is_not_40_hex_digits_is_refused(self):
        argv = ["pack", "--build", str(self.run_.build), "--launcher", str(Path(self.tmp.name) / "launcher.exe"),
                "--version", "0.1.0-ci", "--commit", "abc", "--out", str(self.run_.out)]
        with mock_argv(argv):
            self.assertIn("40", stops(wp.main))


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        run = Run(self.tmp.name)
        self.addCleanup(run.stop)
        self.zip = run.pack()

    def test_a_file_that_changed_after_the_sums_were_written_is_refused(self):
        rewrite(self.zip, lambda m: m.update({f"{wp.NAME}/rattle.exe": b"MZ other"}))
        self.assertIn("SHA256SUMS does not match rattle.exe", check_says(self.zip))

    def test_a_missing_file_is_refused(self):
        rewrite(self.zip, lambda m: m.pop(f"{wp.NAME}/std/core.rtb"))
        self.assertIn("std/core.rtb is missing", check_says(self.zip))

    def test_an_extra_file_that_the_sums_do_not_list_is_refused(self):
        rewrite(self.zip, lambda m: m.update({f"{wp.NAME}/extra.txt": b"x"}))
        self.assertIn("SHA256SUMS does not match extra.txt", check_says(self.zip))

    def test_a_program_that_is_not_a_windows_program_is_refused(self):
        def change(m):
            m[f"{wp.NAME}/rattle.exe"] = b"\x7fELF"
            lines = m[f"{wp.NAME}/SHA256SUMS"].decode().splitlines()
            m[f"{wp.NAME}/SHA256SUMS"] = "".join(
                (f"{wp.sha256(b'\x7fELF')} *rattle.exe\n" if l.endswith(" *rattle.exe") else l + "\n") for l in lines).encode()
        rewrite(self.zip, change)
        self.assertIn("rattle.exe is not a Windows program", check_says(self.zip))

    def test_a_zip_with_a_symlink_in_the_folder_is_not_written(self):
        folder = Path(self.tmp.name) / "folder"
        folder.mkdir()
        try:
            os.symlink("target", folder / "link")
        except (OSError, NotImplementedError):
            self.skipTest("this system makes no symlinks")
        self.assertIn("symlink", stops(lambda: wp.write_zip(folder, Path(self.tmp.name) / "x.zip", 0)))

    def test_a_second_folder_at_the_top_is_refused(self):
        rewrite(self.zip, lambda m: m.update({"other/file": b"x"}))
        self.assertIn("folders at the top", check_says(self.zip))

    def test_a_name_that_leaves_the_package_is_refused(self):
        rewrite(self.zip, lambda m: m.update({f"{wp.NAME}/../x": b"x"}))
        self.assertIn("not a name below the package", check_says(self.zip))

    def test_a_symlink_is_refused(self):
        with zipfile.ZipFile(self.zip, "a") as z:
            info = zipfile.ZipInfo(f"{wp.NAME}/link")
            info.external_attr = (0o120777) << 16
            z.writestr(info, "rattle.exe")
        self.assertIn("link is a symlink", check_says(self.zip))

    def test_a_version_file_of_the_wrong_shape_is_refused(self):
        def change(m):
            m[f"{wp.NAME}/VERSION"] = b"version 1\n"
            lines = m[f"{wp.NAME}/SHA256SUMS"].decode().splitlines()
            m[f"{wp.NAME}/SHA256SUMS"] = "".join(
                (f"{wp.sha256(b'version 1\n')} *VERSION\n" if l.endswith(" *VERSION") else l + "\n") for l in lines).encode()
        rewrite(self.zip, change)
        self.assertIn("VERSION is not the three lines", check_says(self.zip))


class Sources(unittest.TestCase):
    def test_a_symlink_in_the_sources_is_copied_as_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "real").mkdir()
            (tmp / "real" / "lib.rs").write_text("fn main() {}\n")
            try:
                os.symlink(tmp / "real", tmp / "link", target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("this system makes no symlinks")
            out = tmp / "out"
            wp.copy_following(tmp / "link", out / "copy")
            self.assertEqual((out / "copy" / "lib.rs").read_text(), "fn main() {}\n")
            self.assertFalse((out / "copy").is_symlink())

    def test_a_link_to_nothing_stops_the_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            try:
                os.symlink(tmp / "missing", tmp / "dangling")
            except (OSError, NotImplementedError):
                self.skipTest("this system makes no symlinks")
            self.assertIn("link to nothing", stops(lambda: wp.copy_following(tmp / "dangling", tmp / "out")))

    def test_the_stamp_needs_exactly_one_version_line(self):
        self.assertIn("VERSION", stops(lambda: wp.stamp_cargo_rattle("no version here\n", "1")))
        self.assertEqual(wp.stamp_cargo_rattle('a\nVERSION = "0.1.0"\nb\n', "2"), 'a\nVERSION = "2"\nb\n')

    def test_the_sources_of_the_dll_are_in_this_checkout(self):
        if not (wp.ROOT / "antt/Cargo.toml").is_file():
            self.skipTest("this is not a whole checkout")
        for relative in wp.HOST_SOURCES:
            if relative in ("antt/rustfmt.toml", "antt/third_party", "rattle/third_party"):
                continue
            self.assertTrue((wp.ROOT / relative).exists(), relative)

    def test_the_programs_and_crates_the_test_reads_are_in_this_checkout(self):
        if not (wp.ROOT / "rattle/library/core/src/lib.rt").is_file():
            self.skipTest("this is not a whole checkout")
        for name in wp.PROGRAMS:
            self.assertTrue((wp.ROOT / "rattle/tests/first_programs" / name / "src/main.rt").is_file(), name)
        for crate in wp.CRATES:
            self.assertTrue((wp.ROOT / "rattle/library" / crate / "src/lib.rt").is_file(), crate)


if __name__ == "__main__":
    unittest.main()
