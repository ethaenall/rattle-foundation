# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""stack_scope.py: a pull request runs the stack controls its change can break, and no fewer."""
import sys
import unittest
from pathlib import Path

import stack_scope as S

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
TEST_SH = '''CRATES=(
  "log:rattle_log:"
  "http:rattle_http:rattle_log"
  "ws:rattle_ws:rattle_http"
  "server:rattle_server:rattle_ws,rattle_log"
  "tls:rattle_tls:"
  "docs:rattle_docs:"
)
'''
GRAPH = S.crates(TEST_SH)
PER = {"log": 10, "http": 20, "ws": 10, "server": 40, "tls": 20}
EACH = 20  # controls a part takes in these tests


class Graph(unittest.TestCase):
    def test_crates_maps_folders_to_dependency_folders(self):
        self.assertEqual(GRAPH, {"log": set(), "http": {"log"}, "ws": {"http"},
                                 "server": {"ws", "log"}, "tls": set(), "docs": set()})

    def test_the_real_test_sh_holds_every_crate_with_controls(self):
        graph = S.crates((ROOT / "stack/test.sh").read_text(encoding="utf-8"))
        self.assertGreater(len(graph), 20)
        for folder, deps in graph.items():
            self.assertLessEqual(deps, set(graph), folder)
        self.assertLessEqual(set(S.counts(S.load_controls(ROOT / "stack/controls.py"))), set(graph))


class Scope(unittest.TestCase):
    def test_a_crate_change_reaches_every_crate_built_on_it(self):
        self.assertEqual(S.scope(["stack/log/src/lib.rs"], GRAPH), {"log", "http", "ws", "server"})
        self.assertEqual(S.scope(["stack/http/src/lib.rs"], GRAPH), {"http", "ws", "server"})

    def test_a_leaf_change_stays_in_its_crate(self):
        self.assertEqual(S.scope(["stack/server/src/a.rs", "stack/tls/tests/t.rs"], GRAPH), {"server", "tls"})

    def test_files_outside_stack_reach_nothing(self):
        self.assertEqual(S.scope(["antt/src/lib.rs", "README.md"], GRAPH), set())

    def test_shared_files_and_the_runner_run_everything(self):
        for f in ("stack/test.sh", "stack/controls.py", "stack/README.md", "stack/assets/x.css",
                  ".github/workflows/ci.yml", "tools/ci/stack_scope.py"):
            self.assertIsNone(S.scope(["stack/log/src/lib.rs", f], GRAPH), f)

    def test_every_real_control_is_in_scope_when_its_planted_file_changes(self):
        # A control may plant its bug in a crate its tests' crate depends on;
        # the dependents rule must still pick it.
        graph = S.crates((ROOT / "stack/test.sh").read_text(encoding="utf-8"))
        for control in S.load_controls(ROOT / "stack/controls.py"):
            self.assertIn(control[0], S.scope(["stack/" + control[1]], graph), control[:2])


CONTROLS = [("http", "http/src/lib.rs", "a", "b", "t"), ("server", "http/src/lib.rs", "a", "b", "t"), ("tls", "tls/src/lib.rs", "a", "b", "t")]


