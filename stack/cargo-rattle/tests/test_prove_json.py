# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for `prove --message-format json` (stack/cargo-rattle/PROVE-JSON.md): the lines that it prints for
the goals that the compiler prints as text.

The compiler is a stand-in, as in test_prove.py. What these tests keep: the page's example is what `prove`
prints for the page's text, every field of a line is named in the page's table, the status of a goal, its
place and its facts are read from the text and not guessed, and the last line says how `prove` ended.
`Controls` plants each fault in the reader and shows that its test would then fail.

Run: python3 -m unittest discover -s tests -v
"""

import json
import re
import unittest
from pathlib import Path
from unittest import mock

from test_build import write
from test_cargo_rattle import SCRIPT, cargo_rattle
from test_prove import Exec, ProveBase

PAGE = SCRIPT.parent / "PROVE-JSON.md"


def fences(name):
    """The blocks of the page that start with ```NAME, as text."""
    return re.findall(r"```%s\n(.*?)```" % name, PAGE.read_text(encoding="utf-8"), re.S)


def lines_of(out):
    return [json.loads(line) for line in out.splitlines()]


class Says(Exec):
    """The stand-in, with the text that the failing step prints."""

    def __init__(self, text):
        super().__init__()
        self.text = text
        self.fail_on = "theorem"

    def __call__(self, command, cwd, env, what):
        status, out, err = super().__call__(command, cwd, env, what)
        if status == 0:
            return status, out, err
        text = self.text(command) if callable(self.text) else self.text
        return 1, "", text


class JsonBase(ProveBase):
    def setUp(self):
        super().setUp()
        self.pkg = self.package(self.work / "p", {"mid": ("bin", ["std"], {})})

    def says(self, text):
        patcher = mock.patch.object(cargo_rattle, "_prove_exec", Says(text))
        patcher.start()
        self.addCleanup(patcher.stop)

    def json(self, *extra):
        return self.prove(self.pkg, "--message-format", "json", *extra)

    def source(self, text, rel="src/main.rt"):
        write(self.pkg / rel, text)


OPEN = """\
error: `double` has goals that proofs/ doesn't answer
 --> src/main.rt:4:1
  |
4 | fn double(x: u8) -> u8
  | ^
      this-call : ThisCall
      args : { x : ℕ; }
      requires : ⟦x < 128⟧ where x = args.x
      ranges : { x : args.x < (2 ^ 8); }
    goal overflow_add-result, line 8 : (args.x + args.x) < (2 ^ 8)
    goal returns, line 9 : ⟦result ≡ x + x⟧ where x = args.x, result = args.x + args.x
    to have the default tactic try every goal, put this line in proofs/Lib.antt:
      pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic
    or answer each goal in proofs/, like this:
      from RattleGenerated.Prelude use ThisTarget
      mod proofs ⦃this_target : ThisTarget⦄ where
      from Rattle.mid.crate.needs use double-overflow_add-result-goal
      pub double-overflow_add-result {𝓁} : double-overflow_add-result-goal {𝓁}
      double-overflow_add-result known = grind_qf
"""

DOUBLE = "".join("// line %d\n" % n for n in range(1, 4)) + "fn double(x: u8) -> u8 {\n" + \
    "".join("// line %d\n" % n for n in range(5, 8)) + "\t  x + x\n    x\n}\n"


# What the compiler printed for a loop with no invariant (copied from a run of the proof kit).
LOOP = """\
error: `count_above` has goals that its tactic doesn't prove
  --> src/main.rt:21:1
   |
21 | fn count_above(readings: &[u32], limit: u32) -> usize
   | ^
    given loop-x : count_above-loop-x → Type κ
      -- count_above-loop-x is { this-call : ThisCall; args : { readings : slice-RefSlice-Value ℕ; limit : ℕ; }; readings : slice-RefSlice-Value ℕ; limit : ℕ; count : ℕ; count-initial : ℕ; x-iterator : slice-iter-Iter-Value ℕ; x-iterator-initial : slice-iter-Iter-Value ℕ; target : Target; }
      -- each loop's invariant is ⊤ until Invariants.antt gives these
      this-call : ThisCall
      args : { readings : slice-RefSlice-Value ℕ; limit : ℕ; }
      target : Target
      target-width : address_space target ≡ 2 ^ usize_bits
      ranges : { readings-length : (2 * (length args.readings.now)) < (address_space target); readings-items : EachItem ℕ (λ item. item < (2 ^ 32)) args.readings.now; limit : args.limit < (2 ^ 32); }
      into_iter : { result : slice-iter-Iter-Value ℕ; ensures : { value : ⟦into_iter_gives self result⟧ where self = args.readings, result = into_iter.result; }; }
      loop-x : { count : ℕ; x-iterator : slice-iter-Iter-Value ℕ; is-finite : ((slice-iter-impl-Iterator-for-Iter-a-T-members ℕ).remaining.at_most loop-x.x-iterator) < endless; invariant : ⊤; }
      ranges-loop-x : { count : loop-x.count < (address_space target); }
      borrow-next : { new : slice-iter-Iter-Value ℕ; }
      next : { result : option-Option-Value (RefValue ℕ); ensures : { value : ⟦next_gives self.old result self.new⟧ where self = { old = loop-x.x-iterator; new = borrow-next.new; }, result = next.result; }; range-variants : { Some : (this-field-0 : RefValue ℕ) → (next.result ≡ option-Option-make-Some (RefValue ℕ) this-field-0) → this-field-0.now < (2 ^ 32); }; }
      in-Some : { field-0 : RefValue ℕ; is : next.result ≡ option-Option-make-Some (RefValue ℕ) in-Some.field-0; }
      ranges-x : { x : in-Some.field-0.now < (2 ^ 32); }
      if-x-limit : { is : args.limit < in-Some.field-0.now; }
    goal overflow_add-count, line 27 : (loop-x.count + 1) < (address_space target)
      -- a `usize` may have 32 bits here, unless the crate has #![targets("x86_64-linux")]
      -- no longer known: if-x-limit
      if-x-limit : { count : ℕ; branch :
      | inl way
        if-x-limit : { is : args.limit < in-Some.field-0.now; }
        count : { result : ℕ; is : count.result ≡ loop-x.count + 1; range : count.result < (address_space target); }
        count-is : if-x-limit.count ≡ count.result
      | inr way
        if-x-limit : { is : in-Some.field-0.now ≤ args.limit; }
        count-is : if-x-limit.count ≡ loop-x.count
      }
      ranges-if-x-limit : { count : if-x-limit.count < (address_space target); }
      -- no longer known: in-Some, ranges-x, if-x-limit, ranges-if-x-limit
      in-None : { is : next.result ≡ option-Option-make-None (RefValue ℕ); }
      drop-x-iterator : ⟦dropped self⟧ where self = borrow-next.new
    goal returns, line 30 : ⟦result ≡ specs.above limit readings.now⟧ where readings = args.readings, limit = args.limit, result = loop-x.count
    give those in proofs/Invariants.antt, like this:
      from RattleGenerated.Prelude use ThisTarget
      mod invariants ⦃this_target : ThisTarget⦄ where
      from Rattle.probe.crate.given use count_above-given
      abbrev pub count_above {𝓁} : count_above-given {𝓁, _}
      count_above = record { loop-x = ..; }
    if a goal is false, fix the code, its contract or an invariant
    otherwise answer each goal in proofs/, like this:
      from RattleGenerated.Prelude use ThisTarget
      mod proofs ⦃this_target : ThisTarget⦄ where
      from Rattle.probe.crate.needs use count_above-overflow_add-count-goal
      pub count_above-overflow_add-count {𝓁} : count_above-overflow_add-count-goal {𝓁}
      -- A tactic sees inside an `unfoldable` spec only with the line `unfolding NAME` here.
      count_above-overflow_add-count known = grind_qf
"""
LOOP_SOURCE = "".join("    // line %d\n" % n for n in range(1, 21)) + "fn count_above() {\n" + \
    "".join("    // line %d\n" % n for n in range(22, 27)) + "            count += 1;\n" + \
    "".join("    // line %d\n" % n for n in range(28, 30)) + "    count\n}\n"


class Page(JsonBase):
    def test_the_example_of_the_page_is_what_prove_prints_for_its_text(self):
        (source,), (text,), (example,) = fences("rattle"), fences("text"), fences("json")
        self.source(source)
        self.says(text)
        status, out, err = self.json()
        self.assertEqual(status, 101, err)
        self.assertEqual(lines_of(out), lines_of(example))

    def test_every_field_that_a_line_has_is_in_the_pages_table(self):
        page = PAGE.read_text(encoding="utf-8")
        (source,), (text,) = fences("rattle"), fences("text")
        self.source(source)
        self.says(text + "\nerror: another\n --> src/main.rt:2:3\n")
        goal, error, end = lines_of(self.json()[1])
        for line in (goal, error, end):
            for key in line:
                self.assertIn("`%s`" % key, page, "%s is not in the page" % key)
        for key in ("name", "text", "given", "purpose", "file", "line", "column"):
            self.assertIn("`%s`" % key, page)

    def test_a_line_is_one_object_that_is_plain_ascii_and_has_a_version(self):
        self.source(DOUBLE)
        self.says(OPEN)
        out = self.json()[1]
        self.assertTrue(out.isascii())
        for line in lines_of(out):
            self.assertEqual(line["version"], 1)
            self.assertIn(line["reason"], ("goal", "error", "prove-finished"))
        self.assertEqual([x["id"] for x in lines_of(out)[:-1]], [0, 1])


class Goals(JsonBase):
    def test_a_given_and_a_later_fact_of_the_same_name_are_both_kept(self):
        self.source(LOOP_SOURCE)
        self.says(LOOP)
        first, second, _ = lines_of(self.json()[1])
        names = [(f["name"], f["given"]) for f in first["facts"]]
        self.assertEqual(names.count(("loop-x", True)), 1)
        self.assertEqual(names.count(("loop-x", False)), 1)
        self.assertEqual([f["name"] for f in first["facts"] if f["given"]], ["loop-x"])
        self.assertEqual([f["name"] for f in second["facts"] if f["given"]], ["loop-x"])
        self.assertTrue(any("each loop's invariant is" in note for note in first["notes"]))
        self.assertEqual((first["name"], first["line"], first["column"]), ("overflow_add-count", 27, 13))
        self.assertEqual((second["name"], second["line"], second["column"]), ("returns", 30, 5))

    def test_a_goal_without_an_answer_is_open_and_gets_the_text_to_paste(self):
        self.source(DOUBLE)
        self.says(OPEN)
        first, second, end = lines_of(self.json()[1])
        self.assertEqual((first["status"], second["status"]), ("open", "open"))
        self.assertEqual((first["name"], second["name"]), ("overflow_add-result", "returns"))
        self.assertEqual(first["declaration"], "double")
        self.assertEqual(second["message"], "⟦result ≡ x + x⟧ where x = args.x, result = args.x + args.x")
        purposes = lambda goal: [p["purpose"] for p in goal["paste"]]
        self.assertEqual(purposes(first), ["default_tactic", "answer"])
        self.assertEqual(purposes(second), ["default_tactic"])  # only the first goal has its answer printed
        answer = first["paste"][1]
        self.assertEqual(answer["file"], "proofs/")
        self.assertTrue(answer["text"].startswith("from RattleGenerated.Prelude use ThisTarget\n"))
        self.assertTrue(answer["text"].endswith("double-overflow_add-result known = grind_qf\n"))
        self.assertEqual(first["paste"][0]["text"], "pub from Rattle.core.specs.Lemmas.Auto use auto as default_tactic\n")
        self.assertEqual(end["goals"], 2)

    def test_a_goal_that_a_tactic_refused_is_refused_and_one_that_it_gave_up_on_timed_out(self):
        self.source(DOUBLE)
        text = OPEN.replace("proofs/ doesn't answer", "its tactic doesn't prove")
        text = text.replace("(2 ^ 8)\n", "(2 ^ 8)\n      -- `grind_qf`: the goal does not follow.\n", 1)
        text = text.replace("result = args.x + args.x\n",
                            "result = args.x + args.x\n"
                            "      -- `omega` then went on past its bounds, and gave up: for that it has 9 steps in a call\n", 1)
        self.says(text)
        first, second, _ = lines_of(self.json()[1])
        self.assertEqual(first["status"], "refused")
        self.assertEqual(first["notes"], ["`grind_qf`: the goal does not follow."])
        self.assertEqual(second["status"], "timed_out")
        self.assertEqual(len(second["notes"]), 1)

    def test_the_place_is_the_line_of_the_goal_and_its_first_character_that_is_not_blank(self):
        self.source(DOUBLE)
        self.says(OPEN)
        first, second, _ = lines_of(self.json()[1])
        self.assertEqual((first["file"], first["line"], first["column"]), ("src/main.rt", 8, 4))  # a tab and two spaces
        self.assertEqual((second["line"], second["column"]), (9, 5))
        self.assertEqual(first["declaration_at"], {"line": 4, "column": 1})

    def test_a_goal_with_no_line_or_a_line_that_is_not_there_is_at_the_function(self):
        self.source(DOUBLE)
        self.says(OPEN.replace(", line 8 :", " :").replace(", line 9 :", ", line 99 :"))
        first, second, _ = lines_of(self.json()[1])
        self.assertEqual((first["line"], first["column"]), (4, 1))
        self.assertEqual((second["line"], second["column"]), (4, 1))

    def test_a_source_that_can_not_be_read_gives_the_place_of_the_compiler(self):
        self.says(OPEN.replace("src/main.rt:4:1", "src/other.rt:4:7"))
        first, _, _ = lines_of(self.json()[1])
        self.assertEqual((first["file"], first["line"], first["column"]), ("src/other.rt", 4, 7))

    def test_a_fact_is_what_is_printed_above_the_goal_and_not_yet_gone(self):
        self.source(DOUBLE)
        text = OPEN.replace(
            "    goal returns, line 9",
            "      -- no longer known: ranges, this-call\n      extra : { a : ℕ;\n        | inl way\n        b : ℕ; }\n"
            "    goal returns, line 9")
        self.says(text)
        first, second, _ = lines_of(self.json()[1])
        self.assertEqual([f["name"] for f in first["facts"]], ["this-call", "args", "requires", "ranges"])
        self.assertEqual([f["name"] for f in second["facts"]], ["args", "requires", "extra"])
        self.assertEqual(second["facts"][2]["text"], "{ a : ℕ;\n  | inl way\n  b : ℕ; }")
        self.assertEqual(first["facts"][0], {"name": "this-call", "text": "ThisCall", "given": False})

    def test_a_given_is_a_fact_that_says_so(self):
        self.source(DOUBLE)
        self.says(OPEN.replace("      this-call", "    given f : ℕ → ℕ\n      this-call", 1))
        first, _, _ = lines_of(self.json()[1])
        self.assertEqual(first["facts"][0], {"name": "f", "text": "ℕ → ℕ", "given": True})

    def test_the_path_of_the_copy_that_the_step_read_is_the_crates_own(self):
        self.source(DOUBLE, "crates/mid/src/main.rt")
        self.says(lambda command: OPEN.replace("src/main.rt", command[-1]))
        first, _, _ = lines_of(self.json()[1])
        self.assertEqual((first["file"], first["line"], first["column"]), ("crates/mid/src/main.rt", 8, 4))


class Other(JsonBase):
    def test_an_error_that_is_not_about_goals_is_a_line_with_the_whole_text(self):
        text = ("error: the function around this uses `std::fmt::printing::output::impl-Arguments::begin`, "
                "which may do any IO\n  --> src/main.rs:12:5\n   |\n12 |     println!(\"x\");\n   |     ^^^\n"
                "    mark the function `#[unconfined]`\n\nfound 1 error\n")
        self.says(text)
        status, out, err = self.json()
        error, end = lines_of(out)
        self.assertEqual((error["reason"], error["kind"], error["severity"], error["code"]), ("error", "error", "error", None))
        self.assertEqual((error["file"], error["line"], error["column"]), ("src/main.rs", 12, 5))
        self.assertTrue(error["message"].startswith("the function around this uses"))
        self.assertIn("mark the function `#[unconfined]`", error["rendered"])
        self.assertIn("found 1 error", err)  # not in a block: standard error
        self.assertEqual((end["errors"], end["goals"]), (1, 0))

    def test_a_warning_with_a_code_has_its_severity_and_code(self):
        self.says("warning[W1]: unused\n --> src/main.rs:1:2\n")
        error, _ = lines_of(self.json()[1])
        self.assertEqual((error["severity"], error["code"]), ("warning", "W1"))

    def test_the_text_is_not_printed_twice(self):
        self.source(DOUBLE)
        self.says(OPEN)
        status, out, err = self.json()
        self.assertNotIn("has goals that", err)
        status, out, err = self.prove(self.pkg)
        self.assertEqual(out, "")
        self.assertIn("has goals that proofs/ doesn't answer", err)  # without the flag, as it was


