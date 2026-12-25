# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle contracts` (rattle/docs/CONTRACTS-JSON.md).

The compiler is the stand-in of test_build. What it writes for `contract-list` is the list that the real one
writes for rattle/tests/unproved/contract_list, whose own test keeps it true, or a few lines made from it. So a
key that the compiler renames fails here too. Nothing needs the real compiler.

Run: python3 -m unittest discover -s tests -v
"""

import copy
import json
import unittest
from pathlib import Path
from unittest import mock

from test_build import Base, Fake
from test_cargo_rattle import SCRIPT, cargo_rattle

REAL = (Path(SCRIPT).resolve().parents[2] / "rattle/tests/unproved/contract_list/expected.jsonl")
LINES = [json.loads(line) for line in REAL.read_text(encoding="utf-8").split("\n") if line]
BY_PATH = {line["path"]: line for line in LINES if line["reason"] == "function"}
NEXT = "core::iter::iterator::Iterator::next"


def listed(*paths, crate="hello"):
    """What the compiler writes for a crate that has just these functions."""
    lines = [LINES[0]] + [BY_PATH[path] for path in paths] + [LINES[-1]]
    return copy.deepcopy([dict(line, crate=crate) if line["reason"] != "function" else line for line in lines])


def trait_method(path, *clauses, parameters=()):
    line = copy.deepcopy(BY_PATH["one_of_each::Score::score"])
    line.update(path=path, clauses=[
        {"kind": kind, "name": None, "starred": False, "text": text, "values": {}, "inherited": False,
         "at": {"file": "src/there.rt", "line": 3}} for kind, text in clauses])
    line["parameters"] = [dict(line["parameters"][0], name=name) for name in parameters]
    return line


class Lister(Fake):
    """Writes for each crate the list that `lists` has for it."""

    def __init__(self):
        super().__init__()
        self.lists = {}
        self.refusal = ""

    def __call__(self, command, cwd):
        if command[1] != "contract-list":
            return super().__call__(command, cwd)
        self.calls.append((list(command), Path(cwd)))
        if self.refusal:
            return 1, "", self.refusal
        name = command[command.index("--crate-name") + 1]
        text = "".join(json.dumps(line, ensure_ascii=False) + "\n" for line in self.lists.get(name, listed(crate=name)))
        out = Path(cwd) / command[command.index("--output") + 1]
        out.write_bytes(text.encode("utf-8"))
        return 0, "", ""


class Case(Base):
    def setUp(self):
        super().setUp()
        self.fake = Lister()
        mock.patch.object(cargo_rattle, "run_compiler", self.fake).start()

    def contracts(self, folder, *argv):
        return self.run_in(folder, "contracts", "--compiler", str(self.compiler), *argv)

    def json(self, folder, *argv):
        code, out, err = self.contracts(folder, "--message-format", "json", *argv)
        self.assertTrue(out.isascii())
        lines = [json.loads(line) for line in out.splitlines()]
        self.assertEqual({line["version"] for line in lines}, {1})
        self.assertEqual([line["reason"] for line in lines].count("contracts-finished"), 1)
        self.assertEqual(lines[-1]["reason"], "contracts-finished")
        self.assertEqual(lines[-1]["exit_status"], code, err)
        return code, lines, err


class ContractsTests(Case):
    def test_the_whole_list_of_the_real_compiler_passes_through(self):
        folder = self.project()
        self.fake.lists["hello"] = [dict(line, crate="hello") if "crate" in line and line["reason"] != "type" else line
                                    for line in LINES]
        code, lines, err = self.json(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual(lines[1:-1], LINES[1:-1])
        first, end = lines[0], lines[-1]
        self.assertEqual({k: first[k] for k in LINES[0] if k != "crate"}, {k: v for k, v in LINES[0].items() if k != "crate"})
        self.assertEqual((first["package"], first["package_version"], first["kind"], first["settings"]),
                         ("hello", "0.1.0", "bin", {}))
        self.assertEqual((end["crates"], end["errors"], end["message"]), (1, 0, None))
        for key in ("types", "functions", "clauses"):
            self.assertEqual(end[key], LINES[-1][key], key)

    def test_it_asks_for_interfaces_and_for_no_body_or_proof(self):
        folder = self.two_crates()
        code, lines, err = self.json(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual([line["crate"] for line in lines if line["reason"] == "crate"], ["app_a", "app_b", "app"])
        self.assertEqual(set(self.fake.steps()), {"interface", "contract-list"})
        self.assertEqual([c[c.index("--crate-name") + 1] for c in self.fake.commands("interface")], ["app_a", "app_b"])
        last = self.fake.commands("contract-list")[-1]
        below = [Path(last[i + 1]).name for i, word in enumerate(last) if word == "--interface"]
        self.assertEqual(below[-2:], ["app_a.rti", "app_b.rti"])
        self.assertIn("std.rti", below)
        self.assertNotIn("--tests", last)
        self.assertEqual(list((folder / "target/check").glob("*.jsonl")), [])

    def test_tests_and_the_crate_that_is_asked_for(self):
        folder = self.two_crates()
        code, lines, err = self.json(folder, "--tests", "--bin", "app")
        self.assertEqual(code, 0, err)
        self.assertEqual([line["crate"] for line in lines if line["reason"] == "crate"], ["app"])
        self.assertEqual(["--tests" in c for c in self.fake.commands("contract-list")], [False, False, True])

    def test_the_clauses_of_a_trait_in_another_crate_of_the_package(self):
        folder = self.two_crates()
        line = copy.deepcopy(BY_PATH["one_of_each::impl-Score-for-Range::add_to"])
        line.update(clauses=[], clauses_complete=False, contract_from="app_a::Scale::by")
        line["parameters"][1]["name"] = "own_name"
        self.fake.lists["app_a"] = listed(crate="app_a")[:1] + [
            trait_method("app_a::Scale::by", ("ensures", "result ≡ factor"), parameters=("self", "factor"))]
        self.fake.lists["app"] = listed(crate="app")[:1] + [line]
        code, lines, err = self.json(folder, "--bin", "app")
        self.assertEqual(code, 0, err)
        (made,) = [it for it in lines if it["reason"] == "function"]
        self.assertTrue(made["clauses_complete"])
        self.assertEqual([(c["text"], c["inherited"], c["at"]["file"]) for c in made["clauses"]],
                         [("result ≡ factor", True, "src/there.rt")])
        self.assertEqual([p["name"] for p in made["parameters"]], ["self", "factor"])
        self.assertEqual(lines[-1]["clauses"], 0)  # it is written once, in app_a

    def test_the_clauses_of_a_trait_of_the_standard_library(self):
        folder = self.project()
        path = "one_of_each::impl-Iterator-for-Countdown::next"
        self.fake.lists["hello"] = listed(path)
        code, lines, _ = self.json(folder)
        self.assertEqual((code, lines[1]["clauses_complete"], lines[1]["contract_from"]), (0, False, NEXT))
        library = self.compiler / "std/contracts.jsonl"
        library.write_text(json.dumps(trait_method(NEXT, ("ensures", "next_gives self.old result self.new"),
                                                   parameters=("self",))) + "\n", encoding="utf-8")
        code, lines, _ = self.json(folder)
        self.assertEqual((code, lines[1]["clauses_complete"]), (0, True))
        self.assertEqual([(c["text"], c["at"]) for c in lines[1]["clauses"]],
                         [("next_gives self.old result self.new", None)])

    def test_the_settings_of_a_crate_say_what_is_left_unproved(self):
        folder = self.project(extra={"crates": {"hello": {"path": ".", "deps": ["std"], "unproved": ["io-error"]}}})
        _, lines, _ = self.json(folder)
        self.assertEqual(lines[0]["settings"], {"unproved": ["io-error"]})

    def test_a_line_ends_only_at_a_newline(self):
        folder = self.project()
        self.fake.lists["hello"] = listed("one_of_each::midpoint")
        self.fake.lists["hello"][1]["clauses"][0]["text"] = "a\u2028b\x85c\x0cd"
        code, lines, err = self.json(folder)
        self.assertEqual((code, lines[1]["clauses"][0]["text"]), (0, "a\u2028b\x85c\x0cd"), err)

    def test_a_refused_crate_gives_its_error_and_an_end(self):
        folder = self.project()
        self.fake.refusal = "error: nothing named `Missing` is in scope\n --> src/main.rt:3:5\n  |\n\nfound 1 error\n"
        code, lines, _ = self.json(folder)
        self.assertEqual(code, 101)
        self.assertEqual([line["reason"] for line in lines], ["error", "contracts-finished"])
        self.assertEqual((lines[0]["file"], lines[0]["line"], lines[-1]["errors"]), ("src/main.rt", 3, 1))
        code, out, err = self.contracts(folder)
        self.assertEqual((code, out), (101, ""))
        self.assertIn("Missing", err)

    def test_an_older_or_a_newer_compiler_is_named_as_the_reason(self):
        folder = self.project()
        self.fake.refusal = "usage: rattle STEP --crate-name NAME --output FILE [OPTION]... INPUT...\n"
        code, lines, _ = self.json(folder)
        self.assertEqual(code, 1)
        self.assertIn("use a newer compiler package", lines[-1]["message"])
        self.fake.refusal = ""
        self.fake.lists["hello"] = [dict(line, version=2) for line in listed()]
        code, lines, _ = self.json(folder)
        self.assertEqual(code, 1)
        self.assertIn("version 2", lines[-1]["message"])

    def test_the_text_for_a_person(self):
        folder = self.project()
        self.fake.lists["hello"] = listed("one_of_each::midpoint", "one_of_each::quotes", "one_of_each::at_most_ten",
                                          "one_of_each::impl-Score-for-Range::score", "one_of_each::getpid")
        code, out, err = self.contracts(folder)
        self.assertEqual(code, 0, err)
        self.assertIn("hello (program)", out)
        self.assertIn("  one_of_each::midpoint  src/lib.rt:55\n      #[total]\n      pub fn midpoint(a: u8, b: u8) -> (u8, u8)\n"
                      "          requires { a ≤ b }\n          ensures lower { a ≤ result.0 }\n", out)
        self.assertIn("          ensures {\n              -- a comment with \"quotes\" and a \\ in it\n"
                      "              (result ≡ true) ⊎ (result ≡ false)\n          }\n", out)
        self.assertIn("(from a macro)", out)
        self.assertIn("ensures small { result ≤ $most }  ($most = 10)", out)
        self.assertIn("the clauses are those of `one_of_each::Score::score`", out)
        self.assertIn("its contract is an axiom", out)


if __name__ == "__main__":
    unittest.main()
