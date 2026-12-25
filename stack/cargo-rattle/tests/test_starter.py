# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A package has the program as `cargo_rattle.py`, and `starter.py` as `cargo-rattle` beside it. The starter keeps the
program's bytecode, so that a command need not wait for it to be compiled: what it keeps may never stand for another
program. And the program imports what only some commands need when they need it.

Run: python3 -m unittest discover -s tests -v
"""

import concurrent.futures
import marshal
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from importlib.util import MAGIC_NUMBER, source_hash
from pathlib import Path

TOOL = Path(__file__).resolve().parent.parent
TAG = sys.implementation.cache_tag


class Package(unittest.TestCase):
    """A folder as a package has it, with a short program in the real one's place."""

    def setUp(self):
        base = tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.folder = Path(base.name).resolve() / "a package"
        self.folder.mkdir()
        shutil.copyfile(TOOL / "starter.py", self.folder / "cargo-rattle")
        self.program = self.folder / "cargo_rattle.py"
        self.kept = self.folder / "__pycache__" / ("cargo_rattle.%s.pyc" % TAG)
        self.write("one")

    def write(self, word):
        self.program.write_text("import sys\nprint('%s', __name__, *sys.argv[1:])\n" % word, encoding="utf-8")

    def run_it(self, *args, python=(), start=None, status=0, **env):
        done = subprocess.run([sys.executable, *python, str(start or self.folder / "cargo-rattle"), *args], text=True,
                              capture_output=True, timeout=60, env=dict(self.env(), **env))
        self.assertEqual(done.returncode, status, done.stderr)
        return (done.stdout if status == 0 else done.stderr).strip()

    @staticmethod
    def env():
        return {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")}

    def plant(self, code, head=None):
        self.kept.parent.mkdir(exist_ok=True)
        own = MAGIC_NUMBER + (3).to_bytes(4, "little") + source_hash(self.program.read_bytes())
        self.kept.write_bytes((head or own) + marshal.dumps(compile(code, "planted", "exec")))


class Starter(Package):
    def test_the_program_runs_as_if_it_had_been_started(self):
        self.assertEqual(self.run_it("a", "b c"), "one __main__ a b c")
        self.assertEqual(self.run_it("a", "b c"), "one __main__ a b c")

    def test_its_bytecode_is_kept_and_used(self):
        self.run_it()
        self.assertTrue(self.kept.is_file())
        self.assertEqual([p.name for p in self.kept.parent.iterdir()], [self.kept.name])  # and nothing beside it
        self.plant("print('kept')")
        self.assertEqual(self.run_it(), "kept")

    def test_another_program_with_the_old_size_and_time_is_run(self):
        self.run_it()
        was = self.program.stat()
        self.write("two")
        os.utime(self.program, ns=(was.st_atime_ns, was.st_mtime_ns))
        now = self.program.stat()
        self.assertEqual((was.st_size, was.st_mtime_ns), (now.st_size, now.st_mtime_ns))
        self.assertEqual(self.run_it(), "two __main__")
        self.plant("print('kept anew')")  # (what was kept is replaced, and serves the new one)
        self.assertEqual(self.run_it(), "kept anew")

    def test_what_another_python_kept_is_not_used(self):
        self.plant("print('wrong')", b"\0\0\r\n" + (3).to_bytes(4, "little") + source_hash(self.program.read_bytes()))
        self.assertEqual(self.run_it(), "one __main__")

    def test_what_is_kept_by_the_time_of_the_file_is_not_used(self):
        st = self.program.stat()
        head = MAGIC_NUMBER + bytes(4) + int(st.st_mtime).to_bytes(4, "little") + st.st_size.to_bytes(4, "little")
        self.plant("print('wrong')", head)
        self.assertEqual(self.run_it(), "one __main__")

    def test_a_kept_file_that_was_cut_off_is_made_again(self):
        self.run_it()
        whole = self.kept.read_bytes()
        for length in (0, 3, 16, 17, len(whole) // 2, len(whole) - 1):
            self.kept.write_bytes(whole[:length])
            self.assertEqual(self.run_it(), "one __main__", length)
            self.assertEqual(self.kept.read_bytes(), whole, length)

    def test_a_kept_file_that_holds_no_program_is_not_used(self):
        self.run_it()
        self.kept.write_bytes(self.kept.read_bytes()[:16] + marshal.dumps([1]))
        self.assertEqual(self.run_it(), "one __main__")

    def test_a_folder_that_cannot_be_written_serves(self):
        (self.folder / "__pycache__").write_text("a file, so no folder can be made here")
        self.assertEqual(self.run_it(), "one __main__")
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["__pycache__", "cargo-rattle", "cargo_rattle.py"])

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "the rights of a folder don't bind here")
    def test_a_folder_without_the_right_to_write_serves(self):
        self.folder.chmod(0o555)
        self.addCleanup(self.folder.chmod, 0o755)
        self.assertEqual(self.run_it(), "one __main__")
        self.assertFalse(self.kept.exists())

    def test_nothing_is_looked_for_in_another_folder(self):
        """A shared folder for the bytecode of all programs is one that somebody else may write."""
        shared = self.folder.parent / "shared"
        self.assertEqual(self.run_it(PYTHONPYCACHEPREFIX=str(shared)), "one __main__")
        self.assertTrue(self.kept.is_file())
        self.assertFalse([p for p in shared.rglob("*") if "cargo_rattle" in p.name])

    def test_who_wants_no_bytecode_gets_none(self):
        self.assertEqual(self.run_it(PYTHONDONTWRITEBYTECODE="1"), "one __main__")
        self.assertEqual(self.run_it(python=["-B"]), "one __main__")
        self.assertFalse(self.kept.exists())

    def test_python_o_goes_by_nothing_kept(self):
        self.plant("print('kept')")
        self.assertEqual(self.run_it(python=["-O"]), "one __main__")

    def test_a_link_to_the_starter_finds_the_program(self):
        link = self.folder.parent / "cargo-rattle"
        try:
            link.symlink_to(self.folder / "cargo-rattle")
        except OSError:
            self.skipTest("no links here")
        self.assertEqual(self.run_it(start=link), "one __main__")

    def test_a_file_of_a_modules_name_in_the_current_folder_is_not_imported(self):
        (self.folder.parent / "marshal.py").write_text("print('wrong')")
        done = subprocess.run([sys.executable, str(self.folder / "cargo-rattle")], capture_output=True, text=True,
                              cwd=self.folder.parent, env=self.env(), timeout=60)
        self.assertEqual(done.stdout.strip(), "one __main__", done.stderr)

    def test_a_starter_without_its_program_says_what_is_missing(self):
        self.program.unlink()
        said = self.run_it(status=1)
        self.assertIn("cargo_rattle.py", said)
        self.assertNotIn("Traceback", said)

    def test_many_first_runs_at_once(self):
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            said = list(pool.map(lambda _: self.run_it(), range(16)))
        self.assertEqual(set(said), {"one __main__"})
        self.assertEqual([p.name for p in self.kept.parent.iterdir()], [self.kept.name])

    def test_an_old_python_is_told_what_the_program_says(self):
        words = [text[text.index("if sys.version_info"):].split("\n\n")[0] for text in
                 ((TOOL / name).read_text(encoding="utf-8") for name in ("starter.py", "cargo-rattle"))]
        self.assertEqual(*(" ".join(it.split()) for it in words))


