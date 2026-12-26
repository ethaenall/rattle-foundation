# SPDX-License-Identifier: Apache-2.0
"""Boundary checks for the reference interpreter and independent word table."""
import shutil
import struct
import subprocess
import unittest

from a64check.spec import encode, evaluate


HIGH = 1 << 63
MAX = (1 << 64) - 1


class SpecificationTests(unittest.TestCase):
    def test_empty_program_is_one_return(self):
        self.assertEqual(encode(""), [0xD65F03C0])
        self.assertEqual(evaluate("", MAX, 0, 15), (MAX, 15, 1))

    def test_input_domain(self):
        for program in ("C", "0", "a\n", "a" * 49, "c" * 33, ["a"], b"a"):
            with self.subTest(program=program):
                with self.assertRaises(ValueError):
                    encode(program)
                with self.assertRaises(ValueError):
                    evaluate(program, 0, 0, 0)
        for args in ((-1, 0, 0), (0, MAX + 1, 0), (1, 2, 16), (1, 2, -1),
                     (0.0, 0, 0), (True, 1, 1), (1, 2, False)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                evaluate("", *args)

    def test_ordinary_alu_wraps_and_preserves_flags(self):
        for op, x, y, expected in (
            ("a", MAX, 1, 0), ("s", 0, 1, MAX), ("x", MAX, HIGH, HIGH - 1),
            ("f", MAX, 1, 8191), ("t", HIGH + 1, 0, HIGH + 5),
            ("m", 1, HIGH + 1, MAX - 126), ("az", MAX, 1, 0),
        ):
            with self.subTest(op=op):
                self.assertEqual(evaluate(op, x, y, 15), (expected, 15, len(op) + 1))

    def test_adds_carry_and_signed_overflow_are_independent(self):
        for x, y, result, flags in (
            (0, 0, 0, 4), (MAX, 1, 0, 6), (HIGH - 1, 1, HIGH, 9),
            (HIGH, HIGH, 0, 7), (HIGH, MAX, HIGH - 1, 3), (1, 2, 3, 0),
        ):
            with self.subTest(x=x, y=y):
                self.assertEqual(evaluate("p", x, y, 15), (result, flags, 2))

    def test_subs_and_cmp_agree_on_flags_only(self):
        for x, y, result, flags in (
            (0, 1, MAX, 8), (5, 2, 3, 2), (HIGH, 1, HIGH - 1, 3),
            (HIGH - 1, MAX, HIGH, 9), (MAX, MAX, 0, 6), (0, MAX, 1, 0),
        ):
            with self.subTest(x=x, y=y):
                self.assertEqual(evaluate("q", x, y, 15), (result, flags, 2))
                self.assertEqual(evaluate("v", x, y, 15), (x, flags, 2))

    def test_ands_clears_carry_and_overflow(self):
        self.assertEqual(evaluate("k", MAX, HIGH, 15), (HIGH, 8, 2))
        self.assertEqual(evaluate("k", 2, 1, 15), (0, 4, 2))
        self.assertEqual(evaluate("k", MAX, 1, 15), (1, 0, 2))

    def test_branches_for_all_incoming_flags(self):
        for flags in range(16):
            n, z, carry, overflow = f"{flags:04b}"
            for op, skip, changed in (
                ("e", z == "1", 11), ("l", n != overflow, 9),
                ("b", carry == "1", 9), ("z", False, 13),
            ):
                with self.subTest(op=op, flags=flags):
                    expected, steps = (10, 2) if skip else (changed, 3)
                    self.assertEqual(evaluate(op, 10, 3, flags), (expected, flags, steps))
            self.assertEqual(evaluate("z", 0, 3, flags), (0, flags, 2))

    def test_comparison_controls_the_next_branch(self):
        self.assertEqual(evaluate("vl", HIGH, 1, 0), (HIGH, 3, 3))
        self.assertEqual(evaluate("ve", MAX, MAX, 0), (MAX, 6, 3))
        self.assertEqual(evaluate("ve", MAX, 0, 4), (0, 10, 4))
        self.assertEqual(evaluate("qb", 0, 1, 2), (MAX - 1, 8, 4))

    def test_unwind_after_the_suffix_preserves_leaf_flags(self):
        self.assertEqual(evaluate("csct", 10, 3, 10), (41, 10, 15))
        self.assertEqual(evaluate("cqk", 3, 3, 0), (3, 4, 9))
        program = "c" * 32 + "s" * 16
        self.assertEqual(len(encode(program)), 209)
        self.assertEqual(evaluate(program, 1, MAX, 5), (MAX - 14, 5, 209))

    def test_every_word_against_clang(self):
        clang = shutil.which("clang")
        if not clang:
            self.skipTest("clang unavailable")
        targets = subprocess.check_output([clang, "--print-targets"], text=True)
        if "aarch64" not in targets.lower():
            self.skipTest("clang has no AArch64 target")
        # Two NOPs delimit the exact image inside the ELF object. This test
        # needs no linker, disassembler, native execution or Apple SDK.
        asm = b"""
        .text
        nop
        add x0, x0, x1
        sub x0, x0, x1
        eor x0, x0, x1
        eor x0, x0, x0, lsl #13
        add x0, x0, x0, lsl #2
        sub x0, x0, x1, lsl #7
        adds x0, x0, x1
        subs x0, x0, x1
        ands x0, x0, x1
        cmp x0, x1
        b.eq 1f
        add x0, x0, #1
    1:  b.lt 1f
        sub x0, x0, #1
    1:  b.cs 1f
        eor x0, x0, x1
    1:  cbz x0, 1f
        add x0, x0, x1
    1:  stp x29, x30, [sp, #-16]!
        mov x29, sp
        bl 1f
        add x0, x0, x1
        ldp x29, x30, [sp], #16
        ret
    1:  ret
        nop
        """
        obj = subprocess.check_output(
            [clang, "--target=aarch64-none-elf", "-x", "assembler", "-c", "-o", "-", "-"],
            input=asm,
        )
        nop = 0xD503201F
        words = [nop, *encode("asxftmpqkvelbzc"), nop]
        self.assertIn(struct.pack(f"<{len(words)}I", *words), obj)


if __name__ == "__main__":
    unittest.main()
