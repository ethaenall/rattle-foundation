# SPDX-License-Identifier: Apache-2.0
"""Input and trace validation on any host, plus real hardware checks on ARM64."""
import platform
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from a64check import native

MAX = (1 << 64) - 1
RET = 0xD65F03C0
EXAMPLE = [[(1, 2, 3)]]
# Synthetic sentinel addresses. Never print the process's stack or code pointers.
HEADER = struct.pack("<4QI", 0, 1, 0x1000, 1, RET)
ROW = struct.pack("<13Q", 0, 1, 2, 3, 0x4000, 0x4010, 0x8000,
                  1, 2, 0x4000, 0x4010, 0x8000, 3)


def replace_field(data, index, value):
    return data[:8 * index] + struct.pack("<Q", value) + data[8 * index + 8:]


class ProtocolTests(unittest.TestCase):
    def test_unknown_symbols_never_reach_the_assembler(self):
        with patch.object(native, "_build") as build:
            for seq in ("ret", "a\n", "a\x00", ".word", "A", "c" * 33, "a" * 49):
                with self.subTest(seq=seq), self.assertRaises(ValueError):
                    list(native.observe([seq], EXAMPLE))
            build.assert_not_called()

    def test_bounds_checked_before_launch(self):
        with patch.object(native, "_build") as build:
            for programs, groups in [
                ([], []), (["a", "b"], EXAMPLE), (["a"], [[]]), ([""] * 513, EXAMPLE * 513),
                (["a"], [EXAMPLE[0] * 4097]), ([""] * 33, [EXAMPLE[0] * 4096] * 33),
            ]:
                with self.assertRaises(ValueError):
                    list(native.observe(programs, groups))
            for case in ((-1, 0, 0), (0, MAX + 1, 0), (0, 0, 16), (0, 1, -1),
                         (True, 1, 1), (1.0, 1, 1)):
                with self.subTest(case=case), self.assertRaises(ValueError):
                    list(native.observe(["a"], [[case]]))
            build.assert_not_called()

    def test_incompatible_host_does_not_claim_hardware_results(self):
        with patch("platform.machine", return_value="x86_64"), patch.object(native, "_build") as build:
            with self.assertRaisesRegex(RuntimeError, "ARM64"):
                list(native.observe(["a"], EXAMPLE))
            build.assert_not_called()

    def test_response_format(self):
        [(pc, words, rows)] = native._read(HEADER + ROW, [""], EXAMPLE)
        self.assertEqual((pc, words), (0x1000, [RET]))
        self.assertEqual(rows, [(0x4000, 0x4010, 0x8000, 1, 2, 0x4000, 0x4010, 0x8000, 3)])

    def test_bad_image_header(self):
        for field, value in [(0, 1), (1, 0), (1, 2), (2, 0), (2, 5), (3, 0), (3, MAX)]:
            with self.subTest(field=field, value=value), self.assertRaises(RuntimeError):
                native._read(replace_field(HEADER, field, value) + ROW, [""], EXAMPLE)

    def test_truncation_and_extra_data(self):
        for trace in (b"", HEADER[:-1], HEADER, HEADER + ROW[:-1], HEADER + ROW + b"\0"):
            with self.assertRaises(RuntimeError):
                native._read(trace, [""], EXAMPLE)

    def test_bad_echo_or_impossible_state(self):
        for index, value in [(0, 1), (1, 0), (2, 0), (3, 0), (4, 1), (5, 0),
                             (6, 1), (6, 0x1000), (12, 16)]:
            with self.subTest(index=index, value=value), self.assertRaises(RuntimeError):
                native._read(HEADER + replace_field(ROW, index, value), [""], EXAMPLE)

    def test_repeated_observations_cannot_hide_missing_cases(self):
        # The two input tuples really are identical. Check the case ID too.
        header = replace_field(HEADER, 1, 2)
        with self.assertRaisesRegex(RuntimeError, "case 1"):
            native._read(header + ROW + ROW, [""], [EXAMPLE[0] * 2])
        with self.assertRaisesRegex(RuntimeError, "program 1"):
            native._read((HEADER + ROW) * 2, ["", ""], EXAMPLE * 2)


@unittest.skipUnless(sys.platform in ("linux", "darwin") and sys.byteorder == "little"
                     and platform.machine().lower() in ("arm64", "aarch64"), "native ARM64 only")
class HardwareTests(unittest.TestCase):
    def test_native_reader_rejects_malformed_requests(self):
        request = native._request(["a"], EXAMPLE)
        damaged = [
            b"", request[:-1], request + b"x", replace_field(request, 0, 1),
            replace_field(request, 1, 0), replace_field(request, 1, 4097),
            replace_field(request, 4, 16),
        ]
        with tempfile.TemporaryDirectory(prefix="a64check with spaces ") as tmp:
            binary = native._build(Path(tmp), ["a"])
            for data in damaged:
                run = subprocess.run([binary], input=data, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 2)

    def test_linked_image_and_entry_exit_state(self):
        programs = ["", "c", "c" * 32, "p", "q", "k", "v", "asxftm"]
        inputs = [(MAX, 1, 15), (1 << 63, 1, 0)]
        outputs = list(native.observe(programs, [inputs] * len(programs)))
        self.assertEqual(len(outputs), len(programs))
        self.assertEqual(outputs[0][1], [RET])
        # BL at word 2 must land at word 6 and return to the ADD at word 3.
        self.assertEqual(outputs[1][1], [0xA9BF7BFD, 0x910003FD, 0x94000004,
                                         0x8B010000, 0xA8C17BFD, RET, RET])
        self.assertEqual(len(outputs[2][1]), 193)
        for pc, words, rows in outputs:
            self.assertEqual(pc % 4, 0)
            self.assertEqual(words[-1], RET)
            self.assertEqual(len(rows), 2)
            for sp, fp, lr, _, y, out_sp, out_fp, out_lr, _ in rows:
                self.assertEqual(sp % 16, 0)
                self.assertEqual(y, 1)
                self.assertTrue((sp, fp, lr) == (out_sp, out_fp, out_lr), "frame changed")

        def result(program, case):
            row = outputs[programs.index(program)][2][case]
            return row[3], row[-1]

        self.assertEqual(result("", 0), (MAX, 15))
        self.assertEqual(result("c" * 32, 0), (31, 15))
        self.assertEqual(result("p", 0), (0, 6))  # wrap, zero with carry
        self.assertEqual(result("q", 1), ((1 << 63) - 1, 3))  # signed overflow
        self.assertEqual(result("k", 1), (0, 4))
        self.assertEqual(result("v", 1), (1 << 63, 3))  # compare leaves X0 alone
        self.assertEqual(result("asxftm", 0), (0x3ffe * 5 - 128, 15))

    def test_both_paths_for_all_conditions(self):
        programs = ["e", "l", "b", "z", "ecb", "c" * 32 + "elbz" * 4]
        cases = [(x, 2, flags) for x in (0, 5) for flags in range(16)]
        outputs = list(native.observe(programs, [cases] * len(programs)))
        self.assertEqual(len(outputs), len(programs))
        for i, (x, y, flags) in enumerate(cases):
            n, z, c, v = (bool(flags & bit) for bit in (8, 4, 2, 1))
            equal = x if z else x + 1
            expected = [equal, x if n != v else (x - 1) & MAX,
                        x if c else x ^ y, x + y if x else x,
                        (equal if c else equal ^ y) + y]
            for (_, _, rows), value in zip(outputs, expected):
                self.assertEqual((rows[i][3], rows[i][8]), (value, flags))
            self.assertEqual(outputs[-1][2][i][8], flags)
