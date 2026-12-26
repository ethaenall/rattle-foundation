# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `cargo rattle try`: how much of a Cargo project builds with Rattle.

No compiler is started: `FakeRattle` stands in for it, reads the `.rs` files in the folder that it is
run in, and says what the real one says (the same words and the same `--> file:line:col` lines) about a
few things that Rust code can hold: a union, `default fn`, a crate that Rattle does not have, a function
that does not exist, a type that was set aside. The project in each test is made in a folder of its own.

Run: python3 -m unittest discover -s tests -p 'test_try.py' -v
"""

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_build import make_compiler
from test_cargo_rattle import _cwd, cargo_rattle, interface_package, run_cargo_rattle


def say(errors):
    out = []
    for message, path, line, col in errors:
        if path is None:
            out.append("error: %s\n" % message)
        else:
            out.append("error: %s\n --> %s:%d:%d\n  |\n%d | ...\n  | ^\n" % (message, path, line, col, line))
    out.append("found %d error%s\n" % (len(errors), "" if len(errors) == 1 else "s"))
    return "\n".join(out)


class FakeRattle:
    """The stand-in for `run_compiler`, with the compiler's wording for the cases that the tests use."""

    MISSING_CRATES = ("serde", "rand", "thiserror")

    def __init__(self):
        self.calls = []
        self.seconds = []
        self.fail_object = False

    def __call__(self, command, cwd, seconds=None):
        self.calls.append((list(command), Path(cwd)))
        self.seconds.append(seconds)
        if command[1] == "--print":
            lines = ["unix", "debug_assertions", 'target_os="linux"', 'target_pointer_width="64"']
            for i, word in enumerate(command):
                if word == "--feature":
                    lines.append('feature="%s"' % command[i + 1].partition("/")[2])
            return 0, "\n".join(lines) + "\n", ""
        step = command[1]
        errors = self.errors(step, Path(cwd))
        if errors:
            return 1, "", say(errors)
        for flag in ("--output", "--codegen-output", "--export-output"):
            if flag in command:
                path = Path(cwd) / command[command.index(flag) + 1]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"out")
        return 0, "", ""

    def files(self, cwd):
        for path in sorted(Path(cwd).rglob("*.rs")):
            rel = path.relative_to(cwd).as_posix()
            if rel.startswith((".try-out", "tests/", "benches/", "examples/")) or rel == "build.rs":
                continue
            yield rel, path.read_text(encoding="utf-8").split("\n")

    def errors(self, step, cwd):
        found = []
        for rel, lines in self.files(cwd):  # the real one names no place in the source for this
            for m in re.finditer(r"(?m)^(?:pub )?mod (\w+);", "\n".join(lines)):
                root = Path(rel).parent if Path(rel).name in ("lib.rs", "main.rs", "mod.rs") else Path(rel).with_suffix("")
                if "#[path" not in "\n".join(lines) and "path =" not in "\n".join(lines) and not any(
                        (cwd / root / p).is_file() for p in (m.group(1) + ".rs", m.group(1) + "/mod.rs")):
                    return [("can't read %s: No such file or directory (os error 2)"
                             % (root / (m.group(1) + ".rt")).as_posix(), None, 0, 0)]
        all_text = "\n".join("\n".join(lines) for _, lines in self.files(cwd))
        for rel, lines in self.files(cwd):
            for n, line in enumerate(lines, 1):
                if step == "interface":
                    m = re.search(r"\bunion\s+\w+", line)
                    if m:
                        found.append(("unions aren't supported yet", rel, n, m.start() + 1))
                    m = re.search(r"\bdefault fn", line)
                    if m:
                        found.append(("expected another token", rel, n, m.start() + 9))
                    m = re.match(r"\s*(?:pub )?use (\w+)::", line)
                    if m and m.group(1) in self.MISSING_CRATES:
                        found.append(("nothing named `%s` is in scope" % m.group(1), rel, n, line.index(m.group(1)) + 1))
                    for m in re.finditer(r"[{,]\s*(serde)::|\W::(top)\b|::(NOSUCH)\b", line):
                        name = next(g for g in m.groups() if g)
                        found.append(("nothing named `%s` is in scope" % name, rel, n, m.start(m.lastindex) + 1))
                    if "follows_on()" in line and re.search(r"\bunion\s", all_text):
                        found.append(("this depends on itself, or on an item that has an error", rel, n, 1))
                    m = re.search(r"#!\[feature\(", line)
                    if m:
                        found.append(("unknown attribute", rel, n, m.start() + 4))
                    # a type that the source uses and nothing defines any more
                    for name in re.findall(r"\b(?:Strange|Holder)\b", line):
                        defining = re.match(r"\s*(?:pub )?(?:struct|enum|union) (\w+)", line)
                        if not re.search(r"\b(struct|enum|union)\s+%s\b" % name, all_text) and \
                                name != (defining.group(1) if defining else None):
                            found.append(("nothing named `%s` is in scope" % name, rel, n, line.index(name) + 1))
                elif step == "bodies":
                    m = re.search(r"\bnosuch_fn\(", line)
                    if m:
                        found.append(("nothing named `nosuch_fn` is in scope", rel, n, m.start() + 1))
                    m = re.search(r"needs_(\w+)\(\)", line)
                    if m:
                        found.append(("`%s` doesn't implement `Copy`" % m.group(1), rel, n, m.start() + 1))
                    m = re.search(r"\.nosuch\(\)", line)
                    if m:
                        found.append(("`Vec<u8, Global>` has no method `nosuch` in scope", rel, n, m.start() + 2))
                    # a member of a type, and `turn`, which only an impl of `Turns` gives
                    for m in re.finditer(r"\b(Own|Vec|i128)::(\w+)", line):
                        if not re.search(r"\b(?:fn|const) %s\b" % m.group(2), all_text):
                            found.append(("this type or trait has no member `%s`" % m.group(2), rel, n, m.start(2) + 1))
                    m = re.search(r"\bown\.(turn)\(", line)
                    if m and "for Own { fn step" not in all_text:
                        found.append(("`&Own` has no method `turn` in scope", rel, n, m.start(1) + 1))
        if step == "object" and self.fail_object:
            return [("the code generator gave up", None, 0, 0)]
        return found

    def steps(self):
        return [c[1] for c, _ in self.calls]


def write(path, text=""):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def tree_digest(folder, skip=("target",)):
    """Everything below `folder`: names, bytes and times of change, for a test that nothing was touched."""
    out = []
    for here, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in skip)
        for name in sorted(names):
            p = Path(here, name)
            out.append((p.relative_to(folder).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest(),
                        p.stat().st_mtime_ns))
    return out


