# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Text of a cloned project, of a package or of an index never reaches the terminal with a character that
moves the cursor, starts a control sequence, or turns the direction of a line: a line could otherwise hide
what a command says, or say something in its name.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_build
from test_build import write
from test_cargo_rattle import cargo_rattle

# What may not be printed: C0 but the line end and the tab, DEL, C1, line separators, direction controls, half a pair.
FORBIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")
MARKS = ("\x1b[1mMARK", "a\rMARK", "\x9b1mMARK", "\u202eMARK", "a\nMARK")


def make_index(folder):
    """An index with one package, extra 1.2.3. Returns the file of the package."""
    file = Path(folder) / "packages/ex/extra.json"
    write(file, "".join(json.dumps(record) + "\n" for record in (
        {"t": "owners", "github": [{"id": 1, "login": "me"}]},
        {"t": "version", "vers": "1.2.3", "url": "https://example.org/extra-1.2.3.zip", "sha256": "1" * 64,
         "size": 100, "crates": ["extra"], "requires": {}, "license": "Apache-2.0"})))
    return file


class Printed(test_build.Base):
    def clean(self, result, what):
        code, out, err = result
        text = out + err
        self.assertIsNone(FORBIDDEN.search(text), "%s printed %r" % (what, text))
        self.assertFalse(any(line.startswith("MARK") for line in text.splitlines()),
                         "%s let a text start a line of its own: %r" % (what, text))
        self.assertNotIn("Traceback", err)
        return code, text

    def manifest(self, folder, **more):
        data = {"name": "hello", "version": "0.1.0", "crates": {"hello": {"path": ".", "deps": ["std"]}}}
        data.update(more)
        write(folder / "Rattle.json", json.dumps(data))

    def test_no_text_of_a_manifest(self):
        folder = self.project("hello")
        entry = {"version": "1.2.3", "url": "https://example.org/x.zip", "sha256": "0" * 64}
        for mark in MARKS:
            places = {
                "the version": {"version": mark},
                "a crate that is needed": {"crates": {"hello": {"path": ".", "deps": [mark]}}},
                "a version that is required": {"requires": {"extra": mark}},
                "a name that is required": {"requires": {mark: "0.1.0"}},
                "the version of a package": {"packages": {"extra": dict(entry, version=mark)}},
                "the url of a package": {"packages": {"extra": dict(entry, url="https://example.org/" + mark)}},
                "the path of a package": {"packages": {"extra": {"version": "1.2.3", "path": mark}}},
            }
            for place, more in places.items():
                self.manifest(folder, **more)
                for argv in (["tree"], ["lock", "--offline"], ["update", "--index", str(self.work)],
                             ["build", "--offline", "--compiler", str(self.compiler)],
                             ["check", "--offline", "--compiler", str(self.compiler)], ["status"],
                             ["vendor", "--offline"], ["remove", "extra", "--dry-run"], ["pack"]):
                    if argv[0] == "status" and "packages" in more:
                        continue  # it would download the package
                    with self.subTest(place, mark=mark, command=argv[0]):
                        self.clean(self.run_in(folder, *argv), argv[0])

    def test_no_text_of_a_lock(self):
        folder = self.project("hello")
        for mark in MARKS:
            write(folder / "Rattle.lock.json", json.dumps({"format_version": 1, "requires": {}, "packages": [
                {"name": mark, "version": "0.1.0", "source": {}, "requires": {}}]}))
            with self.subTest(mark=mark):
                code, text = self.clean(self.run_in(folder, "lock", "--locked"), "lock")
                self.assertEqual(code, 1, text)

    def test_no_text_of_a_rattle_toml(self):
        for mark in MARKS:
            for key in ("name", "version"):
                folder = Path(tempfile.mkdtemp(dir=self.work))
                fields = {"name": "tiny", "version": "0.1.0", key: mark}
                write(folder / "rattle.toml", "[package]\n" + "".join(
                    "%s = %s\n" % (k, json.dumps(v)) for k, v in fields.items())
                    + "[proof]\nchecked = %s\n" % json.dumps(mark))
                for argv in (["proof-status"], ["tree"], ["pack"]):
                    with self.subTest(key, mark=mark, command=argv[0]):
                        self.clean(self.run_in(folder, *argv), argv[0])

    def test_no_text_of_an_index(self):
        for mark in MARKS:
            for place, more in {"a version that is required": {"requires": {"other": mark}},
                                "a name that is required": {"requires": {mark: "0.1.0"}},
                                "a version": {"vers": mark}}.items():
                index = Path(tempfile.mkdtemp(dir=self.work))
                file = make_index(index)
                first = json.loads(file.read_text(encoding="utf-8").splitlines()[1])
                second = {**first, "vers": "1.2.4", **more}
                with open(file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(second) + "\n")
                folder = Path(tempfile.mkdtemp(dir=self.work))
                self.manifest(folder, packages={"extra": {
                    "version": "1.2.3", "url": first["url"], "sha256": first["sha256"]}})
                for argv in (["update", "--dry-run"], ["yank", "extra", "9.9.9", "why", "--owner", "1=me"],
                             ["add", "extra@1.2.4"]):
                    with self.subTest(place, mark=mark, command=argv[0]):
                        self.clean(self.run_in(folder, *argv, "--index", str(index)), argv[0])

    def test_no_version_that_install_wrote_down(self):
        root = self.tmp / "root"
        for mark in MARKS:
            write(root / ".rattle-install.json", json.dumps({"format_version": 1, "installs": {
                "tool": {"package": "tool", "version": mark, "path": "/x/" + mark, "label": "//:tool"}}}))
            with self.subTest(mark=mark):
                code, text = self.clean(self.run_in(self.work, "install", "--list", "--root", str(root)), "install")
                self.assertEqual(code, 0, text)

    @unittest.skipIf(os.name == "nt", "Windows has no such file names")
    def test_no_name_of_a_file(self):
        for mark in MARKS + (("\udcffMARK",) if sys.platform == "linux" else ()):  # the name b"\xffMARK"
            folder = Path(tempfile.mkdtemp(dir=self.work))
            self.manifest(folder)
            write(folder / "src/main.rt", "fn main() {}\n")
            write(folder / ("src/" + mark + ".rt"), "fn f() {}\n")
            write(folder / ("benches/" + mark + ".rt"), "fn main() {}\n")
            write(folder / ("fuzz/fuzz_targets/" + mark + ".rt"), "fn main() {}\n")
            for argv in (["build", "--compiler", str(self.compiler)], ["bench", "--no-run"], ["fuzz", "list"]):
                with self.subTest(mark=mark, command=argv[0]):
                    self.clean(self.run_in(folder, *argv), argv[0])
            with self.subTest(mark=mark, command="fmt"), \
                    mock.patch.object(cargo_rattle, "find_formatter", lambda _: "rattle_format"), \
                    mock.patch.object(cargo_rattle, "_fmt_format", lambda _, items: [("changed", b"") for _ in items]):
                self.clean(self.run_in(folder, "fmt", "--check"), "fmt")

    def test_ordinary_text_is_printed_as_it_is(self):
        text = "Gr\u00fc\u00dfe, \u4f60\u597d \u2261 \u2713\n  a second line"
        with self.assertRaises(SystemExit) as end:
            cargo_rattle.die(text)
        self.assertEqual(str(end.exception), "cargo rattle: " + text)
        line = text.replace("\n", " ")
        self.assertEqual(cargo_rattle.visible(line), line)
        self.assertEqual(cargo_rattle.visible("a\x1bb\nc"), "a\ufffdb\ufffdc")


if __name__ == "__main__":
    unittest.main()
