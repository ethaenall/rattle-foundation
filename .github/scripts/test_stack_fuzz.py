# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""stack/*/fuzz/run.sh: where the scripts build, and run, their programs."""
import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = sorted(ROOT.glob("stack/*/fuzz/run.sh"))

# Stand-ins for the tools that the scripts call. mkdir makes a folder only below $ALLOWED and names every
# other one, so a script that would write elsewhere is found without doing it.
MKDIR = """#!/bin/sh
for path; do
    case $path in
    -*) ;;
    "$ALLOWED"/*) ;;
    *) echo "outside: $path"; exit 1 ;;
    esac
done
exec "$REAL_MKDIR" "$@"
"""
RUSTC = """#!/bin/sh
while [ $# -gt 1 ]; do
    [ "$1" = -o ] && out=$2
    shift
done
printf '#!/bin/sh\\necho "ran: $0"\\n' > "$out"
chmod +x "$out"
"""
OPENSSL = """#!/bin/sh
exit 0
"""


@unittest.skipIf(os.name == "nt", "the scripts need a POSIX shell")
class OutputFolder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.home, self.tools = self.root / "home", self.root / "tools"
        self.home.mkdir()
        self.tools.mkdir()
        for name, text in (("mkdir", MKDIR), ("rustc", RUSTC), ("openssl", OPENSSL)):
            tool = self.tools / name
            tool.write_text(text, encoding="utf-8")
            tool.chmod(0o755)

    def run_script(self, script, allowed, **more):
        """The program that the script built and ran, when it made folders only below ALLOWED."""
        target = re.search(r"name a target: (\w+)", script.read_text(encoding="utf-8"))[1]
        real = subprocess.run(["sh", "-c", "command -v mkdir"], capture_output=True, text=True, check=True).stdout.strip()
        env = {k: v for k, v in os.environ.items() if k not in ("FUZZ_OUT", "XDG_CACHE_HOME")}
        env.update(HOME=str(self.home), PATH=f"{self.tools}{os.pathsep}{env['PATH']}", REAL_MKDIR=real, ALLOWED=str(allowed), **more)
        # A usual umask, so that a private folder is the script's doing.
        done = subprocess.run(["sh", "-c", 'umask 022; exec sh "$0" "$@"', str(script), target, "1"],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        ran = Path(re.search(r"^ran: (.*)$", done.stdout, re.M)[1])
        self.assertIn(allowed, ran.parents)
        return ran

    def test_every_script_is_found(self):
        self.assertGreaterEqual(len(SCRIPTS), 5)

    def test_a_program_is_built_and_run_in_a_folder_of_the_user_alone(self):
        for script in SCRIPTS:
            with self.subTest(script=str(script.relative_to(ROOT))):
                ran = self.run_script(script, self.home)
                for folder in (ran.parent, ran.parent.parent):
                    self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700, folder)

    def test_a_folder_that_the_user_names_is_used(self):
        for script in SCRIPTS:
            with self.subTest(script=str(script.relative_to(ROOT))):
                self.run_script(script, self.root / "named", FUZZ_OUT=str(self.root / "named"))


if __name__ == "__main__":
    unittest.main()
