# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for the values that `prove` says under a refused goal ("broken by", in cargo-rattle).

`tests/fixtures/broken-by/` holds what the real compiler printed for twelve small functions with a wrong
contract or a real bug (recorded on the Linux machine with preview 2's compiler, 23 December 2026), each with
its source, and the words of `omega` for two goals that the default tactic leaves with no values. So when the
compiler's wording changes, the reader fails here, and does not go silent.

What these tests keep: the values are read from the notes of a goal and named as the user names them; a
line is "ran" only when the function really was built and run on them, and says "fits" (never "counterexample")
otherwise; a run is only for the clause of the `ensures`, never for a loop; a clause that holds for the run is
said to hold. `Controls` plants each fault and shows that its test would then fail.

Run: python3 -m unittest discover -s tests -v
"""

import json
import os
import re
import signal
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import SCRIPT, cargo_rattle
from test_prove_json import JsonBase, Says, lines_of

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "broken-by"
PAGE = SCRIPT.parent / "PROVE-JSON.md"


def text_of(name):
    return (FIXTURES / (name + ".txt")).read_text(encoding="utf-8")


def source_of(name):
    return (FIXTURES / (name + ".lib.rt")).read_text(encoding="utf-8")


def goals_of(name):
    """[(function, goal)] of the fixture's text, as the reader sees them."""
    out = []
    for lines in cargo_rattle._blocks_of(text_of(name))[0]:
        block = cargo_rattle._parse_block(lines)
        head = cargo_rattle._GOALS_HEAD.match(block["message"])
        if head:
            out += [(head.group(1), g) for g in cargo_rattle._parse_goals(block["body"], head.group(1))]
    return out


CASES = ["c01-midpoint", "c02-abs", "c03-distance", "c04-clamp", "c05-withdraw", "c06-sum3", "c07-bump",
         "c08-largest", "c09-find", "c10-twice", "c11-count", "c12-last"]

# What the notes of each goal give, by goal: (the user's name, the number) in the order that `say` shows them.
VALUES = {
    "c01-midpoint": {"overflow_add-result": [("a", 2147483648), ("b", 2147483648)]},
    "c02-abs": {"overflow_neg-result": [("x", -2147483648)]},
    "c03-distance": {"overflow_sub-result": [("a", 0), ("b", 1)], "returns": [("a", 0), ("b", 1)]},
    "c04-clamp": {"returns": [("x", 0), ("lo", 1), ("hi", 2), ("value", 2)]},
    "c05-withdraw": {"overflow_sub-balance": [("balance.old", 0), ("amount", 1)],
                     "returns": [("balance.old", 0), ("balance.new", 0), ("amount", 1)]},
    "c06-sum3": {"returns": [("a", 1), ("b", 0), ("c", 0)]},
    "c07-bump": {"returns": [("x.old", 0), ("x.new", 1)]},
    # no values: the default tactic printed none for these goals (the compiler's text has no such note)
    "c08-largest": {"in_bounds-v": None, "returns": None},
    "c09-find": {"loop-lo-smaller": None},
    "c10-twice": {"loop-i-preserved": [("n", 1), ("now.i", 0), ("now.s", 0), ("s", 3), ("i", 1)]},
    "c11-count": {"loop-i-preserved": [("n", 6), ("now.i", 5), ("i", 6)], "returns": [("n", 0), ("now.i", 1)]},
    "c12-last": {"overflow_sub-len": None, "in_bounds-v": None},
}


class Probe:
    """The stand-in for `_bb_exec`: the build says yes and keeps the program, the run prints what it is told."""

    def __init__(self, *outputs, build=0):
        self.outputs, self.build, self.calls, self.programs = list(outputs), build, [], []

    def __call__(self, command, seconds):
        self.calls.append(list(command))
        if Path(command[0]).name == "rattle":
            app = [a for a in command if a.startswith("app=")][0]
            self.programs.append(Path(app.split("=", 1)[1].split(",")[0]).read_text(encoding="utf-8"))
            return self.build, "" if self.build == 0 else "error: does not compile\n"
        return 0, self.outputs.pop(0)


class Reading(unittest.TestCase):
    def test_the_values_of_each_recorded_goal_are_read_in_the_users_names(self):
        for case in CASES:
            for function, goal in goals_of(case):
                with self.subTest(case=case, goal=goal["name"]):
                    wanted = VALUES[case][goal["name"]]
                    values, caveat, zero = cargo_rattle._bb_read(goal["notes"])
                    if wanted is None:
                        self.assertFalse(values)
                        continue
                    self.assertEqual(sorted((n, v) for _, n, _, v in values), sorted(wanted))

    def test_every_recorded_goal_is_in_the_table(self):
        for case in CASES:
            self.assertEqual(sorted(g["name"] for _, g in goals_of(case)), sorted(VALUES[case]), case)

    def test_the_words_of_omega_give_its_values_and_what_it_left_out(self):
        for case, wanted in (("omega-c12", [("v.len()", 0)]),
                             ("omega-c09", [("hi", 1), ("now.hi", 1), ("v.len()", 1), ("key", 1)])):
            note = (FIXTURES / (case + ".txt")).read_text(encoding="utf-8").strip()
            values, caveat, zero = cargo_rattle._bb_read([note])
            self.assertEqual([(n, v) for _, n, _, v in values], wanted)
            self.assertIn("did not read", caveat)

    def test_names_that_have_no_name_of_the_users_are_dropped(self):
        name = cargo_rattle._bb_name
        self.assertEqual(name("known.args.a"), ("arg", "a"))
        self.assertEqual(name("known.args.v.now"), ("arg", "v.now"))
        self.assertEqual(name("known.loop-i.s"), ("loop", "now.s"))
        self.assertEqual(name("known.s.result"), ("step", "s"))
        self.assertEqual(name("length_in {𝓁} ℕ known.args.v.now"), ("arg", "v.len()"))
        for term in ("known.len.result", "known.loop-i.i-initial", "address_space known.target", "2 ^ usize_bits",
                     "Prim.Native.Nat.max known.args.a known.args.b", "known.this-call", "known.args"):
            self.assertIsNone(name(term), term)

    def test_numbers_that_are_not_whole_numbers_are_dropped_and_signed_ones_are_read(self):
        value = cargo_rattle._bb_value
        self.assertEqual(value("`RattleIntegers.Integer.negsuc 2147483647`"), -2147483648)
        self.assertEqual(value("`RattleIntegers.Integer.pos 7`"), 7)
        self.assertEqual(value("-3"), -3)
        self.assertIsNone(value("`record {}`"))

    def test_no_values_are_read_where_no_tactic_said_that_the_goal_fails(self):
        self.assertEqual(cargo_rattle._bb_read(["`grind_qf` finds no proof, but `known.args.a` = `1` is a fact"])[0], None)
        self.assertEqual(cargo_rattle._bb_read([])[0], None)


class Computing(unittest.TestCase):
    def holds(self, text, **env):
        return cargo_rattle._bb_holds(text, env)

    def test_arithmetic_stops_at_zero_and_binds_as_written(self):
        self.assertIs(self.holds("a - b ≡ 0", a=1, b=3), True)
        self.assertIs(self.holds("result + min a b ≡ max a b", result=1, a=0, b=1), True)
        self.assertIs(self.holds("result + min a b ≡ max a b", result=4294967295, a=0, b=1), False)
        self.assertIs(self.holds("2 + 3 * 4 ≡ 14"), True)
        self.assertIs(self.holds("2 ^ 3 ^ 2 ≡ 512"), True)
        self.assertIs(self.holds("7 / 2 ≡ 3 × 7 % 2 ≡ 1"), True)

    def test_and_or_and_implication_are_looser_than_a_comparison(self):
        self.assertIs(self.holds("a ≤ b × b ≤ c", a=1, b=2, c=3), True)
        self.assertIs(self.holds("a ≤ b × b ≤ c", a=1, b=2, c=1), False)
        self.assertIs(self.holds("a < b ⊎ b < a", a=1, b=1), False)
        self.assertIs(self.holds("a < b → b < a", a=2, b=1), True)

    def test_what_is_not_in_the_piece_is_not_computed(self):
        for text in ("length xs ≡ 1", "x <ℤ pos 100", "a ≡ b", "result ≡ ltb a 3", "a / 0 ≡ 1", "f a ≡ 1", "a ≡"):
            self.assertIsNone(self.holds(text, a=1), text)
        self.assertIsNone(self.holds("a + 1", a=1))  # a number is no statement
        self.assertIsNone(self.holds("2 ^ 4000 ≡ 1"))

    def test_the_clause_is_what_is_inside_the_brackets(self):
        self.assertEqual(cargo_rattle._bb_clause("⟦result ≡ x + x⟧ where x = args.x, result = args.x + args.x"), "result ≡ x + x")
        self.assertIsNone(cargo_rattle._bb_clause("(args.a + args.b) < (2 ^ 32)"))


class Signatures(unittest.TestCase):
    def sig(self, text):
        return cargo_rattle._bb_signature(text.splitlines())

    def test_a_plain_function_of_numbers_and_bools_has_one(self):
        self.assertEqual(self.sig("pub fn f(a: u32, b: bool, c: &mut i8) -> u64"),
                         ("f", [("a", "u32", False), ("b", "bool", False), ("c", "i8", True)], "u64"))
        self.assertEqual(self.sig("pub fn g(x: &mut u32)\n    requires { x.old < 100 }"), ("g", [("x", "u32", True)], None))
        self.assertEqual(self.sig("pub fn h() -> bool {"), ("h", [], "bool"))

    def test_anything_else_has_none(self):
        for text in ("fn f(a: u32) -> u32 {", "pub fn f<T>(a: T) -> T {", "pub fn f(v: &[u32]) -> u32 {",
                     "pub fn f(&self) -> u32 {", "pub fn f(a: u32) -> Vec<u32> {", "pub fn f(a: f64) -> u32 {",
                     "pub fn f(a: &u32) -> u32 {"):
            self.assertIsNone(self.sig(text), text)

    def test_the_names_of_the_parameters_come_in_the_order_of_the_source(self):
        self.assertEqual(cargo_rattle._bb_param_names(["pub fn f(v: &[u32], key: u32, mut n: usize) -> usize {"]),
                         ["v", "key", "n"])


class Setup(JsonBase):
    """A package of one library crate, as `cargo rattle new --lib` makes it, with the source of a fixture."""

    FLAGS = ("--run-values",)  # a run is only for the one who asks: the tests of the run ask

    def prove(self, folder, *extra):
        return super().prove(folder, *self.FLAGS, *extra)

    def lib(self, case, text=None):
        folder = self.work / "lib"
        name = case.split("-")[0]
        write(folder / "Rattle.json", json.dumps({"name": name, "version": "0.1.0",
                                                  "crates": {name: {"path": ".", "deps": ["std"]}}}))
        write(folder / "src" / "lib.rt", source_of(case))
        self.pkg = folder
        self.says(text if text is not None else text_of(case))
        return folder

    def human(self, *extra):
        status, out, err = self.prove(self.pkg, *extra)
        self.assertEqual(status, 101, err)
        return err

    def probe(self, *outputs, build=0):
        probe = Probe(*outputs, build=build)
        patcher = mock.patch.object(cargo_rattle, "_bb_exec", probe)
        patcher.start()
        self.addCleanup(patcher.stop)
        return probe


def said(err):
    """The lines that this adds: those that start `broken by:` or `values at this goal:`."""
    return [l.strip() for l in err.splitlines() if l.strip().startswith(("broken by:", "values at this goal:"))]


class Lines(Setup):
    def test_a_line_stands_under_the_place_of_the_function_and_the_compilers_text_is_kept(self):
        self.lib("c01-midpoint")
        self.probe()
        err = self.human()
        plain = self.prove(self.pkg, "--no-values")[2]
        lines = err.splitlines()
        at = next(i for i, l in enumerate(lines) if l.strip() == "| ^")
        self.assertTrue(lines[at + 1].startswith("    values at this goal: in `midpoint` (src/lib.rt:10)"), lines[at + 1])
        self.assertEqual("\n".join(lines[:at + 1] + lines[at + 2:]), plain.rstrip("\n"))

    def test_no_values_is_the_text_as_it_was(self):
        for case in CASES:
            self.lib(case)
            self.probe()
            status, out, err = self.prove(self.pkg, "--no-values")
            self.assertEqual(said(err), [], case)
            self.assertIn(text_of(case).strip().splitlines()[0], err)

    def test_the_values_are_the_users_names_in_the_order_of_the_parameters(self):
        self.lib("c03-distance")
        self.probe("4294967295\n")
        lines = said(self.human())
        self.assertIn("a = 0, b = 1 fit everything that is known here, and the claim `b ≤ a` is false for them (1 ≤ 0)", lines[0])
        self.assertNotIn("known.", "".join(lines))

    def test_a_fits_line_never_says_counterexample_and_names_what_may_be_missing(self):
        for case in CASES:
            self.lib(case)
            self.probe(build=1)  # no run: every line is a "fits"
            for line in said(self.human()):
                self.assertNotIn("counterexample", line.lower(), case)
                self.assertTrue(line.startswith("values at this goal:"), line)
                self.assertIn("fit everything that is known here", line)
                self.assertIn("an invariant or a `requires` is missing", line)

    def test_a_goal_that_a_tactic_gave_up_on_says_nothing(self):
        text = text_of("c01-midpoint").replace("`grind_qf`: the goal does not follow.",
                                               "`grind_qf`: the goal does not follow. It ran out of steps.")
        self.lib("c01-midpoint", text)
        self.probe()
        self.assertEqual(said(self.human()), [])

    def test_what_the_tactic_left_out_is_said_in_the_line(self):
        omega = (FIXTURES / "omega-c12.txt").read_text(encoding="utf-8").strip()
        text = text_of("c12-last").replace("    goal overflow_sub-len, line 10 : 1 ≤ len.result\n",
                                           "    goal overflow_sub-len, line 10 : 1 ≤ len.result\n      -- %s\n" % omega)
        self.lib("c12-last", text)
        self.probe()
        (line,) = said(self.human())
        self.assertIn("v.len() = 0 fit everything that is known here", line)
        self.assertIn("(the tactic did not read some of the facts).", line)

    def test_a_goal_with_no_values_gets_no_line(self):
        for case in ("c08-largest", "c09-find", "c12-last"):
            self.lib(case)
            probe = self.probe()
            self.assertEqual(said(self.human()), [], case)
            self.assertEqual(probe.calls, [])

    def test_a_loop_goal_is_never_run(self):
        for case in ("c10-twice", "c11-count"):
            self.lib(case)
            probe = self.probe("0\n")
            lines = said(self.human())
            loop = [l for l in lines if "loop `i`" in l]
            self.assertEqual(len(loop), 1, lines)
            self.assertTrue(loop[0].startswith("values at this goal:"), loop[0])
            self.assertEqual(len(probe.calls), 2 if case == "c11-count" else 0)  # only the `ensures` of c11 is run


class Runs(Setup):
    def test_the_function_is_built_and_run_on_the_values_and_what_it_returns_is_said(self):
        self.lib("c04-clamp")
        probe = self.probe("2\n")
        line = said(self.human())[0]
        self.assertEqual(line, "broken by: `clamp` (src/lib.rt:9), the `ensures`: I ran clamp(0, 1, 2): it returns 2, "
                               "and the contract asks for 1.")
        self.assertEqual(probe.programs, ["#![dialect(Rust)]\nfn main() {\n    let mut x = 0u32;\n    let mut lo = 1u32;\n"
                                          "    let mut hi = 2u32;\n    let result = c04::clamp(x, lo, hi);\n"
                                          "    println!(\"{}\", result);\n}\n"])
        build = probe.calls[0]
        self.assertIn("--unproved", build)
        self.assertEqual(Path(build[0]).name, "rattle")

    def test_a_clause_that_is_false_for_the_run_is_shown_with_its_numbers(self):
        self.lib("c03-distance")
        self.probe("4294967295\n")
        line = said(self.human())[1]
        self.assertEqual(line, "broken by: `distance` (src/lib.rt:8), the `ensures`: I ran distance(0, 1): it returns "
                               "4294967295, and the clause `result + min a b ≡ max a b` is false for that "
                               "(4294967295 + min 0 1 ≡ max 0 1).")

    def test_a_mut_parameter_is_run_and_its_value_after_the_call_is_said(self):
        self.lib("c07-bump")
        probe = self.probe("1\n")
        line = said(self.human())[0]
        self.assertIn("I ran bump(0): it leaves x = 1, and the clause `x.new ≡ x.old + 2` is false for that "
                      "(1 ≡ 0 + 2)", line)
        self.assertIn("    let mut x = 0u32;\n    c07::bump(&mut x);\n    println!(\"{}\", x);\n", probe.programs[0])

    def test_a_clause_that_holds_for_the_run_says_that_the_values_are_no_run_of_the_program(self):
        self.lib("c11-count")
        self.probe("0\n")
        line = [l for l in said(self.human()) if l.startswith("broken by:")][0]
        self.assertIn("I ran count(0): it returns 0, and the clause `result ≡ n` holds for that (0 ≡ 0). "
                      "So the values are no run of this program", line)
        self.assertNotIn("is false", line)

    def test_a_clause_that_cannot_be_computed_is_not_called_false(self):
        self.lib("c05-withdraw")
        self.probe("4294967295\n")
        text = text_of("c05-withdraw").replace("⟦balance.new + amount ≡ balance.old⟧", "⟦length xs ≡ balance.old⟧")
        self.lib("c05-withdraw", text)
        self.probe("4294967295\n")
        line = [l for l in said(self.human()) if l.startswith("broken by:")][0]
        self.assertIn("I ran withdraw(0, 1): it leaves balance = 4294967295, and I cannot compute the clause here", line)

    def test_a_run_that_panics_says_so(self):
        self.lib("c06-sum3")
        probe = self.probe()
        probe.__class__ = type("Dies", (Probe,), {"__call__": lambda self, c, s: (
            Probe.__call__(self, c, s) if Path(c[0]).name == "rattle" else (132, ""))})
        self.assertIn("I ran sum3(1, 0, 0), and it panics.", said(self.human())[0])

    def test_a_build_that_fails_leaves_the_fits_line(self):
        self.lib("c06-sum3")
        self.probe(build=1)
        line = said(self.human())[0]
        self.assertTrue(line.startswith("values at this goal:"), line)

    def test_nothing_is_run_where_the_requires_is_not_known_to_hold(self):
        text = text_of("c04-clamp").replace("⟦lo ≤ hi⟧", "⟦length xs ≡ 1⟧")
        self.lib("c04-clamp", text)
        probe = self.probe("2\n")
        self.assertTrue(said(self.human())[0].startswith("values at this goal:"))
        self.assertEqual(probe.calls, [])
        text = text_of("c04-clamp").replace("⟦lo ≤ hi⟧", "⟦hi ≤ lo⟧")  # false for lo = 1, hi = 2
        self.lib("c04-clamp", text)
        probe = self.probe("2\n")
        self.assertTrue(said(self.human())[0].startswith("values at this goal:"))
        self.assertEqual(probe.calls, [])

    def test_nothing_is_run_for_a_function_that_takes_a_list_or_has_a_missing_value(self):
        self.lib("c08-largest")
        text = text_of("c06-sum3").replace("known.args.c` = `0`", "known.args.d` = `0`")
        self.lib("c06-sum3", text)
        probe = self.probe("2\n")
        self.assertTrue(said(self.human())[0].startswith("values at this goal:"))
        self.assertEqual(probe.calls, [])

    def test_a_value_out_of_the_range_of_its_type_is_not_run(self):
        text = text_of("c06-sum3").replace("known.args.a` = `1`", "known.args.a` = `300`")
        self.lib("c06-sum3", text)
        probe = self.probe("2\n")
        self.assertTrue(said(self.human())[0].startswith("values at this goal:"))
        self.assertEqual(probe.calls, [])

    def test_the_same_call_is_built_once(self):
        self.lib("c05-withdraw")
        probe = self.probe("4294967295\n")
        self.human()
        self.assertEqual(len([c for c in probe.calls if Path(c[0]).name == "rattle"]), 1)

    def test_only_a_few_different_calls_are_built(self):
        block = text_of("c06-sum3")
        self.lib("c06-sum3", "\n".join(block.replace("known.args.a` = `1`", "known.args.a` = `%d`" % n)
                                       for n in range(1, 8)))
        probe = self.probe(*["2\n"] * 8)
        lines = said(self.human())
        builds = [c for c in probe.calls if Path(c[0]).name == "rattle"]
        self.assertEqual(len(builds), cargo_rattle._BB_RUNS_MOST)
        self.assertEqual(len([l for l in lines if l.startswith("broken by:")]), cargo_rattle._BB_RUNS_MOST)
        self.assertEqual(len(lines), 7)


class Json(Setup):
    def goals(self, case, *extra):
        self.lib(case)
        status, out, err = self.json(*extra)
        return [g for g in lines_of(out) if g["reason"] == "goal"]

    def test_a_goal_has_its_values_by_name_and_the_line_that_human_prints(self):
        self.probe("4294967295\n")
        first, second = self.goals("c03-distance")
        entry = first["broken_by"]
        self.assertEqual(entry["how"], "fits")
        self.assertEqual([(v["name"], v["value"], v["prover"], v["group"]) for v in entry["values"]],
                         [("a", "0", "known.args.a", "arg"), ("b", "1", "known.args.b", "arg")])
        self.assertEqual(entry["claim"], {"claim": "b ≤ a", "numbers": "1 ≤ 0"})
        self.assertTrue(entry["text"].startswith("values at this goal: in `distance` (src/lib.rt:8)"))
        self.assertEqual(entry["ran"], None)

    def test_a_run_is_in_the_line_with_what_it_called_and_what_came_back(self):
        self.probe("4294967295\n")
        first, second = self.goals("c03-distance")
        ran = second["broken_by"]["ran"]
        self.assertEqual(second["broken_by"]["how"], "ran")
        self.assertEqual((ran["call"], ran["returned"], ran["holds"], ran["expected"]),
                         ("distance(0, 1)", "4294967295", False, None))

    def test_a_goal_with_no_values_has_null_and_the_notes_are_as_they_were(self):
        self.probe()
        goals = self.goals("c12-last")
        self.assertEqual([g["broken_by"] for g in goals], [None, None])
        self.assertEqual(goals[0]["version"], 1)

    def test_no_values_leaves_the_field_null(self):
        self.probe()
        for goal in self.goals("c01-midpoint", "--no-values"):
            self.assertIsNone(goal["broken_by"])

    def test_the_page_names_the_field_and_each_of_its_keys(self):
        page = PAGE.read_text(encoding="utf-8")
        for key in ("broken_by", "how", "values", "prover", "group", "caveat", "ran", "claim", "call", "returned",
                    "holds", "expected", "outcome"):
            self.assertIn("`%s`" % key, page)


class Controls(Setup):
    """Each plants a fault in the reader, and shows that the test above would then fail."""

    def test_if_a_clause_always_held_a_wrong_run_would_be_called_right(self):
        self.lib("c03-distance")
        self.probe("4294967295\n")
        with mock.patch.object(cargo_rattle, "_bb_holds", lambda clause, env: True):
            line = said(self.human())[1]
        self.assertIn("holds for that", line)

    def test_if_the_names_were_not_mapped_the_provers_names_would_show(self):
        self.lib("c01-midpoint")
        self.probe()
        with mock.patch.object(cargo_rattle, "_bb_name", lambda term: ("arg", term)):
            line = said(self.human())[0]
        self.assertIn("known.args.a = 2147483648", line)

    def test_if_a_fits_line_said_counterexample_the_test_for_the_word_would_see_it(self):
        self.lib("c01-midpoint")
        self.probe()
        real = cargo_rattle.BrokenBy.say
        with mock.patch.object(cargo_rattle.BrokenBy, "say", lambda self, e: real(self, e).replace("values at", "counterexample at")):
            line = said(self.human())
        self.assertEqual(line, [])  # the line no longer starts as a line of this kind: a reader would see it gone

    def test_if_a_loop_goal_were_run_it_would_build(self):
        self.lib("c10-twice")
        probe = self.probe("0\n")
        real = cargo_rattle.BrokenBy.run

        def run_any(self, crate, function, declaration_at, goal, file, values, zero):
            return real(self, crate, function, declaration_at, dict(goal, name="returns"), file, values, zero)
        with mock.patch.object(cargo_rattle.BrokenBy, "run", run_any):
            self.human()
        self.assertNotEqual(probe.calls, [])


if __name__ == "__main__":
    unittest.main()


class TheCodeOfAPackageIsNotStartedByProve(Setup):
    """`prove` on a package that came from somewhere must not start its functions: only --run-values does."""

    FLAGS = ()

    def test_without_the_flag_nothing_is_built_or_run_and_the_values_are_still_said(self):
        self.lib("c04-clamp")
        probe = self.probe("2\n")
        line = said(self.human())[0]
        self.assertEqual(probe.calls, [])
        self.assertTrue(line.startswith("values at this goal:"), line)
        self.assertNotIn("I ran", line)

    def test_the_flag_is_what_starts_the_function(self):
        self.lib("c04-clamp")
        probe = self.probe("2\n")
        line = said(self.human("--run-values"))[0]
        self.assertTrue(line.startswith("broken by:"), line)
        self.assertEqual(len(probe.calls), 2)

    def test_a_target_that_is_a_link_gets_no_probe_folder(self):
        folder = self.work / "linked"
        (folder / "src").mkdir(parents=True)
        elsewhere = self.work / "elsewhere"
        elsewhere.mkdir()
        try:
            os.symlink(elsewhere, folder / "target", target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        compiler = self.work / "compiler"
        (compiler / "std").mkdir(parents=True)
        (compiler / "rattle").write_bytes(b"")
        by = cargo_rattle.BrokenBy(folder, compiler, lambda file, n: None, exec_=lambda command, seconds: (1, ""),
                                   may_run=True)
        made = []
        real = tempfile.mkdtemp
        sig = ("f", [("a", "u32", False)], "u32")
        with mock.patch.object(cargo_rattle, "doc_crates", lambda f: [("c", folder / "src" / "lib.rt", [])]), \
                mock.patch.object(tempfile, "mkdtemp", lambda *a, **k: made.append(k.get("dir")) or real(*a, **k)):
            by.build_and_run("c", sig, {"a": 1})
        self.assertEqual(len(made), 1)
        self.assertNotEqual(str(made[0]), str(folder / "target"))
        self.assertEqual(list(elsewhere.iterdir()), [])


@unittest.skipUnless(os.name == "posix", "groups and limits are the system's of Linux and macOS")
class TheProbeIsHeldInCheck(unittest.TestCase):
    def test_what_the_program_started_ends_with_it_when_time_is_up(self):
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            code = ("import subprocess, sys, time\n"
                    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                    "open(sys.argv[1], 'w').write(str(child.pid))\n"
                    "time.sleep(60)\n")
            status, text = cargo_rattle._bb_exec([sys.executable, "-c", code, str(pid_file)], 2)
            self.assertIsNone(status)
            pid = int(pid_file.read_text())
            for _ in range(40):
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.1)
            else:
                os.kill(pid, signal.SIGKILL)
                self.fail("the program that the probe started was still running")

    def test_what_it_prints_is_cut_at_a_size_and_never_held_in_memory_whole(self):
        status, text = cargo_rattle._bb_exec(
            [sys.executable, "-c", "import sys\nwhile True: sys.stdout.write('x' * 65536); sys.stdout.flush()"], 20)
        self.assertLessEqual(len(text), 1 << 20)
        self.assertNotEqual(status, 0)  # the limit on what it writes stopped it

    def test_a_normal_program_gives_its_status_and_its_text(self):
        self.assertEqual(cargo_rattle._bb_exec([sys.executable, "-c", "print(7)"], 20), (0, "7\n"))
