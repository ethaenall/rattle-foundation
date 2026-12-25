"""stack/proof_controls.py: what it changes and what it leaves alone. No compiler is needed here.

What a proof says of a change is not tested here: that takes the package of a release.
"""
import importlib.util
import sys
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("proof_controls", TOP / "stack" / "proof_controls.py")
controls = importlib.util.module_from_spec(spec)
sys.modules["proof_controls"] = controls
spec.loader.exec_module(controls)


def changes(text, kind=None):
    """What each change makes of the text, as (kind, old, new). A whole body is only there if it is asked for."""
    return [(c.kind, text[c.start:c.end], c.new) for c in controls.Planter(text).all()
            if kind == c.kind or kind is None and c.kind != "panic"]


class Reading(unittest.TestCase):
    def test_a_contract_is_never_changed(self):
        text = """
            ghost { from Rattle.x.specs use f -- a comment's } and an it's
            };
            /// Doc: a < b.
            fn least(a: u8, b: Vec<u8>) -> u8
                requires io { a < 9 }
                ensures small { result ≤ a - 1 }
                ensures { (i : ℕ) → i < a → it's i ≡ 0 }
            {
                prove! { a < 9 };
                0
            }"""
        self.assertEqual(changes(text), [])

    def test_a_ghost_member_with_a_default_is_read(self):
        text = "trait T { ghost fits: { Self → Type 0 } = { λ _. a < b }; fn f(&self) -> bool { self.x < 1 } }"
        self.assertEqual([c[0] for c in changes(text)], ["index", "compare"])

    def test_tests_are_left_alone(self):
        text = "#[cfg(test)] mod tests { fn f() { x = 1; } } #[test] fn g() { x = 1; } fn h() { x = 1; }"
        self.assertEqual(changes(text), [("write", "x = 1;", "")])

    def test_each_function_has_its_type_and_its_promise(self):
        text = """impl<'a, T> Slice<'a, T> { fn a() ensures { ⊤ } { } fn b() { } }
            impl Clone for Key { fn clone(&self) -> Key { *self } } fn c() { }"""
        found = [(f.name, f.promise) for f in controls.functions(controls.read(text))]
        self.assertEqual(found, [("Slice<'a, T>::a", "own"), ("Slice<'a, T>::b", "none"),
                                 ("Clone for Key::clone", "trait"), ("c", "none")])

    def test_what_it_cannot_read_is_an_error(self):
        with self.assertRaises(controls.Unreadable):
            controls.read("fn f() { (] }")


