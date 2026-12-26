# SPDX-License-Identifier: Apache-2.0
"""check.py and find.py with their worker processes. Run in this folder: python -m unittest test_workers"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent

# Starts a script so that its workers import it without its arguments, as the fork server does on CPython 3.13.8+,
# 3.14.1 and 3.14.2 (gh-143706). With spawn and the arguments taken out, that happens on every version.
WITHOUT_ARGUMENTS = """
import multiprocessing, runpy, sys
from multiprocessing import spawn

multiprocessing.set_start_method("spawn")
prepared = spawn.get_preparation_data


def without_arguments(name):
    data = prepared(name)
    data.pop("sys_argv", None)
    return data


spawn.get_preparation_data = without_arguments
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


class Workers(unittest.TestCase):
    def test_a_draft_does_not_import_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            for name in ("tools", "src/Base", "coded/src", "work/out/draft", "no-programs"):
                (tmp / name).mkdir(parents=True)
            shutil.copy(TOOLS / "check.py", tmp / "tools")
            for name in ("src/Lib.antt", "src/Base/Choice.antt", "coded/src/Lib.antt"):
                (tmp / name).write_text("", encoding="utf-8")
            first = {"kind": "data", "name": "d1", "lean": "D1", "sig": "data d1 : Type", "uses": [], "term_uses": []}
            second = {"kind": "def", "name": "d2", "lean": "D2", "sig": "d2 : Type", "body": "d2 = d1",
                      "uses": [["d1", "proof.A"]], "term_uses": []}
            (tmp / "work/out/draft/A.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in ({"module": "A"}, first, second)), encoding="utf-8")
            # No `antt` on PATH: the script stops at its first check, after it has written the drafts' modules.
            done = subprocess.run(
                [sys.executable, "-B", "-c", WITHOUT_ARGUMENTS, str(tmp / "tools/check.py"), "--over", str(tmp / "work"),
                 str(tmp)], env={**os.environ, "PATH": str(tmp / "no-programs"), "JOBS": "2"},
                capture_output=True, text=True, timeout=120)
            self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
            written = (tmp / "work/tree/src/A.antt").read_text(encoding="utf-8")
            self.assertIn("d2 = d1", written)
            self.assertNotIn("from proof.A ", written)


if __name__ == "__main__":
    unittest.main()
