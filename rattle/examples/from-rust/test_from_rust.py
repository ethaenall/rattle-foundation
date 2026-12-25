# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A Rust program that calls one function written and proved in Rattle: the files tell the truth.

The first group reads the files and needs no compiler: the page has at most 250 words, the Rust program and
the Rattle library are short, and the page says what the example cannot say. The second group runs the real
tools, on Linux, when $RATTLE_COMPILER names an unpacked compiler package that has a `prove/` folder, and
`cargo`, `rustc` and a C compiler are in PATH:

  * `cargo rattle prove` proves the library, and refuses a parser that reads past the end or that finds no frame,
  * `cargo run` builds the Rattle library as a shared object, links the Rust program to it and prints what
    the file `output` says,
  * a Rattle panic ends the Rust process with SIGILL, and runs none of its destructors,
  * a call that breaks a `requires` meets the check of the index, which ends the process, and with `--unchecked`
    it returns, and nothing is proved of what it read.

Run: python3 -B -m unittest discover -s rattle/examples/from-rust -v
     RATTLE_COMPILER=/path/to/rattle-x86_64-linux python3 -B -m unittest discover -s rattle/examples/from-rust -v
"""

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CARGO_RATTLE = REPO / "stack" / "cargo-rattle" / "cargo-rattle"
MAX_PAGE_WORDS = 250
TIMEOUT = 900
COMPILER = os.environ.get("RATTLE_COMPILER", "")


def read(path):
    return Path(path).read_text(encoding="utf-8")


def words(text):
    return len(re.sub(r"<!--.*?-->", "", text, flags=re.S).split())


class Files(unittest.TestCase):
    """The files, with no compiler."""

    def test_the_page_has_at_most_250_words(self):
        n = words(read(HERE / "README.md"))
        self.assertLessEqual(n, MAX_PAGE_WORDS, f"README.md has {n} words")

    def test_the_page_says_what_is_not_proved(self):
        page = read(HERE / "README.md")
        for needed in ("No verdict", "pointer", "Rust side", "requires", "SIGILL"):
            self.assertIn(needed, page)
        self.assertNotIn("your Rust program is proved", page.lower())

    def test_the_example_has_its_files(self):
        for part in ("Cargo.toml", "build.rs", "src/main.rs", "frames/Rattle.json", "frames/src/lib.rt",
                     "frames/proofs/Lib.antt", "panic/Rattle.json", "panic/src/lib.rt", "panic/main.rs", "output"):
            self.assertTrue((HERE / part).is_file(), part)

    def test_the_rust_program_has_no_dependency(self):
        self.assertNotRegex(read(HERE / "Cargo.toml"), r"(?m)^\[(dev-|build-)?dependencies\]")

    def test_the_programs_are_short(self):
        for part, most in (("src/main.rs", 60), ("frames/src/lib.rt", 40), ("build.rs", 40)):
            n = len(read(HERE / part).splitlines())
            self.assertLessEqual(n, most, f"{part} has {n} lines")

    def test_the_rust_side_keeps_the_contract_before_it_calls(self):
        main = read(HERE / "src/main.rs")
        self.assertIn("index >= data.len()", main)
        self.assertIn("requires { index < length data.now }", read(HERE / "frames/src/lib.rt"))


def tools_present():
    return all(shutil.which(t) for t in ("cargo", "rustc", "cc")) and sys.platform.startswith("linux")


@unittest.skipUnless(COMPILER and tools_present() and (Path(COMPILER) / "prove").is_dir(),
                     "needs $RATTLE_COMPILER (a package with prove/), cargo, rustc and cc on Linux")
class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="from-rust-"))
        bin = cls.tmp / "bin"
        bin.mkdir()
        # `cargo-rattle` for build.rs is the one of this checkout, which has --shared.
        wrapper = bin / "cargo-rattle"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{CARGO_RATTLE}" "$@"\n', encoding="utf-8")
        wrapper.chmod(0o755)
        cls.env = dict(os.environ, PATH=f"{bin}{os.pathsep}{os.environ['PATH']}", RATTLE_COMPILER=COMPILER,
                       CARGO_TARGET_DIR=str(cls.tmp / "cargo-target"), HOME=str(cls.tmp / "home"))
        (cls.tmp / "home").mkdir()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def copy(self, name):
        target = self.tmp / name
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(HERE, target, ignore=shutil.ignore_patterns("target", "__pycache__", "*.pyc"))
        return target

    def run_in(self, folder, *command, check=True):
        done = subprocess.run(command, cwd=folder, env=self.env, capture_output=True, text=True,
                              timeout=TIMEOUT)
        if check and done.returncode:
            self.fail(f"{' '.join(command)} exited {done.returncode}\n{done.stdout}\n{done.stderr}")
        return done

    def test_1_the_library_proves(self):
        folder = self.copy("prove") / "frames"
        done = self.run_in(folder, "cargo-rattle", "prove")
        self.assertIn("Proved `frames`", done.stdout + done.stderr)

    def test_2_a_parser_that_reads_past_the_end_is_refused(self):
        folder = self.copy("wrong") / "frames"
        source = folder / "src/lib.rt"
        text = read(source)
        self.assertEqual(text.count("if size > data.len() {"), 1)
        source.write_text(text.replace("if size > data.len() {", "if size > data.len() + 1 {"), encoding="utf-8")
        done = self.run_in(folder, "cargo-rattle", "prove", check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("Proved `frames`", done.stdout + done.stderr)
        self.assertIn("goal", done.stdout + done.stderr)

    def test_2_a_parser_that_finds_no_frame_is_refused(self):
        folder = self.copy("nothing") / "frames"
        source = folder / "src/lib.rt"
        text = read(source)
        self.assertEqual(text.count("    size\n}"), 1)
        source.write_text(text.replace("    size\n}", "    0\n}"), encoding="utf-8")
        done = self.run_in(folder, "cargo-rattle", "prove", check=False)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("Proved `frames`", done.stdout + done.stderr)
        self.assertIn("whole", done.stdout + done.stderr)

    def test_3_cargo_run_prints_what_the_page_says(self):
        folder = self.copy("run")
        done = self.run_in(folder, "cargo", "run", "--offline", "--quiet")
        self.assertEqual(done.stdout, read(HERE / "output"))
        built = [p for p in (self.tmp / "cargo-target").rglob("libframes.so") if p.parent.name != ".fingerprint"]
        self.assertEqual(len(built), 1, built)
        symbols = subprocess.run(["nm", "-D", "--defined-only", str(built[0])], capture_output=True, text=True)
        if symbols.returncode == 0:
            exported = sorted(l.split()[-1] for l in symbols.stdout.splitlines() if " T " in l)
            self.assertEqual(exported, ["frame_byte", "frame_len"])

    def test_4_a_second_cargo_run_does_not_build_the_library_again(self):
        folder = self.copy("run2")
        self.run_in(folder, "cargo", "run", "--offline", "--quiet")
        done = self.run_in(folder, "cargo", "run", "--offline", "-v")
        self.assertNotIn("cargo-rattle", done.stderr)

    def build_panic(self, *options):
        folder = self.copy("panic") / "panic"
        self.run_in(folder, "cargo-rattle", "build", "--lib", "--shared", "--quiet", *options)
        self.run_in(folder, "rustc", "-O", "main.rs", "-L", str(folder / "target/debug"), "-l", "dylib=boom",
                    "-C", f"link-arg=-Wl,-rpath,{folder / 'target/debug'}", "-o", "main")
        return folder

    def test_5_a_rattle_panic_ends_the_process_and_runs_no_rust_destructor(self):
        folder = self.build_panic()
        done = self.run_in(folder, "./main", "panic", check=False)
        self.assertEqual(done.returncode, -signal.SIGILL, done.stderr)
        self.assertEqual(done.stdout, "before\n")  # no "after", and no "a Rust destructor ran"

    def test_6_a_call_that_breaks_a_requires_ends_at_the_check_of_the_index(self):
        folder = self.build_panic()
        done = self.run_in(folder, "./main", "outside", check=False)
        self.assertEqual(done.returncode, -signal.SIGILL, done.stderr)
        self.assertEqual(done.stdout, "before\n")
        self.assertIn("panicked at", done.stderr)

    def test_7_with_no_checks_a_call_that_breaks_a_requires_comes_back(self):
        folder = self.build_panic("--unchecked")
        done = self.run_in(folder, "./main", "outside")
        self.assertEqual(done.stdout, "before\nbyte_at came back\nafter\na Rust destructor ran\n")


if __name__ == "__main__":
    unittest.main()
