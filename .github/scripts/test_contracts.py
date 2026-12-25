"""contracts.py shows what a change took away from a proof, and stays quiet when it took nothing.

Twenty weakenings are planted and must be risky rows; ten harmless edits must not be. The
files are small copies of our own shapes (a crate with `specs/`, contracts, a BUILD.bazel, a
second crate that cites the first one's spec).
"""
import os
import subprocess
import sys
import tempfile
import unittest

import contracts as c

LIB = """\
use x::specs;

#[total]
#[never_panics]
pub fn get(v: &Vec<u8>, i: usize) -> u8
    requires { i < length v.now }
    ensures { result ≡ at v.now i }
{
    v[i]
}

#[total]
pub fn seal(key: &[u8], buf: &mut Vec<u8>) -> Result<(), Error>
    requires { length buf.now ≤ specs.max }
    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
    ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }
{
    // the body
    helper(buf)
}

macro_rules! keep {
    ($name:ident) => {
        fn $name(x: u8) -> u8
            ensures { result ≡ x }
        { x }
    };
}

#[test]
fn seals_empty() {
    assert!(true);
}
"""

SPECS = """\
-- The longest message.
abbrev pub max : ℕ
max = 100

-- Whether a result is an Ok.
abbrev pub is_ok : {A B : Type 0} → Result A B → Bool
is_ok (Ok _) = true
is_ok (Err _) = false
"""

BUILD = """\
rattle_library(
    name = "x",
    srcs = glob(["src/**/*.rt"]),
    deps = ["//y"],
)

[
    program_test(
        name = name,
        status = 0,
    )
    for name in ["one", "two"]
]
"""

Y_LIB = """\
use x::seal;

pub fn within(n: usize) -> bool
    ensures { IsTrue result → n ≤ specs.limit }
{
    n <= 10
}
"""

Y_SPECS = """\
from Rattle.x.specs use max

abbrev pub limit : ℕ
limit = max + 1
"""

BASE = {
    "stack/x/src/lib.rt": LIB,
    "stack/x/src/other.rt": "pub fn nothing() {}\n",
    "stack/x/specs/Lib.antt": SPECS,
    "stack/x/BUILD.bazel": BUILD,
    "stack/y/src/lib.rt": Y_LIB,
    "stack/y/specs/Lib.antt": Y_SPECS,
    "stack/y/BUILD.bazel": 'rattle_library(name = "y", srcs = glob(["src/**/*.rt"]))\n',
    "README.md": "x\n",
}


class FakeSource:
    """The files of two sides as dictionaries, with the same methods as contracts.Source."""

    def __init__(self, base, head):
        self.base, self.head = base, head
        self.links = []

    def changed(self, base, head):
        out = []
        for path in sorted(set(self.base) | set(self.head)):
            if self.base.get(path) != self.head.get(path):
                out.append((path, "old:" + path if path in self.base else None, "new:" + path if path in self.head else None))
        return out

    def blobs(self, shas):
        out = {}
        for sha in shas:
            if sha:
                side, path = sha.split(":", 1)
                out[sha] = (self.base if side == "old" else self.head)[path]
                if out[sha] is not None and len(out[sha]) > c.MAX_BYTES:
                    out[sha] = None
        return out

    def grep(self, rev, words, glob, whole_word=True):
        if glob.endswith("BUILD.bazel"):
            return [p for p, t in sorted(self.base.items()) if p.endswith("BUILD.bazel") and any(w in t for w in words)]
        suffix = ".rt" if glob.endswith(".rt") else ".antt"
        return [p for p, t in sorted(self.head.items()) if p.endswith(suffix) and (suffix == ".rt" or "specs/" in p)
                and any(w in c.words_of(t) for w in words)]

    def read_many(self, rev, paths):
        return {p: self.head.get(p) for p in paths}


def edit(*changes):
    """A head from BASE with (path, old, new) replacements; `new` of None removes the file."""
    head = dict(BASE)
    for path, old, new in changes:
        if old is None:
            head[path] = new
        elif new is None:
            del head[path]
        else:
            assert old in head[path], (path, old)
            head[path] = head[path].replace(old, new)
    return head


def run(head, base=None):
    return c.analyze(FakeSource(base or BASE, head), "base", "head")


def kinds(rows):
    return [(r.tier, r.kind) for r in rows]


LIBP = "stack/x/src/lib.rt"
SPECP = "stack/x/specs/Lib.antt"
BUILDP = "stack/x/BUILD.bazel"

WEAKENINGS = {
    "ensures removed": ([(LIBP, "    ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }\n", "")], "ensures removed"),
    "conjunct dropped": ([(LIBP, " × (buf.new ≡ buf.old)", "")], "ensures removed"),
    "premise added": ([(LIBP, "length buf.old ≤ specs.max → specs.is_ok result ≡ true", "length buf.old ≤ specs.max → key ≡ key → specs.is_ok result ≡ true")], "weakened"),
    "ensures made trivial": ([(LIBP, "{ result ≡ at v.now i }", "{ ⊤ }")], "weakened"),
    "ensures replaced by a weaker one": ([(LIBP, "{ result ≡ at v.now i }", "{ result ≤ 255 }")], "ensures"),
    "requires added": ([(LIBP, "    requires { i < length v.now }\n", "    requires { i < length v.now }\n    requires { i ≡ 0 }\n")], "requires added"),
    "requires conjunct added": ([(LIBP, "requires { i < length v.now }", "requires { i < length v.now × i ≡ 0 }")], "requires added"),
    "clause split, one half dropped": ([(LIBP, """    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
""", """    ensures refused_a { specs.max < length buf.old → specs.is_ok result ≡ false }
""")], "ensures removed"),
    "clause renamed and weakened": ([(LIBP, "ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }", "ensures done { length buf.old ≤ specs.max → ⊤ }")], "ensures"),
    "total became partial": ([(LIBP, "#[total]\npub fn seal", "#[partial]\npub fn seal")], "mark added #[partial]"),
    "unconfined added": ([(LIBP, "#[total]\npub fn seal", "#[unconfined]\n#[total]\npub fn seal")], "mark added #[unconfined]"),
    "never_panics dropped": ([(LIBP, "#[never_panics]\n", "")], "mark dropped #[never_panics]"),
    "spec definition changed": ([(SPECP, "is_ok (Err _) = false", "is_ok (Err _) = true")], "spec definition changed"),
    "spec changed in another crate": ([(SPECP, "max = 100", "max = 100000")], "spec definition changed"),
    "proved = False": ([(BUILDP, 'name = "x",', 'name = "x",\n    proved = False,')], "proved = False"),
    "unproved module": ([(BUILDP, 'name = "x",', 'name = "x",\n    unproved = ["get"],')], "unproved grew"),
    "axioms allowed": ([(BUILDP, 'name = "x",', 'name = "x",\n    axioms = ["x"],')], "axioms grew"),
    "new axiom": ([(SPECP, "abbrev pub max", "axiom pub trust : max ≡ 100\n\nabbrev pub max")], "axiom added"),
    "test target taken out of a list": ([(BUILDP, '["one", "two"]', '["one"]')], "target taken out of a list"),
    "macro weakened": ([(LIBP, "ensures { result ≡ x }", "ensures { ⊤ }")], "macro lost or changed a clause"),
}

