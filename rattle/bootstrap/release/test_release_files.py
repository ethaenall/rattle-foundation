#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""test_download.py takes the files that docs/package-layout.md names. The release here is made up, and nothing is downloaded."""

import hashlib
import io
import re
import shutil
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import test_download as D

LAYOUT = Path(__file__).resolve().parents[2] / "docs" / "package-layout.md"


def pack(path, names):
    top = path.name.split(".")[0]
    if path.suffix == ".zip":
        with zipfile.ZipFile(path, "w") as packed:
            for name in names:
                packed.writestr(f"{top}/{name}", "")
    else:
        with tarfile.open(path, "w:" + path.suffix[1:]) as packed:
            for name in names:
                packed.addfile(tarfile.TarInfo(f"{top}/{name}"), io.BytesIO())


class Download(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="release-files-")
        self.addCleanup(folder.cleanup)
        self.release = Path(folder.name)

    def publish(self, files):
        for file in files:
            pack(self.release / file, ["cargo-rattle", "cargo-rattle.exe", "antt", "antt.exe"])
        self.sums({file: hashlib.sha256((self.release / file).read_bytes()).hexdigest() for file in files})

    def sums(self, by_name):
        (self.release / "SHA256SUMS").write_text("".join(f"{sha} *{name}\n" for name, sha in by_name.items()), encoding="utf-8")

    def download(self, windows):
        """Runs test_download with this release; the programs are not started, but have to be where it looks for them."""
        started = []

        def fetch(tag, name, folder):
            return Path(shutil.copy(self.release / name, folder / name))

        def run(folder, *command):
            if command[1] != "run":
                self.assertTrue(Path(command[0]).is_file(), command[0])
            started.append(command[1])
            return "Hello, Rattle! Twice 21 is 42."

        with mock.patch.multiple(D, fetch=fetch, run=run, WINDOWS=windows), mock.patch("builtins.print"):
            D.test_download("v0.0.1")
        self.assertEqual(started, ["new", "run", "check"])

    def test_the_files_of_the_package_layout(self):
        files = re.findall(r"^\| `((?:rattle|antt)-[\w-]+\.[a-z.]+)` \|", LAYOUT.read_text(encoding="utf-8"), re.M)
        self.assertIn("rattle-x86_64-linux.tar.xz", files)
        self.publish(files)
        for windows in (False, True):
            with self.subTest(windows=windows):
                self.download(windows)

    def test_the_files_of_preview_1(self):
        self.publish(["rattle-x86_64-linux.tar.gz", "antt-x86_64-linux.tar.gz"])
        self.download(windows=False)

    def test_a_wrong_checksum_stops_it(self):
        files = ["rattle-x86_64-linux.tar.gz", "antt-x86_64-linux.tar.gz"]
        self.publish(files)
        self.sums(dict.fromkeys(files, "0" * 64))
        with self.assertRaisesRegex(SystemExit, "differs from SHA256SUMS"):
            self.download(windows=False)

    def test_a_release_without_the_package_stops_it(self):
        self.publish(["rattle-x86_64-windows.zip", "antt-x86_64-windows.zip"])
        with self.assertRaisesRegex(SystemExit, "rattle-x86_64-linux"):
            self.download(windows=False)


if __name__ == "__main__":
    unittest.main()
