# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""bazel_select.py: a change reaches the targets it can break, they are cut into even shards, and what does not fit is said."""
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bazel_select as B  # noqa: E402

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
FILES = {
    "rattle/MODULE.bazel": "", "rattle/BUILD.bazel": "", "rattle/library/core/BUILD.bazel": "", "rattle/library/core/a.rt": "1",
    "rattle/library/std/BUILD.bazel": "", "rattle/library/std/b.rt": "1", "rattle/compiler/BUILD.bazel": "", "rattle/compiler/c.rt": "1",
    "rattle/tests/x/BUILD.bazel": "", "rattle/tests/x/t.rt": "1",
}
# what each package holds, and which packages depend on it
TESTS = {"library/core": ["//library/core:core_test"], "library/std": ["//library/std:std_test"],
         "tests/x": ["//tests/x:one_test", "//tests/x:two_test"], "compiler": ["//compiler:lemmas_test", "//compiler/syntax:syntax_test"]}
USERS = {"library/core": ["library/std", "tests/x"], "library/std": ["tests/x"]}
PROVED = {"//compiler:lemmas_test"}


def fake_graph(expr, cwd, bazel="bazel"):
    return 'digraph mygraph {\n}\n'


VERDICTS = set()     # what `kind("_verdict_test rule", ...)` answers


def fake_query(expr, cwd, bazel="bazel"):
    if expr.startswith('kind("_verdict_test rule"'):
        return set(VERDICTS), []
    if expr.startswith("tests(//compiler:proved)"):
        return set(PROVED), []
    every = {l for ls in TESTS.values() for l in ls}
    if "rdeps" not in expr:
        return every, []
    named = {p for p in TESTS if f"//{p}:*" in expr}
    todo = list(named)
    while todo:
        for u in USERS.get(todo.pop(), []):
            if u not in named:
                named.add(u)
                todo.append(u)
    return {l for p in named for l in TESTS[p]}, []


def repo(changed):
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for f, t in FILES.items():
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text(t)
    subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
    subprocess.run(GIT + ["commit", "-qm", "base"], cwd=root, check=True)
    for f in changed:
        (root / f).write_text("2")
    subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)  # a path that is new in the change is in it too
    subprocess.run(GIT + ["commit", "-qm", "change", "--allow-empty"], cwd=root, check=True)
    return tmp, root


def selection(changed, **kw):
    tmp, root = repo(changed)
    with tmp:
        return B.select(root, "HEAD~1", "HEAD", query=fake_query, graph=fake_graph, timings={}, **kw)


