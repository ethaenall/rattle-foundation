#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of tools/library/compare.py (no compiler and no rustdoc needed):
    python3 -m unittest discover -s tools/library -p 'test_*.py'
"""
import re
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import compare  # noqa: E402

STABLE = {"other": '#[attr = Stability {stability: Stability {level: Stable {since: Version(RustcVersion { major: 1, minor: 0, patch: 0 })},\nfeature: "f"}}]'}
UNSTABLE = {"other": '#[attr = Stability {stability: Stability {level: Unstable {reason: None,\nissue: 1}, feature: "f"}}]'}
CONST_STABLE = {"other": "#[attr = RustcConstStability {level: Stable {since: Version(RustcVersion { major: 1, minor: 9, patch: 0 })}}]"}
U8 = {"primitive": "u8"}
NONE = {"params": [], "where_predicates": []}


def item(number, name, inner, attrs=(STABLE,), visibility="public"):
    return {"id": number, "crate_id": 0, "name": name, "attrs": list(attrs), "inner": inner, "visibility": visibility}


def parameter(name, *traits):
    bounds = [{"trait_bound": {"trait": {"path": trait, "id": 0, "args": None}, "generic_params": [], "modifier": "none"}} for trait in traits]
    return {"name": name, "kind": {"type": {"bounds": bounds, "default": None, "is_synthetic": False}}}


def function(inputs, output, const=False, unsafe=False, generics=NONE):
    return {"function": {"sig": {"inputs": inputs, "output": output, "is_c_variadic": False}, "generics": generics, "has_body": True,
                         "header": {"is_const": const, "is_unsafe": unsafe, "is_async": False, "abi": "Rust"}}}


def an_impl(target, items, trait=None, generics=NONE, **more):
    return {"impl": {"is_unsafe": False, "generics": generics, "provided_trait_methods": [], "trait": trait, "for": target, "items": items,
                     "is_negative": False, "is_synthetic": False, "blanket_impl": None, **more}}


def named(path, number, *arguments):
    args = {"angle_bracketed": {"args": [{"type": each} for each in arguments], "constraints": []}} if arguments else None
    return {"resolved_path": {"path": path, "id": number, "args": args}}


def small_core():
    """A `core` with a private module that a `use` opens, a struct `Pair<T>` with methods, a trait, an enum and some impls."""
    itself = ["self", {"borrowed_ref": {"lifetime": None, "is_mutable": False, "type": {"generic": "Self"}}}]
    generics = {"params": [parameter("T")], "where_predicates": []}
    module = lambda items: {"module": {"is_crate": False, "items": items, "is_stripped": False}}  # noqa: E731
    items = [
        item(1, "core", module([2, 3, 20])),
        item(2, "pair", module([30])),
        item(3, "hidden", module([10]), visibility="crate"),
        item(30, None, {"use": {"source": "hidden::Pair", "name": "Pair", "id": 10, "is_glob": False}}),
        item(10, "Pair", {"struct": {"kind": {"plain": {"fields": [], "has_stripped_fields": True}}, "generics": generics, "impls": []}}),
        item(20, "Way", {"enum": {"generics": NONE, "has_stripped_variants": False, "variants": [21, 22], "impls": []}}),
        item(21, "Left", {"variant": {"kind": "plain", "discriminant": None}}, attrs=()),
        item(22, "Later", {"variant": {"kind": "plain", "discriminant": None}}, attrs=(UNSTABLE,)),
        item(11, None, an_impl(named("Pair", 10, {"generic": "T"}), [12, 13, 14, 15], generics=generics), attrs=()),
        item(12, "first", function([itself], {"generic": "T"}, const=True), attrs=(CONST_STABLE, STABLE)),
        item(13, "grow", function([itself, ["f", {"generic": "F"}]], None, generics={"params": [parameter("F", "Fn")], "where_predicates": []})),
        item(14, "soon", function([itself], U8), attrs=(UNSTABLE,)),
        item(15, "LANES", {"assoc_const": {"type": U8, "value": "2"}}),
        item(16, None, an_impl(named("Pair", 10, U8), [], trait={"path": "From", "id": 40, "args": named("", 0, U8)["resolved_path"]["args"]})),
        item(17, None, an_impl(named("Pair", 10, U8), [], trait={"path": "Send", "id": 41, "args": None}, is_synthetic=True), attrs=()),
        item(40, "From", {"trait": {"is_auto": False, "is_unsafe": False, "is_dyn_compatible": False, "items": [], "generics": generics, "bounds": [],
                                    "implementations": []}}),
        item(42, "convert", module([40])),
    ]
    items[0]["inner"]["module"]["items"].append(42)
    paths = {"10": ["core", "hidden", "Pair"], "20": ["core", "Way"], "40": ["core", "convert", "From"]}
    return {"root": 1, "index": {str(each["id"]): each for each in items},
            "paths": {number: {"crate_id": 0, "path": path, "kind": "struct"} for number, path in paths.items()}}


class FakeCompiler:
    """Refuses each line that a pattern fits. Like the real one, it says the errors of a later step only when no earlier one is left."""

    def __init__(self, *steps):
        self.steps = steps
        self.runs = 0

    def errors(self, text):
        self.runs += 1
        for pattern, message in self.steps:
            found = [(number, message) for number, line in enumerate(text.splitlines(), 1) if re.search(pattern, line)]
            if found:
                return found
        return []


class Questions(unittest.TestCase):
    def setUp(self):
        self.probes, self.left_out = compare.probes(compare.Surface({"core": small_core()}))
        self.texts = {(probe.group, probe.name, probe.kind): probe.text for probe in self.probes}

    def test_an_item_is_named_by_its_public_path(self):
        self.assertEqual(self.texts["core::pair", "Pair", "struct"], "pub use core::pair::Pair as AN_ITEM;")
        self.assertNotIn(("core::hidden", "Pair", "struct"), self.texts)

    def test_a_method_is_named_at_a_concrete_type(self):
        self.assertEqual(self.texts["Pair", "first", "method"], "pub fn a_probe() { let _ = <core::pair::Pair<u8>>::first; }")
        self.assertIn(("Pair", "LANES", "constant"), self.texts)

    def test_a_call_has_rusts_types(self):
        self.assertEqual(self.texts["Pair", "first", "call"],
                         "pub fn a_probe(it_0: &'static core::pair::Pair<u8>) -> u8 { <core::pair::Pair<u8>>::first(it_0) }")
        self.assertIn("it_1: fn(u8) -> u8) -> ()", self.texts["Pair", "grow", "call"])

    def test_only_a_const_fn_is_called_in_one(self):
        self.assertIn(("Pair", "first", "const call"), self.texts)
        self.assertNotIn(("Pair", "grow", "const call"), self.texts)

    def test_what_is_unstable_isnt_asked(self):
        names = {probe.name for probe in self.probes}
        self.assertNotIn("soon", names)
        self.assertNotIn("Later", names)
        self.assertIn("Left", names)

    def test_a_from_asks_for_what_follows_from_it(self):
        impls = {name: text for (group, name, kind), text in self.texts.items() if kind == "impl"}
        self.assertEqual(set(impls), {"From<u8>", "TryFrom where there is a From", "Into where there is a From", "TryInto where there is a From"})
        self.assertIn("T: core::convert::Into<core::pair::Pair<u8>>>() {} needs::<u8>()", impls["Into where there is a From"])


class Asking(unittest.TestCase):
    def test_errors_of_a_later_step_are_found(self):
        probes = [compare.Probe("A", name, "method", f"pub fn a_probe() {{ {name} }}") for name in ("one", "two", "three")]
        compiler = FakeCompiler((r"\bone\b", "nothing named `one` is in scope"), (r"\btwo\b", "this type or trait has no member `two`"))
        compare.ask(compiler, probes)
        self.assertEqual([probe.verdict for probe in probes], ["missing", "missing", "there"])
        self.assertEqual(compiler.runs, 3)

    def test_every_file_of_questions_is_asked(self):
        probes = [compare.Probe("A", f"m{number}", "method", f"m{number}") for number in range(7)]
        compare.ask(FakeCompiler((r"\bm[06]\b", "this type or trait has no member `m`")), probes, size=3)
        self.assertEqual([probe.name for probe in probes if probe.verdict == "missing"], ["m0", "m6"])

    def test_verdicts(self):
        method, call, an = (compare.Probe("A", "m", kind, "") for kind in ("method", "call", "impl"))
        for probe, message, verdict in (
            (method, "this type or trait has no member `m`", "missing"),
            (method, "this needs a type annotation", "there"),
            (method, "`u8` doesn't implement `Iterator`", "there"),
            (an, "`u8` doesn't implement `Iterator`", "missing"),
            (call, "only a `const fn` can be called here, and no thread local can be used", "missing"),
            (call, "expected `&u8`, found `u8`", "differs"),
            (call, "this call takes 1 argument, but has 2", "differs"),
            (an, "this has no size, so it has to be behind a reference, or in a type such as `Box`", "compiler"),
            (an, "something new", "unclear"),
        ):
            self.assertEqual(compare.judge(probe, message), verdict, message)


class Tables(unittest.TestCase):
    def test_the_most_used_names_come_first(self):
        probes = [compare.Probe("A", name, "method", name) for name in ("rare", "used", "there")]
        probes[0].verdict = probes[1].verdict = "missing"
        text = compare.table(probes, {"used": (3, 9)})
        self.assertIn("| `A` | `used` (3), `rare` |", text)
        self.assertIn("| method | 3 | 1 | 2 | 0 | 0 | 0 |", text)

    def test_a_name_that_another_type_has_is_marked(self):
        probes = [compare.Probe(group, "get", "method", group) for group in ("A", "B")]
        probes[0].verdict = "missing"
        self.assertIn("| `A` | `get` (5*) |", compare.table(probes, {"get": (5, 5)}))

    def test_uses_are_counted_by_crate(self):
        with tempfile.TemporaryDirectory() as folder:
            for crate, text in (("a-1.0.2", "x.get(1); Y::get(z); getter()"), ("a-1.1.0", "x.get(1)"), ("b", "get(1); try_it!()")):
                Path(folder, crate).mkdir()
                Path(folder, crate, "lib.rs").write_text(text, encoding="utf-8")
            self.assertEqual(compare.uses([Path(folder)], {"get", "try_it"}), {"get": (1, 3), "try_it": (1, 1)})


if __name__ == "__main__":
    unittest.main()
