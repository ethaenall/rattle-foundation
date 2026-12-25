#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of report.py on made-up results: the page may say only what the numbers say.

  python3 -m unittest discover -s rattle/benchmarks/rust -p 'test_report.py'

Standard library only. No measurement is made; every number below is invented.
"""
import copy, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import report

PROGS = report.PROGRAMS
SAME, FAT = report.RUST_SAME, report.RUST_FAT
RUST_RUN = list(report.RUST_BUILDS)


def S(median, below=0.01, above=0.01):
    """The summary of a measurement: the middle half reaches `below` under and `above` over the median (as shares of it)."""
    return {"n": 20, "median": median, "min": median * (1 - below), "max": median * (1 + above),
            "q1": median * (1 - below), "q3": median * (1 + above), "mad": 0.0, "mean": median, "stdev": 0.0}


def entry(median, below=0.01, above=0.01):
    s = S(median, below, above)
    return {"samples": [], "summary": {"wall": s, "cpu": s, "maxrss_kb": s}}


def make():
    """Results in which Rattle is exactly as fast as Rust everywhere, built in every way the real script builds it."""
    r = {"args": {"runs": 20, "warmup": 2, "proof_runs": 3},
         "environment": {"perf_counters_usable": {"instructions": False, "cycles": False}, "cgroup_cpu_max": "400000 100000",
                         "affinity": [0, 1, 2, 3], "rustc": "rustc 1.99.0 (made up)", "rattle_package_VERSION": "version 0.0.0 (made up)",
                         "cpu": "Made-up CPU", "kernel": "6.0.0-made-up"},
         "build": {}, "run": {}, "run_debug": {}, "run_diag": {}, "size": {}, "proof": {}}
    for p in PROGS:
        for v in RUST_RUN:
            r["run"][f"{v}/{p}"] = entry(1.0)
        r["run"][f"rattle-O3/{p}"] = entry(1.0)
        for t, x in {"rust-debug": 1.0, "rustc-debug": 0.9, "rust-debug-o1": 2.0, "rattle-dev": 0.2, "rust-release": 2.0,
                     "rustc-release": 1.9, "rattle-O3": 2.2}.items():
            r["build"][f"{t}/{p}"] = entry(x)
        for v, x in {"rust-debug": 1.0, "rust-debug-o1": 0.5, "rattle-dev": 0.4}.items():
            r["run_debug"][f"{v}/{p}"] = entry(x)
    for p in PROGS + ["hello"]:
        r["size"][p] = {"rattle-O3": {"bytes": 100_000, "stripped_bytes": 80_000}, "rust-release": {"bytes": 500_000, "stripped_bytes": 200_000}}
    for name in ("binary_trees", "wordcount", "wordcount_fx", "wordcount_sip"):
        for v in (SAME, SAME + "-mimalloc", "rattle-O3"):
            r["run_diag"][f"{v}/{name}"] = entry(1.0)
    for name in ("hello", "spikes", "sha256"):
        for c in (1, 4):
            r["proof"][f"{name}@{c}cpu"] = {"samples": [{"wall": 5.0, "proved": True}] * 3, "summary": {"wall": S(5.0)}}
    return r


def page(r, **kw):
    return report.render(r, "a made-up run", **kw)


def set_run(r, p, v, median, below=0.01, above=0.01):
    r["run"][f"{v}/{p}"] = entry(median, below, above)


class Page(unittest.TestCase):
    def test_made_up_results_make_a_page(self):
        text = page(make())
        self.assertEqual(text.count("Rattle is level on 8 of 8, faster on 0 and slower on 0"), 2)     # once against each of the two Rust comparisons

    def test_refused_proof_is_not_shown_as_a_time(self):
        r = make()
        for c in (1, 4):
            k = f"hello@{c}cpu"
            r["proof"][k] = {"samples": [{"wall": 0.3, "proved": False}] * 3, "summary": {"wall": S(0.3)}}
        with self.assertRaises(SystemExit) as e:
            page(r)
        self.assertIn("refused", str(e.exception))

    def test_fastest_rust_includes_the_fat_build(self):
        r = make()
        set_run(r, "sieve", "rust-release-fat", 0.5)        # twice as fast as every other Rust build, and not the one called "same work, LTO"
        f = report.facts(r)
        self.assertAlmostEqual(f["run"]["sieve"]["ratio_best"], 2.0)
        self.assertEqual(f["run"]["sieve"]["best_name"], "rust-release-fat")
        text = page(r)
        self.assertIn("2.0 (v3 + LTO)", text)
        self.assertIn(f"all {len(RUST_RUN)} Rust builds", text)
        self.assertNotIn("three Rust columns", text)

    def test_one_limit_for_no_difference(self):
        r = make()
        set_run(r, "sieve", "rattle-O3", 1.08)
        f = report.facts(r)
        self.assertEqual(f["lose"], [])
        self.assertIn("sieve", f["level"])
        text = page(r)
        self.assertIn("slower on 0", text)
        self.assertIn(f"more than {report.NO_DIFFERENCE:.0%} away from 1", text)
        set_run(r, "sieve", "rattle-O3", 1.15)               # past the limit and past the spread: a difference, in the counts and the table
        self.assertEqual(report.facts(r)["lose"], ["sieve"])
        self.assertIn("slower on 1", page(r))

    def test_a_wide_spread_widens_the_limit(self):
        r = make()
        set_run(r, "sieve", "rattle-O3", 1.15, 0.25, 0.25)
        self.assertEqual(report.facts(r)["lose"], [])

    def test_spread_is_the_larger_distance(self):
        r = make()
        set_run(r, "sort", "rattle-O3", 1.0, 0.01, 0.19)     # q1 at -1%, q3 at +19%
        self.assertAlmostEqual(report.facts(r)["run"]["sort"]["spread_rattle"], 0.19)
        self.assertIn("within ±19% of the median for Rattle", page(r))

    def test_mimalloc_that_is_not_the_reason_is_not_called_the_reason(self):
        r = make()
        set_run(r, "binary_trees", "rattle-O3", 1.6)
        for k in ("binary_trees",):
            r["run_diag"][f"rattle-O3/{k}"] = entry(1.6)
            r["run_diag"][f"{SAME}-mimalloc/{k}"] = entry(0.8)
        for name in ("wordcount", "wordcount_fx", "wordcount_sip"):
            r["run_diag"][f"rattle-O3/{name}"] = entry(1.5)
            r["run_diag"][f"{SAME}-mimalloc/{name}"] = entry(0.9)
            r["run_diag"][f"{SAME}/{name}"] = entry(1.0)
        text = page(r)
        for phrase in ("allocator is the difference", "not the compiler", "accounts for", "lead", "I have not found", "-100%"):
            self.assertNotIn(phrase, text)
        self.assertIn("<td>2.0</td>", text)                 # the number is there: Rattle 1.6 over mimalloc 0.8

    def test_page_argues_nothing(self):
        text = page(make())
        for phrase in ("because", "the cause", "random key", "profile", "machine code", "unrolls", "fairer", "I read"):
            self.assertNotIn(phrase, text)

    def test_no_diag_stage(self):
        r = make()
        r["run_diag"] = {}
        text = page(r)
        self.assertNotIn("takes 0 ms", text)
        self.assertNotIn("mimalloc", text)

    def test_missing_stage_is_named(self):
        for stage, key in (("builds", "build"), ("sizes", "size")):
            r = make()
            r[key] = {}
            with self.assertRaises(SystemExit) as e:
                page(r)
            self.assertIn(f"`{stage}`", str(e.exception))
            self.assertIn("--stages", str(e.exception))

    def test_programs_without_a_proof_are_named(self):
        text = page(make())
        for p in ("sieve", "matmul", "sort", "wordcount", "binary_trees", "numbers", "nbody"):
            self.assertIn(f"<code>{p}</code>", text.split("I did not try the proof of")[1].split("</p>")[0])
        self.assertNotIn("<code>sha256</code>.", text.split("I did not try the proof of")[1].split("</p>")[0])

    def test_no_sentence_about_proofs_that_ran_for_all(self):
        r = make()
        for p in PROGS:
            for c in (1, 4):
                r["proof"][f"{p}@{c}cpu"] = {"samples": [{"wall": 5.0, "proved": True}] * 3, "summary": {"wall": S(5.0)}}
        self.assertNotIn("I did not try the proof", page(r))

    def test_raw_results_sentence_only_when_they_are_there(self):
        r = make()
        self.assertNotIn("raw samples of every run are in", page(r))
        self.assertNotIn("raw results of the run above", page(r))
        text = page(r, raw="results/results.json")
        self.assertIn("raw samples of every run are in", text)
        self.assertIn("results/results.json", text)

    def test_memory_is_not_claimed(self):
        self.assertNotIn("resident", page(make()))

    def test_tables_work_without_the_other_stages(self):
        r = make()
        r["build"], r["size"], r["run_debug"], r["run_diag"], r["proof"] = {}, {}, {}, {}, {}
        self.assertIn("RUN", report.text_tables(r))


def lede(text):
    """The first two paragraphs of the page as plain words."""
    import re
    top = text.split('<div class="part">')[0]
    return re.sub(r"<[^>]+>", "", top)


class TopOfThePage(unittest.TestCase):
    def test_the_worst_program_is_one_that_loses_by_the_rule(self):
        r = make()
        set_run(r, "sieve", "rattle-O3", 1.15)
        set_run(r, "sort", "rattle-O3", 1.30, 0.4, 0.4)      # slower, but inside its own spread: not a loss
        top = lede(page(r))
        self.assertIn("by up to 1.15 times (sieve)", top)
        self.assertNotIn("(sort)", top)

    def test_both_comparisons_are_in_the_first_paragraph_with_the_build_named(self):
        r = make()
        for p in PROGS:
            set_run(r, p, "rust-release-fat", 0.5)           # the LTO builds are twice as fast as Rattle everywhere
            set_run(r, p, "rust-release-fat-checked", 0.5)
        top = lede(page(r)).split("I measured")[0]
        self.assertIn("Rust built to do the same work", top)
        self.assertIn("the fastest of the 5 Rust builds", top)
        self.assertIn("slower on 8, by up to 2.0 times", top)
        self.assertIn("level on 8 of 8, faster on 0 and slower on 0", top)      # against the same-work build: still said
        self.assertLess(top.index("the fastest of the 5"), top.index("Rust built to do the same work"))   # the worse comparison first
        self.assertIn("Against the fastest Rust build: ", lede(page(r)))

    def test_where_rattle_loses_is_not_nowhere_when_the_fastest_rust_is_faster(self):
        r = make()
        for p in PROGS:
            set_run(r, p, "rust-release", 0.7)               # plain cargo build --release, 30 percent faster everywhere
        paragraph = lede(page(r)).split("I measured")[1]
        self.assertIn("Against Rust built to do the same work: nowhere.", paragraph)
        self.assertNotIn("Against the fastest Rust build: nowhere", paragraph)

    def test_when_they_agree_nothing_is_said_to_differ(self):
        self.assertNotIn("The two differ", lede(page(make())))
        r = make()
        set_run(r, "nbody", "rust-release-fat", 0.5)
        self.assertIn("The two differ for nbody", lede(page(r)))

    def test_counts_come_from_what_was_measured(self):
        r = make()
        r["program_lines"] = {p: 20 + 10 * i for i, p in enumerate(PROGS)}
        text = page(r)
        self.assertIn("Eight programs of 20 to 90 lines each are not", text)
        self.assertIn("on eight programs", text.split("\n")[1])
        # one program only, as with --only
        one = make()
        for k in [k for k in one["run"] if not k.endswith("/sieve")]: del one["run"][k]
        for sec in ("build", "run_debug", "run_diag"):
            for k in [k for k in one[sec] if not k.endswith("/sieve") and not k.split("/")[1].startswith(("binary_trees", "wordcount"))]: del one[sec][k]
        one["program_lines"] = {"sieve": 31}
        for k in [k for k in one["proof"] if k.startswith("sha256")]: del one["proof"][k]
        text = page(one)
        self.assertIn("one program", text)
        self.assertNotIn("1 programs", text)
        self.assertNotIn("Eight programs", text)
        self.assertIn("One program of 31 lines is not a compiler’s test suite", text)
        self.assertNotIn("20 to 100", text)

    def test_a_noisy_row_that_counts_as_level_is_named(self):
        r = make()
        set_run(r, "sort", "rattle-O3", 1.30, 0.4, 0.4)
        top = lede(page(r))
        self.assertIn("Counted as level although the ratio is more than 10% from 1, because the spread is wider: against the same-work build sort (1.30)", top)
        self.assertNotIn("Counted as level", lede(page(make())))

    def test_all_programs_differ_is_said_shortly(self):
        r = make()
        for p in PROGS:
            set_run(r, p, "rust-release-fat", 0.5)
        self.assertIn("The two differ for every program.", lede(page(r)))

    def test_a_slower_plain_build_is_said_where_rattle_loses(self):
        r = make()
        for p in PROGS:
            r["build"][f"rattle-dev/{p}"] = entry(4.0)
        self.assertIn("The plain build takes 4.0 times as long as cargo build.", lede(page(r)).split("I measured")[1])
        self.assertNotIn("The plain build takes", lede(page(make())))

    def test_the_proof_of_each_program_is_shown_only_when_it_exists(self):
        self.assertNotIn("a few dozen", page(make()))


class PlantedBugs(unittest.TestCase):
    """Each test fails if one particular mistake is made in report.py (a reviewer planted them to see what these tests miss)."""

    def test_the_spread_of_rust_counts_in_the_limit(self):
        r = make()
        set_run(r, "sieve", SAME, 1.0, 0.25, 0.25)          # Rust is noisy, Rattle is not
        set_run(r, "sieve", "rattle-O3", 1.15)
        self.assertEqual(report.facts(r)["lose"], [])

    def test_the_spread_of_rattle_counts_in_the_limit(self):
        r = make()
        set_run(r, "sieve", "rattle-O3", 1.15, 0.25, 0.25)
        self.assertEqual(report.facts(r)["lose"], [])

    def test_the_spread_is_also_read_from_below(self):
        r = make()
        set_run(r, "sort", "rattle-O3", 1.0, 0.19, 0.01)    # q1 at -19%, q3 at +1%
        self.assertAlmostEqual(report.facts(r)["run"]["sort"]["spread_rattle"], 0.19)

    def test_the_spread_of_the_fastest_rust_counts_against_it(self):
        r = make()
        set_run(r, "sieve", "rust-release-fat", 0.8, 0.25, 0.25)
        set_run(r, "sieve", "rattle-O3", 1.0)               # 1.25 against the fat build, inside its spread
        self.assertEqual(report.facts(r)["lose_best"], [])

    def test_rattle_wins_by_the_same_limit(self):
        r = make()
        set_run(r, "sieve", "rattle-O3", 0.92)              # 8 percent faster: not a difference
        set_run(r, "sort", "rattle-O3", 0.85)               # 15 percent faster: a win
        f = report.facts(r)
        self.assertEqual(f["win"], ["sort"])
        self.assertIn("sieve", f["level"])
        self.assertEqual(f["lose"], [])
        self.assertIn("faster on 1 and slower on 0", lede(page(r)))

    def test_a_win_is_not_a_loss_in_the_other_direction(self):
        r = make()
        set_run(r, "sort", "rattle-O3", 0.5)
        f = report.facts(r)
        self.assertEqual((f["win"], f["lose"], f["win_best"], f["lose_best"]), (["sort"], [], ["sort"], []))

    def test_as_fast_goes_the_right_way(self):
        self.assertEqual(report.as_fast(5.0), "5.0 times as fast as")
        self.assertEqual(report.as_fast(0.5), "2.0 times as slow as")
        self.assertEqual(report.as_fast(1.05), "about as fast as")
        self.assertEqual(report.as_fast(0.95), "about as fast as")

    def test_the_first_sentence_says_slower_when_the_build_is_slower(self):
        r = make()
        for p in PROGS:
            r["build"][f"rattle-dev/{p}"] = entry(4.0)       # Rattle's plain build takes four times as long as cargo build
        self.assertIn("4.0 times as slow as cargo build", lede(page(r)))
        self.assertIn("5.0 times as fast as cargo build", lede(page(make())))

    def test_the_debug_run_ratios_are_rust_over_rattle(self):
        text = page(make())      # Rust's debug run 1.0 s, with opt-level=1 0.5 s, Rattle's 0.4 s
        self.assertIn("is 2.50 for <code>cargo build</code> and 1.25 for the <code>opt-level=1</code>", text)

    def test_the_build_ratios_are_rust_over_rattle(self):
        text = page(make())      # cargo 1.0 s, rustc 0.9 s, opt-level 1 2.0 s, Rattle's plain build 0.2 s; -O3 2.2 s against release 2.0 s
        self.assertIn("5.0 for <code>cargo build</code>, 4.5 for <code>rustc</code> alone, 10.0 for Cargo with <code>opt-level=1</code>", text)
        self.assertIn("divided by <code>cargo build --release</code>: 1.10", text)

    def test_the_size_ratio_is_rust_over_rattle(self):
        self.assertIn("geometric mean over the programs: 2.50", page(make()))      # 200000 over 80000

    def test_the_label_of_the_page_is_the_release_that_was_measured(self):
        r = make()
        for version, label in (("0.1.0-preview.3", "Rattle preview 3"), ("0.2.0", "Rattle 0.2.0")):
            r["environment"]["rattle_package_VERSION"] = f"version {version}\ncommit abc"
            self.assertEqual(report.release_label(r), label)
        del r["environment"]["rattle_package_VERSION"]
        with self.assertRaisesRegex(SystemExit, "--label"):
            report.release_label(r)


if __name__ == "__main__":
    unittest.main()
