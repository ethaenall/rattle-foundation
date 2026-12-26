# SPDX-License-Identifier: Apache-2.0
# Adapted from A64 Crosscheck 0.1.0 (see NOTICE). Build the reader from the model under test.
"""Exercise a compiled Lean adapter directly. Set A64CHECK_MODEL to the model folder."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from a64check import models


MODEL = os.environ.get("A64CHECK_MODEL")
HEADER = "A64CHECK 1\n"
RET = 0xD65F03C0
ROW = "I 2 3 11 16384 777 8192\n"
PROGRAM = f"P 1 4096 {RET}\n"


@unittest.skipUnless(MODEL, "set A64CHECK_MODEL to the arm64-model folder to test the Lean reader")
class AdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        work = tempfile.TemporaryDirectory(prefix="a64check-tests-")
        cls.addClassCleanup(work.cleanup)
        cls.reader = models.build(Path(MODEL), Path(work.name))

    def invoke(self, data):
        return subprocess.run(
            [self.reader], input=data, capture_output=True, text=True, timeout=30, check=False
        )

    def reject(self, message):
        reply = self.invoke(message)
        self.assertGreater(reply.returncode, 0, reply.stdout[-128:])
        self.assertNotIn("END ", reply.stdout)
        self.assertTrue(reply.stderr.strip())

    def test_nested_calls_and_flows_in_one_batch(self):
        # STP, MOV, BL +16, ADD, LDP, RET. The return sites add y 32 times.
        frame = [0xA9BF7BFD, 0x910003FD, 0x94000004, 0x8B010000, 0xA8C17BFD, RET]
        nested = " ".join(map(str, frame * 32 + [RET]))
        # ADDS, B.EQ +8, ADD #1, RET. Exercise both branch outcomes.
        branch = " ".join(map(str, [0xAB010000, 0x54000040, 0x91000400, RET]))
        data = (
            HEADER + f"P 1 4096 {nested}\n" + ROW + f"P 2 4096 {branch}\n"
            + ROW + f"I {2**64 - 1} 1 0 16384 777 8192\n"
        )
        reply = self.invoke(data)
        self.assertEqual(reply.returncode, 0, reply.stderr)
        self.assertEqual(
            reply.stdout,
            HEADER
            + "O 1 1 98 3 11 16384 777 8192 8192 193\n"
            + "O 2 1 6 3 0 16384 777 8192 8192 4\n"
            + "O 2 2 0 1 6 16384 777 8192 8192 3\n"
            + "END 2 3 200\n",
        )

    def test_missing_and_extra_records(self):
        for bad in (
            "",
            HEADER,
            "A64CHECK 2\n" + PROGRAM + ROW,
            HEADER + PROGRAM,
            HEADER + PROGRAM + ROW[:-4],  # A truncated LR can still be aligned.
            HEADER + PROGRAM + ROW + ROW,
            HEADER + PROGRAM + ROW + PROGRAM,
            HEADER + PROGRAM + ROW + "\n",
            HEADER + PROGRAM + ROW + "END 1 1 1\n",
        ):
            with self.subTest(message=bad):
                self.reject(bad)

    def test_image_bounds_and_bad_instructions(self):
        for bad in (
            f"0 4096 {RET}", f"4097 4096 {RET}", "1 4096",
            f"1 4097 {RET}", f"1 {2**64 - 4} {RET} {RET}",
            f"1 4096 {RET + 2**32}", "1 4096 " + " ".join([str(RET)] * 226),
            f"1 4096 {0x14000002} {0xFFFFFFFF} {RET}",  # bad skipped instruction
            "1 4096 " + "0" * 10000 + str(RET),
        ):
            with self.subTest(header=bad[:64]):
                self.reject(HEADER + f"P {bad}\n" + ROW)

    def test_invalid_input_values(self):
        for bad in (
            "I 2 3 11 16384 777", "I 2 3 11 16384 777 8192 0",
            "I -1 3 11 16384 777 8192", "I 2 0x3 11 16384 777 8192",
            f"I {2**64} 3 11 16384 777 8192", "I 2 3 16 16384 777 8192",
            "I 2 3 1 16385 777 8192", "I 2 3 1 16384 777 8193",
            "I 2 3 1 16384 777 4096",
        ):
            with self.subTest(row=bad):
                self.reject(HEADER + PROGRAM + bad + "\n")

    def test_only_a_real_return_can_end_a_case(self):
        for image in (
            [0x14000000],  # loop
            [0x14000400],  # B straight to the link, without RET
            [0x14000003, RET],  # unmapped target
            [0x8B010000],  # falls off the end
        ):
            with self.subTest(image=image):
                self.reject(HEADER + "P 1 4096 " + " ".join(map(str, image)) + "\n" + ROW)

    def test_program_and_batch_limits(self):
        self.reject(HEADER + (PROGRAM + ROW) * 513)
        block = f"P 4096 4096 {RET}\n" + ROW * 4096
        self.reject(HEADER + block * 32 + PROGRAM + ROW)


if __name__ == "__main__":
    unittest.main()
