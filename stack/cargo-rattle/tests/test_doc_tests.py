# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Tests for the doc tests of `cargo rattle test`: the examples in `///` and `//!` comments.

Three layers. The reading of the source (which fences count, hidden lines, the wrapper, the
name of each test, nested modules) is pure and runs everywhere. The running (`ignore`,
`no_run`, `should_panic`, `compile_fail`, the summary, the exit status) uses a stand-in for
the compiler, a shell script named by `--compiler`, so it needs a POSIX shell. The last layer
runs the real compiler on a real package, and runs only when $RATTLE_COMPILER names a
compiler package (the folder with `rattle` and `std/`, see stack/rattle.sh).

Run: python3 -m unittest discover -s tests -v
"""

import os
import stat
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from test_cargo_rattle import _cwd, cargo_rattle, interface_package, run_cargo_rattle


def examples(source):
    """[(line, flags, code)] of every Rattle example in a source text."""
    found = []
    for block in cargo_rattle.scan_doc_comments(textwrap.dedent(source))[0]:
        found += cargo_rattle.fenced_examples(block)
    return found


class Fences(unittest.TestCase):
    def test_a_bare_fence_and_rust_and_rattle_are_examples(self):
        for info in ("", "rust", "rattle", "rust,edition2021", "{.rust}"):
            self.assertEqual(cargo_rattle.fence_flags(info), set(), info)

    def test_other_languages_are_not_examples(self):
        for info in ("text", "console", "antt", "python", "rust,notrust", "sh"):
            self.assertIsNone(cargo_rattle.fence_flags(info), info)

    def test_the_attributes_are_read_in_any_order_and_with_commas_or_spaces(self):
        self.assertEqual(cargo_rattle.fence_flags("should_panic,no_run"),
                         {"should_panic", "no_run"})
        self.assertEqual(cargo_rattle.fence_flags("rust compile_fail"), {"compile_fail"})
        self.assertEqual(cargo_rattle.fence_flags("ignore-windows"), {"ignore"})

    def test_only_fenced_code_is_an_example_and_its_line_is_the_fence(self):
        found = examples('''\
            /// Text.
            ///
            /// ```
            /// let a = 1;
            /// ```
            ///
            /// ```text
            /// not code
            /// ```
            ///
            /// ~~~rust,ignore
            /// let b = 2;
            /// ~~~
            pub fn f() {}
            ''')
        self.assertEqual([(line, flags) for line, flags, _ in found],
                         [(3, set()), (11, {"ignore"})])
        self.assertEqual(found[0][2], "let a = 1;\n")

    def test_a_longer_fence_holds_a_shorter_one(self):
        found = examples('''\
            /// ````
            /// ```
            /// still the example
            /// ````
            fn f() {}
            ''')
        self.assertEqual(found[0][2], "```\nstill the example\n")

    def test_hidden_lines_stay_in_the_code_and_two_hashes_make_one(self):
        found = examples('''\
            /// ```
            /// # let hidden = 1;
            /// #
            /// ## not hidden
            /// let shown = hidden;
            /// #[allow(unused)]
            /// ```
            fn f() {}
            ''')
        self.assertEqual(found[0][2], "let hidden = 1;\n\n# not hidden\nlet shown = hidden;\n"
                                      "#[allow(unused)]\n")

    def test_the_indent_that_all_lines_share_is_taken_away(self):
        found = examples('''\
            ///    ```
            ///    if true {
            ///        f();
            ///    }
            ///    ```
            fn f() {}
            ''')
        self.assertEqual(found[0][2], "if true {\n    f();\n}\n")


class Wrapper(unittest.TestCase):
    def test_a_body_goes_into_main(self):
        self.assertEqual(cargo_rattle.wrap_example("let a = 1;\n"), "fn main() {\nlet a = 1;\n}\n")

    def test_a_program_with_main_is_kept(self):
        code = "fn main() {\n    let a = 1;\n}\n"
        self.assertEqual(cargo_rattle.wrap_example(code), code)

    def test_inner_attributes_and_extern_crate_go_above_main(self):
        wrapped = cargo_rattle.wrap_example("#![allow(unused)]\nextern crate x;\nlet a = 1;\n")
        self.assertEqual(wrapped, "#![allow(unused)]\nextern crate x;\nfn main() {\nlet a = 1;\n}\n")


class Names(unittest.TestCase):
    def blocks(self, source):
        blocks, modules = cargo_rattle.scan_doc_comments(textwrap.dedent(source))
        return [(b.line, b.path) for b in blocks], modules

    def test_an_item_is_named_by_its_path(self):
        blocks, _ = self.blocks('''\
            //! The crate.
            /// A function.
            #[inline]
            pub fn add() {}
            /// A struct.
            pub struct Pair { /** x */ pub x: u32 }
            pub mod inner {
                //! The module.
                /// Deep.
                pub const fn twice() {}
                /// An impl.
                impl Pair {
                    /// A method.
                    pub fn new() {}
                }
                impl<T: Into<u8>> Trait for Wrapper<T> where T: Copy {
                    /// A method of a trait impl.
                    fn go() {}
                }
            }
            /// After the block.
            fn last() {}
            ''')
        self.assertEqual(blocks, [
            (1, ()), (2, ("add",)), (5, ("Pair",)), (8, ("inner",)), (9, ("inner", "twice")),
            (11, ("inner", "Pair")), (13, ("inner", "Pair", "new")),
            (17, ("inner", "Wrapper", "go")), (21, ("last",))])

    def test_braces_in_strings_and_comments_do_not_move_the_path(self):
        blocks, _ = self.blocks('''\
            pub mod a {
                fn f() { let s = "}"; let c = '}'; /* } */ } // }
                /// Still in a.
                fn g() {}
            }
            ''')
        self.assertEqual(blocks, [(3, ("a", "g"))])

    def test_a_module_declared_in_a_file_is_found(self):
        _, modules = self.blocks('''\
            mod one;
            pub mod two;
            mod inline {
                mod three;
            }
            ''')
        self.assertEqual(modules, [((), "one"), ((), "two"), (("inline",), "three")])

    def test_a_test_is_named_like_rustdoc_names_it(self):
        test = cargo_rattle.DocTest("c", "src/lib.rt", 5, ("inner", "twice"), set(), "")
        self.assertEqual(test.name, "src/lib.rt - inner::twice (line 5)")
        test = cargo_rattle.DocTest("c", "src/lib.rt", 1, (), set(), "")
        self.assertEqual(test.name, "src/lib.rt - (line 1)")


def write(folder, files):
    for name, text in files.items():
        path = Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")


MANIFEST = '{"name": "tiny", "version": "0.1.0", "crates": {"tiny": {"path": ".", "deps": ["std"]}}}'


class Collect(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.package = Path(self._dir.name).resolve() / "tiny"

    def test_examples_in_a_nested_module_file_are_found_with_their_path(self):
        write(self.package, {"Rattle.json": MANIFEST,
                             "src/lib.rt": "//! ```\n//! let a = 1;\n//! ```\npub mod outer;\n",
                             "src/outer.rt": "pub mod deep;\n/// ```\n/// let b = 2;\n/// ```\npub fn f() {}\n",
                             "src/outer/deep.rt": "/// ```\n/// let c = 3;\n/// ```\npub fn g() {}\n"})
        names = [t.name for t in cargo_rattle.collect_doc_tests(self.package)["tiny"]]
        self.assertEqual(names, ["src/lib.rt - (line 1)", "src/outer.rt - outer::f (line 2)",
                                 "src/outer/deep.rt - outer::deep::g (line 1)"])

    def test_a_module_line_that_leads_back_to_a_file_does_not_read_it_again(self):
        """The compiler refuses such a crate, but the examples are looked for before it runs."""
        example = "//! ```\n//! let a = 1;\n//! ```\n"
        cases = {"itself": {"src/lib.rt": example + "mod lib;\n"},
                 "a module that names itself": {"src/lib.rt": example + "mod outer;\n",
                                                "src/outer/mod.rt": example + "mod r#mod;\nmod mod;\n"},
                 "in an inline module": {"src/lib.rt": example + "mod lib;\nmod a {\n    mod b;\n}\n",
                                         "src/a/b.rt": example}}
        plain = cargo_rattle.scan_doc_comments
        for name, files in cases.items():
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                package = Path(tmp).resolve() / "tiny"
                write(package, {"Rattle.json": MANIFEST, **files})
                calls = []

                def scan(text):
                    calls.append(text)
                    self.assertLess(len(calls), 50, "the same files are read again and again")
                    return plain(text)

                with mock.patch.object(cargo_rattle, "scan_doc_comments", scan):
                    found = [t.file for t in cargo_rattle.collect_doc_tests(package)["tiny"]]
                self.assertEqual(sorted(found), sorted(files))

    def test_a_package_without_examples_has_no_tests(self):
        write(self.package, {"Rattle.json": MANIFEST,
                             "src/lib.rt": "/// No example here.\n/// ```text\n/// x\n/// ```\npub fn f() {}\n"})
        self.assertEqual(cargo_rattle.collect_doc_tests(self.package), {"tiny": []})

    def test_a_crate_without_a_library_root_is_left_out(self):
        write(self.package, {"Rattle.json": MANIFEST, "src/main.rt": "/// ```\n/// 1\n/// ```\nfn main() {}\n"})
        self.assertEqual(cargo_rattle.collect_doc_tests(self.package), {})


# The stand-in for `rattle build ... --output OUT ... app=EXAMPLE,...`. The example's text says
# what happens: `COMPILE_ERROR` fails the build, `PANIC` makes a program that ends with the status
# of a panic (132), `FAIL` one that ends with 1, `HANG` one that never ends. It records what it
# built in $FAKE_LOG.
FAKE_COMPILER = """#!/bin/sh
[ "$1" = build ] || exit 2
# A NUL after each argument and one more after each build.
printf '%s\\0' "$@" "" >> "$FAKE_LOG.args"
out=""; example=""
while [ $# -gt 0 ]; do
  case "$1" in
    --output) out="$2"; shift ;;
    app=*) example="${1#app=}"; example="${example%%,*}" ;;
  esac
  shift