CARGO = '[package]\nname = "demo"\nversion = "0.3.1"\nedition = "2021"\n'

CLEAN = """\
pub fn double(x: u32) -> u32 { x * 2 }

pub fn sum(values: &[u8]) -> u32 {
    let mut total = 0;
    for v in values { total += *v as u32; }
    total
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn it_doubles() { assert_eq!(double(2), 4); }
}
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.enterContext(interface_package())
        self.enterContext(mock.patch.dict(os.environ, RATTLE_STD=""))
        self._tmp = tempfile.TemporaryDirectory(prefix="cargo-rattle-try-")
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name).resolve()
        self.compiler = make_compiler(self.tmp / "compiler")
        self.fake = FakeRattle()
        patcher = mock.patch.object(cargo_rattle, "run_compiler", self.fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        home = mock.patch.object(Path, "home", return_value=self.tmp / "home")
        home.start()
        self.addCleanup(home.stop)

    def project(self, files, cargo=CARGO, name="demo"):
        folder = self.tmp / name
        write(folder / "Cargo.toml", cargo)
        for path, text in files.items():
            write(folder / path, text)
        return folder

    def try_(self, folder, *argv, json_out=False):
        extra = ["--json"] if json_out else []
        code, out, err = run_cargo_rattle("try", str(folder), "--compiler", str(self.compiler),
                                          "--target-dir", str(self.tmp / "work"), *extra, *argv)
        if json_out and code == 0:
            return code, json.loads(out), err
        return code, out, err


class TheReport(Base):
    def test_a_project_that_builds_says_so_with_counts(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, out, err = self.try_(folder)
        self.assertEqual(code, 0, err)
        self.assertIn("demo 0.3.1", out)
        self.assertIn("Builds      2 of 2 functions", out)
        self.assertNotIn("What stops the rest", out)
        self.assertIn("Build as they are: 1 of 1 files (src/lib.rs)", out)
        self.assertIn("Nothing was run or proved", out)

    def test_the_functions_of_a_test_module_are_left_out_and_counted_apart(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["functions"]["looked_at"], 2)
        self.assertEqual(data["functions"]["left_out_by_cfg"], 1)  # `it_doubles`

    def test_causes_are_grouped_counted_and_the_most_frequent_comes_first(self):
        lib = """\
mod parts;
use serde::Serialize;
pub fn ok(x: u32) -> u32 { x + 1 }
pub fn bad_a() -> u32 { nosuch_fn(1) }
pub fn bad_b() -> u32 { nosuch_fn(2) }
pub fn bad_c() -> u32 { nosuch_fn(3) }
"""
        parts = """\
pub union Bits { a: u32, b: f32 }
pub fn one() -> u32 { 1 }
"""
        folder = self.project({"src/lib.rs": lib, "src/parts.rs": parts})
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        keys = [c["key"] for c in data["causes"]]
        by = {c["key"]: c for c in data["causes"]}
        self.assertEqual(by["union"]["places"], 1)
        self.assertEqual(by["union"]["example"]["file"], "src/parts.rs")
        self.assertEqual(by["union"]["example"]["line"], 1)
        self.assertEqual(by["dependency:serde"]["places"], 1)
        name = next(c for c in data["causes"] if "nosuch_fn" in (c["compiler_says"] or ""))
        self.assertEqual((name["places"], name["functions"]), (3, 3))
        self.assertEqual(data["causes"][0]["key"], name["key"])  # three functions: the most
        self.assertEqual(data["functions"]["built"], 2)  # `ok` and `one`
        self.assertEqual(data["functions"]["set_aside"], 3)
        self.assertEqual(data["files"], {"read": 2, "unchanged": 0})

    def test_the_text_names_each_cause_with_a_place_and_what_to_do(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\npub fn f() -> u32 { 1 }\n"})
        code, out, _ = self.try_(folder)
        self.assertIn("What stops the rest, the most frequent first:", out)
        self.assertIn("1. a union (not supported): 1 place, 0 functions", out)
        self.assertIn("e.g. src/lib.rs:1  pub union U { a: u32 }", out)
        self.assertIn("What you can do:", out)
        self.assertIn("Builds      1 of 1 functions", out)

    def test_a_type_that_is_set_aside_takes_its_users_with_it_and_they_are_counted_as_following(self):
        lib = """\
pub union Strange { a: u32 }
pub struct Holder { inner: Strange }
impl Holder {
    pub fn get(&self) -> u32 { 1 }
    pub fn put(&mut self) {}
}
pub fn plain() -> u32 { 2 }
"""
        folder = self.project({"src/lib.rs": lib})
        code, data, _ = self.try_(folder, json_out=True)
        union = next(c for c in data["causes"] if c["key"] == "union")
        self.assertEqual(union["places"], 1)
        self.assertEqual(union["functions"], 2)  # `get` and `put`, lost to the union through `Holder`
        self.assertGreaterEqual(union["knock_on_places"], 1)
        self.assertEqual(len(data["causes"]), 1)
        self.assertEqual(data["functions"]["built"], 1)

    def test_a_member_that_went_with_an_item_that_was_set_aside_is_no_cause_of_its_own(self):
        lib = """\
pub union Strange { a: u32 }
pub struct Own { x: u32 }
pub trait Turns<T> { fn step(&self) -> u32; }
impl Own {
    pub fn made(from: Strange) -> Own { Own { x: 1 } }
}
impl Turns<Strange> for Own { fn step(&self) -> u32 { 1 } }
macro_rules! sizes { ($t:ident) => { impl Size for $t { const MOST: Strange = 1; } } }
pub fn a() -> u32 { Own::made(1).x }
pub fn b() -> u32 { i128::MOST }
pub fn c(own: &Own) -> u32 { own.turn() }
pub fn plain() -> u32 { 2 }
"""
        folder = self.project({"src/lib.rs": lib})
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        cause, = data["causes"]  # no `no-member` and no `method:Own::turn`: Rattle lacks none of them
        self.assertEqual((cause["key"], cause["places"]), ("union", 1))
        self.assertEqual(data["functions"]["built"], 1)

    def test_a_macro_that_ends_the_file_is_read_to_its_end(self):
        lib = ("pub union Strange { a: u32 }\npub fn plain() -> u32 { 2 }\n"
               "macro_rules! sizes { ($t:ident) => { fn made(x: Strange) {} } }")
        code, data, err = self.try_(self.project({"src/lib.rs": lib}), json_out=True)
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(data["functions"]["built"], 1)

    def test_a_member_that_the_library_lacks_stays_a_cause_even_if_one_of_that_name_was_set_aside(self):
        lib = """\