class Ending(JsonBase):
    def test_a_proof_ends_with_one_line_that_says_proved(self):
        status, out, err = self.json()
        self.assertEqual(status, 0, err)
        (end,) = lines_of(out)
        self.assertEqual(end, {"reason": "prove-finished", "version": 1, "verdict": "proved", "exit_status": 0,
                               "goals": 0, "errors": 0, "message": None})
        self.assertIn("Proved `mid`", err)  # the status lines stay where they were

    def test_a_proof_of_a_program_with_foreign_functions_says_that_it_rests_on_them(self):
        with mock.patch.object(cargo_rattle, "_foreign_assumed", lambda project, args: (["getpid", "write"], 0)):
            status, out, err = self.json()
            self.assertEqual(status, 0, err)
            (end,) = lines_of(out)
            self.assertEqual(end["verdict"], "proved")
            self.assertEqual(end["assumed"], ["getpid", "write"])
            status, out, err = self.prove(self.pkg)
        self.assertIn("proved up to assumptions: 2 foreign functions (getpid, write) are taken on trust", err)

    def test_a_proof_with_no_foreign_function_says_nothing_of_assumptions(self):
        status, out, err = self.json()
        self.assertNotIn("assumed", lines_of(out)[-1])
        self.assertNotIn("assumed_may_lack", lines_of(out)[-1])
        self.assertNotIn("up to assumptions", err)

    def test_a_macro_that_may_declare_a_foreign_function_leaves_the_list_open(self):
        main = next(p for p in self.pkg.rglob("*.r[st]") if "target" not in p.parts)
        text = main.read_text(encoding="utf-8")
        for macro, may in (("macro_rules! out { ($n:ident) => { unsafe extern \"C\" { fn $n() -> u32; } }; }\n", True),
                           ("wrap! { extern \"C\" { fn f() -> u32; } }\n", True),
                           ("macro_rules! one { () => { 1 }; }\n", False)):
            with self.subTest(macro):
                main.write_text(text + macro, encoding="utf-8")
                status, out, err = self.json()
                self.assertEqual(status, 0, err)
                self.assertEqual(lines_of(out)[-1].get("assumed_may_lack", False), may)
                self.assertEqual("may be too short" in err, may, err)

    def test_a_refusal_says_refused_and_the_status_of_the_command(self):
        self.says(OPEN)
        status, out, err = self.json()
        self.assertEqual(status, 101)
        self.assertEqual(lines_of(out)[-1]["verdict"], "refused")
        self.assertEqual(lines_of(out)[-1]["exit_status"], 101)
        self.assertIn("so nothing is proved", err)

    def test_a_command_that_cannot_start_says_failed_and_why(self):
        (self.kit / "KIT.json").unlink()
        status, out, err = self.json()
        self.assertEqual(status, 1)
        (end,) = lines_of(out)
        self.assertEqual((end["verdict"], end["exit_status"]), ("failed", 1))
        self.assertIn("no proof kit", end["message"])
        self.assertIn("no proof kit", err)

    def test_a_step_that_runs_too_long_says_timed_out_and_keeps_its_old_words(self):
        def late(command, cwd, env, what):
            raise cargo_rattle.StepTimedOut("the %s took more than 3600 seconds" % what)
        with mock.patch.object(cargo_rattle, "_prove_exec", late):
            status, out, err = self.json()
            plain = self.prove(self.pkg)
        (end,) = lines_of(out)
        self.assertEqual((end["verdict"], end["exit_status"]), ("timed_out", 1))
        self.assertIn("took more than 3600 seconds", end["message"])
        self.assertEqual(plain[0], 1)
        self.assertIn("cargo rattle: the interface of `mid` took more than 3600 seconds", plain[2])
        self.assertEqual(plain[1], "")

    def test_the_flag_has_two_values(self):
        status, out, err = self.prove(self.pkg, "--message-format", "xml")
        self.assertNotEqual(status, 0)
        self.assertIn("invalid choice", err)


