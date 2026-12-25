# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Each script of the Mac build and of .github/scripts imports, and each name that one takes from another is there. A
script that only a Mac or a workflow runs would otherwise break unseen. Run: python3 -m unittest test_mac_scripts_import"""

import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MACOS = ROOT / "rattle/bootstrap/macos"
FOLDERS = (MACOS, MACOS / "tests", MACOS / "tests/arm64_incremental", ROOT / ".github/scripts")

# Run in a process of its own: imports the file (not as __main__), then looks up each `from SIBLING import NAME` in it,
# also one inside a function.
LOOK = """
import ast, importlib, sys
from pathlib import Path
path = Path(sys.argv[1])
sys.path[:0] = [str(path.parent)] + sys.argv[2:]
importlib.import_module(path.stem)
for node in ast.walk(ast.parse(path.read_bytes())):
    if isinstance(node, ast.ImportFrom) and not node.level and any(
            (Path(folder) / (node.module + ".py")).is_file() for folder in sys.path[:1 + len(sys.argv[2:])]):
        module = importlib.import_module(node.module)
        for name in node.names:
            if name.name != "*" and not hasattr(module, name.name):
                sys.exit("line %d: %s has no %r" % (node.lineno, node.module, name.name))
"""


def look(path, beside=()):
    """The end of what went wrong, or an empty string."""
    done = subprocess.run([sys.executable, "-B", "-c", LOOK, str(path), *map(str, beside)], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=60)
    return "" if done.returncode == 0 else (done.stderr.strip().splitlines() or ["exit %d" % done.returncode])[-1]


class Scripts(unittest.TestCase):
    def test_every_script_imports_and_takes_only_names_that_are_there(self):
        for folder in FOLDERS:
            scripts = sorted(folder.glob("*.py"))
            self.assertTrue(scripts, folder)
            for path in scripts:
                with self.subTest(path=path.relative_to(ROOT).as_posix()):
                    self.assertEqual(look(path, (MACOS,) if folder != MACOS else ()), "")


if __name__ == "__main__":
    unittest.main()
