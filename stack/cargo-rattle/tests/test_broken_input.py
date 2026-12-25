# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A file or an answer that is broken ends a command with a sentence that says what is wrong, never with
Python's own words for an error that nobody expected: JSON and TOML that nest too deeply, a manifest that is
not JSON or not an object, records of an index with values of another type, and a server that breaks off.

Run: python3 -m unittest discover -s tests -v
"""

import http.client
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_build
from test_build import write
from test_cargo_rattle import cargo_rattle

DEPTH = 20_000  # more than any Python follows, in 40 kB


def nested(inside="1"):
    return "[" * DEPTH + inside + "]" * DEPTH


def make_index(folder):
    """An index with one package, extra 1.2.3. Returns the file of the package."""
    file = Path(folder) / "packages/ex/extra.json"
    write(file, "".join(json.dumps(record) + "\n" for record in (
        {"t": "owners", "github": [{"id": 1, "login": "me"}]},
        {"t": "version", "vers": "1.2.3", "url": "https://example.org/extra-1.2.3.zip", "sha256": "1" * 64,
         "size": 100, "crates": ["extra"], "requires": {}, "license": "Apache-2.0"})))
    return file


class Broken(test_build.Base):
    def refused(self, folder, *argv):
        code, out, err = self.run_in(folder, *argv)  # an error that is not caught fails the test here
        self.assertEqual(code, 1, out + err)
        self.assertIn("cargo rattle: ", err)
        self.assertLess(len(err), 2000)
        return err

    def commands(self):
        compiler = ["--compiler", str(self.compiler)]
        return (["metadata"], ["tree"], ["lock", "--offline"], ["vendor", "--offline"], ["pack"], ["status"],
                ["update", "--index", str(self.work)], ["build", *compiler], ["check", *compiler],
                ["bench", *compiler], ["test", "--doc", *compiler], ["remove", "extra"],
                ["add", "extra", "--index", str(self.index)])

    def setUp(self):
        super().setUp()
        self.index = self.tmp / "index"
        self.file = make_index(self.index)

    def test_a_manifest_that_is_not_an_object_of_json(self):
        cases = {"too deep": '{"name": "hello", "version": "0.1.0", "crates": %s}' % nested(),
                 "half a surrogate pair": '{"name": "hello", "version": "0.1.0", "crates": {}, '
                                          '"packages": {"extra": {"version": "1.2.3", "path": "\\ud800"}}}',
                 "cut short": '{"name": "hello"', "a list": "[]", "a number": "7"}
        for case, text in cases.items():
            folder = self.work / case.replace(" ", "-")
            write(folder / "Rattle.json", text)
            write(folder / "src/lib.rt", "pub fn f() {}\n")
            write(folder / "benches/b.rt", "fn main() {}\n")
            for argv in self.commands():
                with self.subTest(case, command=argv[0]):
                    self.refused(folder, *argv)

    def test_a_member_whose_name_no_folder_can_have(self):
        write(self.work / "Rattle.json", json.dumps({"workspace": {"members": ["a" * 300]}}))
        for argv in (["metadata"], ["tree"], ["lock", "--offline"]):
            with self.subTest(command=argv[0]):
                self.assertIn("is not a folder", self.refused(self.work, *argv))

    def test_a_file_url_that_no_file_can_have(self):
        for url in ("file:///a%00b.zip", "file:///a%ffb.zip"):
            write(self.work / "Rattle.json", json.dumps({
                "name": "hello", "version": "0.1.0", "crates": {"hello": {"path": "."}},
                "packages": {"extra": {"version": "1.2.3", "url": url, "sha256": "0" * 64}}}))
            for argv in (["tree"], ["lock", "--offline"], ["vendor", "--offline"],
                         ["build", "--offline", "--compiler", str(self.compiler)]):
                if argv[0] == "tree" and "00" not in url:
                    continue  # it does not read the archive, and decodes the address only where Python does
                with self.subTest(url[-6:], command=argv[0]):
                    said = self.refused(self.work, *argv)  # code 1 and a sentence, as on every system
                    if "00" in url:
                        self.assertIn("no path that a file can have", said)

    def test_a_name_of_a_crate_that_is_too_long_for_a_file(self):
        write(self.work / "Rattle.json", json.dumps({"name": "hello", "version": "0.1.0",
                                                     "crates": {"a" * 300: {"path": "."}}}))
        write(self.work / "src/main.rt", "fn main() {}")
        for argv in (["build", "--compiler", str(self.compiler)], ["check", "--compiler", str(self.compiler)]):
            with self.subTest(command=argv[0]):
                self.assertIn("the most is 200", self.refused(self.work, *argv))

    def test_a_name_that_is_too_long_for_an_archive(self):
        for name, version in (("a" * 300, "1.2.3"), ("hello", "1" * 300)):
            write(self.work / "Rattle.json", json.dumps({"name": name, "version": version, "crates": {}}))
            with self.subTest(name=len(name)):
                self.assertIn("at most", self.refused(self.work, "pack"))

    def test_a_toml_file(self):
        cases = {"too deep": "a = " + nested(), "cut short": "[package", "no table": "package = 3\n",
                 "a name that is no text": "[package]\nname = 3\n"}
        for case, text in cases.items():
            folder = self.work / case.replace(" ", "-")
            write(folder / "rattle.toml", text)
            for argv in (["pack"], ["tree"], ["proof-status"]):
                if case == "a name that is no text" and argv[0] == "proof-status":
                    continue  # it prints the number
                with self.subTest(case, file="rattle.toml", command=argv[0]):
                    self.refused(folder, *argv)
        folder = self.work / "proof"
        write(folder / "rattle.toml", "proof = 3\n")
        with self.subTest("proof is no table"):
            self.refused(folder, "proof-status")
        write(folder / "rattle.toml", "[proof]\nchecked = 2026-01-02\n")
        with self.subTest("a date, which JSON does not have"):
            code, out, err = self.run_in(folder, "proof-status", "--json")
            self.assertEqual((code, json.loads(out)[0]["proof"]), (0, {"checked": "2026-01-02"}), err)
        folder = self.project("hello")
        write(folder / "rattle-toolchain.toml", "a = " + nested())
        with self.subTest(file="rattle-toolchain.toml"):
            self.refused(folder, "toolchain", "show")
        write(folder / ".rattle/config.toml", "a = " + nested())
        with self.subTest(file=".rattle/config.toml"):
            self.refused(folder, "search", "x")

    def test_a_record_of_an_index_with_a_value_of_another_type(self):
        for line in ('{"t":"version","vers":["1.2.4"]}', '{"t":"version","vers":7}', '{"t":"version"}',
                     '{"t":"yank","vers":{}}', '{"t":"unyank","vers":[]}', '{"t":"owners","github":3}',
                     '{"t":"owners","github":[{"id":[1],"login":"a"}]}', '{"t":"owners"}', '{"t":["version"]}'):
            index = Path(tempfile.mkdtemp(dir=self.work))
            with open(make_index(index), "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
            for argv in (["add", "extra"], ["search", "extra"], ["yank", "extra", "1.2.3", "why", "--owner", "1=me"]):
                folder = Path(tempfile.mkdtemp(dir=self.work))
                with self.subTest(line, command=argv[0]):
                    self.assertIn("index-invalid", self.refused(folder, *argv, "--index", str(index)))

    def test_a_kind_of_record_that_nobody_knows_yet_is_still_passed_over(self):
        with open(self.file, "a", encoding="utf-8", newline="\n") as f:
            f.write('{"t":"later","vers":[1]}\n')
        code, out, err = self.run_in(self.work, "search", "extra", "--index", str(self.index))
        self.assertEqual(code, 0, err)
        self.assertIn("1.2.3", out)

    def test_the_list_that_search_reads(self):
        with mock.patch.object(cargo_rattle, "fetch", lambda *_, **__: nested().encode("ascii")):
            err = self.refused(self.work, "search", "x", "--index", "https://index.example.org/")
        self.assertIn("search-invalid", err)

    def test_a_record_of_install(self):
        root = self.tmp / "root"
        write(root / ".rattle-install.json", '{"format_version": 1, "installs": %s}' % nested())
        self.assertIn("cannot be used", self.refused(self.work, "install", "--list", "--root", str(root)))

    def test_a_server_that_breaks_off_or_does_not_speak_http(self):
        class Reply(io.BytesIO):
            def read1(self, *_):
                raise http.client.IncompleteRead(b"x", 10)

        for error in (http.client.BadStatusLine("x"), http.client.IncompleteRead(b"x", 10), None):
            opener = mock.Mock()
            opener.open = mock.Mock(side_effect=error or (lambda *_, **__: Reply()))
            with self.subTest(repr(error)), \
                    mock.patch.object(cargo_rattle.urllib.request, "build_opener", lambda *_: opener):
                with self.assertRaises(cargo_rattle.Refusal) as refused:
                    cargo_rattle.fetch("https://example.org/x.zip", 100)
                self.assertEqual(refused.exception.code, "dl-unreachable")
                with self.assertRaises(cargo_rattle.Refusal) as refused:
                    cargo_rattle._toolchain_download("https://example.org/x.tar.gz", self.tmp / "x")
                self.assertEqual(refused.exception.code, "dl-stopped")

    def test_an_address_that_is_none(self):
        for code, get in (("dl-unreachable", lambda url: cargo_rattle.fetch(url, 100)),
                          ("dl-scheme", lambda url: cargo_rattle._toolchain_download(url, self.tmp / "x"))):
            with self.assertRaises(cargo_rattle.Refusal) as refused:
                get("https://[example.org/x")  # a bracket that is never closed
            self.assertEqual(refused.exception.code, code)


if __name__ == "__main__":
    unittest.main()