class Selection(unittest.TestCase):
    def test_a_change_reaches_its_tests_and_those_of_the_packages_built_on_it(self):
        sel = selection(["rattle/library/core/a.rt"])
        self.assertEqual(sorted(l for _, l in sel["tests"]), ["//library/core:core_test", "//library/std:std_test", "//tests/x:one_test", "//tests/x:two_test"])

    def test_a_change_to_a_leaf_reaches_only_its_own_tests(self):
        sel = selection(["rattle/tests/x/t.rt"])
        self.assertEqual(sorted(l for _, l in sel["tests"]), ["//tests/x:one_test", "//tests/x:two_test"])

    def test_the_members_of_the_proved_set_are_proofs_not_tests(self):
        sel = selection(["rattle/compiler/c.rt"])
        self.assertIn(("rattle", "//compiler:lemmas_test"), sel["proofs"])
        self.assertNotIn(("rattle", "//compiler:lemmas_test"), sel["tests"])

    def test_a_change_to_the_compiler_also_builds_the_verdicts(self):
        self.assertIn(("rattle", B.VERDICTS), selection(["rattle/compiler/c.rt"])["proofs"])
        self.assertNotIn(("rattle", B.VERDICTS), selection(["rattle/tests/x/t.rt"])["proofs"])

    def test_a_change_to_a_build_input_selects_everything(self):
        sel = selection(["rattle/MODULE.bazel"])
        self.assertEqual(len(sel["tests"]) + len(sel["proofs"]), 7)

    def test_a_full_run_selects_everything_and_says_why(self):
        tmp, root = repo(["rattle/tests/x/t.rt"])
        with tmp:
            sel = B.select(root, None, "HEAD", everything=True, query=fake_query, graph=fake_graph, timings={})
        self.assertEqual(len(sel["tests"]) + len(sel["proofs"]), 7)
        self.assertIn("full run", sel["reason"])

    def test_a_change_that_no_proof_reads_selects_nothing_and_says_so(self):
        tmp, root = repo([])
        with tmp:
            (root / "docs").mkdir()
            (root / "docs/a.md").write_text("x")
            subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "docs"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=fake_query, graph=fake_graph, timings={})
        self.assertEqual((sel["tests"], sel["proofs"]), ([], []))
        self.assertTrue(any("docs/a.md" in n for n in sel["notes"]))

    def test_a_changed_file_with_a_non_ascii_name_reaches_its_tests(self):
        sel = selection(["rattle/tests/x/\u00e9.rt"])
        self.assertEqual(sorted(l for _, l in sel["tests"]), ["//tests/x:one_test", "//tests/x:two_test"])

    def test_a_file_in_a_package_with_a_non_ascii_name_reaches_that_package(self):
        tmp, root = repo([])
        with tmp:
            (root / "rattle/tests/\u00e9").mkdir()
            (root / "rattle/tests/\u00e9/BUILD.bazel").write_text("")
            subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "package"], cwd=root, check=True)
            self.assertIn("rattle/tests/\u00e9/BUILD.bazel", B.tree_files(root))

    def test_a_new_folder_with_no_build_file_reaches_nothing_and_says_so(self):
        # rattle/BUILD.bazel is the root package: `//:bootstrapped` is under every test, but it reads nothing of this folder.
        def root_aware(expr, cwd, bazel="bazel"):
            # the root package holds `//:bootstrapped`, which every test depends on
            if "rdeps" in expr and "//:*" in expr:
                return {l for ls in TESTS.values() for l in ls}, []
            return fake_query(expr, cwd, bazel)
        tmp, root = repo([])
        with tmp:
            (root / "rattle/BUILD.bazel").write_text('genrule(name = "b", srcs = ["build/rattle"], outs = ["r"], cmd = "cp $< $@")\n')
            subprocess.run(GIT + ["commit", "-qam", "root build file"], cwd=root, check=True)
            (root / "rattle/benchmarks/rust").mkdir(parents=True)
            (root / "rattle/benchmarks/rust/bench.py").write_text("x")
            subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "folder"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=root_aware, graph=fake_graph, timings={})
            self.assertEqual((sel["tests"], sel["proofs"]), ([], []))
            self.assertTrue(any("benchmarks/rust/bench.py" in n and "no target reads it" in n for n in sel["notes"]), sel["notes"])
            # the same file, once the root BUILD file reads the folder
            (root / "rattle/BUILD.bazel").write_text('f = glob(["benchmarks/**"])\n')
            subprocess.run(GIT + ["commit", "-qam", "reads"], cwd=root, check=True)
            (root / "rattle/benchmarks/rust/bench.py").write_text("y")
            subprocess.run(GIT + ["commit", "-qam", "edit"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=root_aware, graph=fake_graph, timings={})
            self.assertTrue(sel["tests"])
            self.assertFalse(any("no target reads it" in n for n in sel["notes"]), sel["notes"])

    def test_a_change_that_also_edits_a_bzl_file_skips_no_file(self):
        def root_aware(expr, cwd, bazel="bazel"):
            if "rdeps" in expr and "//:*" in expr:
                return {l for ls in TESTS.values() for l in ls}, []
            return fake_query(expr, cwd, bazel)
        tmp, root = repo([])
        with tmp:
            (root / "rattle/BUILD.bazel").write_text('genrule(name = "b", srcs = ["build/rattle"], outs = ["r"], cmd = "cp $< $@")\n')
            subprocess.run(GIT + ["commit", "-qam", "root build file"], cwd=root, check=True)
            (root / "rattle/benchmarks/rust").mkdir(parents=True)
            (root / "rattle/benchmarks/rust/bench.py").write_text("x")
            (root / "rattle/benchmarks/rules.bzl").write_text("x = 1\n")
            subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "folder and a rule file"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=root_aware, graph=fake_graph, timings={})
            self.assertFalse(any("bench.py" in n and "no target reads it" in n for n in sel["notes"]), sel["notes"])

    def test_the_target_of_a_link_and_a_deleted_build_file_are_still_reached(self):
        def root_aware(expr, cwd, bazel="bazel"):
            if "rdeps" in expr and "//:*" in expr:
                return {l for ls in TESTS.values() for l in ls}, []
            return fake_query(expr, cwd, bazel)
        tmp, root = repo([])
        with tmp:
            (root / "rattle/BUILD.bazel").write_text('genrule(name = "b", srcs = ["build/rattle"], outs = ["r"], cmd = "cp $< $@")\n')
            (root / "rattle/third_party_like").mkdir()
            (root / "rattle/third_party_like/buffer.rt").write_text("1")
            sha = subprocess.run(GIT + ["hash-object", "-w", "--stdin"], cwd=root, input=b"../../third_party_like/buffer.rt",
                                 capture_output=True, check=True).stdout.decode().strip()
            subprocess.run(GIT + ["add", "-A"], cwd=root, check=True)
            subprocess.run(GIT + ["update-index", "--add", "--cacheinfo", f"120000,{sha},rattle/library/core/buffer.rt"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "link"], cwd=root, check=True)
            (root / "rattle/third_party_like/buffer.rt").write_text("2")
            subprocess.run(GIT + ["commit", "-qam", "edit the target"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=root_aware, graph=fake_graph, timings={})
            self.assertTrue(sel["tests"], "the target of a link must be reached")
            self.assertFalse(any("no target reads it" in n for n in sel["notes"]), sel["notes"])
            # a deleted BUILD file is a change of Bazel's own
            subprocess.run(GIT + ["rm", "-q", "rattle/tests/x/BUILD.bazel"], cwd=root, check=True)
            subprocess.run(GIT + ["commit", "-qm", "delete"], cwd=root, check=True)
            sel = B.select(root, "HEAD~1", "HEAD", query=root_aware, graph=fake_graph, timings={})
            self.assertFalse(any("BUILD.bazel" in n and "no target reads it" in n for n in sel["notes"]), sel["notes"])

    def test_a_package_that_does_not_load_is_an_error_not_an_empty_answer(self):
        def broken(expr, cwd, bazel="bazel"):
            raise RuntimeError("bazel query failed: package contains errors")
        tmp, root = repo(["rattle/tests/x/t.rt"])
        with tmp:
            sel = B.select(root, "HEAD~1", "HEAD", query=broken, timings={})
        self.assertTrue(sel["errors"])


def chain_graph(heavy, small):
    """A fake `--output=graph` text: each heavy target reaches 60 packages, each small one 3, and all share the first 3."""
    lines = ["digraph mygraph {"]
    for i in range(3):
        lines.append(f'  "//base{i}:x" -> "//base{i + 1}:x";')
    for h in heavy:
        lines.append(f'  "{h}" -> "//base0:x";')
        prev = h
        for i in range(60):
            lines.append(f'  "{prev}" -> "//deep{i}:x";')
    for s in small:
        lines.append(f'  "{s}" -> "//base0:x";')
    lines.append("}")
    return "\n".join(lines)


class Heavy(unittest.TestCase):
    """The targets that need the proofs of the whole compiler are found in the dependency graph, never by name."""
    SMALL = [f"//small{i}:small{i}_test" for i in range(12)]

    def found(self, heavy, small=None, extra=()):
        small = self.SMALL if small is None else small
        return B.heavy_targets(chain_graph(heavy, small), list(heavy) + list(small) + list(extra))

    def test_a_verdict_that_reaches_much_of_the_graph_is_heavy_by_its_dependencies(self):
        big = ["//compiler/cli/rattle:rattle_verdict_test"]
        h, sizes, whole = B.heavy_targets(chain_graph(big, self.SMALL), big + self.SMALL, candidates=big)
        self.assertEqual(h, big)
        self.assertGreater(sizes[h[0]], 60)

    def test_a_new_verdict_lands_there_whatever_it_is_called(self):
        big = ["//somewhere/new:odd_name", "//compiler/cli/rattle:rattle_verdict_test"]
        h, _, _ = B.heavy_targets(chain_graph(big, self.SMALL), big + self.SMALL, candidates=big)
        self.assertEqual(h, sorted(big))

    def test_a_theorem_test_with_as_large_a_closure_as_a_verdict_is_not_heavy(self):
        """driver_tests_test reaches as many packages as bootstrap_verdict_test, and costs a third (run 51236800267)."""
        both = ["//compiler/driver/tests:driver_tests_test", "//compiler/cli/bootstrap:bootstrap_verdict_test"]
        h, sizes, _ = B.heavy_targets(chain_graph(both, self.SMALL), both + self.SMALL, candidates=[both[1]])
        self.assertEqual(sizes[both[0]], sizes[both[1]])
        self.assertEqual(h, [both[1]])

    def test_a_verdict_that_reaches_less_than_a_third_of_the_packages_is_not_heavy(self):
        graph = chain_graph(["//big:big_verdict_test"], []) + "\n"
        graph = graph.replace("}", "".join(f'  "//mid:mid_verdict_test" -> "//mid{i}:x";\n' for i in range(60)) + "}")
        graph = graph.replace("}", "".join(f'  "//big:big_verdict_test" -> "//more{i}:x";\n' for i in range(100)) + "}")
        labels = ["//big:big_verdict_test", "//mid:mid_verdict_test"]
        h, sizes, whole = B.heavy_targets(graph, labels, candidates=labels)
        self.assertGreaterEqual(sizes[labels[1]], 50)
        self.assertLess(sizes[labels[1]], whole / 3)
        self.assertEqual(h, ["//big:big_verdict_test"])

    def test_a_verdict_test_with_a_small_closure_is_not_heavy(self):
        small = self.SMALL + ["//tiny:tiny_verdict_test"]
        h, _, _ = B.heavy_targets(chain_graph([], small), small, candidates=small)
        self.assertEqual(h, [])

    def test_nothing_is_heavy_when_the_closures_are_small(self):
        h, _, _ = B.heavy_targets("digraph mygraph {\n  \"//a:a\" -> \"//b:b\";\n}", ["//a:a", "//b:b"])
        self.assertEqual(h, [])

    def test_the_heavy_ones_are_one_shard_of_their_own_with_a_limit_of_their_own_and_it_comes_first(self):
        ws = "rattle"
        heavy = [(ws, "//compiler/cli/rattle:rattle_verdict_test"), (ws, "//compiler/cli/bootstrap:bootstrap_verdict_test")]
        sel = {"tests": [], "proofs": heavy + [(ws, f"//p{i:03}:t") for i in range(60)],
               "heavy": heavy, "notes": [], "errors": [], "reason": "", "full": {}}
        sh = B.split(sel, {"defaults": {"proofs": 100}}, budget=2700, cap=16)
        self.assertLessEqual(len(sh["proofs"]), 16)
        self.assertLessEqual(len(B.split(sel, {"defaults": {"proofs": 100}}, budget=100, cap=3)["proofs"]), 3)    # the heavy one counts
        first = sh["proofs"][0]
        self.assertTrue(first.get("heavy"))
        self.assertEqual(sorted(first["labels"]), sorted(l for _, l in heavy))
        self.assertEqual(first["limit"], 300)
        self.assertEqual(B.matrix(sh, "proofs")["include"][0], {"index": 1, "of": len(sh["proofs"]), "limit": 300})
        self.assertTrue(all(not s.get("heavy") and s["limit"] == 120 for s in sh["proofs"][1:]))
        self.assertFalse(any(l in s["labels"] for s in sh["proofs"][1:] for _, l in heavy))
        self.assertIn("One shard of its own", B.render(sh))

    def test_select_asks_the_graph_and_hands_the_heavy_ones_on(self):
        calls = []

        def graph(expr, cwd, bazel="bazel"):
            calls.append(expr)
            return chain_graph(["//compiler:lemmas_test"], [])
        tmp, root = repo(["rattle/library/core/a.rt"])
        with tmp:
            VERDICTS.add("//compiler:lemmas_test")
            try:
                sel = B.select(root, None, "HEAD", everything=True, query=fake_query, graph=graph, timings={})
            finally:
                VERDICTS.clear()
            self.assertEqual(sel["heavy"], [("rattle", "//compiler:lemmas_test")])
            # the same closure, but the target is no verdict: nothing is heavy
            sel = B.select(root, None, "HEAD", everything=True, query=fake_query, graph=graph, timings={})
        self.assertEqual(sel["heavy"], [])
        self.assertTrue(calls and calls[0].startswith("deps(set(//compiler:lemmas_test"))

    def test_the_graph_is_asked_unfactored_and_a_failing_or_empty_answer_stops_the_run(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return types.SimpleNamespace(returncode=self.rc, stdout=self.out, stderr="boom")
        with mock.patch.object(B.subprocess, "run", fake_run), tempfile.TemporaryDirectory() as t:
            self.rc, self.out = 0, "digraph mygraph {\n}\n"
            self.assertIn("digraph", B.graph_query("deps(//a:b)", t))
            for flag in ("--output=graph", "--nograph:factored", "--noimplicit_deps"):
                self.assertIn(flag, calls[0])
            for self.rc, self.out in ((0, ""), (3, "digraph mygraph {\n}\n"), (1, "")):
                with self.assertRaises(RuntimeError):
                    B.graph_query("deps(//a:b)", t)


class Warning(unittest.TestCase):
    """A shard that nears its limit says which targets are done and which are left."""

    def test_the_text_names_the_done_and_the_left_targets(self):
        text = B.warning_text(["//a:a", "//b:b", "//c:c"], {"//a:a"}, 120)
        self.assertIn("80 percent of its limit of 120", text)
        self.assertIn("1 of 3 target(s) have a result; 2 are left: `//b:b`, `//c:c`", text)
        self.assertIn("Done: `//a:a`", text)

    def test_finished_targets_are_read_from_the_event_file_even_when_its_last_line_is_cut(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "bep.json"
            f.write_text('{"id":{"testSummary":{"label":"//a:a"}}}\n{"id":{"targetCompleted":{"label":"//b:b"}}}\n{"id":{"progress":{}}}\n{"id":{"testSumm',
                         encoding="utf-8")
            self.assertEqual(B.finished_targets([f, Path(t) / "missing.json"]), {"//a:a", "//b:b"})

    def test_a_shard_that_reaches_80_percent_of_its_limit_writes_the_warning_to_the_summary(self):
        import time
        sh = {"proofs": [{"ws": "rattle", "labels": ["//a:a", "//b:b"], "seconds": 10, "limit": 0.01}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            summary = Path(t) / "summary.md"

            def slow(cmd, cwd):
                bep = [c for c in cmd if str(c).startswith("--build_event_json_file=")][0].split("=", 1)[1]
                Path(bep).write_text('{"id":{"targetCompleted":{"label":"//a:a"}}}\n', encoding="utf-8")
                time.sleep(1.2)
                return 0
            with mock.patch.dict(os.environ, {"RUNNER_TEMP": t}):
                B.run_shard(sh, "proofs", 1, t, runner=slow, free=lambda p: 100.0, summary=str(summary))
            self.assertTrue(summary.exists(), "no warning was written")
            text = summary.read_text(encoding="utf-8")
        self.assertIn("1 of 2 target(s) have a result; 1 are left: `//b:b`", text)

    def test_a_test_that_is_only_built_is_not_done(self):
        """For tests only `testSummary` is a result; `targetCompleted` comes when the test is built, before it runs."""
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "bep.json"
            f.write_text('{"id":{"targetCompleted":{"label":"//a:a"}}}\n{"id":{"testSummary":{"label":"//b:b"}}}\n', encoding="utf-8")
            self.assertEqual(B.finished_targets([f], ("testSummary",)), {"//b:b"})
            sh = {"tests": [{"ws": "rattle", "labels": ["//a:a", "//b:b"], "seconds": 10, "limit": 0.01}], "proofs": []}
            summary = Path(t) / "summary.md"

            def slow(cmd, cwd):
                import time
                bep = [c for c in cmd if str(c).startswith("--build_event_json_file=")][0].split("=", 1)[1]
                Path(bep).write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
                time.sleep(1.2)
                return 0
            with mock.patch.dict(os.environ, {"RUNNER_TEMP": t}):
                B.run_shard(sh, "tests", 1, t, runner=slow, free=lambda p: 100.0, summary=str(summary))
            self.assertTrue(summary.exists(), "no warning was written")
            self.assertIn("1 of 2 target(s) have a result; 1 are left: `//a:a`", summary.read_text(encoding="utf-8"))

    def test_a_shard_that_ends_in_time_says_nothing(self):
        sh = {"proofs": [{"ws": "rattle", "labels": ["//a:a"], "seconds": 10, "limit": 120}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            summary = Path(t) / "summary.md"
            with mock.patch.dict(os.environ, {"RUNNER_TEMP": t}):
                B.run_shard(sh, "proofs", 1, t, runner=lambda c, cwd: 0, free=lambda p: 100.0, summary=str(summary))
            self.assertFalse(summary.exists())


class Shards(unittest.TestCase):
    def labels(self, n, ws="rattle"):
        return [(ws, f"//p{i:03}:t") for i in range(n)]

    def test_every_target_lands_in_exactly_one_shard_or_in_the_left_out_list(self):
        items = self.labels(60)
        out, left = B.shard(items, "tests", {"defaults": {"tests": 100.0}}, budget=1000)
        got = [l for s in out for l in s["labels"]] + [l for _, l in left]
        self.assertEqual(sorted(got), sorted(l for _, l in items))
        self.assertEqual(len(got), len(set(got)))

    def test_shards_have_nearly_even_time(self):
        w = {"packages": {"a": 900.0, "b": 100.0}, "defaults": {"tests": 100.0}}
        items = [("rattle", f"//a/{i}:t") for i in range(4)] + [("rattle", f"//b/{i}:t") for i in range(36)]
        out, left = B.shard(items, "tests", w, budget=1000, cap=6)
        self.assertEqual(left, [])
        secs = [s["seconds"] for s in out]
        self.assertLessEqual(max(secs) - min(secs), 900)
        self.assertLessEqual(max(secs), 1000 * 4 / 3)

    def test_what_does_not_fit_is_left_out_and_never_dropped_silently(self):
        items = self.labels(100)
        out, left = B.shard(items, "tests", {"defaults": {"tests": 100.0}}, budget=1000, cap=2)
        self.assertTrue(left)
        self.assertLessEqual(len(out), 2)
        self.assertEqual(len([l for s in out for l in s["labels"]]) + len(left), 100)

    def test_a_target_that_was_never_timed_is_not_free(self):
        self.assertGreater(B.weight("//new/pkg:t", "tests", {}), 0)
        self.assertGreater(B.weight("//new/pkg:t", "proofs", {}), B.weight("//new/pkg:t", "tests", {}))

    def test_the_longest_measured_prefix_wins(self):
        t = {"packages": {"library": 10.0, "library/core": 99.0}}
        self.assertEqual(B.weight("//library/core/inner:t", "tests", t), 99.0)
        self.assertEqual(B.weight("//library/std:t", "tests", t), 10.0)
        self.assertEqual(B.weight("//librarian:t", "tests", t), B.DEFAULT_SECONDS["tests"])

    def test_the_time_of_a_target_itself_wins_over_its_package(self):
        t = {"defaults": {"tests": 5.0}, "packages": {"tests/prover": 50.0}, "targets": {"tests/prover:slow_test": 700.0}}
        self.assertEqual(B.weight("//tests/prover:slow_test", "tests", t), 700.0)
        self.assertEqual(B.weight("@rattle//tests/prover:slow_test", "tests", t), 700.0)
        self.assertEqual(B.weight("//tests/prover:slow_test_too", "tests", t), 50.0)
        self.assertEqual(B.weight("//tests/other:slow_test", "tests", t), 5.0)

    def test_the_slowest_tests_never_meet_in_one_shard(self):
        # Pull request 424: four of the slowest tests had the weight of any other and met in one shard, which took over two hours.
        t = B.load_timings()
        slowest = sorted(t["targets"], key=lambda k: -t["targets"][k])[:8]
        items = [("rattle", "//" + l) for l in t["targets"]] + self.labels(4500)
        out, left = B.shard(items, "tests", t, budget=2700, cap=16)
        self.assertEqual(left, [])
        for s in out:
            self.assertLessEqual(len([l for l in slowest if "//" + l in s["labels"]]), 1)
        for s in out:
            if len(s["labels"]) > 1:
                self.assertLessEqual(s["seconds"], 2700 * 4 / 3, s["labels"][:3])
        # (one target alone may be longer than a shard: then the shard is that target)
        self.assertLessEqual(max(s["seconds"] for s in out), max(2700 * 4 / 3, max(t["targets"].values())))

    def test_a_shard_has_room_for_twice_its_planned_time_within_what_github_allows(self):
        # Pull request 424: a test that took four times its weight ended a shard planned at 85 minutes one second after its last test.
        for weight in (10, 1800, 2700, 3600, 5000, 9000, 90000):
            sel = {"tests": [("rattle", "//a:t")] + [("rattle", f"//b:t{i}") for i in range(30)], "proofs": [], "heavy": [],
                   "notes": [], "errors": [], "reason": "", "full": {}}
            out = B.split(sel, {"targets": {"a:t": weight}, "defaults": {"tests": 20.0, "proofs": 100.0}}, budget=2700, cap=16)
            for s in out["tests"]:
                self.assertGreaterEqual(s["limit"], B.SHARD_LIMIT_MINUTES)
                self.assertLessEqual(s["limit"], B.MAX_LIMIT_MINUTES)
                self.assertGreaterEqual(s["limit"], min(B.MAX_LIMIT_MINUTES, 2 * s["seconds"] / 60), (weight, s["seconds"]))

    def test_a_workspace_never_shares_a_shard_with_another(self):
        items = self.labels(3) + self.labels(3, "stack/http")
        out, _ = B.shard(items, "proofs", {}, budget=10**6)
        self.assertEqual(sorted({s["ws"] for s in out}), ["rattle", "stack/http"])

    def test_a_large_workspace_leaves_a_shard_for_each_small_one(self):
        # A change that reaches everything: Rattle's own proofs would fill all 15 shards, and the targets of stack/http were
        # left out, so that ci-ok could never be green for such a change.
        items = self.labels(150) + self.labels(10, "stack/http") + self.labels(2, "stack/zlib")
        out, left = B.shard(items, "proofs", {"defaults": {"proofs": 100.0}}, budget=1000, cap=15)
        self.assertEqual(left, [])
        self.assertEqual(len(out), 15)
        self.assertEqual({ws: len([s for s in out if s["ws"] == ws]) for ws in ("rattle", "stack/http", "stack/zlib")},
                         {"rattle": 13, "stack/http": 1, "stack/zlib": 1})
        # fewer shards than workspaces: what gets none is named, not lost
        out, left = B.shard(items, "proofs", {"defaults": {"proofs": 1.0}}, budget=1000, cap=2)
        self.assertEqual([s["ws"] for s in out], ["rattle", "stack/http"])
        self.assertEqual({ws for ws, _ in left}, {"stack/zlib"})

    def test_a_workspace_in_the_middle_that_wants_several_shards_leaves_one_for_the_last(self):
        # Rattle takes the rest of the cap, and stack/crypto, the middle one, wants four shards of its own: it gets what is
        # left but one, and stack/http, the last, still gets its shard. Keeping shards back only while Rattle is cut
        # lets the middle workspace take them, and the last one is left out.
        items = self.labels(150) + self.labels(40, "stack/crypto") + self.labels(10, "stack/http")
        out, left = B.shard(items, "proofs", {"defaults": {"proofs": 100.0}}, budget=1000, cap=15)
        self.assertEqual({ws: len([s for s in out if s["ws"] == ws]) for ws in ("rattle", "stack/crypto", "stack/http")},
                         {"rattle": 13, "stack/crypto": 1, "stack/http": 1})
        self.assertEqual({ws for ws, _ in left}, {"stack/crypto"})  # what the one shard of stack/crypto cannot hold is named

    def test_the_matrix_has_at_least_one_entry_per_kind(self):
        sh = B.split({"tests": [], "proofs": [], "notes": [], "errors": [], "reason": "", "full": {}}, {})
        for kind in ("tests", "proofs"):
            self.assertEqual(B.matrix(sh, kind), {"include": [{"index": 1, "of": 1, "limit": 120}]})

    def test_the_summary_names_what_was_left_out(self):
        sh = B.split({"tests": self.labels(40), "proofs": [], "notes": [], "errors": [], "reason": "", "full": {}},
                     {"defaults": {"tests": 3600.0}})
        self.assertIn("NOT RUN here", B.render(sh))


class Timings(unittest.TestCase):
    def test_the_timings_file_in_the_repository_is_valid_and_has_no_free_target(self):
        t = B.load_timings()
        self.assertGreater(t["defaults"]["tests"], 0)
        self.assertGreater(t["defaults"]["proofs"], 0)
        for prefix, sec in t["packages"].items():
            self.assertFalse(prefix.startswith("/") or prefix.startswith("//"), prefix)
            self.assertGreater(sec, 0, prefix)
        for label, sec in t["targets"].items():
            self.assertRegex(label, r"^[a-z][^:]*:[^:/]+(/[^:/]+)*$")
            self.assertGreater(sec, t["defaults"]["tests"], label)


class TimedTargetsExist(unittest.TestCase):
    """Every label under 'targets' of bazel_timings.json still names a target, read from the BUILD files without Bazel."""

    LOOP = ('load("//bazel:logic.bzl", "logic_test")\n[\n    logic_test(\n        name = name + "_test",\n        program = name + ".sh",\n    )\n'
            '    for name, size in [\n        ("advice", "large"),\n        ("claims", "medium"),\n    ]\n]\n'
            'printing_test(\n    name = "optimized_floor",\n)\nverdict_test(\n    name = "verdict_test",\n)\n')

    def tree(self, files):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for rel, text in files.items():
            path = Path(folder.name, "rattle", rel)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode("utf-8"))
        return folder.name

    def test_names_come_from_a_name_a_macro_suffix_and_the_rows_of_a_loop(self):
        names = B.target_names(self.LOOP)
        for n in ("advice_test", "claims_test", "optimized_floor_test", "optimized_floor", "verdict_test"):
            self.assertIn(n, names)
        self.assertNotIn("other_test", names)

    def test_a_label_that_names_a_target_passes_and_one_that_names_none_is_listed_with_its_reason(self):
        root = self.tree({"tests/prover/BUILD.bazel": self.LOOP, "tests/old/BUILD": 'x(name = "kept_test")\n'})
        timings = {"targets": {"tests/prover:advice_test": 200, "tests/prover:optimized_floor_test": 200,
                               "tests/prover:renamed_test": 200, "tests/old:kept_test": 200, "tests/gone:a_test": 200}}
        gone = dict(B.timed_targets_that_are_gone(root, timings))
        self.assertEqual(sorted(gone), ["tests/gone:a_test", "tests/prover:renamed_test"])
        self.assertIn("no BUILD file", gone["tests/gone:a_test"])
        self.assertIn("renamed_test", gone["tests/prover:renamed_test"])

    def test_the_command_exits_with_1_and_names_the_label(self):
        root = self.tree({"tests/p/BUILD.bazel": 'x(name = "a_test")\n'})
        with mock.patch.object(B, "load_timings", return_value={"targets": {"tests/p:b_test": 200}}), \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
            self.assertEqual(B.main(["check-timings", "--root", root]), 1)
        self.assertIn("tests/p:b_test", out.getvalue())

    @unittest.skipUnless((B.ROOT / "rattle/BUILD.bazel").is_file(), "the folder rattle/ is not here")
    def test_every_timed_target_of_the_repository_is_still_a_target(self):
        self.assertEqual(B.timed_targets_that_are_gone(B.ROOT), [])

    def test_the_file_says_that_its_times_are_weights_and_not_wall_time(self):
        self.assertIn("weights for balancing the shards, not wall time", B.load_timings()["about"])


class Run(unittest.TestCase):
    def test_a_shard_runs_its_targets_in_its_workspace_with_bazel_test(self):
        calls = []
        sh = {"tests": [{"ws": "rattle", "labels": ["//a:b"], "seconds": 5}], "proofs": []}
        with tempfile.TemporaryDirectory() as t:
            (Path(t) / "rattle").mkdir()
            (Path(t) / "rattle" / "MODULE.bazel.lock").write_text("{}", encoding="utf-8")
            rc = B.run_shard(sh, "tests", 1, t, runner=lambda cmd, cwd: calls.append((cmd, cwd)) or 0)
        self.assertEqual(rc, 0)
        cmd, cwd = calls[0]
        self.assertEqual(cmd[:2], ["bazel", "test"])
        self.assertTrue(str(cwd).endswith("rattle"))
        self.assertIn("--lockfile_mode=error", cmd)

    def test_a_workspace_without_tests_is_built_not_tested(self):
        calls = []
        sh = {"proofs": [{"ws": "stack/http", "labels": ["//a:b"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: calls.append(cmd) or 0)
        self.assertEqual(calls[0][:2], ["bazel", "build"])
        self.assertNotIn("--test_output=errors", calls[0])

    def test_the_build_of_a_library_workspace_really_builds(self):
        """`--nobuild` would load and analyze and prove nothing, and stay green."""
        calls = []
        sh = {"proofs": [{"ws": "stack/crypto", "labels": ["//a:b"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: calls.append(cmd) or 0)
        for flag in ("--nobuild", "--nobuild_runfile_links", "--check_up_to_date"):
            self.assertNotIn(flag, calls[0])
        for flag in B.BUILD_FLAGS + B.BAZEL_FLAGS + B.TEST_FLAGS:
            self.assertNotIn("nobuild", flag)

    def test_a_status_that_is_not_zero_is_the_shards_status_in_every_workspace(self):
        sh = {"proofs": [{"ws": "stack/http", "labels": ["//a:b"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: 4), 4)

    def test_a_workspace_without_a_lock_file_updates_it_instead_of_stopping(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(B.lockfile_flag(t), "--lockfile_mode=update")
            (Path(t) / "MODULE.bazel.lock").write_text("{}", encoding="utf-8")
            self.assertEqual(B.lockfile_flag(t), "--lockfile_mode=error")

    def test_bazels_failure_is_the_shards_failure(self):
        sh = {"tests": [{"ws": "rattle", "labels": ["//a:b"], "seconds": 5}], "proofs": []}
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(B.run_shard(sh, "tests", 1, t, runner=lambda cmd, cwd: 3), 3)

    def test_a_package_at_a_time_and_a_clean_when_the_disk_runs_low(self):
        calls = []
        sh = {"proofs": [{"ws": "rattle", "labels": ["//a:x", "//a:y", "//b:z"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            rc = B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: calls.append(cmd[1]) or 0, free=lambda p: 2.0)
        self.assertEqual(rc, 0)
        self.assertEqual(calls, ["test", "clean", "test", "clean"])

    def test_no_clean_while_the_disk_is_roomy_and_a_failure_does_not_stop_the_next_package(self):
        calls = []
        sh = {"proofs": [{"ws": "rattle", "labels": ["//a:x", "//b:z"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            rc = B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: calls.append(cmd[1]) or (3 if len(calls) == 1 else 0), free=lambda p: 20.0)
        self.assertEqual(rc, 3)
        self.assertEqual(calls, ["test", "test"])

    def test_with_plenty_of_disk_a_shard_is_one_call(self):
        calls = []
        sh = {"proofs": [{"ws": "rattle", "labels": ["//a:x", "//b:z"], "seconds": 5}], "tests": []}
        with tempfile.TemporaryDirectory() as t:
            B.run_shard(sh, "proofs", 1, t, runner=lambda cmd, cwd: calls.append(cmd[1]) or 0, free=lambda p: 100.0)
        self.assertEqual(calls, ["test"])

    def test_an_empty_shard_says_so_and_succeeds_without_calling_bazel(self):
        def never(cmd, cwd):
            raise AssertionError("bazel was called")
        self.assertEqual(B.run_shard({"tests": [], "proofs": []}, "tests", 1, ".", runner=never), 0)

    def test_a_change_that_reaches_only_proofs_or_only_tests_still_gives_both_jobs_an_answer(self):
        """Both jobs always start (the matrix has one entry): the kind without targets passes by saying so, the other runs."""
        for have, empty in (("proofs", "tests"), ("tests", "proofs")):
            sel = {"tests": [], "proofs": [], "notes": [], "errors": [], "reason": "", "full": {}}
            sel[have] = [("rattle", f"//p{i}:t") for i in range(3)]
            sh = B.split(sel, {})
            for kind in ("tests", "proofs"):
                self.assertEqual(B.matrix(sh, kind), {"include": [{"index": 1, "of": 1, "limit": 120}]}, kind)
            calls = []
            with tempfile.TemporaryDirectory() as t:
                self.assertEqual(B.run_shard(sh, empty, 1, t, runner=lambda c, cwd: calls.append(c) or 1, free=lambda p: 100.0), 0)
                self.assertEqual(calls, [], f"no {empty} target: bazel must not be called")
                B.run_shard(sh, have, 1, t, runner=lambda c, cwd: calls.append(c) or 0, free=lambda p: 100.0)
                self.assertTrue(calls, f"the {have} must run")

    def test_a_shard_that_the_file_does_not_have_is_a_failure(self):
        sh = {"tests": [{"ws": "rattle", "labels": ["//a:b"], "seconds": 5}], "proofs": []}
        self.assertEqual(B.run_shard(sh, "tests", 2, ".", runner=lambda c, cwd: 0), 1)


if __name__ == "__main__":
    unittest.main()