pub union Strange { a: u32 }
pub struct Own { x: u32 }
impl Own { pub fn made(from: Strange) -> Own { Own { x: 1 } } }
pub fn a() -> u32 { Vec::made(1) }
"""
        folder = self.project({"src/lib.rs": lib})
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual({c["key"]: c["places"] for c in data["causes"]}, {"union": 1, "no-member": 1}, err)

    def test_a_name_that_went_with_a_part_of_a_use_is_no_cause_of_its_own(self):
        lib = "use {core::fmt, serde::de::Holder};\npub fn a(h: &Holder) {}\npub fn plain() -> u32 { 1 }\n"
        code, data, err = self.try_(self.project({"src/lib.rs": lib}), json_out=True)
        cause, = data["causes"]
        self.assertEqual((cause["key"], cause["places"], cause["functions"]), ("dependency:serde", 1, 1), err)

    def test_an_error_that_only_follows_waits_for_the_next_round(self):
        lib = "pub const C: u32 = follows_on();\npub union U { a: u32 }\npub fn plain() -> u32 { C }\n"
        code, data, err = self.try_(self.project({"src/lib.rs": lib}), json_out=True)
        self.assertEqual([(c["key"], c["knock_on_places"]) for c in data["causes"]], [("union", 0)], err)

    def test_a_path_of_edition_2015_says_to_write_crate(self):
        lib = ("pub fn top() -> u32 { 1 }\n"
               "pub mod inner { pub fn a() -> u32 { ::top() } }\n"
               "pub mod other { pub fn b() -> u32 { crate::inner::c() } }\n")
        folder = self.project({"src/lib.rs": lib}, cargo=CARGO.replace("2021", "2015"))
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual([c["key"] for c in data["causes"]], ["edition-2015"], err)
        self.assertIn("`crate::top`", data["causes"][0]["what_to_do"])

    def test_a_library_path_below_self_is_named_as_the_library_has_it(self):
        lib = "extern crate std;\npub use self::std::sync::NOSUCH;\npub fn plain() -> u32 { 1 }\n"
        code, data, err = self.try_(self.project({"src/lib.rs": lib}), json_out=True)
        self.assertEqual([c["key"] for c in data["causes"]], ["library:std::sync::NOSUCH"], err)

    def test_a_message_of_one_kind_is_the_title_and_of_two_kinds_leaves_the_names_out(self):
        one = self.project({"src/lib.rs": "pub fn a() { needs_Own() }\n"}, name="one")
        code, data, _ = self.try_(one, json_out=True)
        self.assertEqual([c["title"] for c in data["causes"]], ["`Own` doesn't implement `Copy`"])
        two = self.project({"src/lib.rs": "pub fn a() { needs_Own() }\npub fn b() { needs_Other() }\n"}, name="two")
        code, data, _ = self.try_(two, json_out=True)
        self.assertEqual([(c["title"], c["places"]) for c in data["causes"]], [("`_` doesn't implement `_`", 2)])

    def test_the_text_names_the_folder_of_the_copy(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, out, _ = self.try_(folder)
        self.assertIn("The copy is in %s\n" % (self.tmp / "work" / "rattle-try"), out)
        code, out, _ = run_cargo_rattle("try", str(folder), "--compiler", str(self.compiler))
        self.assertIn("The copy is in target/rattle-try\n", out)

    def test_the_set_aside_items_are_listed_in_json(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\npub fn f() -> u32 { 1 }\n"})
        code, data, _ = self.try_(folder, json_out=True)
        item, = data["packages"][0]["targets"][0]["set_aside_items"]
        self.assertEqual((item["file"], item["line"], item["what"], item["name"]), ("src/lib.rs", 1, "union", "U"))

    def test_the_compiler_is_asked_again_until_it_is_clean(self):
        lib = "use serde::Serialize;\npub fn f() -> u32 { nosuch_fn() }\npub fn g() -> u32 { 1 }\n"
        folder = self.project({"src/lib.rs": lib})
        code, data, _ = self.try_(folder, json_out=True)
        target = data["packages"][0]["targets"][0]
        self.assertEqual(target["status"], "builds after items were set aside")
        self.assertEqual(target["compiler_step"], "object")
        self.assertEqual(target["rounds"], 3)  # the use, then the body, then clean
        self.assertEqual(self.fake.steps().count("object"), 1)

    def test_a_limit_on_the_rounds_leaves_the_rest_undecided_and_says_so(self):
        lib = "use serde::Serialize;\npub fn f() -> u32 { nosuch_fn() }\npub fn g() -> u32 { 1 }\n"
        folder = self.project({"src/lib.rs": lib})
        code, out, _ = self.try_(folder, "--rounds", "1")
        self.assertIn("were not decided", out)
        self.assertIn("at most that", out)
        self.assertIn("`demo` (demo): 1 round was not enough", out)
        code, data, _ = self.try_(folder, "--rounds", "1", json_out=True)
        self.assertEqual(data["functions"]["built"], 0)
        self.assertEqual(data["functions"]["unknown"], 2)
        self.assertEqual(data["packages"][0]["targets"][0]["status"], "did not end")

    def test_a_name_that_is_not_found_is_named(self):
        folder = self.project({"src/lib.rs": "pub fn f() -> u32 { nosuch_fn() }\n"})
        code, out, _ = self.try_(folder)
        self.assertIn("1. the name `nosuch_fn`, which is not found: 1 place, 1 function", out)

    def test_a_long_step_is_cut_off_at_the_time_limit(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, _, _ = self.try_(folder, "--time-limit", "50")
        self.assertTrue(self.fake.seconds and all(s is not None and s <= 50 for s in self.fake.seconds), self.fake.seconds)

        clock = [0.0]

        def slow(command, cwd, seconds=None):  # the first step takes all the time that it may
            if command[1] == "--print":
                return self.fake(command, cwd, seconds)
            clock[0] += seconds + 1
            raise SystemExit("error: the compiler took more than %d seconds" % seconds)
        with mock.patch.object(cargo_rattle, "run_compiler", slow), \
                mock.patch.object(cargo_rattle.time, "monotonic", lambda: clock[0]):
            code, data, _ = self.try_(folder, "--time-limit", "50", json_out=True)
        target = data["packages"][0]["targets"][0]
        self.assertEqual((target["status"], target["why"]), ("did not end", "the time limit ran out"))

    def test_a_percentage_is_never_printed(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\npub fn f() -> u32 { 1 }\n"})
        code, out, _ = self.try_(folder)
        self.assertNotIn("%", out)

    def test_an_error_that_names_no_place_ends_the_rounds_without_a_claim(self):
        self.fake.fail_object = True
        folder = self.project({"src/lib.rs": CLEAN})
        code, data, _ = self.try_(folder, json_out=True)
        target = data["packages"][0]["targets"][0]
        self.assertEqual(target["status"], "did not end")
        self.assertEqual(target["compiler_step"], "bodies")
        self.assertEqual(data["functions"]["built"], 0)
        self.assertIn("code generator", target["unplaced"][0])
        code, out, _ = self.try_(folder)
        self.assertIn("`demo` (demo): the compiler's message names no place that can be set aside: the code generator "
                      "gave up", " ".join(out.split()))
        self.assertNotIn("time", out)


class WhatIsLeftOut(Base):
    LIB = """\