class Quiet(unittest.TestCase):
    """A folder of stack/ that test.sh does not build and no control plants a bug in runs no stack job."""
    PLANTED = S.planted(CONTROLS)
    INCLUDED = {"stack/cargo-rattle/PROVE-JSON.md"}

    def quiet(self, path, test_sh=TEST_SH, included=INCLUDED):
        return S.quiet(path, GRAPH, self.PLANTED, test_sh, included)

    def test_a_program_outside_the_crates_is_quiet(self):
        self.assertTrue(self.quiet("stack/cargo-rattle/cargo-rattle"))
        self.assertTrue(self.quiet("stack/cargo-rattle/tests/test_prove.py"))
        self.assertTrue(self.quiet("stack/cargo-rattle/README.md"))

    def test_a_new_folder_is_not_quiet_by_itself(self):
        # nothing builds it, no control plants a bug in it, test.sh does not name it: and still it runs everything until it is named
        self.assertFalse(self.quiet("stack/brand-new/tool.py"))
        self.assertEqual(set(S.QUIET), {"cargo-rattle"})

    def test_every_quiet_folder_has_a_first_stage_step_that_runs_its_tests(self):
        import steps
        commands = [" ".join(step.cmd) for step in steps.script_steps()]
        for folder, why in S.QUIET.items():
            self.assertTrue(any(f"stack/{folder}/tests" in c for c in commands), folder)
            self.assertIn("stage1-scripts", why)
            self.assertNotIn(folder, GRAPH)

    def test_a_crate_is_never_quiet(self):
        for f in ("stack/http/src/lib.rs", "stack/docs/README.md", "stack/tls/x.py"):
            self.assertFalse(self.quiet(f), f)

    def test_a_folder_that_a_control_plants_a_bug_in_is_never_quiet(self):
        planted = S.planted([("http", "cargo-rattle/cargo-rattle", "a", "b", "t")])
        self.assertFalse(S.quiet("stack/cargo-rattle/cargo-rattle", GRAPH, planted, TEST_SH, set()))
        self.assertTrue(S.quiet("stack/cargo-rattle/cargo-rattle", GRAPH, self.PLANTED, TEST_SH, set()))

    def test_a_folder_that_test_sh_names_is_never_quiet(self):
        named = TEST_SH + "python3 -B cargo-rattle/check.py\n"
        self.assertFalse(self.quiet("stack/cargo-rattle/cargo-rattle", named))
        self.assertTrue(self.quiet("stack/cargo-rattle/cargo-rattle"))
        # only the whole name counts, a longer word does not
        self.assertTrue(self.quiet("stack/cargo-rattle/cargo-rattle", TEST_SH + "cargo-rattle-two\n"))

    def test_a_file_that_a_rust_source_includes_is_never_quiet(self):
        self.assertFalse(self.quiet("stack/cargo-rattle/PROVE-JSON.md"))
        self.assertTrue(self.quiet("stack/cargo-rattle/PROVE-JSON.md", included=set()))

    def test_files_straight_in_stack_are_shared_and_never_quiet(self):
        for f in ("stack/README.md", "stack/test.sh", "stack/controls.py", "stack/chrome.py"):
            self.assertFalse(self.quiet(f), f)

    def test_the_files_a_rust_source_includes_are_found_from_its_own_folder(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "stack/lsp/src").mkdir(parents=True)
            (root / "stack/lsp/src/tests.rs").write_text(
                'let a = include_str!("../../cargo-rattle/PROVE-JSON.md");\nlet b = include_bytes!( "data/x.bin" );\n'
                'include!("gen.rs");\n// a mention of include_str without a call\n', encoding="utf-8")
            self.assertEqual(S.included(root), {"stack/cargo-rattle/PROVE-JSON.md", "stack/lsp/src/data/x.bin", "stack/lsp/src/gen.rs"})


def controls_text(rows, code="def run(row):\n    return row\n"):
    return "import os\n" + code + "CONTROLS = [\n" + "".join(f"    {r!r},\n" for r in rows) + "]\n"


BEFORE = controls_text([("log", "log/src/lib.rs", "a", "b", "t1"), ("http", "http/src/lib.rs", "a", "b", "t2")])


class ChangedRows(unittest.TestCase):
    """A change to controls.py that only adds rows runs the controls of those rows' crates."""

    def rows(self, after, before=BEFORE):
        return S.changed_rows(before, after, GRAPH)

    def test_an_added_row_names_its_crate_alone(self):
        after = controls_text([("log", "log/src/lib.rs", "a", "b", "t1"), ("http", "http/src/lib.rs", "a", "b", "t2"),
                               ("tls", "tls/src/lib.rs", "a", "b", "t3")])
        self.assertEqual(self.rows(after), {"tls"})

    def test_an_altered_row_names_its_crate(self):
        after = controls_text([("log", "log/src/lib.rs", "a", "CHANGED", "t1"), ("http", "http/src/lib.rs", "a", "b", "t2")])
        self.assertEqual(self.rows(after), {"log"})

    def test_removed_or_moved_rows_need_no_run(self):
        self.assertEqual(self.rows(controls_text([("log", "log/src/lib.rs", "a", "b", "t1")])), set())
        self.assertEqual(self.rows(controls_text([("http", "http/src/lib.rs", "a", "b", "t2"), ("log", "log/src/lib.rs", "a", "b", "t1")])), set())

    def test_a_change_to_the_code_around_the_list_runs_everything(self):
        rows = [("log", "log/src/lib.rs", "a", "b", "t1"), ("http", "http/src/lib.rs", "a", "b", "t2")]
        self.assertIsNone(self.rows(controls_text(rows, code="def run(row):\n    return None\n")))
        self.assertIsNone(self.rows(controls_text(rows, code="def run(row):\n    return row\n\n\ndef extra():\n    pass\n")))

    def test_a_comment_or_blank_line_around_the_list_changes_nothing(self):
        after = BEFORE.replace("CONTROLS = [", "# a note\n\nCONTROLS = [")
        self.assertEqual(self.rows(after), set())

    def test_a_row_of_a_folder_that_test_sh_does_not_build_runs_everything(self):
        after = controls_text([("log", "log/src/lib.rs", "a", "b", "t1"), ("http", "http/src/lib.rs", "a", "b", "t2"),
                               ("nowhere", "nowhere/src/lib.rs", "a", "b", "t3")])
        self.assertIsNone(self.rows(after))

    def test_text_that_is_not_plain_data_or_not_python_runs_everything(self):
        self.assertIsNone(self.rows("CONTROLS = [make()]\n"))
        self.assertIsNone(self.rows("CONTROLS = [\n"))
        self.assertIsNone(self.rows("x = 1\n"))
        self.assertIsNone(self.rows(BEFORE, before="x = 1\n"))

    def test_the_real_controls_file_compared_with_itself_adds_nothing(self):
        text = (ROOT / "stack/controls.py").read_text(encoding="utf-8")
        graph = S.crates((ROOT / "stack/test.sh").read_text(encoding="utf-8"))
        self.assertEqual(S.changed_rows(text, text, graph), set())
        row = repr(("http", "http/src/lib.rs", "a", "b", "t")) + ",\n"
        self.assertEqual(S.changed_rows(text, text.replace("CONTROLS = [\n", "CONTROLS = [\n    " + row, 1), graph), {"http"})

    def test_extra_crates_run_without_the_crates_built_on_them(self):
        self.assertEqual(S.scope([], GRAPH, extra={"http"}), {"http"})
        self.assertEqual(S.scope(["stack/log/src/a.rs"], GRAPH, extra={"tls"}), {"log", "http", "ws", "server", "tls"})
        self.assertIsNone(S.scope(["stack/test.sh"], GRAPH, extra={"tls"}))
        self.assertEqual(S.plan([], GRAPH, PER, per_part=EACH, extra={"http"}), (["http"], True, [1]))


