# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for text that is not the UTF-8 or the ASCII that one hopes for, as it is on Windows: a
folder whose name the code page of a pipe cannot show, a `.gitignore` in UTF-16, and a `Rattle.json` with a byte order mark.

Run: python3 -m unittest discover -s tests -v
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_build import Base
from test_cargo_rattle import run_cargo_rattle

SCRIPT = Path(__file__).resolve().parents[1] / "cargo-rattle"


class TextEncodingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.dir = Path(self._tmp.name)

    def test_a_folder_that_the_code_page_cannot_show_does_not_stop_the_output(self):
        folder = self.dir / "\u0141\u00f3d\u017a" / "hello"
        code, out, err = run_cargo_rattle("new", str(folder))
        self.assertEqual(code, 0, out + err)
        # What Python on Windows does when the output goes to a file or a pipe.
        env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
        done = subprocess.run([sys.executable, str(SCRIPT), "tree"], cwd=folder, env=env,
                              capture_output=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr.decode("cp1252"))
        self.assertIn(b"hello v0.1.0 (", done.stdout)
        self.assertIn(b"\\u0141", done.stdout)

    def test_init_names_a_gitignore_that_is_not_utf_8_and_writes_nothing(self):
        folder = self.dir / "hello"
        folder.mkdir()
        ignore = folder / ".gitignore"
        before = "notes\r\n".encode("utf-16")  # what `>` of Windows PowerShell writes
        ignore.write_bytes(before)
        code, out, err = run_cargo_rattle("init", str(folder))
        self.assertEqual(code, 1, out + err)
        self.assertIn(".gitignore", err)
        self.assertIn("UTF-8", err)
        self.assertEqual(ignore.read_bytes(), before)
        self.assertEqual([p.name for p in folder.iterdir()], [".gitignore"])


class ByteOrderMark(Base):
    def test_a_manifest_that_powershell_wrote_is_read(self):
        folder = self.project()
        manifest = folder / "Rattle.json"
        manifest.write_bytes(b"\xef\xbb\xbf" + manifest.read_bytes())  # Set-Content -Encoding UTF8 of PowerShell 5
        compiler = ("--compiler", str(self.compiler))
        for argv in (("build", *compiler), ("check", *compiler), ("status", *compiler), ("metadata",), ("tree",), ("pack",)):
            status, _, err = self.run_in(folder, *argv)
            self.assertEqual(status, 0, err)


if __name__ == "__main__":
    unittest.main()