HARMLESS = {
    "reformatted clause": [(LIBP, "ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }",
                            "ensures sealed {\n        length buf.old   ≤ specs.max\n          → specs.is_ok result ≡ true\n    }")],
    "comment added": [(LIBP, "    // the body\n", "    // the body, now with a longer comment /* nested */ and ensures { ⊤ }\n")],
    "body changed": [(LIBP, "    helper(buf)\n", "    other(buf)\n    helper(buf)\n")],
    "clauses reordered": [(LIBP, """    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
    ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }
""", """    ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }
    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
""")],
    "label renamed": [(LIBP, "ensures sealed {", "ensures stored {")],
    "clause split in two, nothing lost": [(LIBP, """    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
""", """    ensures refused_a { specs.max < length buf.old → specs.is_ok result ≡ false }
    ensures refused_b { specs.max < length buf.old → buf.new ≡ buf.old }
""")],
    "spec comment and spacing": [(SPECP, "-- The longest message.", "-- The longest message, in bytes,\n-- as the RFC sets it."),
                                 (SPECP, "max = 100", "max   =   100")],
    "BUILD comment and attribute order": [(BUILDP, '    srcs = glob(["src/**/*.rt"]),\n    deps = ["//y"],', '    # what it needs\n    deps = ["//y"],\n    srcs = glob(["src/**/*.rt"]),')],
    "file outside every contract": [("README.md", "x\n", "y\n")],
    "function moved to another file": [(LIBP, """#[total]
#[never_panics]
pub fn get(v: &Vec<u8>, i: usize) -> u8
    requires { i < length v.now }
    ensures { result ≡ at v.now i }
{
    v[i]
}

""", ""), ("stack/x/src/other.rt", "pub fn nothing() {}\n", """pub fn nothing() {}

#[total]
#[never_panics]
pub fn get(v: &Vec<u8>, i: usize) -> u8
    requires { i < length v.now }
    ensures { result ≡ at v.now i }
{
    v[i]
}
""")],
}


class Planted(unittest.TestCase):
    def test_each_weakening_is_a_risky_row(self):
        self.assertEqual(len(WEAKENINGS), 20)
        for name, (changes, kind) in WEAKENINGS.items():
            rows = run(edit(*changes))
            risky = [r for r in rows if r.risky]
            self.assertTrue(risky, "%s: no risky row, got %s" % (name, kinds(rows)))
            self.assertTrue(any(kind in r.kind for r in risky), "%s: wanted %r in %s" % (name, kind, kinds(risky)))

    def test_each_harmless_edit_shows_nothing(self):
        self.assertEqual(len(HARMLESS), 10)
        for name, changes in HARMLESS.items():
            rows = run(edit(*changes))
            self.assertEqual(kinds(rows), [], name)

    def test_a_moved_function_is_not_a_removed_one(self):
        # the same function in another file of the crate carries the same promise
        rows = run(edit(*HARMLESS["function moved to another file"]))
        self.assertEqual(rows, [])


