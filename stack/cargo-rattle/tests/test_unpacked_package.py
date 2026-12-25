# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A folder of target/packages can come with a cloned project, together with the right archive beside it. The
look whether the folder still holds the files of the archive ends for whatever lies there: a pipe, which has no
end, a link, or a file that is much longer than the one of the archive.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import signal
import stat
import unittest
from pathlib import Path
from unittest import mock

import test_build
from test_build import write
from test_cargo_rattle import _cwd, cargo_rattle


class Hung(Exception):
    pass


def stop(*_):
    raise Hung("the read has no end")


class Unpacked(test_build.Base):
    def setUp(self):
        super().setUp()
        source = self.tmp / "extra"
        write(source / "Rattle.json", json.dumps({"name": "extra", "version": "1.2.3", "crates": {
            "extra": {"path": ".", "deps": ["std"]}}}))
        write(source / "src/lib.rt", "pub fn good() {}\n")
        with _cwd(self.tmp):
            archive = cargo_rattle.pack_folder(source)[0].resolve()
        self.folder = self.project("hello", extra={
            "crates": {"hello": {"path": ".", "deps": ["std", "extra"]}},
            "packages": {"extra": {"version": "1.2.3", "url": archive.as_uri(),
                                   "sha256": cargo_rattle.sha256_file(archive)}}})
        code, _, err = self.build(self.folder)
        self.assertEqual(code, 0, err)
        self.unpacked = self.folder / "target/packages/extra-1.2.3"
        self.file = self.unpacked / "src/lib.rt"

    @unittest.skipUnless(hasattr(os, "mkfifo"), "pipes in a folder")
    def test_a_pipe_in_the_place_of_a_file_does_not_stop_the_build(self):
        self.file.unlink()
        os.mkfifo(self.file)
        old = signal.signal(signal.SIGALRM, stop)
        signal.alarm(10)
        try:
            code, _, err = self.build(self.folder)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, old)
        self.assertEqual(code, 0, err)
        self.assertTrue(stat.S_ISREG(os.lstat(self.file).st_mode))
        self.assertEqual(self.file.read_text(encoding="utf-8"), "pub fn good() {}\n")

    def test_a_file_is_read_no_further_than_the_one_of_the_archive_is_long(self):
        size = self.file.stat().st_size
        self.file.write_bytes(self.file.read_bytes() + b"x" * 1000)
        archive = (self.folder / "target/packages/extra-1.2.3.zip").read_bytes()
        asked, plain = {}, cargo_rattle.read_regular

        def read_regular(path, most, follow=False):
            asked[Path(path)] = most
            return plain(path, most, follow)

        with mock.patch.object(cargo_rattle, "read_regular", read_regular):
            self.assertFalse(cargo_rattle._holds_archive(self.unpacked, archive))
        self.assertEqual(asked.get(self.file), size)

    def test_the_folder_as_it_was_unpacked_is_kept(self):
        archive = (self.folder / "target/packages/extra-1.2.3.zip").read_bytes()
        self.assertTrue(cargo_rattle._holds_archive(self.unpacked, archive))


if __name__ == "__main__":
    unittest.main()