pub fn always() -> u32 { 1 }
#[cfg(feature = "extra")]
pub fn extra() -> u32 { 2 }
#[cfg(windows)]
pub fn windows_only() -> u32 { 3 }
"""

    def test_a_feature_that_is_off_leaves_its_functions_out(self):
        folder = self.project({"src/lib.rs": self.LIB}, CARGO + '[features]\nextra = []\n')
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual((data["functions"]["looked_at"], data["functions"]["left_out_by_cfg"]), (1, 2))

    def test_a_feature_that_is_asked_for_turns_them_on(self):
        folder = self.project({"src/lib.rs": self.LIB}, CARGO + '[features]\nextra = []\n')
        code, data, _ = self.try_(folder, "--features", "extra", json_out=True)
        self.assertEqual((data["functions"]["looked_at"], data["functions"]["left_out_by_cfg"]), (2, 1))
        self.assertEqual(data["packages"][0]["features"], ["extra"])
        flags = [c for c, _ in self.fake.calls if c[1] == "interface"][0]
        self.assertIn("demo/extra", flags)

    def test_default_features_are_on_unless_refused(self):
        folder = self.project({"src/lib.rs": self.LIB}, CARGO + '[features]\ndefault = ["extra"]\nextra = []\n')
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["packages"][0]["features"], ["default", "extra"])
        code, data, _ = self.try_(folder, "--no-default-features", json_out=True)
        self.assertEqual(data["packages"][0]["features"], [])

    def test_a_feature_that_needs_a_crate_brings_the_crate_into_the_report(self):
        cargo = CARGO + '[features]\nsupport = ["dep:serde"]\n[dependencies]\nserde = { version = "1", optional = true }\n'
        folder = self.project({"src/lib.rs": "pub fn f() -> u32 { 1 }\n"}, cargo)
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["packages"][0]["dependencies"], [])
        code, data, _ = self.try_(folder, "--features", "support", json_out=True)
        self.assertEqual([d["name"] for d in data["packages"][0]["dependencies"]], ["serde"])

    def test_tests_benches_and_examples_are_not_read_and_are_named(self):
        folder = self.project({"src/lib.rs": CLEAN, "tests/a.rs": "fn t() { nosuch_fn(); }\n",
                               "examples/e.rs": "fn main() {}\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["packages"][0]["not_read"], {"examples": 1, "tests": 1})
        self.assertEqual(data["functions"]["built"], 2)

    def test_an_item_that_the_parser_refuses_but_cfg_leaves_out_does_not_count(self):
        lib = '#[cfg(feature = "union")]\nunion Bits { a: u32 }\npub fn f() -> u32 { 1 }\n'
        folder = self.project({"src/lib.rs": lib}, CARGO + '[features]\nunion = []\n')
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["causes"], [])
        self.assertEqual(data["functions"]["built"], 1)
        self.assertTrue(any("leaves out anyway" in n for n in data["notes"]))
        self.assertEqual(data["packages"][0]["targets"][0]["refused_but_left_out_by_cfg"][0]["line"], 2)
        code, data, _ = self.try_(folder, "--features", "union", json_out=True)
        self.assertEqual([c["key"] for c in data["causes"]], ["union"])

    def test_cfg_attr_path_moves_a_module(self):
        lib = '#[cfg_attr(not(feature = "x"), path = "moved.rs")]\nmod inner;\npub fn f() -> u32 { 1 }\n'
        folder = self.project({"src/lib.rs": lib, "src/moved.rs": "pub fn g() -> u32 { 2 }\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["functions"]["looked_at"], 2)


class Walls(Base):
    def test_a_dependency_is_named_with_where_it_comes_from_and_what_to_do(self):
        cargo = CARGO + '[dependencies]\nserde = "1"\n'
        folder = self.project({"src/lib.rs": "use serde::Serialize;\npub fn f() -> u32 { 1 }\n"}, cargo)
        code, out, _ = self.try_(folder)
        self.assertIn("depends on: serde (crates.io)", out)
        self.assertIn("depends on the crate `serde`: 1 place", out)
        self.assertIn("Rattle has no crates.io", out)

    def test_a_crate_of_macros_is_a_wall_and_says_so_plainly(self):
        cargo = CARGO + '[dependencies]\nthiserror = "1"\n'
        folder = self.project({"src/lib.rs": "use thiserror::Error;\npub fn f() -> u32 { 1 }\n"}, cargo)
        code, out, _ = self.try_(folder)
        self.assertIn("A wall: Macros of other crates", out)
        self.assertIn("Rattle cannot run them", " ".join(out.split()))

    def test_a_build_script_is_named_and_never_run(self):
        marker = self.tmp / "build-ran"
        folder = self.project({"src/lib.rs": CLEAN,
                               "build.rs": "fn main() { std::fs::write(r\"%s\", \"x\").unwrap(); }\n" % marker})
        with mock.patch.object(subprocess, "Popen", side_effect=AssertionError("something was started")), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("something was started")):
            code, out, _ = self.try_(folder)
        self.assertEqual(code, 0)
        self.assertFalse(marker.exists())
        self.assertIn("has a build script (build.rs)", out)
        self.assertIn("never run here", out)

    def test_a_proc_macro_crate_is_not_tried(self):
        cargo = CARGO + "[lib]\nproc-macro = true\n"
        folder = self.project({"src/lib.rs": "pub fn f() {}\n"}, cargo)
        code, out, _ = self.try_(folder)
        self.assertIn("proc-macro crate", out)
        self.assertEqual(self.fake.calls[:0], [])
        self.assertNotIn("interface", self.fake.steps())

    def test_nothing_is_fetched(self):
        folder = self.project({"src/lib.rs": "use serde::Serialize;\npub fn f() -> u32 { 1 }\n"},
                              CARGO + '[dependencies]\nserde = "1"\n')
        with mock.patch.object(socket, "socket", side_effect=AssertionError("network")), \
                mock.patch.object(socket, "create_connection", side_effect=AssertionError("network")), \
                mock.patch("urllib.request.urlopen", side_effect=AssertionError("network")):
            code, out, err = self.try_(folder)
        self.assertEqual(code, 0, err)


class OneCopyAndNoChange(Base):
    def test_the_project_is_byte_for_byte_what_it_was(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\nuse serde::Serialize;\npub fn f() -> u32 { nosuch_fn() }\n",
                               "build.rs": "fn main() {}\n"})
        before = tree_digest(folder)
        code, _, err = self.try_(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual(tree_digest(folder), before)

    def test_the_copy_is_where_it_was_asked_and_loses_the_item_there(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\npub fn f() -> u32 { 1 }\n"})
        self.try_(folder)
        copy = (self.tmp / "work" / "rattle-try").glob("*-lib-demo")
        copy = next(copy) / "src" / "lib.rs"
        text = copy.read_text(encoding="utf-8")
        self.assertNotIn("union", text)
        self.assertEqual(text.count("\n"), 2)  # lines keep their numbers
        self.assertIn("pub fn f()", text)

    def test_the_default_place_is_target_in_the_project(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, out, err = run_cargo_rattle("try", str(folder), "--compiler", str(self.compiler))
        self.assertEqual(code, 0, err)
        self.assertTrue((folder / "target" / "rattle-try").is_dir())

    def test_a_target_that_is_a_link_is_refused(self):
        folder = self.project({"src/lib.rs": CLEAN})
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        try:
            os.symlink(elsewhere, folder / "target", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        code, out, err = run_cargo_rattle("try", str(folder), "--compiler", str(self.compiler))
        self.assertNotEqual(code, 0)
        self.assertIn("is a link", err)
        self.assertEqual(list(elsewhere.iterdir()), [])

    def test_a_second_run_starts_from_the_project_and_not_from_the_last_copy(self):
        folder = self.project({"src/lib.rs": "pub union U { a: u32 }\npub fn f() -> u32 { 1 }\n"})
        self.try_(folder)
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual([c["key"] for c in data["causes"]], ["union"])

    def test_links_inside_the_project_are_not_copied(self):
        folder = self.project({"src/lib.rs": CLEAN})
        secret = self.tmp / "secret.rs"
        secret.write_text("pub fn leaked() {}\n", encoding="utf-8")
        try:
            os.symlink(secret, folder / "src" / "other.rs")
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        code, out, _ = self.try_(folder)
        copy = next((self.tmp / "work" / "rattle-try").glob("*-lib-demo"))
        self.assertFalse((copy / "src" / "other.rs").exists())
        self.assertIn("note: src/other.rs is a link, and links are not copied", out)


class Layout(Base):
    def test_a_program_and_a_library_are_both_tried_and_the_program_sees_the_library(self):
        folder = self.project({"src/lib.rs": "pub fn twice(x: u32) -> u32 { x * 2 }\n",
                               "src/main.rs": "fn main() { let _ = demo::twice(2); }\n"})
        code, data, _ = self.try_(folder, json_out=True)
        kinds = [(t["kind"], t["name"], t["status"]) for t in data["packages"][0]["targets"]]
        self.assertEqual(kinds, [("lib", "demo", "builds whole"), ("bin", "demo", "builds whole")])
        bin_command = [c for c, _ in self.fake.calls if c[1] == "interface" and c[-1] == "src/main.rs"][0]
        self.assertTrue(any(w.endswith("demo.rti") and "try-out" in w for w in bin_command))

    def test_a_workspace_is_tried_member_by_member_and_a_path_dependency_comes_first(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["app", "util"]\n')
        write(self.tmp / "ws" / "util" / "Cargo.toml", '[package]\nname = "util"\nversion = "0.1.0"\n')
        write(self.tmp / "ws" / "util" / "src" / "lib.rs", "pub fn helper() -> u32 { 1 }\n")
        write(self.tmp / "ws" / "app" / "Cargo.toml",
              '[package]\nname = "app"\nversion = "0.2.0"\n[dependencies]\nutil = { path = "../util" }\n')
        write(self.tmp / "ws" / "app" / "src" / "lib.rs", "pub fn go() -> u32 { util::helper() }\n")
        code, data, err = self.try_(self.tmp / "ws", json_out=True)
        self.assertEqual(code, 0, err)
        self.assertEqual([p["name"] for p in data["packages"]], ["util", "app"])
        app_command = [c for c, _ in self.fake.calls if c[1] == "interface" and "--crate-name" in c
                       and c[c.index("--crate-name") + 1] == "app"][0]
        self.assertTrue(any(w.endswith("util.rti") for w in app_command))
        self.assertEqual(data["functions"]["built"], 2)

    def test_a_workspace_may_name_its_own_folder_as_a_member(self):
        for members in ('"."', '"./"', '".", "util"', '"", "util"'):
            with self.subTest(members):
                write(self.tmp / "ws" / "Cargo.toml", CARGO + "[workspace]\nmembers = [%s]\n" % members)
                write(self.tmp / "ws" / "src" / "lib.rs", "pub fn go() -> u32 { 1 }\n")
                write(self.tmp / "ws" / "util" / "Cargo.toml", '[package]\nname = "util"\nversion = "0.1.0"\n')
                write(self.tmp / "ws" / "util" / "src" / "lib.rs", "pub fn helper() -> u32 { 1 }\n")
                code, data, err = self.try_(self.tmp / "ws", json_out=True)
                self.assertEqual(code, 0, err)
                self.assertEqual([p["name"] for p in data["packages"]], ["demo"] + (["util"] if "util" in members else []))

    def test_the_folder_itself_is_not_searched_for(self):
        """Python 3.11 and 3.12 end a search for `.` with an error of their own, and each later one with another."""
        asked = []
        glob = Path.glob

        def noted(self, pattern, *more, **options):
            asked.append(str(pattern))
            return glob(self, pattern, *more, **options)

        folder = self.tmp / "ws"
        write(folder / "util" / "Cargo.toml", '[package]\nname = "util"\nversion = "0.1.0"\n')
        table = {"package": {"name": "demo"}, "workspace": {"members": [".", "./", "", "./.", "util"]}}
        with mock.patch.object(Path, "glob", noted):
            self.assertEqual(cargo_rattle._try_members(folder, table), [folder, folder / "util"])
        self.assertEqual(asked, ["util"])

    def test_a_pattern_that_python_refuses_is_passed_over(self):
        """Which patterns those are depends on the version: `a**` until Python 3.12, and none on Linux since 3.13."""
        folder = self.tmp / "ws"
        table = {"package": {"name": "demo"}, "workspace": {"members": ["a**"]}}
        for refusal in (ValueError("Invalid pattern"), NotImplementedError("Non-relative patterns are unsupported")):
            with self.subTest(type(refusal).__name__), mock.patch.object(Path, "glob", side_effect=refusal):
                self.assertEqual(cargo_rattle._try_members(folder, table), [folder])

    def test_a_file_of_a_dependency_beside_the_folder_is_named_from_the_folder(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["demo"]\n')  # a dependency outside the workspace is not read
        write(self.tmp / "ws" / "util" / "Cargo.toml", '[package]\nname = "util"\nversion = "0.1.0"\n')
        write(self.tmp / "ws" / "util" / "src" / "lib.rs", "pub union U { a: u32 }\n")
        write(self.tmp / "ws" / "demo" / "Cargo.toml", CARGO + '[dependencies]\nutil = { path = "../util" }\n')
        write(self.tmp / "ws" / "demo" / "src" / "lib.rs", "pub fn go() -> u32 { 1 }\n")
        code, data, _ = self.try_(self.tmp / "ws" / "demo", json_out=True)
        self.assertEqual(data["causes"][0]["example"]["file"], "../util/src/lib.rs")

    def test_a_package_of_a_workspace_can_be_named(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["a", "b"]\n')
        for n in "ab":
            write(self.tmp / "ws" / n / "Cargo.toml", '[package]\nname = "%s"\nversion = "0.1.0"\n' % n)
            write(self.tmp / "ws" / n / "src" / "lib.rs", "pub fn f() -> u32 { 1 }\n")
        code, data, _ = self.try_(self.tmp / "ws", "--package", "b", json_out=True)
        self.assertEqual([p["name"] for p in data["packages"]], ["b"])

    def test_a_folder_with_no_cargo_toml_is_refused_with_the_way_out(self):
        (self.tmp / "empty").mkdir()
        code, out, err = run_cargo_rattle("try", str(self.tmp / "empty"), "--compiler", str(self.compiler))
        self.assertNotEqual(code, 0)
        self.assertIn("no readable Cargo.toml", err)
        self.assertIn("Rattle.json", err)

    def test_modules_in_folders_are_followed(self):
        folder = self.project({"src/lib.rs": "pub mod a;\nmod b;\n", "src/a/mod.rs": "pub fn one() {}\npub mod deep;\n",
                               "src/a/deep.rs": "pub fn two() {}\n", "src/b.rs": "pub fn three() {}\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual((data["files"]["read"], data["functions"]["looked_at"]), (4, 3))

    def test_a_module_with_no_file_is_set_aside_and_the_rest_is_still_tried(self):
        folder = self.project({"src/lib.rs": "mod missing;\nuse missing::Thing;\npub fn f() -> u32 { 1 }\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(code, 0)
        self.assertTrue(any("`mod missing;`" in n for n in data["notes"]))
        self.assertEqual((data["functions"]["built"], data["functions"]["unknown"]), (1, 0))
        cause, = data["causes"]
        self.assertEqual((cause["key"], cause["places"], cause["example"]["line"]), ("no-file", 1, 1))

    def test_a_module_called_target_is_copied_and_the_folder_where_cargo_builds_is_not(self):
        folder = self.project({"src/lib.rs": "mod target;\npub fn f() -> u32 { 1 }\n",
                               "src/target/mod.rs": "pub fn g() -> u32 { 2 }\n",
                               "target/debug/build/x.rs": "pub fn old() {}\n",
                               "elsewhere/target/CACHEDIR.TAG": "Signature: 8a477f597d28d172789f06886806bc55\n",
                               "elsewhere/target/debug/y.rs": "pub fn old() {}\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual((data["functions"]["built"], data["causes"], data["notes"]), (2, [], []))
        copy = next((self.tmp / "work" / "rattle-try").glob("*-lib-demo"))
        self.assertFalse((copy / "target").exists())
        self.assertFalse((copy / "elsewhere" / "target").exists())

    def test_a_path_that_leaves_its_folder_is_left_to_the_compiler_and_named(self):
        folder = self.project({"src/lib.rs": '#[path = "../shared/one.rs"]\nmod one;\npub fn f() -> u32 { 1 }\n',
                               "shared/one.rs": "pub fn g() -> u32 { 2 }\n"})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual((data["functions"]["built"], data["causes"]), (1, []))
        self.assertTrue(any("`mod one;`" in n and "is not counted" in n for n in data["notes"]))

    def test_the_files_of_a_workspace_are_named_from_its_folder(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["a", "b"]\n')
        for n, text in (("a", "pub fn f(x: u32) -> u32 { x }\n"), ("b", "pub union U { a: u32 }\n")):
            write(self.tmp / "ws" / n / "Cargo.toml", '[package]\nname = "%s"\nversion = "0.1.0"\n' % n)
            write(self.tmp / "ws" / n / "src" / "lib.rs", text)
        code, data, _ = self.try_(self.tmp / "ws", json_out=True)
        self.assertEqual(data["files_unchanged"], ["a/src/lib.rs"])
        self.assertEqual(data["causes"][0]["example"]["file"], "b/src/lib.rs")
        self.assertEqual(data["nearest"]["file"], "b/src/lib.rs")
        self.assertEqual(data["prove_first"]["file"], "a/src/lib.rs")

    def test_a_workspace_with_more_packages_than_are_tried_says_so(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["p*"]\n')
        for n in ("p1", "p2", "p3"):
            write(self.tmp / "ws" / n / "Cargo.toml", '[package]\nname = "%s"\nversion = "0.1.0"\n' % n)
            write(self.tmp / "ws" / n / "src" / "lib.rs", "pub fn f() -> u32 { 1 }\n")
        with mock.patch.object(cargo_rattle, "_TRY_MOST_PACKAGES", 2):
            code, out, _ = self.try_(self.tmp / "ws")
            self.assertIn("this workspace has 3 packages, and only the first 2 were tried", out)
            code, out, _ = self.try_(self.tmp / "ws", "-p", "p3")
        self.assertIn("p3 0.1.0", out)
        self.assertNotIn("were tried", out)


class TheNextStep(Base):
    def test_the_nearest_file_is_the_one_with_the_fewest_places_in_the_way(self):
        lib = "mod near;\nmod far;\n"
        near = "use serde::Serialize;\npub fn n() -> u32 { 1 }\n"
        far = "pub union A { a: u32 }\npub union B { a: u32 }\nuse rand::Rng;\npub fn f() -> u32 { 1 }\n"
        folder = self.project({"src/lib.rs": lib, "src/near.rs": near, "src/far.rs": far})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["nearest"]["file"], "src/near.rs")
        self.assertEqual(data["nearest"]["places"], 1)
        code, out, _ = self.try_(folder)
        self.assertIn("Nearest to building: src/near.rs", out)

    def test_a_function_of_numbers_and_slices_is_the_one_to_prove_first(self):
        lib = """\
