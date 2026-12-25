# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of library.py: python3 -B tools/contracts/test_library.py"""

import contextlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import library  # noqa: E402

CORE = """
//! pub fn in_a_comment() -> u8 { 1 }
pub mod iter;
pub mod list;
mod hidden;
mod private;
pub mod intrinsics;
pub mod lang;
mod macros;
pub use hidden::shown;
pub use private::{Named, inner as renamed};

pub mod prelude {
    pub use crate::iter::Iterator;
}
"""

ITER = """
pub trait Iterator<level l> logic l {
    type Item;
    ghost next_gives: { Self → Option Self-Item → Self → Type l } = { λ _ _ _. Unit {l} };
    ghost laws: { Self → Type 0 };

    fn next(&mut self) -> Option<Self::Item>
        ensures { next_gives self.old result self.new };
    fn size_hint(&self) -> (usize, Option<usize>) { (0, None) }
    final fn by_ref(&mut self) -> &mut Self ensures { result ≡ self } { self }
}

pub struct Said<T> { item: T }
pub struct Silent<T>(T);

impl<T: Copy> Iterator for Said<T> {
    type Item = T;
    ghost next_gives = { specs.iter.Gives };
    fn next(&mut self) -> Option<T> total_if { ⊤ } { None }
}
impl<T, F: Fn(u8) -> T> Iterator for Silent<T> where T: Copy {
    type Item = T;
    fn next(&mut self) -> Option<T> { let _ = "fn in_a_string() -> u8 {"; fn in_a_body() -> u8 { 1 } None }
}
impl<T> Drop for Silent<T> { fn drop(&mut self) {} }
"""

LIST = """
use super::private::Secret;
pub struct List<T> { items: T }
struct Own;

impl<T: Drop> List<T> {
    pub const fn len(&self) -> usize ensures { result ≡ length self.now } { 0 }
    pub fn old_only(&mut self) -> usize
        requires { 0 < length self.old }
        ensures same { length self.old ≡ 1 }
    { 0 }
    pub fn both(&mut self, other: &mut List<T>, by: &'a mut u8) -> (u8, u8)
        where T: Copy,
        total_if { ⊤ }
        ensures { result.0 ≡ 1 × self.new ≡ self.old }
        ensures kept { other.new ≡ other.old }
    { (1, 1) }
    pub fn under_a_binder(self) -> u8 ensures { $at usize_bits λ bits _. result ≡ specs.int.wrapped bits self } { 1 }
    pub fn a_field(self) -> u8 ensures { self.result ≡ 1 } { 1 }
    pub fn raw(&self) -> *const T ghost m: { specs.Model } ensures* { specs.fact (result-model ≡ m) } { x }
    pub fn rows(self) -> *mut T spec rows { specs.fields.Reads 0 self-source.name result-source.name } { x }
    pub fn logs(&self) -> usize always io { specs.Follows io.log } ensures io { specs.Opens result } { 3 }
    pub fn clear(&mut self) { }
    pub fn never(self) -> ! { loop {} }
    pub fn nothing(&self) -> () { }
    pub fn makes(&self) -> Secret { Secret }
    pub(crate) fn inside(&self) -> usize { 3 }
    fn own(&self) -> usize { 3 }
    #[test] pub fn a_test() -> u8 { 1 }
    pub unsafe extern "C" fn c(&self) -> u8 { 1 }
}
impl Own { pub fn of_a_private_type() -> u8 { 1 } }
impl List<u8> { pub fn sum(&self) -> u8 { 1 } }
pub fn free(x: &mut u8) ensures { x.new ≡ x.old } { }
pub fn pinned(x: Pin<&mut u8>, y: &u8) { }
#[cfg(test)]
mod tests { pub fn in_tests() -> u8 { 1 } }
"""