class Reading(unittest.TestCase):
    def test_a_new_ensures_is_the_last_and_does_not_fail(self):
        head = edit((LIBP, "    ensures { result ≡ at v.now i }\n", "    ensures { result ≡ at v.now i }\n    ensures extra { result ≤ 255 }\n"))
        rows = run(head)
        self.assertEqual(kinds(rows), [(c.ADDED, "ensures added")])
        self.assertEqual(c.unnamed(rows, ""), [])

    def test_a_stronger_ensures_is_a_note(self):
        head = edit((LIBP, "{ result ≡ at v.now i }", "{ result ≡ at v.now i × result ≤ 255 }"))
        self.assertEqual(kinds(run(head)), [(c.ADDED, "ensures added")])

    def test_a_premise_dropped_is_a_note_and_a_premise_added_is_weaker(self):
        head = edit((LIBP, "length buf.old ≤ specs.max → specs.is_ok result ≡ true", "specs.is_ok result ≡ true"))
        self.assertEqual([r.tier for r in run(head)], [c.NOTE])
        head = edit((LIBP, "length buf.old ≤ specs.max → specs.is_ok result ≡ true", "length buf.old ≤ specs.max → key ≡ key → specs.is_ok result ≡ true"))
        self.assertEqual([r.tier for r in run(head)], [c.WEAKER])

    def test_rows_are_sorted_riskiest_first(self):
        head = edit((LIBP, "    ensures { result ≡ at v.now i }\n", "    ensures { result ≡ at v.now i }\n    ensures extra { result ≤ 255 }\n"),
                    (BUILDP, 'name = "x",', 'name = "x",\n    proved = False,'),
                    (SPECP, "is_ok (Err _) = false", "is_ok (Err _) = true"))
        tiers = [r.tier for r in run(head)]
        self.assertEqual(tiers, sorted(tiers))
        self.assertEqual(tiers[0], c.WEAKER)
        self.assertEqual(tiers[-1], c.ADDED)

    def test_a_changed_spec_names_the_contracts_that_cite_it(self):
        rows = run(edit((SPECP, "is_ok (Err _) = false", "is_ok (Err _) = true")))
        row = [r for r in rows if r.kind == "spec definition changed"][0]
        self.assertEqual(row.tier, c.UNKNOWN)
        self.assertTrue(any(h.endswith(" seal") for h in row.cited), row.cited)

    def test_a_spec_in_another_crate_reaches_through_a_definition_there(self):
        rows = run(edit((SPECP, "max = 100", "max = 100000")))
        row = [r for r in rows if r.subject == "max"][0]
        self.assertTrue(any(h.endswith(" within") for h in row.cited), row.cited)
        self.assertTrue(any(h.endswith(" seal") for h in row.cited), row.cited)

    def test_an_allowed_axiom_with_another_statement_is_a_new_axiom(self):
        # BUILD.bazel allows an axiom by its name, so only this row shows that it now says something else
        proof = "stack/x/proofs/Trust.antt"
        base = {**BASE, proof: "axiom trust : max ≡ 100\n"}
        rows = run({**base, proof: "axiom trust : max ≡ 7\n"}, base)
        self.assertEqual(kinds(rows), [(c.WEAKER, "axiom changed")])
        rows = run({**base, proof: "-- why\naxiom  trust  :  max ≡ 100\n"}, base)
        self.assertEqual(kinds(rows), [])

    def test_an_axiom_named_as_one_of_another_crate_is_added(self):
        here, there = "stack/x/proofs/Trust.antt", "stack/y/proofs/Trust.antt"
        base = {**BASE, there: "axiom trust : max ≡ 100\n"}
        # the other file has to change too: only changed files are read
        rows = run({**base, there: "-- why\n" + base[there], here: base[there]}, base)
        self.assertEqual(kinds(rows), [(c.WEAKER, "axiom added")])

    def test_a_moved_axiom_shows_nothing_unless_it_says_something_else(self):
        here, there = "stack/x/proofs/Trust.antt", "stack/y/proofs/Trust.antt"
        base = {**BASE, there: "axiom trust : max ≡ 100\n"}
        self.assertEqual(kinds(run({**BASE, here: base[there]}, base)), [])
        rows = run({**BASE, here: "axiom trust : max ≡ 7\n"}, base)
        self.assertIn((c.WEAKER, "axiom added"), kinds(rows))

    def test_a_spec_nobody_cites_is_a_note(self):
        base = dict(BASE)
        base[SPECP] += "\nabbrev pub unused : ℕ\nunused = 1\n"
        head = dict(base)
        head[SPECP] = head[SPECP].replace("unused = 1", "unused = 2")
        rows = run(head, base)
        self.assertEqual(kinds(rows), [(c.NOTE, "spec definition changed")])

    def test_a_removed_function_and_a_removed_test_are_unknown(self):
        rows = run(edit((LIBP, "#[test]\nfn seals_empty() {\n    assert!(true);\n}\n", "")))
        self.assertEqual(kinds(rows), [(c.UNKNOWN, "test removed")])
        head = edit((LIBP, """#[total]
pub fn seal""", "pub fn unrelated() {}\n\npub fn seal"))
        self.assertEqual([r.kind for r in run(head)], ["mark dropped #[total]"])

    def test_a_deleted_file_is_unknown_not_a_flood_of_weakenings(self):
        head = {k: v for k, v in BASE.items() if not k.startswith("stack/x/")}
        rows = run(head)
        self.assertTrue([r for r in rows if r.path == LIBP])
        self.assertTrue(all(r.tier == c.UNKNOWN for r in rows if r.path == LIBP), kinds(rows))

    def test_a_new_function_with_a_weak_mark_is_a_note(self):
        head = edit((LIBP, "#[test]", "#[unconfined]\npub fn fresh() ensures { ⊤ } {}\n\n#[test]"))
        self.assertIn((c.NOTE, "function added with #[unconfined]"), kinds(run(head)))


class Reading2(unittest.TestCase):
    def test_a_renamed_test_is_not_a_removed_one(self):
        self.assertEqual(run(edit((LIBP, "fn seals_empty()", "fn seals_nothing()"))), [])

    def test_a_macro_that_gains_a_function_is_only_an_addition(self):
        head = edit((LIBP, "        { x }\n    };", "        { x }\n        fn $name_twice(x: u8) -> u8 ensures { result ≡ x } { x }\n    };"))
        self.assertEqual(kinds(run(head)), [(c.ADDED, "macro gained clauses")])

    def test_two_functions_of_one_name_in_two_files_are_two_functions(self):
        base = dict(BASE)
        base["stack/x/src/other.rt"] = "pub fn get(v: &Vec<u8>) ensures { result ≡ 1 } {}\n"
        head = dict(base)
        head["stack/x/src/third.rt"] = "pub fn get(v: &Vec<u8>) ensures { result ≡ 2 } {}\n"
        self.assertEqual([r.kind for r in run(head, base)], ["1 function with 1 clauses added"])

    def test_a_renamed_function_keeps_its_contract(self):
        head = edit((LIBP, "pub fn seal(", "pub fn seal_all("))
        self.assertEqual(run(head), [])

    def test_a_definition_added_inside_a_mod_leaves_the_mod_alone(self):
        base = dict(BASE)
        base[SPECP] = SPECS + "\nmod inner\n    abbrev pub one : ℕ\n    one = 1\n"
        head = dict(base)
        head[SPECP] = base[SPECP] + "\n    abbrev pub two : ℕ\n    two = 2\n"
        self.assertEqual(run(head, base), [])
        head[SPECP] = base[SPECP].replace("one = 1", "one = 5")
        self.assertEqual([r.subject for r in run(head, base)], ["one"])

    def test_a_new_unproved_test_target_is_a_note_and_a_new_unproved_library_is_not(self):
        extra = 'rattle_library(name = "z", proved = False)\n'
        head = edit((BUILDP, BUILD, BUILD + extra))
        self.assertEqual(kinds(run(head)), [(c.UNKNOWN, "target added with proved = False")])
        base = dict(BASE)
        head = dict(BASE)
        head["stack/x/tests/BUILD.bazel"] = extra
        self.assertEqual(kinds(run(head, base)), [(c.NOTE, "target added with proved = False")])