class Planting(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(changes("fn f() { a.len() < b && c == d }", "compare"), [("compare", "<", ">"), ("compare", "==", "!=")])

    def test_types_are_no_comparison(self):
        self.assertEqual(changes("fn f() { let a: Vec<Vec<u8>> = g::<u8>(); }"), [])

    def test_index(self):
        self.assertEqual(changes("fn f() { a[i & 7] }"), [("index", "i & 7", "(i & 7) + 1")])
        self.assertEqual(changes("fn f() { a[0] }"), [("index", "0", "1")])
        self.assertEqual(changes("fn f() { for i in 0..n { } }"), [("index", "0", "1"), ("index", "n", "n - 1")])
        self.assertEqual(changes("fn f() { [0; 4] }"), [])

    def test_branch(self):
        self.assertEqual(changes("fn f() { if a { b } }"), [("branch", "a", "false && (a)")])
        self.assertEqual(changes("fn f() { if a { b } else { c } }"),
                         [("branch", "a", "false && (a)"), ("branch", "a", "true || (a)")])
        self.assertEqual(changes("fn f() { if let Some(a) = b { c } else { d } }"),
                         [("branch", "if let Some(a) = b { c } else { d }", "{ d }")])

    def test_an_arm_goes_only_if_another_takes_the_rest(self):
        self.assertEqual(changes("fn f() { match a { 1 => 2, _ => 3 } }"), [("branch", "1 => 2,", "")])
        self.assertEqual(changes("fn f() { match a { A => 2, B => 3 } }"), [])

    def test_swap(self):
        self.assertEqual(changes("fn f() { x + a.b - c * 2 }"), [("swap", "x + a.b - c * 2", "(c * 2) - (x + a.b)")])
        self.assertEqual(changes("fn f() { g(a, b + 1) }"), [("swap", "a, b + 1", "b + 1, a")])
        self.assertEqual(changes("fn f() { z[..n - m] }", "swap"), [("swap", "n - m", "m - n")])

    def test_write(self):
        self.assertEqual(changes("fn f() { let mut a = 1; a += b; v.push(a); assert!(a); g()?; a }"),
                         [("write", "a += b;", ""), ("write", "v.push(a);", ""), ("write", "g()?;", "")])

    def test_a_write_after_a_block_is_a_statement_of_its_own(self):
        self.assertEqual(changes("fn f() { loop { a = 1; } b = 2; }"), [("write", "a = 1;", ""), ("write", "b = 2;", "")])

    def test_one_change_at_a_time(self):
        text = "fn f() { a = 1; b = 2; }"
        self.assertEqual([controls.with_change(text, c) for c in controls.Planter(text).all() if c.kind != "panic"],
                         ["fn f() {  b = 2; }", "fn f() { a = 1;  }"])


    def test_panic_takes_the_whole_body_but_not_of_a_const_fn(self):
        text = "#[total] fn f() -> u8 ensures { ⊤ } { let a = 1; a } pub const fn g() -> u8 { 1 } const N: u8 = 1; fn h() { }"
        self.assertEqual(changes(text, "panic"), [("panic", "{ let a = 1; a }", "{ panic!() }"), ("panic", "{ }", "{ panic!() }")])


class Judging(unittest.TestCase):
    REFUSED = """error: `f` has goals that its tactic doesn't prove
  --> /w/src/lib.rt:4:1
   |
4  | pub fn f() -> u8
      args : { }
    goal panic-allowed, line 6 : ⊤ → ⊥
    goal other, line 7 : ⊥

found 1 error
"""

    def test_a_body_that_panics_is_judged_by_the_line_of_its_function(self):
        found = controls.judge_panics(self.REFUSED, [("/w/src/lib.rt", 4), ("/w/src/lib.rt", 9)])
        self.assertEqual(found, {("/w/src/lib.rt", 4): "panic-allowed, line 6 : ⊤ → ⊥", ("/w/src/lib.rt", 9): None})

    def test_a_proof_that_ends_early_judges_nothing(self):
        for text in ("error: missing field(s) of `f-given`: loop-i\n", self.REFUSED.replace("found 1 error", "found 2 errors")):
            with self.assertRaises(controls.Unreadable):
                controls.judge_panics(text, [("/w/src/lib.rt", 4)])

    def test_a_refusal_by_name_is_told_apart(self):
        by_name = "error: record `known` has no field `if-a-gt0`\n  --> proofs/Lib.antt:3:1\n"
        goal = "error: `omega`: the goal does not follow from what it read\n  --> proofs/Lib.antt:9:1\n"
        self.assertTrue(all(controls.BY_NAME.search(e) for e in controls.errors(by_name)))
        self.assertFalse(all(controls.BY_NAME.search(e) for e in controls.errors(by_name + goal)))
        self.assertEqual(len(controls.errors(by_name + goal)), 2)

    def test_the_table_counts_each_verdict(self):
        row = {"file": "a.rt", "line": 1, "function": "f", "promise": "own", "old": "<", "new": ">", "seconds": 1.0, "why": ""}
        rows = [dict(row, kind="compare", verdict=v) for v in controls.VERDICTS]
        self.assertIn("| all | 4 | 1 | 0 | 1 | 1 | 1 | 1.0 s |", controls.table(rows))


class EveryProvedCrate(unittest.TestCase):
    def test_the_proved_crates_of_the_stack_can_be_read(self):
        for folder in ("crypto", "http"):
            for build in sorted((TOP / "stack" / folder).rglob("BUILD.bazel")):
                crate = controls.Crate(build.parent)
                with self.subTest(crate.name):
                    self.assertTrue(controls.planted(crate, ["*"], [], controls.KINDS, ("own", "trait", "none")))


if __name__ == "__main__":
    unittest.main()
