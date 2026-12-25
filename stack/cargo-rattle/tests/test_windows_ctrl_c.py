# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Ctrl+C stops what `cargo-rattle.exe` started. The launcher itself waits for the end of it, and must do that with a
handler of its own: a process that ignores Ctrl+C hands that on to every program below it.

Run: python3 -m unittest discover -s tests -v
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[1] / "windows" / "launcher.rs"

# Stands in for the script beside the launcher: it starts a program, as `cargo rattle run` does, and hands on its end.
SCRIPT = """
import subprocess, sys
program = subprocess.Popen([sys.executable, "-c", '''
import pathlib, sys, time
try:
    pathlib.Path(sys.argv[1]).write_text("")
    while True:
        time.sleep(0.02)
except KeyboardInterrupt:
    sys.exit(42)
''', sys.argv[1]])
while True:
    try:
        sys.exit(program.wait())
    except KeyboardInterrupt:
        continue
"""

# Has a console of its own (with no window), starts the launcher in it and presses Ctrl+C there.
PRESS = """
import ctypes, os, subprocess, sys, time
console = ctypes.windll.kernel32
console.SetConsoleCtrlHandler(None, 0)  # whoever runs this test may ignore Ctrl+C, and that would be inherited
launcher, ready = sys.argv[1:]
started = subprocess.Popen([launcher, ready])
until = time.monotonic() + 60
while not os.path.exists(ready) and time.monotonic() < until and started.poll() is None:
    time.sleep(0.02)
stay = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(lambda event: 1)
console.SetConsoleCtrlHandler(stay, 1)
console.GenerateConsoleCtrlEvent(0, 0)
try:
    print("ended", started.wait(20))
except subprocess.TimeoutExpired:
    print("still running")
    subprocess.run([os.path.join(os.environ["SystemRoot"], "System32", "taskkill.exe"), "/T", "/F", "/PID", str(started.pid)],
                   capture_output=True)
"""


class CtrlC(unittest.TestCase):
    def test_the_launcher_never_asks_windows_to_ignore_ctrl_c(self):
        code = re.sub(r"//.*", "", LAUNCHER.read_text(encoding="utf-8"))
        given = re.findall(r"\bSetConsoleCtrlHandler\((\w+)", code)
        self.assertEqual(len(given), 1, "one call, with a handler")
        self.assertEqual(given, ["Some"], "a null handler is inherited by every program that the launcher starts")

    @unittest.skipUnless(os.name == "nt" and shutil.which("rustc"), "needs Windows, and rustc to build the launcher")
    def test_ctrl_c_ends_the_program_below_the_launcher(self):
        with tempfile.TemporaryDirectory(prefix="cargo-rattle-ctrl-c-") as tmp:
            launcher = Path(tmp) / "cargo-rattle.exe"
            subprocess.run(["rustc", "--edition", "2021", "-O", "-C", "panic=abort", str(LAUNCHER), "-o", str(launcher)],
                           check=True, capture_output=True, timeout=300)
            (Path(tmp) / "cargo-rattle").write_text(SCRIPT, encoding="utf-8")
            env = dict(os.environ, PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"])
            done = subprocess.run([sys.executable, "-c", PRESS, str(launcher), str(Path(tmp) / "ready")], env=env,
                                  capture_output=True, text=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(done.stdout.split("\n")[0].strip(), "ended 42", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
