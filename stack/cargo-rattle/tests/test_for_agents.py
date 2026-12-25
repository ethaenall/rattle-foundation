# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for the notes that coding agents read: what `new` and `init` write, `guide`, and the guide itself.

The guide (for-agents/GUIDE.md) is the text an agent that has never seen Rattle learns from, so it must not
rot. Its examples are code blocks marked `<!-- package: NAME -->` and `<!-- file: PATH -->`. A first layer
checks the text and what the commands write, with no compiler. A last layer, only when $RATTLE_COMPILER names
a compiler package that has a `prove/` folder, builds each example package from the text of the guide with
`new`, runs `check`, `prove` and `status` on it, and shows that a wrong body is refused. $AGENTS_CARGO_RATTLE
names the `cargo-rattle` to run there (default: this checkout's, which needs the compiler of the same commit).

Run: python3 -B -m unittest discover -s tests -v
Copy the two texts into cargo-rattle after editing them: python3 -B tests/test_for_agents.py --embed
"""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import SCRIPT, _cwd, cargo_rattle, run_cargo_rattle

FOLDER = SCRIPT.parent / "for-agents"
GUIDE = (FOLDER / "GUIDE.md").read_text(encoding="utf-8")
AGENTS = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
BEGIN, END = "# BEGIN for-agents texts\n", "# END for-agents texts\n"


def embed():
    """Write the two texts into cargo-rattle, between the marker lines."""
    text = SCRIPT.read_text(encoding="utf-8")
    head, rest = text.split(BEGIN)
    _, tail = rest.split(END)
    block = "AGENTS_MD = r'''%s'''\nGUIDE_MD = r'''%s'''\n" % (AGENTS, GUIDE)
    SCRIPT.write_text(head + BEGIN + block + END + tail, encoding="utf-8", newline="\n")


def parse(text):
    """(imports, {package: {path: text}}, console blocks) of the guide's marked code blocks."""
    imports, packages, consoles = None, {}, []
    marker, package = None, None
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        m = re.fullmatch(r"<!-- (imports|package: [a-z]+|file: [A-Za-z./-]+) -->", line)
        if m:
            marker = m.group(1)
            if marker.startswith("package: "):
                package = marker[9:]
                packages[package] = {}
        elif line.startswith("```"):
            info = line[3:]
            j = i + 1
            while not lines[j].startswith("```"):
                j += 1
            body = "\n".join(lines[i + 1:j]) + "\n"
            if info == "console":
                consoles.append(body)
            elif marker == "imports":
                imports = body
            elif marker and marker.startswith("file: "):
                packages[package][marker[6:]] = body
            marker = None
            i = j
        i += 1
    return imports, packages, consoles


IMPORTS, PACKAGES, CONSOLES = parse(GUIDE)


def files_of(package):
    """The files of an example package, with `-- IMPORTS` replaced by the block of imports."""
    return {path: text.replace("-- IMPORTS\n", IMPORTS) for path, text in PACKAGES[package].items()}


class Texts(unittest.TestCase):
    def test_the_copy_in_cargo_rattle_is_the_file(self):
        self.assertEqual(cargo_rattle.AGENTS_MD, AGENTS)
        self.assertEqual(cargo_rattle.GUIDE_MD, GUIDE, "run: python3 -B tests/test_for_agents.py --embed")

    def test_the_notes_are_short_and_say_where_the_guide_is(self):
        self.assertLess(len(AGENTS.splitlines()), 45)
        self.assertIn("cargo rattle guide", AGENTS)
        for word in ("cargo rattle check", "cargo rattle prove", "cargo rattle status", "Never weaken a contract"):
            self.assertIn(word, AGENTS)

    def test_the_texts_hold_nothing_that_a_user_could_mind(self):
        # No network, no way round an agent's own rules, no praise of ourselves.
        banned = ["http", "curl", "wget", "ssh ", "pip install", "npm ", "sudo", "ignore", "disregard", "override",
                  "previous instructions", "greatest", "fastest", "revolution", "powerful", "seamless", "blazing",
                  "world-class", "state-of-the-art", "```sh", "rm -rf", "api key", "token", "password"]
        for name, text in (("AGENTS.md", AGENTS), ("GUIDE.md", GUIDE)):
            low = text.lower()
            for word in banned:
                self.assertFalse(word in low, "%s says %r" % (name, word))

    def test_every_command_of_the_texts_is_one_of_cargo_rattle(self):
        commands = set(re.findall(r"cargo rattle ([a-z-]+)", AGENTS + GUIDE))
        self.assertTrue({"check", "prove", "status", "guide", "new"} <= commands, commands)
        for command in commands:
            got, out, err = run_cargo_rattle(command, "--help")
            self.assertEqual(got, 0, "%s: %s" % (command, err))

    def test_the_examples_are_there(self):
        self.assertEqual(set(PACKAGES), {"tally", "peak"})
        for package, files in PACKAGES.items():
            self.assertTrue({"src/lib.rt", "proofs/Invariants.antt", "proofs/Lib.antt"} <= set(files), package)
        self.assertIn("from Prim.Native.Nat use suc, zero", IMPORTS)
        for package in PACKAGES:
            for path, text in files_of(package).items():
                self.assertNotIn("-- IMPORTS", text)

    def test_no_line_of_the_guide_is_long_to_read_in_a_terminal_without_a_break(self):
        for n, line in enumerate(GUIDE.splitlines(), 1):
            if not line.startswith(("|", "    ", "```")):
                self.assertLess(len(line), 1200, n)


class Writes(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.work = Path(self.dir.name)

    def run_in(self, *argv):
        with _cwd(self.work):
            return run_cargo_rattle(*argv)

    def test_new_writes_the_notes_and_says_so_in_one_line(self):
        got, out, err = self.run_in("new", "hello")
        self.assertEqual(got, 0, err)
        folder = self.work / "hello"
        self.assertEqual((folder / "AGENTS.md").read_text(encoding="utf-8"), AGENTS)
        for name in ("CLAUDE.md", "GEMINI.md"):
            self.assertEqual((folder / name).read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertEqual(len([l for l in err.splitlines() if "coding agents" in l]), 1, err)
        self.assertIn("--no-agents", err)
        for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
            self.assertNotIn(b"\r", (folder / name).read_bytes())

    def test_no_agents_leaves_them_out(self):
        got, out, err = self.run_in("new", "hello", "--no-agents")
        self.assertEqual(got, 0, err)
        self.assertEqual(sorted(p.name for p in (self.work / "hello").iterdir()),
                         [".gitignore", "Rattle.json", "proofs", "src"])
        self.assertNotIn("coding agents", err)
        folder = self.work / "there"
        folder.mkdir()
        got, out, err = self.run_in("init", "there", "--no-agents")
        self.assertEqual(got, 0, err)
        self.assertFalse((folder / "AGENTS.md").exists())

    def test_init_and_guide_never_overwrite_a_file_of_the_user(self):
        folder = self.work / "mine"
        folder.mkdir()
        (folder / "AGENTS.md").write_text("my rules\n", encoding="utf-8")
        (folder / "CLAUDE.md").write_bytes(b"my claude rules\r\n")
        got, out, err = self.run_in("init", "mine")
        self.assertEqual(got, 0, err)
        self.assertEqual((folder / "AGENTS.md").read_text(encoding="utf-8"), "my rules\n")
        self.assertEqual((folder / "CLAUDE.md").read_bytes(), b"my claude rules\r\n")
        self.assertEqual((folder / "GEMINI.md").read_text(encoding="utf-8"), "@AGENTS.md\n")
        self.assertIn("left as", err)
        got, out, err = self.run_in("guide", "--agents", "mine")
        self.assertEqual(got, 0, err)
        self.assertEqual((folder / "AGENTS.md").read_text(encoding="utf-8"), "my rules\n")
        self.assertIn("no file for coding agents", err)
        self.assertIn("add the line `@AGENTS.md`", err)

    def test_guide_adds_the_notes_to_a_package_that_has_none(self):
        self.run_in("new", "old", "--no-agents")
        got, out, err = self.run_in("guide", "--agents", "old")
        self.assertEqual(got, 0, err)
        self.assertEqual((self.work / "old/AGENTS.md").read_text(encoding="utf-8"), AGENTS)
        self.assertEqual(out, "")
        before = (self.work / "old/AGENTS.md").read_bytes()
        self.run_in("guide", "--agents", "old")
        self.assertEqual((self.work / "old/AGENTS.md").read_bytes(), before)

    def test_a_link_is_not_followed(self):
        target = self.work / "secret.txt"
        target.write_text("keep\n", encoding="utf-8")
        self.run_in("new", "linked", "--no-agents")
        try:
            os.symlink(target, self.work / "linked/AGENTS.md")
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        got, out, err = self.run_in("guide", "--agents", "linked")
        self.assertEqual(got, 0, err)
        self.assertEqual(target.read_text(encoding="utf-8"), "keep\n")

    def test_a_file_that_appears_between_the_look_and_the_write_is_not_written_over(self):
        self.run_in("new", "racy", "--no-agents")
        folder = self.work / "racy"
        (folder / "AGENTS.md").write_text("mine\n", encoding="utf-8")
        with mock.patch.object(os.path, "lexists", return_value=False):  # the look said: nothing there
            got, out, err = self.run_in("guide", "--agents", "racy")
        self.assertEqual(got, 0, err)
        self.assertEqual((folder / "AGENTS.md").read_text(encoding="utf-8"), "mine\n")

    def test_a_link_that_leads_nowhere_is_not_followed_either(self):
        self.run_in("new", "dangling", "--no-agents")
        folder = self.work / "dangling"
        try:
            os.symlink(self.work / "nowhere.txt", folder / "AGENTS.md")
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        got, out, err = self.run_in("guide", "--agents", "dangling")
        self.assertEqual(got, 0, err)
        self.assertFalse((self.work / "nowhere.txt").exists())

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no pipes here")
    def test_a_claude_md_that_is_a_pipe_is_not_read_and_does_not_stop_the_command(self):
        self.run_in("new", "piped", "--no-agents")
        folder = self.work / "piped"
        os.mkfifo(folder / "CLAUDE.md")
        done = subprocess.run([sys.executable, str(SCRIPT), "guide", "--agents", str(folder)], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("add the line", done.stderr)

    def test_guide_prints_the_guide_and_needs_a_package_for_agents(self):
        got, out, err = self.run_in("guide")
        self.assertEqual(got, 0, err)
        self.assertEqual(out, GUIDE)
        got, out, err = self.run_in("guide", "--agents")
        self.assertNotEqual(got, 0)
        self.assertIn("no package", err)
        self.assertEqual(list(self.work.iterdir()), [])


COMPILER = os.environ.get("RATTLE_COMPILER", "")
REAL = unittest.skipUnless(COMPILER and (Path(COMPILER) / "prove" / "KIT.json").is_file(),
                           "needs $RATTLE_COMPILER, a compiler package with a prove/ folder")


@REAL
class Examples(unittest.TestCase):
    """Each example package of the guide, made as the guide says, is checked and proved."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.work = Path(self.dir.name)

    def cargo(self, folder, *argv):
        script = os.environ.get("AGENTS_CARGO_RATTLE") or str(SCRIPT)
        run = subprocess.run([sys.executable, "-B", script, *argv, *(["--compiler", COMPILER] if argv[0] != "status" else [])],
                             cwd=folder, capture_output=True, text=True, encoding="utf-8", timeout=900)
        return run.returncode, run.stdout + run.stderr

    def make(self, package):
        run = subprocess.run([sys.executable, "-B", os.environ.get("AGENTS_CARGO_RATTLE") or str(SCRIPT), "new", package, "--lib"],
                             cwd=self.work, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        folder = self.work / package
        for path, text in files_of(package).items():
            target = folder / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8", newline="\n")
        return folder

    def test_each_example_checks_proves_and_is_listed_as_proved(self):
        for package in PACKAGES:
            with self.subTest(package):
                folder = self.make(package)
                got, said = self.cargo(folder, "check")
                self.assertEqual(got, 0, said)
                got, said = self.cargo(folder, "prove")
                self.assertEqual(got, 0, said)
                self.assertIn("Proved `%s`" % package, said)
                got, said = self.cargo(folder, "status")
                self.assertEqual(got, 0, said)
                self.assertRegex(said, r"%s::\w+ +src/lib.rt:\d+ +\(contract: " % package)
                self.assertNotIn("no-contract", said)
                self.assertIn("no verdict covers this library", said)

    def test_the_console_lines_of_the_guide_are_what_prove_prints(self):
        shown = [l.strip() for block in CONSOLES for l in block.splitlines() if not l.startswith("$ ")]
        got, said = self.cargo(self.make("tally"), "prove")
        self.assertEqual(got, 0, said)
        for line in shown:
            want = re.sub(r"\d+\.\d+s", "N.Ns", line)
            self.assertIn(want, [re.sub(r"\d+\.\d+s", "N.Ns", l.strip()) for l in said.splitlines()], said)

    def test_a_wrong_body_is_refused(self):
        for package, old, new in (("tally", "total += x as u64;", "total += (x as u64) + 1;"),
                                  ("peak", "if items[i] > best {", "if items[i] < best {")):
            with self.subTest(package):
                folder = self.make(package)
                source = folder / "src/lib.rt"
                text = source.read_text(encoding="utf-8")
                self.assertEqual(text.count(old), 1)
                source.write_text(text.replace(old, new), encoding="utf-8", newline="\n")
                got, said = self.cargo(folder, "prove")
                self.assertNotEqual(got, 0, said)
                self.assertNotIn("Proved", said)

    def test_a_missing_invariant_is_refused_and_says_where_to_write_it(self):
        folder = self.make("tally")
        (folder / "proofs/Invariants.antt").unlink()
        got, said = self.cargo(folder, "prove")
        self.assertNotEqual(got, 0, said)
        self.assertIn("proofs/Invariants.antt", said)


if __name__ == "__main__":
    if sys.argv[1:] == ["--embed"]:
        embed()
        print("copied the texts into", SCRIPT)
    else:
        unittest.main()