class TheRealProgram(Package):
    def setUp(self):
        super().setUp()
        shutil.copyfile(TOOL / "cargo-rattle", self.program)

    def test_it_says_and_does_the_same_through_the_starter(self):
        for args in (["rattle", "--version"], ["rattle", "--help"], ["rattle", "prove", "--help"]):
            said = [subprocess.run([sys.executable, str(start), *args], capture_output=True, timeout=60,
                                   env=dict(self.env(), COLUMNS="100")).stdout
                    for start in (TOOL / "cargo-rattle", self.folder / "cargo-rattle", self.folder / "cargo-rattle")]
            self.assertTrue(said[0])
            self.assertEqual(said, [said[0]] * 3, args)
        self.assertTrue(self.kept.is_file())

    def test_it_makes_a_package_through_the_starter(self):
        done = subprocess.run([sys.executable, str(self.folder / "cargo-rattle"), "rattle", "new", "hello"], text=True,
                              cwd=self.folder.parent, capture_output=True, timeout=60, env=self.env())
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.folder.parent / "hello" / "src" / "main.rt").is_file())


class LazyImports(unittest.TestCase):
    def test_a_command_that_needs_no_network_and_no_archive_imports_nothing_for_them(self):
        code = ("import runpy, sys\nsys.argv = sys.argv[1:]\n"
                "try:\n    runpy.run_path(sys.argv[0], run_name='__main__')\nexcept SystemExit:\n    pass\n"
                "print(*sorted(sys.modules), file=sys.stderr)")
        done = subprocess.run([sys.executable, "-c", code, str(TOOL / "cargo-rattle"), "rattle", "--version"], text=True,
                              capture_output=True, timeout=60, env=Package.env())
        loaded = set(done.stderr.split())
        self.assertIn("argparse", loaded)
        wrong = {"urllib.request", "http.client", "ssl", "email", "zipfile", "tarfile", "concurrent.futures", "difflib",
                 "random", "tempfile", "tomllib", "logging"} & loaded
        self.assertEqual(wrong, set())


if __name__ == "__main__":
    unittest.main()