class Plan(unittest.TestCase):
    def test_everything_runs_all_parts_with_no_crate_filter(self):
        self.assertEqual(S.plan([], GRAPH, PER, everything=True, per_part=EACH), ([], True, [1, 2, 3, 4, 5]))
        self.assertEqual(S.plan(["stack/test.sh"], GRAPH, PER, per_part=EACH), ([], True, [1, 2, 3, 4, 5]))

    def test_parts_follow_the_number_of_controls(self):
        # log reaches 80 controls: 4 parts of 20.
        self.assertEqual(S.plan(["stack/log/a.rs"], GRAPH, PER, per_part=EACH),
                         (["http", "log", "server", "ws"], True, [1, 2, 3, 4]))
        # server alone is 40: 2 parts; 41 would need 3.
        self.assertEqual(S.plan(["stack/server/a.rs"], GRAPH, PER, per_part=EACH), (["server"], True, [1, 2]))
        self.assertEqual(S.plan(["stack/server/a.rs"], GRAPH, {**PER, "server": 41}, per_part=EACH)[2], [1, 2, 3])
        # a few controls still get one part.
        self.assertEqual(S.plan(["stack/ws/a.rs"], GRAPH, {**PER, "ws": 1, "server": 0}, per_part=EACH),
                         (["ws"], True, [1]))

    def test_no_control_in_scope_runs_the_tests_on_one_part(self):
        self.assertEqual(S.plan(["stack/docs/a.md"], GRAPH, PER, per_part=EACH), ([], False, [1]))
        self.assertEqual(S.plan(["antt/x.rs"], GRAPH, PER, per_part=EACH), ([], False, [1]))


class Night(unittest.TestCase):
    """A pull request runs only some controls, so the night has to run all of them."""

    def setUp(self):
        self.text = (ROOT / ".github/workflows/nightly.yml").read_text(encoding="utf-8")
        job = self.text.split("\n  stack-controls:\n")[1].split("\n  lean:\n")[0]
        self.job = job

    def test_the_night_runs_every_planted_bug_of_stack(self):
        self.assertIn('run: python3 -B stack/controls.py --shard "$PART/$PARTS"\n', self.job + "\n")
        self.assertNotIn("CRATES", self.job, "a list of crates would leave the others out of the night")

    def test_the_parts_come_from_a_plan_that_judges_everything(self):
        self.assertIn("--event schedule", self.text)
        self.assertIn("stack_parts=", self.text)

    def test_a_red_part_makes_the_night_red(self):
        report = self.text.split("\n  report:\n")[1]
        self.assertIn("stack-controls", report.split("steps:")[0])


class Reading(unittest.TestCase):
    def test_controls_are_read_as_data_and_never_run(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "ran"
            path = Path(tmp) / "controls.py"
            path.write_text(f"open({str(marker)!r}, 'w').write('x')\nCONTROLS = [('http', 'a', 'b', 'c', 't')]\n", encoding="utf-8")
            self.assertEqual(S.load_controls(path), [("http", "a", "b", "c", "t")])
            self.assertFalse(marker.exists(), "controls.py was executed")

    def test_a_control_list_that_is_not_plain_data_is_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "controls.py"
            path.write_text("CONTROLS = [('http', make())]\n", encoding="utf-8")
            with self.assertRaises(Exception):   # never a result: the file is not run to find out
                S.load_controls(path)

    def test_the_real_controls_are_plain_data(self):
        self.assertGreater(len(S.load_controls(ROOT / "stack/controls.py")), 2000)


if __name__ == "__main__":
    unittest.main()
