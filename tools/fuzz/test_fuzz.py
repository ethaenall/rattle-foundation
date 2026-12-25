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
              "captures": ("move || {", "= |x", "move |x")}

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
                self.assertIn(got.status, (0, 101))
                self.assertTrue(got.out or got.status == 101)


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