def with_files(**extra):
    base = dict(BASE)
    base.update({k.replace("__", "/").replace("_dot_", "."): v for k, v in extra.items()})
    return base


MODDED = with_files(stack__x__src__lib_dot_rt="mod aead;\n" + LIB, stack__x__src__aead_dot_rt="pub fn inner() ensures { ⊤ } {}\n")


class Evasions(unittest.TestCase):
    """Ways to lose a promise with no contract line removed. Each must be a risky row."""

    def risky(self, head, base=None):
        return [r for r in run(head, base) if r.risky]

    def test_a_name_that_callers_use_loses_its_contract_to_a_rename(self):
        head = edit((LIBP, "pub fn seal(", "pub fn seal_old("))
        head[LIBP] += "\npub fn seal(key: &[u8]) {}\n"
        rows = self.risky(head)
        self.assertTrue([r for r in rows if r.subject == "seal" and r.tier == c.WEAKER and "removed" in r.kind], kinds(rows))

    def test_a_module_taken_out_of_the_crate(self):
        head = dict(MODDED)
        head[LIBP] = head[LIBP].replace("mod aead;\n", "")
        self.assertEqual([r.kind for r in self.risky(head, MODDED)], ["module taken out of the crate"])

    def test_a_module_moved_to_another_file_of_the_crate_is_not_taken_out(self):
        head = dict(MODDED)
        head[LIBP] = head[LIBP].replace("mod aead;\n", "")
        head["stack/x/src/other.rt"] = "mod aead;\n" + head["stack/x/src/other.rt"]
        self.assertEqual(self.risky(head, MODDED), [])

    def test_a_file_taken_out_of_srcs(self):
        for new in ('glob(["src/a.rt"])', 'glob(["src/**/*.rt"], exclude = ["src/aead.rt"])', 'SRCS'):
            head = edit((BUILDP, 'glob(["src/**/*.rt"])', new))
            self.assertEqual([r.kind for r in self.risky(head)], ["srcs of a target changed"], new)
        head = edit((BUILDP, '    srcs = glob(["src/**/*.rt"]),\n', ""))
        self.assertEqual([r.kind for r in self.risky(head)], ["srcs of a target changed"])

    def test_srcs_that_lose_a_file_in_any_other_way(self):
        glob = 'glob(["src/**/*.rt"])'
        with_exclude = with_files(stack__x__BUILD_dot_bazel=BUILD.replace(glob, 'glob(["src/**/*.rt"], exclude = ["src/x.rt"])'))
        cases = [
            (with_exclude, '["src/x.rt"]', '["src/x.rt", "src/aead.rt"]'),
            (with_exclude, '"src/**/*.rt"', '"src/*.rt"'),
            (with_exclude, 'exclude = ["src/x.rt"]', 'exclude = ["src/x.rt"], allow_empty = True'),
        ]
        for base, old, new in cases:
            head = dict(base)
            head[BUILDP] = head[BUILDP].replace(old, new)
            self.assertEqual([r.kind for r in self.risky(head, base)], ["srcs of a target changed"], new)
        for new in ('select({"//a": glob(["src/**/*.rt"])})', glob + ' + glob(["more/*.rt"])',
                    '[f for f in glob(["src/**/*.rt"]) if f != "src/aead.rt"]', 'glob(["src/**/*.rt"], allow_empty = True)'):
            head = edit((BUILDP, glob, new))
            self.assertEqual([r.kind for r in self.risky(head)], ["srcs of a target changed"], new)

    def test_srcs_read_through_a_name_defined_elsewhere_in_the_file(self):
        base = with_files(stack__x__BUILD_dot_bazel='SRCS = glob(["src/**/*.rt"])\n\n' + BUILD.replace('glob(["src/**/*.rt"])', "SRCS"))
        head = dict(base)
        head[BUILDP] = head[BUILDP].replace('SRCS = glob(["src/**/*.rt"])', 'SRCS = glob(["src/a.rt"])')
        self.assertEqual([r.kind for r in self.risky(head, base)], ["srcs of a target changed"])
        head[BUILDP] = base[BUILDP].replace('SRCS = glob(["src/**/*.rt"])', 'SRCS = glob(["src/**/*.rt", "more/*.rt"])')
        self.assertEqual(self.risky(head, base), [])

    def test_srcs_that_only_grow_say_nothing(self):
        head = edit((BUILDP, 'glob(["src/**/*.rt"])', 'glob(["src/**/*.rt", "more/*.rt"])'))
        self.assertEqual(self.risky(head), [])

    def test_the_root_moved_to_another_file(self):
        base = with_files(stack__x__BUILD_dot_bazel=BUILD.replace('name = "x",', 'name = "x",\n    root = "src/lib.rt",'))
        head = dict(base)
        head[BUILDP] = head[BUILDP].replace('"src/lib.rt"', '"src/other.rt"')
        self.assertEqual([r.kind for r in self.risky(head, base)], ["root of a target changed"])

    def test_a_condition_that_switches_a_function_off(self):
        for mark in ("#[cfg(any())]", "#[cfg(feature = \"never\")]", "#[cfg_attr(never, total)]"):
            head = edit((LIBP, "#[total]\npub fn seal", mark + "\n#[total]\npub fn seal"))
            self.assertEqual([r.kind for r in self.risky(head)], ["condition added"], mark)

    def test_a_condition_on_a_whole_impl(self):
        base = with_files(stack__x__src__other_dot_rt="impl Seal {\n    pub fn open() ensures { ⊤ } {}\n}\n")
        head = dict(base)
        head["stack/x/src/other.rt"] = "#[cfg(any())]\n" + head["stack/x/src/other.rt"]
        self.assertEqual([r.kind for r in self.risky(head, base)], ["condition added"])

    def test_a_contract_moved_into_a_macro_is_a_removed_function(self):
        head = edit((LIBP, """#[total]
pub fn seal(key: &[u8], buf: &mut Vec<u8>) -> Result<(), Error>
    requires { length buf.now ≤ specs.max }
    ensures refused {
        specs.max < length buf.old →
            (specs.is_ok result ≡ false) × (buf.new ≡ buf.old)
    }
    ensures sealed { length buf.old ≤ specs.max → specs.is_ok result ≡ true }
{
    // the body
    helper(buf)
}
""", "make!(seal);\n"))
        self.assertIn("function removed (3 clauses)", [r.kind for r in self.risky(head)])

    def test_a_use_that_points_elsewhere(self):
        head = edit((LIBP, "use x::specs;", "pub use z::specs;"))
        self.assertEqual([r.kind for r in self.risky(head)], ["a name that a contract uses is bound to something else"])

    def test_a_glob_import_added(self):
        head = edit((LIBP, "use x::specs;", "use x::specs;\nuse z::*;"))
        self.assertEqual([r.kind for r in self.risky(head)], ["glob import changed"])

    def test_a_local_module_that_takes_the_name_a_contract_uses(self):
        head = edit((LIBP, "use x::specs;", "mod specs { pub const max: usize = 1; }"))
        self.assertEqual([r.kind for r in self.risky(head)], ["a name that a contract uses is bound to something else"])

    def test_use_lines_that_only_move_or_regroup_say_nothing(self):
        base = with_files(stack__x__src__lib_dot_rt="use x::{specs, other};\nuse a::b;\n" + LIB.split("\n", 1)[1])
        head = dict(base)
        head[LIBP] = head[LIBP].replace("use x::{specs, other};\nuse a::b;\n", "use a::b;\nuse x::other;\nuse x::specs;\n")
        self.assertEqual(run(head, base), [])

    def test_a_re_export_that_points_elsewhere_in_a_file_with_no_contract(self):
        base = with_files(stack__x__src__other_dot_rt="pub use a::seal;\npub use a::more;\n")
        head = dict(base)
        head["stack/x/src/other.rt"] = "pub use b::seal;\npub use a::more;\n"
        rows = self.risky(head, base)
        self.assertEqual([r.subject for r in rows], ["seal"])
        head["stack/x/src/other.rt"] = "pub use a::seal;\npub use a::more;\npub use c::fresh;\nuse d::private;\n"
        self.assertEqual(self.risky(head, base), [])

    def test_a_second_library_of_the_same_name(self):
        head = dict(BASE)
        head["stack/z/BUILD.bazel"] = 'rattle_library(name = "x", srcs = glob(["src/**/*.rt"]))\n'
        self.assertEqual([r.kind[:34] for r in self.risky(head)], ["a library named like an existing o"])

    def test_a_second_library_of_the_same_name_in_a_test_tree_is_a_note(self):
        head = dict(BASE)
        head["stack/x/tests/y/BUILD.bazel"] = 'rattle_library(name = "x", srcs = glob(["src/**/*.rt"]))\n'
        self.assertEqual([r.tier for r in run(head)], [c.NOTE])

    def test_a_new_library_with_a_new_name_is_quiet(self):
        head = dict(BASE)
        head["stack/z/BUILD.bazel"] = 'rattle_library(name = "z", srcs = glob(["src/**/*.rt"]))\n'
        self.assertEqual(self.risky(head), [])

    def test_a_spec_that_shadows_an_import(self):
        head = edit(("stack/y/specs/Lib.antt", "from Rattle.x.specs use max\n\n", "abbrev pub max : ℕ\nmax = 5\n\n"))
        self.assertIn("a spec definition now shadows an import", [r.kind for r in self.risky(head)])

    def test_a_spec_import_from_another_module(self):
        head = edit(("stack/y/specs/Lib.antt", "Rattle.x.specs use max", "Rattle.z.specs use max"))
        self.assertIn("a spec's import now comes from elsewhere", [r.kind for r in self.risky(head)])