done
echo "build $example" >> "$FAKE_LOG"
cat "$example" >> "$FAKE_LOG.src"
if grep -q COMPILE_ERROR "$example"; then echo "error: the stand-in refuses this"; exit 1; fi
status=0
grep -q PANIC "$example" && status=132
grep -q FAIL "$example" && status=1
printf '#!/bin/sh\\necho "run %s" >> "$FAKE_LOG"\\necho "output of the example"\\nexit %s\\n' "$example" "$status" > "$out"
chmod +x "$out"
"""


@unittest.skipIf(sys.platform == "win32", "the stand-in for the compiler is a shell script")
class Running(unittest.TestCase):
    def setUp(self):
        self.enterContext(interface_package())
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        base = Path(self._dir.name).resolve()
        self.package = base / "tiny"
        self.compiler = base / "compiler"
        (self.compiler / "std").mkdir(parents=True)
        for lib in ("core", "alloc", "std"):
            (self.compiler / "std" / (lib + ".rti")).write_text("")
        rattle = self.compiler / "rattle"
        rattle.write_text(FAKE_COMPILER)
        rattle.chmod(rattle.stat().st_mode | stat.S_IXUSR)
        self.log = base / "log"
        self.log.write_text("")
        os.environ["FAKE_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "FAKE_LOG", None)

    def lib(self, *examples):
        """A package whose docs hold these examples: (fence info, code) each."""
        text = "".join("/// ```%s\n/// %s\n/// ```\npub fn f%d() {}\n" % (info, code, i)
                       for i, (info, code) in enumerate(examples))
        write(self.package, {"Rattle.json": MANIFEST, "src/lib.rt": text})

    def run_doc(self, *argv):
        with _cwd(self.package):
            return run_cargo_rattle("test", "--doc", "--compiler", str(self.compiler), *argv)

    def calls(self):
        return self.log.read_text().splitlines()

    def test_an_example_is_built_and_run_and_reported(self):
        self.lib(("", "assert!(true);"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 0, out)
        self.assertIn("   Doc-tests tiny", out)
        self.assertIn("running 1 doc test\n", out)
        self.assertIn("test src/lib.rt - f0 (line 1) ... ok", out)
        self.assertIn("test result: ok. 1 passed; 0 failed; 0 ignored; 0 filtered out", out)
        self.assertEqual([c.split()[0] for c in self.calls()], ["build", "run"])

    def test_the_example_is_wrapped_in_main(self):
        self.lib(("", "let x = 1;"))
        self.run_doc()
        self.assertEqual(Path(str(self.log) + ".src").read_text(), "fn main() {\nlet x = 1;\n}\n")

    def test_a_failing_example_is_reported_with_its_output_and_exits_101(self):
        self.lib(("", "FAIL"), ("", "assert!(true);"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("test src/lib.rt - f0 (line 1) ... FAILED", out)
        self.assertIn("test src/lib.rt - f1 (line 5) ... ok", out)
        self.assertIn("---- src/lib.rt - f0 (line 1) stdout ----", out)
        self.assertIn("output of the example", out)
        self.assertIn("test result: FAILED. 1 passed; 1 failed; 0 ignored", out)

    def test_an_example_that_does_not_compile_fails_with_the_compiler_output(self):
        self.lib(("", "COMPILE_ERROR"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("the example did not compile", out)
        self.assertIn("error: the stand-in refuses this", out)

    def test_ignore_builds_nothing(self):
        self.lib(("ignore", "COMPILE_ERROR"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 0, out)
        self.assertIn("src/lib.rt - f0 (line 1) ... ignored", out)
        self.assertIn("0 passed; 0 failed; 1 ignored", out)
        self.assertEqual(self.calls(), [])

    def test_no_run_builds_and_never_runs(self):
        self.lib(("no_run", "FAIL"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 0, out)
        self.assertEqual([c.split()[0] for c in self.calls()], ["build"])

    def test_no_run_still_fails_when_the_example_does_not_compile(self):
        self.lib(("no_run", "COMPILE_ERROR"))
        self.assertEqual(self.run_doc()[0], 101)

    def test_should_panic_passes_on_a_panic_and_fails_on_anything_else(self):
        self.lib(("should_panic", "PANIC"), ("should_panic", "FAIL"), ("should_panic", "ok"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("f0 (line 1) ... ok", out)
        self.assertIn("f1 (line 5) ... FAILED", out)
        self.assertIn("f2 (line 9) ... FAILED", out)
        self.assertIn("did not panic as expected (status 1)", out)

    def test_a_panic_fails_an_ordinary_example(self):
        self.lib(("", "PANIC"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("the example panicked (status 132)", out)

    def test_compile_fail_needs_a_build_that_fails_and_never_runs(self):
        self.lib(("compile_fail", "COMPILE_ERROR"), ("compile_fail", "fine"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("f0 (line 1) ... ok", out)
        self.assertIn("f1 (line 5) ... FAILED", out)
        self.assertIn("marked `compile_fail`, and it compiled", out)
        self.assertNotIn("run", [c.split()[0] for c in self.calls()])

    def test_a_filter_keeps_the_tests_whose_name_has_it(self):
        self.lib(("", "assert!(true);"), ("", "assert!(true);"))
        code, out, _ = self.run_doc("f1")
        self.assertEqual(code, 0, out)
        self.assertIn("running 1 doc test", out)
        self.assertNotIn("f0", out)
        self.assertIn("1 passed; 0 failed; 0 ignored; 1 filtered out", out)

    def test_a_package_with_no_examples_says_so_and_needs_no_compiler(self):
        write(self.package, {"Rattle.json": MANIFEST, "src/lib.rt": "/// Plain.\npub fn f() {}\n"})
        with _cwd(self.package):
            code, out, _ = run_cargo_rattle("test", "--doc")
        self.assertEqual(code, 0)
        self.assertIn("no doc tests in", out)
        self.assertNotIn("Doc-tests", out)

    def test_examples_without_a_compiler_are_refused_and_nothing_is_said_to_pass(self):
        self.lib(("", "assert!(true);"))
        self.addCleanup(os.environ.update, dict(os.environ))
        os.environ.pop("RATTLE_COMPILER", None)
        with _cwd(self.package):
            code, out, err = run_cargo_rattle("test", "--doc")
        self.assertEqual(code, 1)
        self.assertIn("no compiler to run them", err)
        self.assertNotIn("passed", out)

    def test_a_folder_that_is_not_a_compiler_is_refused(self):
        self.lib(("", "assert!(true);"))
        with _cwd(self.package):
            code, _, err = run_cargo_rattle("test", "--doc", "--compiler", str(self.package))
        self.assertEqual(code, 1)
        self.assertIn("has no `rattle` and `std/std.rti`", err)

    def test_outside_a_package_it_refuses(self):
        with tempfile.TemporaryDirectory() as bare:
            with _cwd(Path(bare).resolve()):
                code, _, err = run_cargo_rattle("test", "--doc")
        self.assertEqual(code, 1)
        self.assertIn("no Rattle.json", err)

    def test_a_crate_that_needs_a_crate_from_elsewhere_is_refused(self):
        write(self.package, {"Rattle.json": '{"name": "tiny", "version": "0.1.0", "crates": '
                             '{"tiny": {"path": ".", "deps": ["std", "ascii"]}}}',
                             "src/lib.rt": "/// ```\n/// 1\n/// ```\nfn f() {}\n"})
        code, _, err = self.run_doc()
        self.assertEqual(code, 1)
        self.assertIn("depends on ascii", err)

    def test_the_other_crates_of_the_package_are_built_first(self):
        write(self.package, {
            "Rattle.json": '{"name": "tiny", "version": "0.1.0", "crates": {'
                           '"tiny": {"path": "tiny", "deps": ["std", "tiny_base"]},'
                           '"tiny_base": {"path": "base", "deps": ["std"]}}}',
            "tiny/src/lib.rt": "/// ```\n/// 1\n/// ```\nfn f() {}\n",
            "base/src/lib.rt": "/// ```\n/// 2\n/// ```\nfn g() {}\n"})
        with tempfile.TemporaryDirectory(prefix="doc examples Ω ") as temp, mock.patch.object(tempfile, "tempdir", temp):
            code, out, _ = self.run_doc()
        self.assertEqual(code, 0, out)
        self.assertIn("   Doc-tests tiny\n", out)
        self.assertIn("   Doc-tests tiny_base\n", out)
        builds = [build.split("\0") for build in self.log.with_name("log.args").read_text().split("\0\0")]
        tiny = "tiny=%s,core,alloc,std,tiny_base" % (self.package / "tiny/src/lib.rt")
        base = "tiny_base=%s,core,alloc,std" % (self.package / "base/src/lib.rt")
        matches = [args for args in builds if tiny in args]
        self.assertEqual(len(matches), 1)
        first = matches[0]
        self.assertIn(base, first)
        self.assertLess(first.index(base), first.index(tiny))
        output = Path(first[first.index("--output") + 1])
        self.assertRegex(output.name, r"^example\d+\.bin$")
        self.assertIn("app=%s,core,std,tiny,tiny_base" % output.with_suffix(".rt"), first)


class AfterTheTargets(unittest.TestCase):
    """The doc tests come after the Bazel tests, as in `cargo test`, and only if those passed."""

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name).resolve() / "tiny"
        write(self.root, {"MODULE.bazel": 'module(name = "tiny")\n', "Rattle.json": MANIFEST,
                          "src/lib.rt": "/// ```\n/// 1\n/// ```\nfn f() {}\n"})
        self._run_bazel = cargo_rattle.run_bazel
        self.addCleanup(setattr, cargo_rattle, "run_bazel", self._run_bazel)
        self.bazel_status = 0

        def fake(args, cwd, capture=False):
            if args[0] == "query":
                return 0, "//:t\n"
            if args[0] == "info":
                return 0, str(Path(self._dir.name) / "logs") + "\n"
            return self.bazel_status, ""
        cargo_rattle.run_bazel = fake
        log = Path(self._dir.name) / "logs" / "t" / "test.log"
        log.parent.mkdir(parents=True)
        log.write_text("1 passed, 0 failed\n")

    def test_without_a_compiler_the_run_is_refused_and_no_doc_leaves_them_out(self):
        self.addCleanup(os.environ.update, dict(os.environ))
        os.environ.pop("RATTLE_COMPILER", None)
        with _cwd(self.root):
            code, out, err = run_cargo_rattle("test")
            self.assertEqual(code, 1)
            self.assertIn("no compiler to run them", err)
            code, out, _ = run_cargo_rattle("test", "--no-doc")
        self.assertEqual(code, 0, out)
        self.assertNotIn("Doc-tests", out)

    def test_a_failed_target_stops_before_the_doc_tests(self):
        self.bazel_status = 3
        with _cwd(self.root):
            code, out, _ = run_cargo_rattle("test")
        self.assertEqual(code, 101)
        self.assertNotIn("Doc-tests", out)


REAL = os.environ.get("RATTLE_COMPILER")


@unittest.skipUnless(REAL and sys.platform.startswith("linux"),
                     "set RATTLE_COMPILER to a compiler package (rattle and std/) to run these")
class WithTheRealCompiler(unittest.TestCase):
    """Real builds and runs: every example is compiled by `rattle` and its program is run."""

    LIB = textwrap.dedent('''\
        //! The crate.
        //!
        //! ```
        //! assert_eq!(tiny::add(1, 2), 3);
        //! ```

        /// Adds.
        ///
        /// ```
        /// use tiny::add;
        /// # let hidden = 40;
        /// assert_eq!(add(hidden, 2), 42);
        /// ```
        ///
        /// ```should_panic
        /// assert_eq!(tiny::add(1, 1), 3);
        /// ```
        ///
        /// ```no_run
        /// loop {}
        /// ```
        ///
        /// ```ignore
        /// this is not even Rattle
        /// ```
        ///
        /// ```compile_fail
        /// let x: u32 = "text";
        /// ```
        ///
        /// ```text
        /// not code
        /// ```
        pub fn add(a: u32, b: u32) -> u32 {
            a + b
        }

        pub mod inner {
            /// ```
            /// assert_eq!(tiny::inner::twice(2), 4);
            /// ```
            pub fn twice(a: u32) -> u32 {
                a * 2
            }
        }
        ''')

    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.package = Path(self._dir.name).resolve() / "tiny"
        write(self.package, {"Rattle.json": MANIFEST})
        (self.package / "src").mkdir()
        (self.package / "src" / "lib.rt").write_text(self.LIB)

    def run_doc(self):
        with _cwd(self.package):
            return run_cargo_rattle("test", "--doc", "--compiler", REAL, "-j", "4")

    def test_each_example_is_built_and_run(self):
        code, out, err = self.run_doc()
        self.assertEqual(code, 0, out + err)
        self.assertIn("src/lib.rt - (line 3) ... ok", out)
        self.assertIn("src/lib.rt - add (line 9) ... ok", out)
        self.assertIn("src/lib.rt - add (line 15) ... ok", out)
        self.assertIn("src/lib.rt - add (line 19) ... ok", out)
        self.assertIn("src/lib.rt - add (line 23) ... ignored", out)
        self.assertIn("src/lib.rt - add (line 27) ... ok", out)
        self.assertIn("src/lib.rt - inner::twice (line 39) ... ok", out)
        self.assertIn("test result: ok. 6 passed; 0 failed; 1 ignored; 0 filtered out", out)

    def test_a_wrong_example_fails_and_exits_101(self):
        (self.package / "src" / "lib.rt").write_text(
            self.LIB.replace("assert_eq!(tiny::inner::twice(2), 4);",
                             "assert_eq!(tiny::inner::twice(2), 5);"))
        code, out, _ = self.run_doc()
        self.assertEqual(code, 101)
        self.assertIn("src/lib.rt - inner::twice (line 39) ... FAILED", out)
        self.assertIn("test result: FAILED. 5 passed; 1 failed; 1 ignored", out)


if __name__ == "__main__":
    unittest.main()
