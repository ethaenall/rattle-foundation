#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Tests of tools/fuzz/generate.py and run.py (no Rattle compiler required):
    python3 -m unittest discover -s tools/fuzz -p 'test_*.py'
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import generate  # noqa: E402
import night  # noqa: E402
import plant  # noqa: E402
import reduce  # noqa: E402
import run  # noqa: E402


def ran(status=0, out=b"1\n", err=b""):
    return run.Result(status, out, err)


RUSTC_PANIC = b"\nthread 'main' (7) panicked at p.rs:3:48:\nattempt to add with overflow\nnote: run with `RUST_BACKTRACE=1`\n"
RATTLE_PANIC = b"panicked at p.rt:3:47:\nattempt to add with overflow\n"


class Generate(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run(
            [sys.executable, "-B", str(HERE / "generate.py"), *args],
            cwd=HERE.parents[1],
            capture_output=True,
            text=True,
        )

    def test_help_options_print_usage_and_exit_successfully(self):
        for option in ("--help", "-h"):
            with self.subTest(option=option):
                result = self.run_script(option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage: generate.py SEED", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_a_non_integer_seed_is_a_one_line_usage_error(self):
        result = self.run_script("not-a-seed")
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stdout + result.stderr)
        self.assertEqual(len((result.stdout + result.stderr).splitlines()), 1)

    def test_the_groups_are_named_in_the_usage_and_by_the_help(self):
        result = self.run_script("--help")
        self.assertIn("usage: generate.py SEED [GROUP,GROUP,...|none]", result.stdout)
        for group in generate.FEATURES:
            self.assertIn(group, result.stdout)

    def test_a_seed_and_groups_give_the_same_program_as_the_function(self):
        for seed, groups in ((3, "ints,floats"), (5, "none")):
            result = self.run_script(str(seed), groups)
            self.assertEqual(result.returncode, 0, result.stderr)
            only = [g for g in groups.split(",") if g != "none"]
            self.assertEqual(result.stdout.replace("\r\n", "\n"), generate.generate(seed, only))

    def test_an_unknown_group_or_too_many_arguments_is_a_one_line_error(self):
        for args in (("3", "ints,nope"), ("3", "ints", "floats")):
            result = self.run_script(*args)
            self.assertEqual(result.returncode, 2, args)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(len((result.stdout + result.stderr).splitlines()), 1, args)

    def test_a_seed_gives_the_same_program_in_another_process(self):
        for seed in (0, 17):
            texts = {subprocess.run([sys.executable, "-B", str(HERE / "generate.py"), str(seed)], capture_output=True,
                                    env={**os.environ, "PYTHONHASHSEED": hashes}, check=True).stdout for hashes in ("1", "2")}
            self.assertEqual(len(texts), 1)
            self.assertEqual(texts.pop().decode().replace("\r\n", "\n"), generate.generate(seed))

    def test_seeds_differ(self):
        self.assertEqual(len({generate.generate(seed) for seed in range(20)}), 20)

    def test_the_programs_together_use_each_construct(self):
        text = "".join(generate.generate(seed) for seed in range(100))
        for part in ("struct S0", "enum E0", "Vec<", "match ", "loop {", "while ", "for ", ".wrapping_", ".checked_",
                     ".push(", ".iter_mut()", "return ", "break 'l", "continue 'l", ".unwrap()"):
            self.assertIn(part, text)

    GROUPS = {"ints": ("u128", "i128", "usize", "isize"), "intops": (".leading_zeros()", ".abs_diff(", ".rem_euclid(", "from_be_bytes"),
              "floats": ("f64", ".sqrt()", "fb64(", ".mul_add("), "refs": ("let r = &mut", "std::mem::swap(", ".split_at_mut("),
              "slices": ("@ ..", ".partition_point(", "let [d", ".windows(2)"), "strings": ("String::from(", ".parse::<", ".char_indices()"),
              "fmt": ("{:#?}", "{:x}", "derive(Clone, Copy, Debug)"), "closures": ("|z: ", ".inspect(|x|", "move |z"),
              "traits": ("trait Acc0", "impl Iterator for Count0", "partial_cmp"), "dyn": ("Box<dyn Animal>", "Rc::downgrade", "make("),
              "drop": ("impl Drop for D", "drop(", "mem::forget"), "order": ("fn tv<X>", "tv(", "let mut x"),
              "consts": ("const K0", "static TABLE", "const fn cf0"), "atomics": ("compare_exchange(", "fetch_update", "Ordering::SeqCst"),
              "collections": ("BinaryHeap", "BTreeMap", "HashMap"), "unsafe": ("write_unaligned", "as_mut_ptr()", "unsafe {"),
              "layout": ("offset_of!", "size_of::<", "#[repr(C)]"), "patterns": ("enum Pm0", " @ ", "Pm0::V"),
              "abi": ("fn af0(", "fn(", "arec("), "kernels": ('println!("k',),
              "counted": (".map_while(", "|acc: &mut", ".inspect(|&x", ".step_by("),
              "captures": ("move || {", "= |x", "move |x"),
              "shifts": ("println!(\"h", "overflowing_shr(", "rotate_right("), "casts": ("as f32).to_bits()", " as char", "f64::NAN) as"),
              "tryops": ("fn te_parse", "collect::<Result<Vec<_>, _>>()", "sum::<Option<u32>>()"),
              "flow": ("let Some(q)", "while let Some(top)", "'a"), "exits": ("assert_eq!(v, v.wrapping_add(0))", "assert!(v == v,", "std::process::exit("),
              "recenums": ("enum RTree<T>", "RLst::Cons", "ex_eval("), "wheres": ("trait RShape", "wh_total(", "wh_apply("),
              "implargs": ("fn ia_adder", "impl FnMut", "&impl RDescribe"), "updates": ("struct RCfg", "..Default::default()", "..base.clone()"),
              "threads": ("std::thread::spawn", "thread::scope", "mpsc::channel")}

    def test_every_group_is_tested_and_a_group_alone_makes_its_constructs(self):
        self.assertEqual(sorted(self.GROUPS), sorted(generate.FEATURES))
        for group, parts in self.GROUPS.items():
            text = "".join(generate.generate(seed, [group]) for seed in range(60))
            for part in parts:
                self.assertIn(part, text, group)
            self.assertNotIn(parts[0], "".join(generate.generate(seed, []) for seed in range(60)), group)

    def test_zip_comes_before_any_closure_with_an_effect_in_the_counted_chains(self):
        for seed in range(150):
            for line in generate.generate(seed, ["counted"]).splitlines():
                if ".zip(" in line:
                    before = line[:line.index(".zip(")]
                    self.assertNotRegex(before, r"\.(map|inspect)\(")

    def test_leaving_a_group_out_changes_no_other_choice_of_the_seed(self):
        for seed in range(20):
            self.assertEqual(generate.Generator(seed).risky, generate.Generator(seed, []).risky)
            self.assertEqual(generate.generate(seed, []), generate.generate(seed, []))

    def test_the_arguments_of_a_call_hide_no_name_of_the_state(self):
        # Seed 1760 passed a struct as `a4`, which hid the array `a4` that the next statement indexed (rustc: E0608).
        for seed in list(range(300)) + [1760]:
            text = generate.generate(seed)
            state = set(re.findall(r"\blet mut ([a-z]+\d+)\b", text))
            for name in re.findall(r"\blet ([a-z]+\d+) =", text):
                self.assertNotIn(name, state, f"seed {seed}")

    @unittest.skipUnless(shutil.which("rustc"), "rustc is needed")
    def test_rustc_accepts_the_programs_and_they_end(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            for seed, only in [(1760, None)] + [(s, None) for s in range(6)] + [(s, [g]) for g in generate.FEATURES for s in range(2)]:
                Path(work, "p.rs").write_text(generate.generate(seed, only), encoding="utf-8")
                built = run.limited(["rustc", *run.RUSTC_FLAGS, "p.rs", "-o", "p" + run.EXE], work, 300)
                self.assertEqual(built.status, 0, f"seed {seed} {only}: " + built.err.decode())
                got = run.limited([str(Path(work, "p" + run.EXE))], work, 30)
                self.assertTrue(got.status == 101 or 0 <= got.status < 128)
                self.assertTrue(got.out or got.status == 101)


# Seeds 0 to 9 with the hash of the program that tools/fuzz/generate.py wrote for each before the last ten groups were added (sha256 of the text, first 16 hex digits).
BEFORE_THE_EDGE_GROUPS = {0: 'c012f5e5cce10c41', 1: '94a9bd2966295672', 2: 'b94328380baf3a74', 3: 'c1d80d6f566f7caf', 4: '5fdd910166b740bf', 5: 'c2e98fe309463aca', 6: 'db70d4435dc1ecc0', 7: 'c4395d656d4b7927', 8: 'f0989f5cc6be23f8', 9: '38a83b49bba2e556'}


class EdgeGroups(unittest.TestCase):
    def test_a_seed_that_leaves_the_later_groups_out_makes_the_program_it_made_before(self):
        import hashlib
        old_groups = generate.FEATURES[:-10]
        for seed, digest in BEFORE_THE_EDGE_GROUPS.items():
            self.assertEqual(hashlib.sha256(generate.generate(seed, old_groups).encode()).hexdigest()[:16], digest, seed)

    def test_the_new_groups_are_the_last_ten_and_drawn_apart(self):
        self.assertEqual(generate.FEATURES[-10:], generate.EDGE_FEATURES + generate.MORE_FEATURES)
        self.assertEqual(generate.EDGE_FEATURES, ["shifts", "casts", "tryops", "flow", "exits"])
        self.assertEqual(generate.MORE_FEATURES, ["recenums", "wheres", "implargs", "updates", "threads"])
        for seed in range(30):
            self.assertEqual(generate.generate(seed, ["shifts", "casts"]), generate.generate(seed, ["shifts", "casts"]))

    def test_an_exit_code_comes_once_and_only_in_a_program_that_does_not_panic(self):
        for seed in range(120):
            text = generate.generate(seed, ["exits"])
            self.assertLessEqual(text.count("std::process::exit("), 2)
            if generate.Generator(seed).risky:
                self.assertNotIn("std::process::exit(", text)

    def test_run_py_takes_an_exit_code_of_the_program_as_the_reference(self):
        self.assertIsNone(run.difference(ran(37), ran(37)))
        self.assertIn("exit status", run.difference(ran(37), ran(5)))


class Planted(unittest.TestCase):
    """A fault that only one group of forms can find (plant.py): the group's programs differ from the faulty build's, and
    no other group, and not the base, writes the text that the fault looks for."""

    def applicable(self, name, group, count):
        fault = plant.PLANTS[name][1]
        found = []
        for seed in range(1000):
            if group in generate.Generator(seed, [group]).features:
                text = generate.generate(seed, [group])
                if fault(text) != text:
                    found.append(seed)
                    if len(found) == count:
                        break
        return found

    def test_no_other_group_writes_what_a_fault_looks_for(self):
        for name, (group, fault) in plant.PLANTS.items():
            for other in [[]] + [[g] for g in generate.FEATURES if g != group]:
                for seed in range(25):
                    text = generate.generate(seed, other)
                    self.assertEqual(fault(text), text, f"{name} {other} seed {seed}")

    @unittest.skipUnless(shutil.which("rustc"), "rustc is needed")
    def test_each_fault_is_found_by_the_group_it_belongs_to(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as work:
            for name, (group, fault) in plant.PLANTS.items():
                seeds = self.applicable(name, group, 40)
                self.assertTrue(seeds, name)
                found = False
                for seed in seeds:
                    text = generate.generate(seed, [group])
                    runs = []
                    for label, body in (("good", text), ("bad", fault(text))):
                        Path(work, "p.rs").write_text("\n" + body, encoding="utf-8", newline="\n")
                        built = run.limited(["rustc", *run.RUSTC_FLAGS, "p.rs", "-o", label + run.EXE], work, 300)
                        self.assertEqual(built.status, 0, f"{name} seed {seed}: " + built.err.decode()[-600:])
                        runs.append(run.limited([str(Path(work, label + run.EXE))], work, 30))
                    if run.difference(runs[0], runs[1]) is not None:
                        found = True
                        break
                self.assertTrue(found, f"{name}: none of seeds {seeds} shows the fault")


class Reduce(unittest.TestCase):
    PROGRAM = "\n".join(["fn helper() -> u8 {", "    let a = 1;", "    a + 2", "}", "struct S { x: u8 }", "fn main() {",
                         "    let mut v = 0u8;", "    for i in 0..3 {", "        v += i;", "        println!(\"{}\", v);", "    }",
                         "    if v > 1 {", "        println!(\"big\");", "        let boom = v / 0;", "        println!(\"{}\", boom);", "    }",
                         "    let s = S { x: 3 };", "    println!(\"{}\", s.x);", "}", ""])

    def test_it_keeps_the_lines_that_show_the_fault_and_drops_the_rest(self):
        small = reduce.reduce(self.PROGRAM, lambda text: "let boom = v / 0;" in text and text.count("{") == text.count("}"))
        self.assertIn("let boom = v / 0;", small)
        self.assertLessEqual(len(small.splitlines()), 5)
        self.assertNotIn("helper", small)
        self.assertNotIn("struct S", small)

    def test_a_text_without_its_blank_lines_is_returned_only_if_it_still_shows_the_fault(self):
        program = "fn main() {\n    let a = 1;\n\n    println!(\"{}\", a);\n}\n"
        small = reduce.reduce(program, lambda text: "\n\n" in text and "println!" in text)
        self.assertIn("\n\n", small)  # the blank line is part of what shows the fault: it stays
        small = reduce.reduce(program, lambda text: "println!" in text)
        self.assertNotIn("\n\n", small)

    def test_the_text_that_does_not_show_the_fault_is_refused(self):
        with self.assertRaises(ValueError):
            reduce.reduce(self.PROGRAM, lambda text: False)

    def test_it_stops_at_the_budget(self):
        calls = []
        small = reduce.reduce(self.PROGRAM, lambda text: calls.append(1) or True, calls=5)
        self.assertLessEqual(len(calls), 5)
        self.assertTrue(small)

    def test_a_generated_program_gets_small_with_a_fake_compiler(self):
        text = generate.generate(6, ["tryops"])
        fault = plant.PLANTS["question_mark_that_does_not_return"][1]
        self.assertNotEqual(fault(text), text)
        small = reduce.reduce(text, lambda t: "te_chain(" in t and t.count("{") == t.count("}") and fault(t) != t)
        self.assertLess(len(small.splitlines()), len(text.splitlines()) // 3)


class Night(unittest.TestCase):
    TABLE = ("seed {a}: default same; -O3 same\nseed {b}: default same; -O3 {kind}  something\n\n  default  same 8\n  -O3      same 4\n"
             "  -O3      {kind} {n}\n")

    def night(self, kind="same", n=0, minutes=0.02):
        calls = []
        ticks = iter(range(0, 10000, 1))

        def runner(command, **kwargs):
            calls.append(command)
            if "run.py" in command[2]:
                text = self.TABLE.format(a=int(command[command.index("--start") + 1]), b=int(command[command.index("--start") + 1]) + 1,
                                         kind=kind, n=n)
                return subprocess.CompletedProcess(command, 1 if kind != "same" else 0, text, "")
            Path(command[command.index("--out") + 1]).mkdir(parents=True, exist_ok=True)
            return subprocess.CompletedProcess(command, 0, "reduced", "")

        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder, "build.sh")
            script.write_text("")
            out = Path(folder, "out")
            Path(out, "found", "seed-2000000001").mkdir(parents=True)
            Path(out, "found", "seed-2000000001", "p.rs").write_text("fn main() {}\n")
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                status = night.main(["--rattle", str(script), "--out", str(out), "--first-seed", "2000000000", "--minutes", str(minutes)],
                                    runner=runner, clock=lambda: next(ticks) * 10.0)
            return status, said.getvalue(), calls, (out / "summary.md").read_text()

    def test_the_first_seed_is_printed_and_the_new_seed_follows_from_the_date(self):
        import datetime
        status, said, _, _ = self.night()
        self.assertIn("seeds from 2000000000 on", said)
        self.assertEqual(night.first_seed(datetime.date(2026, 1, 2)) - night.first_seed(datetime.date(2026, 1, 1)), night.DAY)
        self.assertGreater(night.first_seed(datetime.date(2026, 1, 1)), 100_000 * 15 * 366 * 10)

    def test_a_night_without_a_difference_is_green_and_counts(self):
        status, _, calls, summary = self.night(minutes=2)
        self.assertEqual(status, 0)
        self.assertIn("builds compared", summary)
        self.assertTrue(all("reduce.py" not in " ".join(c) for c in calls))

    def test_a_build_that_was_too_slow_makes_the_night_untrusted_not_green(self):
        status, _, _, summary = self.night("slow", 1, minutes=2)
        self.assertEqual(status, 2)
        self.assertIn("slow", summary)

    def test_a_difference_is_red_names_its_seed_and_is_reduced(self):
        status, _, calls, summary = self.night("differs", 1, minutes=2)
        self.assertEqual(status, 1)
        self.assertIn("A difference", summary)
        self.assertTrue(any("reduce.py" in c[2] for c in calls))

    def test_the_night_keeps_its_programs_on_the_machine_and_the_levels_are_three(self):
        source = (HERE / "night.py").read_text(encoding="utf-8")
        self.assertIn('"--o3-every", "2", "--whole-program-every", "4"', source)


# A small stand-in for the Rattle compiler: it takes the arguments that a build script takes (`p.rt OUT [flags]`), builds the program
# with rustc, and when a flag is -O3 it makes the program print one line more. So a program differs at -O3 and at no other level.
STAND_IN = """import subprocess, sys
src, out, flags = sys.argv[1], sys.argv[2], sys.argv[3:]
text = open(src, encoding="utf-8").read().replace("#![dialect(Rust)]\\n", "", 1)
if "-O3" in flags:
    text = text.replace("fn main() {", 'fn main() { println!("planted");', 1)
open("stand_in.rs", "w", encoding="utf-8", newline="\\n").write("\\n" + text)
sys.exit(subprocess.run(["rustc", "--edition", "2021", "-A", "warnings", "-A", "arithmetic_overflow", "-A", "unconditional_panic",
                         "stand_in.rs", "-o", out]).returncode)
"""


def stand_in_compiler(folder):
    """The path of a build script (build.sh, or build.cmd on Windows) that runs STAND_IN."""
    script = Path(folder, "stand_in.py")
    script.write_text(STAND_IN, encoding="utf-8")
    if os.name == "nt":
        build = Path(folder, "build.cmd")
        build.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8", newline="")
    else:
        build = Path(folder, "build.sh")
        build.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        build.chmod(0o755)
    return build


@unittest.skipUnless(shutil.which("rustc"), "rustc is needed")
class RealProcesses(unittest.TestCase):
    """The commands that night.py and the documentation give, really started, with the stand-in for the compiler. A fake runner
    had hidden that `--level -O3` ends with "expected one argument", and that a relative `--rattle` is not found from the
    temporary folder that the builds run in."""

    def test_reduce_py_takes_level_with_equals_and_a_relative_rattle(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            build = stand_in_compiler(folder)
            Path(folder, "p.rs").write_text("\nfn extra() -> u8 { 3 }\nfn main() {\n    let a = extra();\n    println!(\"{}\", a);\n}\n")
            done = subprocess.run([sys.executable, "-B", str(HERE / "reduce.py"), "--rattle", build.name, "--file", "p.rs",
                                   "--level=-O3", "--out", "small", "--max-minutes", "3"], cwd=folder, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            small = Path(folder, "small", "p.rt").read_text()
            self.assertNotIn("extra", small)
            self.assertIn("fn main", small)
            bare = subprocess.run([sys.executable, "-B", str(HERE / "reduce.py"), "--rattle", build.name, "--file", "p.rs",
                                   "--level", "-O3"], cwd=folder, capture_output=True, text=True)
            self.assertNotEqual(bare.returncode, 0)  # the bare form is what the documentation no longer says

    def test_night_py_really_runs_run_py_and_reduce_py_and_keeps_the_small_program(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            build = stand_in_compiler(folder)
            out = Path(folder, "night")
            done = subprocess.run([sys.executable, "-B", str(HERE / "night.py"), "--rattle", str(build), "--out", str(out), "--first-seed", "7",
                                   "--minutes", "0.05", "--reduce-minutes", "2"], cwd=folder, capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stdout + done.stderr)  # a difference at -O3
            seeds = sorted(p for p in Path(out, "found").glob("seed-*"))
            self.assertTrue(seeds, done.stdout)
            kept = [p for p in seeds if Path(p, "reduced", "p.rt").exists()]
            self.assertTrue(kept, "no reduced program: " + "".join(Path(p, "reduce.txt").read_text() for p in seeds if Path(p, "reduce.txt").exists()))
            original = Path(kept[0], "p.rs").read_text().count("\n")
            self.assertLess(Path(kept[0], "reduced", "p.rt").read_text().count("\n"), original)


class Difference(unittest.TestCase):
    def test_equal_runs(self):
        self.assertIsNone(run.difference(ran(), ran()))

    def test_another_output(self):
        self.assertIn("line 2", run.difference(ran(out=b"1\n2\n"), ran(out=b"1\n3\n")))
        self.assertIn("(ended)", run.difference(ran(out=b"1\n2\n"), ran(out=b"1\n")))

    def test_another_exit_status(self):
        self.assertIn("exit status", run.difference(ran(), ran(run.RATTLE_PANIC[0])))

    def test_the_documented_status_of_a_panic_is_no_difference(self):
        self.assertIsNone(run.difference(ran(101, err=RUSTC_PANIC), ran(run.RATTLE_PANIC[0], err=RATTLE_PANIC)))

    def test_a_panic_in_128_bit_arithmetic_has_no_place_but_the_message(self):
        reference = ran(101, err=RUSTC_PANIC)
        self.assertIsNone(run.difference(reference, ran(run.RATTLE_PANIC[0], err=b"panicked: attempt to add with overflow\n")))
        self.assertIn("panic", run.difference(reference, ran(run.RATTLE_PANIC[0], err=b"panicked: attempt to subtract with overflow\n")))

    def test_a_signed_128_bit_division_says_zero_and_overflow_in_one_message(self):
        divide = RUSTC_PANIC.replace(b"attempt to add with overflow", b"attempt to divide with overflow")
        merged = b"panicked: attempt to divide by zero, or with overflow\n"
        self.assertIsNone(run.difference(ran(101, err=divide), ran(run.RATTLE_PANIC[0], err=merged)))
        self.assertIsNone(run.difference(ran(101, err=divide.replace(b"with overflow", b"by zero")), ran(run.RATTLE_PANIC[0], err=merged)))
        self.assertIn("panic", run.difference(ran(101, err=RUSTC_PANIC), ran(run.RATTLE_PANIC[0], err=merged)))

    def test_rattle_says_a_range_out_of_bounds_in_fewer_words(self):
        short = b"panicked at p.rt:3:47:\nrange out of bounds, or not on a char boundary\n"
        for message in (b"slice index starts at 2 but ends at 1", b"range end index 9 out of range for slice of length 4",
                        b"byte index 3 is not a char boundary; it is inside 'x' (bytes 2..4) of `abc`", b"begin <= end (4 <= 2) when slicing `ab`"):
            err = RUSTC_PANIC.replace(b"attempt to add with overflow", message)
            self.assertIsNone(run.difference(ran(101, err=err), ran(run.RATTLE_PANIC[0], err=short)), message)
        self.assertIn("panic", run.difference(ran(101, err=RUSTC_PANIC), ran(run.RATTLE_PANIC[0], err=short)))

    def test_the_messages_of_rustc_1_100_for_a_cut_string_and_a_bad_range(self):
        short = b"panicked at p.rt:3:47:\nrange out of bounds, or not on a char boundary\n"
        for message in (b"end byte index 2 is not a char boundary; it is inside '\xc3\xa9' (bytes 1..3 of string)",
                        b"start byte index 2 is not a char boundary; it is inside '\xc3\xa9' (bytes 1..3 of string)",
                        b"end byte index 20 is out of bounds for string of length 6",
                        b"start byte index 20 is out of bounds for string of length 6", b"byte range starts at 4 but ends at 2",
                        b"range start index 4 out of range for slice of length 3"):
            err = RUSTC_PANIC.replace(b"attempt to add with overflow", message)
            self.assertIsNone(run.difference(ran(101, err=err), ran(run.RATTLE_PANIC[0], err=short)), message)

    def test_a_panic_must_be_the_same_one(self):
        reference = ran(101, err=RUSTC_PANIC)
        for err in (RATTLE_PANIC.replace(b"add", b"subtract"), RATTLE_PANIC.replace(b":3:", b":4:"), b""):
            self.assertIn("panic", run.difference(reference, ran(run.RATTLE_PANIC[0], err=err)))
        self.assertIn("panicked", run.difference(reference, ran(0)))

    def test_a_program_that_does_not_end(self):
        self.assertIn("in time", run.difference(ran(), ran(None)))

    def test_refusal_and_crash(self):
        self.assertTrue(run.refusal(ran(1, b"", b"error[E0599]: no method named `x`\n")))
        self.assertFalse(run.refusal(ran(1, b"", b"panicked at a.rt:1:1:\nerror")))
        self.assertFalse(run.refusal(ran(0xC000001D, b"", b"error")))


class Run(unittest.TestCase):
    """main(), with a fake in place of both compilers and of the programs."""

    def campaign(self, rattle_build=ran(), rattle_run=ran(), rustc_build=ran(), extra=()):
        def limited(command, cwd, seconds):
            name = Path(command[0]).name
            if name == "rustc":
                return rustc_build
            if name == "build.sh":
                if rattle_build.status == 0:
                    Path(cwd, command[2]).write_bytes(b"")
                return rattle_build
            return ran() if name.startswith("reference") else rattle_run

        with tempfile.TemporaryDirectory() as folder, mock.patch.object(run, "limited", limited):
            script = Path(folder, "build.sh")
            script.write_text("")
            out, said = Path(folder, "out"), io.StringIO()
            with contextlib.redirect_stdout(said):
                status = run.main(["--rattle", str(script), "--seeds", "2", "--out", str(out), *extra])
            kept = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
            return status, said.getvalue(), kept

    def test_no_difference(self):
        status, said, kept = self.campaign(extra=["--o3-every", "2", "--baseline-every", "2", "--whole-program-every", "1"])
        self.assertEqual((status, kept), (0, []))
        self.assertRegex(said, r"-O3 +same +1\b")
        self.assertRegex(said, r"--baseline +same +1\b")
        self.assertRegex(said, r"-O3 --whole-program +same +2\b")
        self.assertRegex(said, r"default +same +2\b")

    def test_a_difference_keeps_the_seed_and_the_file(self):
        status, said, kept = self.campaign(rattle_run=ran(out=b"2\n"))
        self.assertEqual(status, 1)
        self.assertIn("seed 1: default differs", said)
        self.assertEqual(kept[:3], ["seed-0/p.rs", "seed-0/p.rt", "seed-0/report.txt"])

    def test_a_refused_program_is_no_miscompilation(self):
        status, said, kept = self.campaign(rattle_build=ran(1, b"", b"error: no such thing\n"))
        self.assertEqual(status, 2)  # nothing was compared
        self.assertIn("refused 2 times: error: no such thing", said)
        self.assertNotIn("differs", said)
        self.assertEqual(len(kept), 6)

    def test_a_compiler_crash(self):
        status, said, _ = self.campaign(rattle_build=ran(139, b"", b""))
        self.assertEqual(status, 1)
        self.assertIn("crashed", said)

    def test_rustc_refusing_is_a_fault_of_the_generator(self):
        status, said, _ = self.campaign(rustc_build=ran(1, b"", b"error: bad\n"))
        self.assertEqual(status, 2)
        self.assertIn("generator", said)


if __name__ == "__main__":
    unittest.main()