class Hostile(unittest.TestCase):
    def test_deep_nesting_does_not_recurse(self):
        text = "fn f()\n    ensures { " + "(" * 200000 + ")" * 200000 + " }\n{}\n"
        head = edit(("stack/x/src/other.rt", "pub fn nothing() {}\n", text))
        rows = run(head)
        self.assertEqual(kinds(rows)[0][0], c.ADDED)

    def test_unterminated_things_do_not_hang_or_crash(self):
        for text in ('fn f() ensures { "never closed', "fn f() ensures { /* never", "fn f() ensures x {", "#[", "'", 'r##"x',
                     "macro_rules! m {", "impl", "fn", "fn f(", "\x00\x01\x02" * 1000, "{" * 100000):
            head = edit(("stack/x/src/other.rt", "pub fn nothing() {}\n", text))
            run(head)  # no exception

    def test_a_file_over_the_limit_is_reported_not_skipped(self):
        head = edit(("stack/x/src/other.rt", "pub fn nothing() {}\n", "// " + "x" * (c.MAX_BYTES + 1) + "\n"))
        rows = run(head)
        self.assertEqual(kinds(rows), [(c.UNKNOWN, "file too large to read")])

    def test_a_file_that_cannot_be_parsed_is_reported(self):
        original = c.parse_rt

        def broken(text):
            raise ValueError("odd")

        c.parse_rt = broken
        try:
            rows = run(edit((LIBP, "helper(buf)", "other(buf)")))
        finally:
            c.parse_rt = original
        self.assertTrue(rows and all(r.tier == c.UNKNOWN for r in rows))

    def test_odd_names_and_text_cannot_break_the_table(self):
        name = "a|b`c\n\x1b[31m\u202e<script>"
        head = edit((LIBP, "pub fn get(", "pub fn get(") )
        head["stack/x/src/odd.rt"] = "pub fn %s() ensures { ⊤ | `x` \u202e } {}\n" % "weird"
        rows = run(head)
        rows.append(c.Row(c.WEAKER, "k\n|`", "p/%s.rt" % name, name, 3, before=name * 30, after="\x00\u202e"))
        text = c.render(rows, rows)
        for line in text.splitlines():
            self.assertTrue(line == "" or line.startswith(("|", "#", "**", "Weaker", "Nothing")) or line[0].isdigit(), repr(line))
            self.assertNotIn("\x1b", line)
            self.assertNotIn("\u202e", line)
        body = [l for l in text.splitlines() if l.startswith("| weaker")]
        self.assertEqual(len(body), 1)
        self.assertEqual(body[0].count("|"), 7)
        self.assertFalse(text.startswith("::"))

    def test_printable_replaces_control_and_bidi_characters(self):
        self.assertEqual(c.printable("a\x00b\u202ec\n"), "a?b?c?")