class Controls(JsonBase):
    """Each plants a fault in the reader, and shows that the test above it would then fail."""

    def test_if_every_goal_were_refused_an_open_one_would_say_so(self):
        self.source(DOUBLE)
        self.says(OPEN)
        real = cargo_rattle.JsonReport.goal_lines

        def refused(self, block, function, how, goals):
            return real(self, block, function, "its tactic doesn't prove", goals)
        with mock.patch.object(cargo_rattle.JsonReport, "goal_lines", refused):
            first, _, _ = lines_of(self.json()[1])
        self.assertEqual(first["status"], "refused")

    def test_if_the_column_came_from_the_compiler_it_would_miss_the_goal(self):
        self.source(DOUBLE)
        self.says(OPEN)
        with mock.patch.object(cargo_rattle.JsonReport, "place",
                               lambda self, block, wanted=None: (block["place"][0], wanted or 1, 1)):
            first, _, _ = lines_of(self.json()[1])
        self.assertEqual(first["column"], 1)

    def test_if_no_longer_known_were_ignored_a_gone_fact_would_stay(self):
        self.source(DOUBLE)
        self.says(OPEN.replace("    goal returns", "      -- no longer known: ranges\n    goal returns"))
        real = cargo_rattle._parse_goals
        with mock.patch.object(cargo_rattle, "_parse_goals",
                               lambda body, name: real([ln for ln in body if "no longer known" not in ln], name)):
            _, second, _ = lines_of(self.json()[1])
        self.assertIn("ranges", [f["name"] for f in second["facts"]])

    def test_if_the_page_and_the_output_could_differ_the_example_test_would_see_it(self):
        (source,), (text,), (example,) = fences("rattle"), fences("text"), fences("json")
        self.source(source)
        self.says(text)
        with mock.patch.object(cargo_rattle, "PROVE_JSON_VERSION", 2):
            out = self.json()[1]
        self.assertNotEqual(lines_of(out), lines_of(example))


if __name__ == "__main__":
    unittest.main()
