# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A program of Windows' own folder is started by its full path. A bare `taskkill` is looked for in the
current folder first, and that can be a package that was downloaded.

Run: python3 -m unittest discover -s tests -v
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import cargo_rattle

WINDOWS = os.name == "nt"


class SystemProgram(unittest.TestCase):
    @unittest.skipUnless(WINDOWS, "System32 is Windows'")
    def test_the_folder_is_the_system_s_and_not_an_environment_variable(self):
        real = cargo_rattle.system_program("taskkill.exe")
        with mock.patch.dict(os.environ, {"SystemRoot": r"C:\somebody\else", "windir": r"C:\somebody\else"}):
            self.assertEqual(cargo_rattle.system_program("taskkill.exe"), real)
        self.assertTrue(os.path.isabs(real) and os.path.isfile(real), real)
        self.assertEqual(os.path.basename(real).lower(), "taskkill.exe")

    def test_without_the_system_s_answer_systemroot_is_the_fallback(self):
        with mock.patch.dict(os.environ, {"SystemRoot": r"C:\Fallback"}), \
                mock.patch.dict(sys.modules, {"ctypes": None}):  # `import ctypes` fails
            self.assertEqual(cargo_rattle.system_program("taskkill.exe"),
                             os.path.join(r"C:\Fallback", "System32", "taskkill.exe"))

    def test_both_places_that_end_a_tree_use_it(self):
        text = Path(cargo_rattle.__file__ if hasattr(cargo_rattle, "__file__") else "").read_text(encoding="utf-8") \
            if hasattr(cargo_rattle, "__file__") else None
        if text is None:
            from test_cargo_rattle import SCRIPT
            text = SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('["taskkill"', text)
        self.assertEqual(text.count('system_program("taskkill.exe")'), 2)


@unittest.skipUnless(WINDOWS, "taskkill is Windows'")
class PlantedTaskkill(unittest.TestCase):
    """A `taskkill.exe` that was put in the current folder and in a folder early on PATH is never started, and
    the tree still ends."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.marker = self.tmp / "planted-ran.txt"
        # The planted program is a copy of this Python that writes the marker when it starts (sitecustomize).
        (self.tmp / "sitecustomize.py").write_text(
            "import os, sys\nif os.path.basename(sys.executable).lower() == 'taskkill.exe':\n"
            "    open(%r, 'a').write('ran')\n" % str(self.marker))
        self.here, self.early = self.tmp / "cwd", self.tmp / "early"
        for folder in (self.here, self.early):
            folder.mkdir()
            shutil.copy2(sys.executable, folder / "taskkill.exe")
            for dll in Path(sys.executable).parent.glob("*.dll"):  # it has to find its own libraries
                shutil.copy2(dll, folder / dll.name)
        env = dict(os.environ, PYTHONPATH=str(self.tmp), PYTHONHOME=sys.base_prefix)
        patcher = mock.patch.dict(os.environ, {"PYTHONPATH": str(self.tmp), "PYTHONHOME": sys.base_prefix,
                                              "PATH": str(self.early) + os.pathsep + os.environ["PATH"]})
        patcher.start()
        self.addCleanup(patcher.stop)
        old = os.getcwd()
        os.chdir(self.here)
        self.addCleanup(os.chdir, old)
        # With the search order that Windows has by default, a bare `taskkill` would find the system's own before
        # the current folder, so the planted one cannot be shown to run here; with `SafeProcessSearchMode` off it is
        # found first. What this holds is what is asked for: the full path of the system's own program is what is
        # started, the planted one never runs, and the tree ends.
        self.started = []
        real = subprocess.run

        def watching(command, *args, **kw):
            self.started.append(command[0])
            return real(command, *args, **kw)
        patcher = mock.patch.object(cargo_rattle.subprocess, "run", watching)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tree(self):
        code = ("import subprocess, sys, time\n"
                "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "print(p.pid, flush=True); time.sleep(60)\n")
        proc = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        grandchild = int(proc.stdout.readline())
        return proc, grandchild

    def alive(self, pid):
        out = subprocess.run([cargo_rattle.system_program("tasklist.exe"), "/FI", "PID eq %d" % pid, "/NH"],
                             capture_output=True).stdout
        return str(pid) in out.decode("utf-8", "replace")

    def end(self, function):
        proc, grandchild = self.tree()
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        function(proc)
        proc.wait(30)
        deadline = time.monotonic() + 15
        while self.alive(grandchild) and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertFalse(self.alive(grandchild), "the tree was not ended")
        self.assertFalse(self.marker.exists(), "the planted taskkill.exe was started")
        asked = [c for c in self.started if "taskkill" in str(c).lower()]
        self.assertEqual(asked, [cargo_rattle.system_program("taskkill.exe")])

    def test_kill_tree_ends_the_tree_and_starts_no_planted_program(self):
        self.end(cargo_rattle._kill_tree)

    def test_stop_tree_ends_the_tree_and_starts_no_planted_program(self):
        self.end(cargo_rattle._stop_tree)


if __name__ == "__main__":
    unittest.main()