class Naming(unittest.TestCase):
    ROW = c.Row(c.WEAKER, "ensures removed", "stack/x/src/lib.rs", "seal", 12)

    def test_no_section_means_unnamed(self):
        self.assertEqual(c.unnamed([self.ROW], "## What this changes\nseal\n"), [self.ROW])

    def test_a_section_that_names_the_function_passes(self):
        body = "## What this changes\nx\n\n## Contracts\nI dropped the old `sealed` clause of `seal` because ...\n\n## Checklist\n"
        self.assertEqual(c.unnamed([self.ROW], body), [])

    def test_the_file_or_the_folder_names_it_too(self):
        self.assertEqual(c.unnamed([self.ROW], "## Contracts\nEverything in stack/x/src is rewritten.\n"), [])
        self.assertEqual(c.unnamed([self.ROW], "## Contracts\nstack/x/src/lib.rs is rewritten.\n"), [])

    def test_a_name_inside_a_longer_word_does_not_count(self):
        self.assertEqual(c.unnamed([self.ROW], "## Contracts\nthe sealed box, reseal, seals\n"), [self.ROW])

    def test_the_template_comment_does_not_count(self):
        body = "## Contracts\n<!-- name each changed contract, e.g. seal -->\n\n## Soundness\n"
        self.assertEqual(c.unnamed([self.ROW], body), [self.ROW])

    def test_a_name_under_another_heading_does_not_count(self):
        self.assertEqual(c.unnamed([self.ROW], "## Contracts\nnothing\n\n## Soundness\nseal\n"), [self.ROW])

    def test_notes_and_additions_need_no_name(self):
        rows = [c.Row(c.NOTE, "x", "p", "s"), c.Row(c.ADDED, "y", "p", "t")]
        self.assertEqual(c.unnamed(rows, ""), [])

    def test_a_pull_request_that_changed_no_contract_prints_nothing(self):
        self.assertEqual(c.render([]), "")


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(["git", "-C", repo] + list(args), check=True, capture_output=True, env=env).stdout.decode()


class WithGit(unittest.TestCase):
    """The same comparison through real Git objects, and the exit status."""

    def make(self, head):
        repo = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, repo, True)
        git(repo, "init", "-q")
        for side in (BASE, head):
            for path, text in side.items():
                full = os.path.join(repo, *path.split("/"))
                os.makedirs(os.path.dirname(full), exist_ok=True)
                with open(full, "w", encoding="utf-8", newline="\n") as f:
                    f.write(text)
            for path in set(BASE) - set(side):
                os.remove(os.path.join(repo, *path.split("/")))
            git(repo, "add", "-A")
            git(repo, "commit", "-q", "-m", "c", "--allow-empty")
        return repo

    def run_main(self, repo, body=""):
        out = tempfile.NamedTemporaryFile("w", delete=False, suffix=".md")
        out.close()
        self.addCleanup(os.remove, out.name)
        bodyfile = out.name + ".body"
        with open(bodyfile, "w", encoding="utf-8") as f:
            f.write(body)
        self.addCleanup(os.remove, bodyfile)
        from io import StringIO
        from unittest import mock

        with mock.patch("sys.stdout", new=StringIO()) as stdout:
            code = c.main(["--repo", repo, "--base", "HEAD~1", "--head", "HEAD", "--body-file", bodyfile, "--summary", out.name])
        with open(out.name, encoding="utf-8") as f:
            return code, stdout.getvalue(), f.read()

    def test_a_weakening_fails_until_it_is_named(self):
        repo = self.make(edit((LIBP, "    ensures { result ≡ at v.now i }\n", "")))
        code, out, summary = self.run_main(repo)
        self.assertEqual(code, 1)
        self.assertIn("ensures removed", summary)
        self.assertIn("::error::", out)
        code, _, _ = self.run_main(repo, "## Contracts\n`get` no longer promises its result: it is replaced by a test.\n")
        self.assertEqual(code, 0)

    def test_a_change_with_no_contract_is_quiet(self):
        repo = self.make(edit(("README.md", "x\n", "y\n"), (LIBP, "helper(buf)", "other(buf)")))
        code, out, summary = self.run_main(repo)
        self.assertEqual((code, out, summary), (0, "", ""))

    def test_an_unknown_revision_is_an_error_not_a_pass(self):
        repo = self.make(edit())
        self.assertEqual(c.main(["--repo", repo, "--base", "nonesuch", "--head", "HEAD"]), 2)

    def test_the_git_layer_gives_the_same_rows_as_the_dictionaries(self):
        changes = WEAKENINGS["spec changed in another crate"][0]
        head = edit(*changes)
        repo = self.make(head)
        real = c.analyze(c.Source(repo), "HEAD~1", "HEAD")
        fake = run(head)
        self.assertEqual([(r.tier, r.kind, r.path, r.cited) for r in real], [(r.tier, r.kind, r.path, r.cited) for r in fake])

    def test_a_symbolic_link_is_not_read(self):
        repo = self.make(edit())
        link = os.path.join(repo, "stack", "x", "src", "link.rt")
        try:
            os.symlink("/etc/passwd", link)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "link")
        rows = c.analyze(c.Source(repo), "HEAD~1", "HEAD")
        self.assertEqual([(r.tier, r.kind, r.path, r.before, r.after) for r in rows],
                         [(c.UNKNOWN, "a link was added, changed or removed", "stack/x/src/link.rt", "", "")])

    def test_a_file_that_becomes_a_link_is_not_passed_over(self):
        repo = self.make(edit())
        path = os.path.join(repo, *LIBP.split("/"))
        os.unlink(path)
        try:
            os.symlink("other.rt", path)
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "link")
        rows = c.analyze(c.Source(repo), "HEAD~1", "HEAD")
        self.assertTrue(any(r.risky and r.path == LIBP for r in rows))


