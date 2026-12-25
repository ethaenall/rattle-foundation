# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A manifest is a plain file of a bounded size in every command that reads one: a cloned project can have a
pipe, a device or a huge file there, and reading it would never end or fill the memory.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import signal
import tempfile
import unittest
from pathlib import Path

from test_cargo_rattle import _cwd, cargo_rattle, run_cargo_rattle

APP = {"name": "app", "version": "0.1.0", "crates": {"app": {"path": "."}}}


class ManifestReading(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name).resolve()
        self.manifest = self.dir / "Rattle.json"

    def run_here(self, *argv):
        """The command, which has ten seconds: without a check it would wait at a pipe for ever."""
        def give_up(*_):
            raise AssertionError("%s waits for a pipe" % (argv,))
        if hasattr(signal, "SIGALRM"):
            self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, give_up))
            signal.alarm(10)
        try:
            with _cwd(self.dir):
                return run_cargo_rattle(*argv)
        finally:
            if hasattr(signal, "SIGALRM"):
                signal.alarm(0)

    def test_a_manifest_over_the_limit_is_not_read(self):
        self.manifest.write_text(json.dumps(APP) + " " * cargo_rattle.MOST_MANIFEST)
        for argv in (("metadata",), ("tree",), ("lock",), ("vendor",), ("pack",), ("check",)):
            with self.subTest(argv):
                code, _, err = self.run_here(*argv)
                self.assertEqual(code, 1)
                self.assertIn("not a plain file of at most", err)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs pipes")
    def test_a_pipe_in_place_of_a_manifest_is_not_read(self):
        os.mkfifo(self.manifest)
        other = self.dir / "other"
        other.mkdir()
        (other / "Rattle.json").write_text(json.dumps(dict(APP, name="other")))
        for argv in (("metadata",), ("tree",), ("add", "--path", "other")):
            with self.subTest(argv):
                code, _, err = self.run_here(*argv)
                self.assertEqual(code, 1)
                self.assertIn("plain file", err)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs pipes")
    def test_a_pipe_in_place_of_a_dependencys_manifest_is_a_problem_of_that_package(self):
        (self.dir / "dep").mkdir()
        os.mkfifo(self.dir / "dep/Rattle.json")
        self.manifest.write_text(json.dumps({"packages": {"dep": {"version": "0.1.0", "path": "dep"}}}))
        code, out, err = self.run_here("metadata")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["packages"][0]["status"], "unreadable")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs pipes")
    def test_proof_status_does_not_wait_for_a_pipe(self):
        os.mkfifo(self.dir / "rattle.toml")
        code, _, err = self.run_here("proof-status")
        self.assertEqual(code, 1)
        self.assertIn("plain file", err)

    @unittest.skipIf(os.name == "nt", "making a link needs a privilege on Windows")
    def test_a_link_to_a_plain_manifest_is_read(self):
        (self.dir / "real.json").write_text(json.dumps(APP))
        self.manifest.symlink_to("real.json")
        code, out, err = self.run_here("metadata")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["root"]["package"]["name"], "app")


if __name__ == "__main__":
    unittest.main()