OTHERS = {
    "hidden.rt": "pub fn shown() -> u8 { 1 }\npub fn not_shown() -> u8 { 1 }",
    "private.rt": """
pub struct Named;
impl Named { pub fn get(&self) -> u8 { 1 } }
pub struct Secret;
impl Secret { pub fn told(&self) -> u8 { 1 } }
pub struct Unnamed;
impl Unnamed { pub fn lost(&self) -> u8 { 1 } }
pub fn inner() -> u8 { 1 }
""",
    "intrinsics.rt": "pub fn add(x: u8) -> u8;",
    "lang.rt": "pub mod rust;",
    "lang/rust.rt": "pub fn loose() -> bool { true }",
    "macros.rt": """
macro_rules! numbers {
    ($($T:ident, $most:literal;)*) => {$(
        impl $T {
            pub fn most(self) -> $T { $most }
            pub fn least(self) -> $T ensures { result ≡ 0 } { 0 }
        }
    )*};
    (one $name:ident) => { pub fn $name() -> u8 { 1 } };
}
numbers! { u8, 255; }
""",
}


def make(folder, files):
    for name, text in files.items():
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        files = {"core/src/lib.rt": CORE, "core/src/iter.rt": ITER, "core/src/list.rt": LIST}
        files.update({"core/src/" + name: text for name, text in OTHERS.items()})
        files["alloc/src/lib.rt"] = "use core::iter::Iterator;\npub struct Boxes;\nimpl Iterator for Boxes { type Item = u8; fn next(&mut self) -> Option<u8> { None } }"
        make(cls.folder.name, files)
        cls.rows = library.survey(cls.folder.name)
        cls.lacks = {row.path: row.lacks for row in cls.rows}

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def lacks_of(self, name):
        return self.lacks["core::list::<List<T>>::" + name]

    def test_a_result_that_no_clause_names(self):
        self.assertEqual(self.lacks_of("len"), [])
        self.assertEqual(self.lacks_of("a_field"), ["result"])
        self.assertEqual(self.lacks_of("c"), ["result"])

    def test_a_changed_parameter_that_no_clause_names(self):
        self.assertEqual(self.lacks_of("clear"), ["self"])
        self.assertEqual(self.lacks_of("both"), ["by"])
        self.assertEqual(self.lacks["core::list::free"], [])
        self.assertEqual(self.lacks["core::iter::Iterator::by_ref"], [])

    def test_what_a_parameter_was_is_no_output(self):
        self.assertEqual(self.lacks_of("old_only"), ["result", "self"])

    def test_a_name_after_a_binder_counts_and_a_field_does_not(self):
        self.assertEqual(self.lacks_of("under_a_binder"), [])
        self.assertEqual(self.lacks_of("a_field"), ["result"])

    def test_raw_and_io_clauses_count(self):
        self.assertEqual([self.lacks_of(n) for n in ("raw", "rows", "logs")], [[], [], []])

    def test_a_function_that_gives_nothing_back_is_not_asked(self):
        for name in ("never", "nothing"):
            row = next(r for r in self.rows if r.path.endswith("::" + name))
            self.assertEqual((row.said, library.state([row])), ({}, "-"))

    def test_only_what_can_be_called_from_outside(self):
        names = {row.name for row in self.rows}
        self.assertTrue({"shown", "inner", "get", "told", "sum"} <= names)
        out = {"inside", "own", "of_a_private_type", "not_shown", "lost", "a_test", "in_tests", "in_a_comment", "in_a_string", "in_a_body"}
        self.assertEqual(names & out, set())

    def test_intrinsics_and_loose_comparisons_are_left_out(self):
        self.assertEqual({row.name for row in self.rows} & {"add", "loose"}, set())

    def test_what_a_macro_writes_is_listed_once(self):
        self.assertEqual(self.lacks["core::macros::numbers!::<$T>::most"], ["result"])
        self.assertEqual(self.lacks["core::macros::numbers!::<$T>::least"], [])
        self.assertEqual(self.lacks["core::macros::numbers!::$name"], ["result"])

    def test_an_impl_is_silent_where_it_leaves_a_ghost_member_empty(self):
        silent = [path for path in self.lacks if " as " in path]
        self.assertEqual(silent, ["alloc::<Boxes as Iterator>::next", "core::iter::<Silent<T> as Iterator>::next"])
        self.assertEqual(self.lacks["core::iter::Iterator::size_hint"], ["result"])
        self.assertEqual(self.lacks["core::iter::Iterator::next"], [])

    def test_a_row_says_where_the_function_is(self):
        row = next(r for r in self.rows if r.name == "clear").as_dict()
        line = LIST[: LIST.index("pub fn clear")].count("\n") + 1
        self.assertEqual((row["file"], row["line"], row["says"], row["unsaid"]), ("rattle/library/core/src/list.rt", line, "none", ["self"]))

    def test_a_module_is_all_some_or_none(self):
        text = library.table(self.rows)
        self.assertIn("| `core::list` | some |", text)
        self.assertIn("| `core::hidden` | none |", text)

    def run_with(self, lines, *words):
        """What a run with this list returns and prints, and the list after it."""
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()) as out:
            paths = {"SILENT": os.path.join(folder, "silent.txt"), "TABLE": os.path.join(folder, "LIBRARY.md")}
            with mock.patch.multiple(library, **paths):
                if lines is not None:
                    library.write(paths["SILENT"], "# a comment\n" + "".join(line + "\n" for line in lines))
                return library.main(["--root", self.folder.name, *words]), out.getvalue(), library.read_list()

    def test_a_new_silent_function_fails_and_is_told_what_to_do(self):
        listed = library.silent_lines(self.rows)
        self.assertEqual(self.run_with(listed, "--check")[0], 0)
        code, out, _ = self.run_with(listed[1:], "--check")
        self.assertEqual(code, 1)
        first = out.splitlines()[0]
        self.assertTrue(first.startswith("rattle/library/alloc/src/lib.rt:3: no `ensures` of `alloc::<Boxes as Iterator>::next` speaks of `result` or `self`, so write one"))
        self.assertIn(library.EXAMPLE, first)
        self.assertTrue(first.endswith("`alloc::<Boxes as Iterator>::next: result, self  # WHY`"))

    def test_the_line_that_the_message_gives_is_taken(self):
        listed = library.silent_lines(self.rows)
        self.assertEqual(self.run_with([listed[0] + "  # a program of its own: it says why"] + listed[1:], "--check")[0], 0)

    def test_a_line_that_is_no_longer_true_is_only_a_note(self):
        gone = "core::list::<List<T>>::len: result  # once"
        code, out, _ = self.run_with(library.silent_lines(self.rows) + [gone], "--check")
        self.assertEqual(code, 0)
        self.assertIn("note: ", out)
        self.assertIn(gone, out)

    def test_a_listed_function_may_not_lose_more(self):
        listed = [line.replace("old_only: result, self", "old_only: self") for line in library.silent_lines(self.rows)]
        code, out, _ = self.run_with(listed, "--check")
        self.assertEqual(code, 1)
        self.assertIn("`core::list::<List<T>>::old_only` speaks of `result`, so", out)

    def test_write_shortens_the_list_and_never_adds_to_it(self):
        silent = library.silent_lines(self.rows)
        listed = ["core::list::<List<T>>::len: result", silent[2] + "  # kept", silent[1].replace(": ", ": len, "), silent[0]]
        self.assertEqual(self.run_with(listed, "--write")[2], [silent[0], silent[1], silent[2] + "  # kept"])
        self.assertEqual(self.run_with(None, "--write")[2], silent)

    def test_calls_are_counted_by_owner_and_by_name(self):
        with tempfile.TemporaryDirectory() as programs:
            make(programs, {"a.rs": 'fn main() { l.clear(); List::clear(&mut l); // l.clear()\n let s = "l.clear()"; }', "b.txt": "l.clear()"})
            ranked = library.ranked(self.rows, [programs])
        self.assertEqual((ranked[0][0], ranked[0][1].name), (2, "clear"))

    def test_a_link_that_is_kept_as_text_is_followed(self):
        with tempfile.TemporaryDirectory() as folder:
            make(folder, {"core/src/lib.rt": "pub mod a;", "core/src/a.rt": "../../other/a.rt", "other/a.rt": "pub fn one() -> u8 { 1 }"})
            self.assertEqual([row.path for row in library.survey(folder)], ["core::a::one"])


if __name__ == "__main__":
    unittest.main()