pub struct Thing;
impl Thing { pub fn method(&self, a: u32) -> u32 { a } }
pub fn generic<T>(x: T) -> T { x }
pub unsafe fn risky(a: u32) -> u32 { a }
pub fn name(s: &String) -> u32 { 1 }
pub fn checksum(data: &[u8]) -> u32 {
    let mut a = 0u32;
    for b in data { a = a.wrapping_mul(31).wrapping_add(*b as u32); }
    a
}
"""
        folder = self.project({"src/lib.rs": lib})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertEqual(data["prove_first"]["function"], "checksum")
        self.assertEqual(data["prove_first"]["line"], 6)
        code, out, _ = self.try_(folder)
        self.assertIn("Worth proving first: `pub fn checksum(data: &[u8]) -> u32`", out)
        self.assertIn("cargo rattle prove", out)

    def test_a_function_that_did_not_build_is_never_offered(self):
        lib = "pub fn only(data: &[u8]) -> u32 { nosuch_fn(data) }\n"
        folder = self.project({"src/lib.rs": lib})
        code, data, _ = self.try_(folder, json_out=True)
        self.assertNotIn("prove_first", data)
        code, out, _ = self.try_(folder)
        self.assertIn("Nothing builds yet", out)


class TheScanner(unittest.TestCase):
    def items(self, text):
        return cargo_rattle._TryParser(text).items

    def test_items_attributes_and_braces_in_strings_and_comments(self):
        text = '''\
//! docs { not code
#![allow(dead_code)]
/// a doc with a brace }
#[derive(Debug)]
pub struct S { a: u32, b: &'static str }
pub fn f(x: u32) -> &'static str { "}" /* } */ }
impl S {
    pub fn m(&self) -> u32 { self.a }
    default fn n() {}
}
mod inner { pub fn g() {} }
use std::{fmt, io::{self, Read}};
extern "C" { fn getpid() -> i32; }
macro_rules! m { () => { } }
const N: usize = { 1 + 2 };
'''
        items = self.items(text)
        self.assertEqual([i.kind for i in items], ["attr", "struct", "fn", "impl", "mod", "use", "extern-block", "macro", "const"])
        self.assertEqual([c.name for c in items[3].children], ["m", "n"])
        self.assertEqual([c.name for c in items[4].children], ["g"])
        s = items[1]
        self.assertTrue(text[s.lo:s.hi].startswith("#[derive(Debug)]"))
        self.assertTrue(text[s.lo:s.hi].endswith("}"))
        self.assertTrue(items[2].has_body)
        self.assertFalse(items[6].children[0].has_body)

    def test_blanking_keeps_every_newline_and_the_length(self):
        text = "a\nunion U {\n  x\n}\nb\r\nc"
        out = cargo_rattle._try_blank_ranges(text, [(2, 18)])
        self.assertEqual(len(out), len(text))
        self.assertEqual(out.count("\n"), text.count("\n"))
        self.assertEqual(out.replace(" ", ""), "a\n\n\n\nb\r\nc")
        self.assertTrue(out.startswith("a\n") and out.endswith("b\r\nc"))

    def test_a_use_group_loses_only_the_one_name(self):
        text = "use std::{fmt, nosuch, io};\n"
        parser = cargo_rattle._TryParser(text)
        item = parser.items[0]
        off = text.index("nosuch")
        what, spans = cargo_rattle._try_plan(cargo_rattle._TryFile(Path("x"), "x", text, parser, Path(".")), item, off,
                                              parser.token_at(off))
        self.assertEqual(what, "use-part")
        out = cargo_rattle._try_blank_ranges(text, spans)
        self.assertEqual(out.split(), ["use", "std::{fmt,", "io};"])

    def test_one_derive_loses_only_its_own_name(self):
        text = "#[derive(Debug, Serialize, Clone)]\nstruct S;\n"
        parser = cargo_rattle._TryParser(text)
        off = text.index("Serialize")
        what, spans = cargo_rattle._try_plan(cargo_rattle._TryFile(Path("x"), "x", text, parser, Path(".")),
                                              parser.items[0], off, parser.token_at(off))
        self.assertEqual(what, "derive")
        self.assertEqual("".join(cargo_rattle._try_blank_ranges(text, spans).split()), "#[derive(Debug,Clone)]structS;")

    def test_cfg_conditions(self):
        holds = {"unix", 'target_os="linux"', 'feature="a"'}
        ok = lambda t: cargo_rattle._try_cfg(t, holds)
        self.assertTrue(ok("unix"))
        self.assertTrue(ok('target_os = "linux"'))
        self.assertFalse(ok("windows"))
        self.assertTrue(ok('all(unix, feature = "a")'))
        self.assertFalse(ok('all(unix, feature = "b")'))
        self.assertTrue(ok('any(windows, feature = "a")'))
        self.assertTrue(ok('not(feature = "b")'))
        self.assertFalse(ok("test"))
        self.assertFalse(ok("all("))

    def test_a_manifest_chooses_features_as_cargo_does(self):
        table = {"package": {"name": "x"}, "features": {"default": ["std"], "std": ["alloc", "dep:log"], "alloc": [],
                                                       "serde": ["dep:serde", "serde/derive"], "fast": ["log?/max"]},
                 "dependencies": {"log": {"version": "1", "optional": True}, "serde": {"version": "1", "optional": True},
                                  "plain": "1"}}
        pkg = cargo_rattle._TryPackage(Path("."), table)
        on, active, unknown = pkg.selected([], False, False)
        self.assertEqual((on, active), ({"default", "std", "alloc"}, {"log", "plain"}))
        on, active, _ = pkg.selected(["serde", "fast"], True, False)
        self.assertEqual((on, active), ({"serde", "fast"}, {"serde", "plain"}))
        self.assertEqual(pkg.selected(["nope"], True, False)[2], ["nope"])


if __name__ == "__main__":
    unittest.main()


class AProjectThatNamesThingsOutsideItself(Base):
    """A project is somebody else's text: what its Cargo.toml names must stay inside the project and the copy."""

    def test_a_program_named_with_dots_and_slashes_makes_no_folder_and_deletes_none_outside(self):
        victim = self.tmp / "work" / "victim"
        write(victim / "keep.txt", "keep\n")
        folder = self.project({"src/main.rs": "fn main() {}\n"},
                              cargo=CARGO + '[[bin]]\nname = "../../../victim"\npath = "src/main.rs"\n')
        code, out, err = self.try_(folder)
        self.assertEqual(code, 0, err)
        self.assertEqual((victim / "keep.txt").read_text(), "keep\n")
        self.assertEqual(sorted(p.name for p in victim.iterdir()), ["keep.txt"])
        self.assertEqual(sorted(p.name for p in (self.tmp / "work").iterdir()), ["rattle-try", "victim"])
        for call, _ in self.fake.calls:
            for word in call:
                self.assertNotIn("..", word.replace("\\", "/").split("/"))

    def test_a_root_file_that_is_outside_the_project_is_not_read_and_not_written(self):
        outside = self.tmp / "outside.rs"
        outside.write_text("pub union U { a: u32 }\n", encoding="utf-8")
        before = outside.read_bytes()
        way = "/".join([".."] * 40) + "/" + outside.as_posix().lstrip("/")
        if os.name == "nt":
            self.skipTest("a way up from any folder to a file is a way of Linux and macOS")
        folder = self.project({}, cargo=CARGO + '[lib]\npath = "%s"\n' % way)
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        self.assertEqual(outside.read_bytes(), before)
        self.assertEqual(data["files"]["read"], 0)
        self.assertEqual(data["packages"][0]["targets"], [])

    def test_an_absolute_root_file_is_no_crash(self):
        outside = self.tmp / "abs.rs"
        outside.write_text("pub fn f() {}\n", encoding="utf-8")
        folder = self.project({}, cargo=CARGO + '[[bin]]\nname = "x"\npath = "%s"\n' % outside.as_posix())
        code, out, err = self.try_(folder)
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)

    def test_a_path_dependency_outside_the_project_is_not_read_or_copied(self):
        write(self.tmp / "other" / "Cargo.toml", '[package]\nname = "other"\nversion = "0.1.0"\n')
        write(self.tmp / "other" / "src" / "lib.rs", "pub fn secret(x: u32) -> u32 { x }\n")
        write(self.tmp / "other" / "data.txt", "private\n")
        folder = self.project({"src/lib.rs": "pub fn f(x: u32) -> u32 { other::secret(x) }\n"},
                              cargo=CARGO + '[dependencies]\nother = { path = "../other" }\n')
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        self.assertEqual([p["name"] for p in data["packages"]], ["demo"])
        self.assertFalse(list((self.tmp / "work" / "rattle-try").glob("*other*")))
        self.assertTrue(any("outside the project's folder" in n for n in data["notes"]), data["notes"])

    def test_a_member_that_is_found_through_a_link_outside_the_project_is_not_read(self):
        write(self.tmp / "mine" / "Cargo.toml", '[package]\nname = "mine"\nversion = "0.1.0"\n')
        write(self.tmp / "away" / "home" / "Cargo.toml", '[package]\nname = "yours"\nversion = "1.0.0"\n')
        write(self.tmp / "away" / "home" / "src" / "lib.rs", "pub fn private(x: u32) -> u32 { x }\n")
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["door/*"]\n')
        try:
            os.symlink(self.tmp / "away", self.tmp / "ws" / "door", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        code, out, err = self.try_(self.tmp / "ws")
        self.assertNotEqual(code, 0)
        self.assertIn("no package found", err)
        self.assertFalse(list((self.tmp / "work").rglob("*yours*")))

    def test_a_path_dependency_inside_the_workspace_is_still_read(self):
        write(self.tmp / "ws" / "Cargo.toml", '[workspace]\nmembers = ["app"]\n')
        write(self.tmp / "ws" / "util" / "Cargo.toml", '[package]\nname = "util"\nversion = "0.1.0"\n')
        write(self.tmp / "ws" / "util" / "src" / "lib.rs", "pub fn helper() -> u32 { 1 }\n")
        write(self.tmp / "ws" / "app" / "Cargo.toml",
              '[package]\nname = "app"\nversion = "0.2.0"\n[dependencies]\nutil = { path = "../util" }\n')
        write(self.tmp / "ws" / "app" / "src" / "lib.rs", "pub fn go() -> u32 { util::helper() }\n")
        code, data, err = self.try_(self.tmp / "ws" / "app", json_out=True)
        self.assertEqual(code, 0, err)
        self.assertEqual([p["name"] for p in data["packages"]], ["util", "app"])


class AProjectThatIsTooBig(Base):
    def test_all_the_copies_of_a_run_together_stay_under_one_limit(self):
        files = {"src/lib.rs": "pub fn f(x: u32) -> u32 { x }\n", "blob.bin": "x" * 4000}
        for n in range(8):
            files["src/bin/b%d.rs" % n] = "fn main() {}\n"
        folder = self.project(files)
        with mock.patch.object(cargo_rattle, "_TRY_MOST_TOTAL_BYTES", 10000):
            code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        used = sum(p.stat().st_size for p in (self.tmp / "work" / "rattle-try").rglob("*") if p.is_file()
                   and ".try-out" not in p.parts)
        self.assertLess(used, 10000 + 4100)
        self.assertTrue(any("reached" in n for n in data["notes"]), data["notes"])
        self.assertTrue(any(t.get("why") for p in data["packages"] for t in p["targets"]))

    def test_items_nested_deeper_than_python_reads_stop_one_crate_and_not_the_command(self):
        folder = self.project({"src/lib.rs": "mod a{" * 3000 + "}" * 3000 + "\n"})
        code, data, err = self.try_(folder, json_out=True)
        self.assertEqual(code, 0, err)
        self.assertNotIn("Traceback", err)
        self.assertEqual(data["packages"][0]["targets"][0]["status"], "not tried")

    def test_no_compiler_step_may_run_past_the_time_limit(self):
        folder = self.project({"src/lib.rs": CLEAN})
        code, out, err = self.try_(folder, "--time-limit", "5")
        self.assertEqual(code, 0, err)
        self.assertTrue(self.fake.seconds)
        self.assertTrue(all(s is not None and s <= 5 for s in self.fake.seconds), self.fake.seconds)