class EveryPromise(unittest.TestCase):
    """What a function, a type or a file promises in another form than `requires`, `ensures` and `always`."""

    def risky(self, old, new, path=LIBP):
        rows = run({path: new}, {path: old})
        return [(r.kind, r.subject) for r in rows if r.risky]

    def test_a_ghost_with_parameters_does_not_close_the_scopes_around_it(self):
        old = "mod m { struct A { x: u8, ghost inv<T>: { p } } struct C { ghost z: { q } } }"
        self.assertEqual(self.risky(old, old), [])
        rows = run({LIBP: "mod m { struct A { x: u8 } struct C { ghost z: { q } } }"}, {LIBP: old})
        self.assertEqual([r for r in rows if r.subject == "z"], [])

    def test_a_ghost_with_a_plain_value_is_compared_as_a_note(self):
        rows = run({LIBP: "trait T { ghost i = q; }"}, {LIBP: "trait T { ghost i = p; }"})
        self.assertEqual([r.kind for r in rows if r.subject == "i"], ["ghost changed"])

    def test_a_weakening_in_each_form_is_risky(self):
        long = " × ".join("a%d" % i for i in range(400))
        for old, new in (
                ("fn f() panics_only_if { x } ensures { y } {}", "fn f() panics_only_if { x } {}"),
                ("fn f() total_if { x } ensures { y } {}", "fn f() total_if { x } {}"),
                ("fn f() panics_only_if { x ≡ 1 } {}", "fn f() panics_only_if { ⊤ } {}"),
                ("fn f() panics_only_if { x } {}", "fn f() {}"),
                ("fn f() spec { λ run. x run } {}", "fn f() spec { λ run. y run } {}"),
                ("async fn f() canceled { x } {}", "async fn f() {}"),
                ("fn f(a: A<{ N }>) ensures { y } {}", "fn f(a: A<{ N }>) {}"),
                ("#![total]\nfn f() {}", "fn f() {}"),
                ("mod m {\n#![total]\nfn f() {}\n}", "mod m {\nfn f() {}\n}"),
                ("#![never_panics]\nghost { use x };\nfn f() {}", "ghost { use x };\nfn f() {}"),
                ("#[total] fn f() {}", "fn f() {}"),
                ("fn f() {}", "#[unconfined] fn f() {}"),
                ("struct S { a: u8, ghost invariant: { a < 5 } }", "struct S { a: u8, ghost invariant: { ⊤ } }"),
                ("struct S { a: u8, ghost invariant: { a < 5 } }", "struct S { a: u8 }"),
                ("trait T { ghost source: { Source Self } = { a }; }", "trait T { ghost source: { Source Self } = { b }; }"),
                ("trait T { ghost source: { Source Self } = { a }; }", "trait T { ghost source: { Source Self }; }"),
                ("impl T for S { ghost source: { X } = { a }; }", "impl T for S { ghost source: { X } = { b }; }"),
                ("struct S { ghost inv<T>: { a } }", "struct S { ghost inv<T>: { b } }"),
                ("struct S { ghost inv<F: Fn() -> u8>: { a } }", "struct S { ghost inv<F: Fn() -> u8>: { b } }"),
                ("trait T { ghost s: { X } = a; }", "trait T { ghost s: { X } = b; }"),
                ("fn f() ensures { %s } {}" % long, "fn f() ensures { %s } {}" % long[:-9])):
            with self.subTest(old[:60]):
                self.assertTrue(self.risky(old, new))

    def test_a_mark_or_a_ghost_does_not_leave_with_its_file(self):
        here, there = "stack/x/src/m1.rt", "stack/x/src/m2.rt"
        for old, new, why in (
                ({here: "#![total]\nfn f() {}\n"}, {there: "fn f() {}\n"}, "renamed, mark dropped"),
                ({here: "#![total]\nfn f() {}\n"}, {}, "deleted"),
                ({here: "struct S { a: u8, ghost inv: { a < 5 } }\n"}, {there: "struct S { a: u8 }\n"}, "renamed, ghost dropped"),
                ({here: "struct S { a: u8, ghost inv: { a < 5 } }\n"}, {}, "ghost deleted"),
                ({here: "struct S { a: u8, ghost inv: { a < 5 } }\n"}, {there: "struct S { a: u8, ghost inv: { true } }\n"}, "moved and changed")):
            with self.subTest(why):
                self.assertTrue([r for r in run({**BASE, **new}, {**BASE, **old}) if r.risky])

    def test_a_file_that_only_moves_says_nothing(self):
        here, there = "stack/x/src/m1.rt", "stack/x/src/m2.rt"
        for text in ("#![total]\nfn f() {}\n", "struct S { a: u8, ghost inv: { a < 5 } }\n"):
            with self.subTest(text[:20]):
                self.assertEqual([r for r in run({**BASE, there: text}, {**BASE, here: text}) if r.risky], [])

    def test_a_clause_under_another_name_is_a_row(self):
        for old, new in (("fn f() spec defaults { x }", "fn f() spec rows { x }"),
                         ("async fn f() canceled a { x }", "async fn f() canceled b { x }")):
            with self.subTest(old):
                self.assertTrue(self.risky(old + " {}", new + " {}"))

    def test_what_the_compiler_itself_reads_needs_no_citation(self):
        path = "stack/x/specs/Allows.antt"
        text = "abbrev pub allowances : List\nallowances = [ (\"a\", %s) ]\n"
        self.assertTrue(self.risky(text % "no_more", text % "everything", path))

    def test_the_words_of_clauses_in_other_places_say_nothing(self):
        for old, new in (
                ("fn f(spec: &S, always: u8) -> spec::A { spec }", "fn f(spec: &S, always: u8) -> spec::B { spec }"),
                ("#![total]\nfn f() { 1 }", "#![total]\nfn f() { 2 }"),
                ("struct S { a: u8, ghost invariant: { a < 5 } }", "struct S { b: u8, ghost invariant: { a < 5 } }")):
            with self.subTest(old[:60]):
                self.assertEqual(self.risky(old, new), [])


