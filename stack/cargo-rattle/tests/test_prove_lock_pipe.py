# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""`target/prove.lock` can be a pipe that came with a cloned project. Opening it waits for a reader, for ever: `prove`
says at once that it is no lock file.

Run: python3 -m unittest discover -s tests -v
"""

import os
import threading
import time
import unittest

import test_prove


@unittest.skipUnless(hasattr(os, "mkfifo"), "this system has no pipes with a name")
class Pipe(test_prove.ProveBase):
    def test_prove_does_not_wait_for_a_pipe_in_the_place_of_its_lock(self):
        folder = self.package(self.work / "p", {"p": ("bin", ["std"], {})})
        (folder / "target").mkdir()
        pipe = folder / "target/prove.lock"
        os.mkfifo(pipe)

        def read():  # after a while, so that a `prove` that waits ends, and the test fails and does not hang
            os.close(os.open(pipe, os.O_RDONLY | os.O_NONBLOCK))
        reader = threading.Timer(5, read)
        reader.start()
        # Cancel and join before the temporary folder disappears, even when prove raises.
        self.addCleanup(reader.join)
        self.addCleanup(reader.cancel)
        began = time.monotonic()
        status, _, err = self.prove(folder)
        self.assertLess(time.monotonic() - began, 4)
        self.assertEqual(status, 1, err)
        self.assertIn("prove.lock", err)
        self.assertEqual(self.exec.steps(), [])

    def test_prove_says_so_when_its_folder_is_a_pipe_or_a_file(self):
        for make in (os.mkfifo, lambda path: path.write_text("x")):
            with self.subTest(make=getattr(make, "__name__", "file")):
                folder = self.package(self.work / ("p%d" % len(list(self.work.iterdir()))), {"p": ("bin", ["std"], {})})
                (folder / "target").mkdir()
                make(folder / "target/prove")
                status, _, err = self.prove(folder)
                self.assertEqual(status, 1, err)
                self.assertIn("target/prove is not a folder", err)
                self.assertNotIn("Traceback", err)
                self.assertEqual(self.exec.steps(), [])


if __name__ == "__main__":
    unittest.main()