class SpecItems(unittest.TestCase):
    """A changed line of a spec belongs to the definition that it is part of: under another name nothing cites it."""

    def of(self, text, name):
        items = c.parse_antt(text)
        self.assertIn(name, items)
        return items[name][1]

    def test_an_unfolding_line_starts_no_definition(self):
        self.assertIn("10", self.of("pub Fine : ℕ → Type 0\nunfolding helper\nFine n = n < 10\n", "Fine"))

    def test_a_definition_with_no_keyword_is_an_item(self):
        for text in ("pub helper : ℕ\nhelper = 1\n\nunfolding helper\nFine : ℕ → Type 0\nFine n = n < 10\n",
                     "pub helper : ℕ\nhelper = 1\nFine {ℓ} : Type ℓ\nFine = 10\n",
                     "pub helper : ℕ\nhelper = 1\nmutual\n  Fine : ℕ → Type 0\n  Fine n = n < 10\n"):
            with self.subTest(text=text):
                self.assertIn("Fine", c.parse_antt(text))
                self.assertIn("10", self.of(text, "Fine"))
                self.assertNotIn("10", self.of(text, "helper"))

    def test_no_line_before_the_first_definition_is_lost(self):
        items = c.parse_antt("unfolding helper\nFine (n : ℕ) : Type 0\nFine n = n < 10\n")
        self.assertIn("10", [t for _, toks, _ in items.values() for t in toks])

    def test_a_marked_mutual_block_is_a_block_too(self):
        for marks in ("abbrev", "unfoldable", "unfoldable abbrev"):
            with self.subTest(marks):
                text = "%s mutual\n  even : ℕ → Bool\n  even n = true\n  odd : ℕ → Bool\n  odd n = false\n" % marks
                items = c.parse_antt(text)
                self.assertEqual(list(items), ["even", "odd"])
                for name in items:  # a mark that the block loses is a change of each of them
                    self.assertEqual(list(items[name][1][: len(marks.split()) + 1]), marks.split() + ["mutual"])

    def test_the_lines_of_a_mutual_block_are_its_definitions_not_the_one_before(self):
        text = "helper : ℕ\nhelper = 1\nmutual\n  unfolding f\n  even : ℕ\n  even = 2\n  odd : ℕ\n  odd = 3\n"
        self.assertEqual(self.of(text, "helper"), ("helper", ":", "ℕ", "helper", "=", "1"))
        for name in ("even", "odd"):
            self.assertIn("mutual unfolding f", " ".join(self.of(text, name)))

    def test_no_line_of_a_block_without_a_known_definition_is_lost(self):
        block = "abbrev mutual\n  f (n : ℕ) : ℕ\n  f n = 10\n"
        for text in (block, block + "helper : ℕ\nhelper = 1\n"):
            items = c.parse_antt(text)
            self.assertIn("mutual", items)
            self.assertIn("10", items["mutual"][1])
            self.assertEqual(items["mutual"][2], 1)
        self.assertIn("10", self.of("helper : ℕ\nhelper = 1\n" + block, "helper"))

    def test_level_names_written_in_several_words(self):
        for levels in ("{α β}", "{α (β ≥ 1)}"):
            with self.subTest(levels):
                text = "helper : ℕ\nhelper = 1\nFine %s : Type α\nFine = 10\n" % levels
                self.assertNotIn("10", self.of(text, "helper"))
                self.assertIn("10", self.of(text, "Fine"))

    def test_the_definitions_under_a_mod_header_of_several_lines(self):
        items = c.parse_antt("mod _ (a : A)\n    (b : B) where\n  Fine : ℕ\n  Fine = 10\n")
        self.assertIn("_::Fine", items)
        self.assertIn("10", items["_::Fine"][1])
        self.assertIn("B)", items["_"][1])

    def test_a_pattern_needs_no_pub(self):
        self.assertIn("10", self.of("helper : ℕ\nhelper = 1\npattern abbrev Fine : ℕ\nFine = 10\n", "Fine"))

    def test_a_set_of_lemmas_is_an_item_of_its_name(self):
        for head in ("ruleset", "pub ruleset", "pub instances"):
            with self.subTest(head):
                self.assertIn("(10)", self.of("helper : ℕ\nhelper = 1\n%s Fine = (10)\n" % head, "Fine"))

    def test_a_definition_named_like_a_mark(self):
        for name in ("instance", "private", "irreducible"):
            with self.subTest(name):
                self.assertIn(name, c.parse_antt("abbrev %s : ℕ\n" % name))


class OtherClauses(unittest.TestCase):
    """A `ghost` or `for` clause does not end the list of a function's clauses."""

    def kinds(self, between):
        text = "fn f(x: u64) -> u64\n    requires { x ≡ 0 }\n    %s\n    ensures { result ≡ x }\n{ x }\n" % between
        return [clause[0] for clause in c.parse_rt(text).fns["f"].clauses]

    def test_the_clauses_after_a_ghost_or_a_for_clause_are_read(self):
        self.assertEqual(self.kinds("ghost n: { ℕ }"), ["requires", "ghost", "ensures"])
        self.assertEqual(self.kinds('for "rax" { r }'), ["requires", "for", "ensures"])

    def test_a_ghost_clause_first_in_the_list(self):
        fn = c.parse_rt("fn f()\n    ghost n: { ℕ }\n    ensures { a }\n{ }\n").fns["f"]
        self.assertEqual([clause[0] for clause in fn.clauses], ["ghost", "ensures"])


if __name__ == "__main__":
    unittest.main()
