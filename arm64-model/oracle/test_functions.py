#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Reject broken observations. Independently plant call bugs in disposable model copies."""
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import functions  # noqa: E402
import map_errno  # noqa: E402


class TestFunctions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # cta: x=3, y=7 gives 3*5 + 7 in the leaf, then +7 after the call.
        with tempfile.TemporaryDirectory() as tmp:
            app = functions.build(Path(tmp), ["cta"])
            cls.sample = subprocess.run([app], input="0 1\n3 7 9\n", text=True,
                                        capture_output=True, check=True).stdout
            cls.partial = subprocess.run([app], input="0", text=True, capture_output=True)

    def test_partial_header(self):
        self.assertEqual(self.partial.returncode, 2)

    def test_replayed_program(self):
        # The two programs take the same number of steps. Counts alone cannot distinguish them.
        data = "0 1\n3 7 9\n1 1\n3 7 9\n"
        with self.assertRaisesRegex(RuntimeError, "function 1"):
            functions.check_cases(data, self.sample * 2, ["cta", "csa"], 1)

    def test_replayed_input(self):
        header, row = self.sample.splitlines()
        replay = header.replace("cta 1 ", "cta 2 ") + "\n" + (row + "\n") * 2
        for changed in ("2 7 9", "3 6 9", "3 7 8"):
            with self.subTest(changed=changed), self.assertRaisesRegex(RuntimeError, "case 1"):
                functions.check_cases(f"0 2\n3 7 9\n{changed}\n", replay, ["cta"], 2)

    def test_incomplete_or_extra_trace(self):
        data = "0 1\n3 7 9\n"
        functions.check_cases(data, self.sample, ["cta"], 1)
        header = self.sample.splitlines()[0]
        for trace in ("", header + "\n", self.sample * 2, self.sample.replace("cta 1 ", "cta 2 ")):
            with self.subTest(trace=trace), self.assertRaises(RuntimeError):
                functions.check_cases(data, trace, ["cta"], 1)

    def check_rejected(self, data, message):
        r = subprocess.run([functions.ORACLE], input=data, capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(message, r.stderr)

    def test_example(self):
        self.assertEqual(self.sample.splitlines()[1].split()[6], "29")
        r = subprocess.run([functions.ORACLE], input=self.sample, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "1 functions, 1 cases, 9 model steps: all agree")

    def test_no_vacuous_success(self):
        self.check_rejected("", "no observations")
        self.check_rejected(self.sample.splitlines()[0] + "\n", "expected a decimal number")
        self.check_rejected(self.sample.replace("cta ", "q "), "unknown program")

    def test_wrong_image(self):
        # Even if two operations produce the same number at (0, 0),
        # the linked instruction has to match the source.
        header, _ = self.sample.splitlines()
        data = header.replace("cta ", "csa ") + "\n" + " ".join(["0"] * 12) + "\n"
        self.check_rejected(data, "linked words differ")

    def test_observations(self):
        header, data = self.sample.splitlines()
        for i, field in enumerate(["x0", "x1", "sp", "fp", "lr", "nzcv"], start=6):
            with self.subTest(field=field):
                row = data.split()
                row[i] = str(int(row[i]) ^ 1)
                self.check_rejected(header + "\n" + " ".join(row) + "\n", field + ": spec=")


class TestMapErrno(unittest.TestCase):
    # A linked write stub (including the 27 packed words) from a tiny
    # std::raw_write program. Give it two copies to catch a search that
    # finds a good table somewhere else when the requested one is wrong.
    stub = struct.pack("<51I",
        0xa9bf7bfd, 0x910003fd, 0xd2800310, 0xf2a00030, 0x8b100370, 0xf9400210,
        0xd63f0200, 0xb100041f, 0x54000521, 0xd2800110, 0xf2a00030, 0x8b100370,
        0xf9400210, 0xd63f0200, 0xb9400000, 0xf101ac1f, 0x54000408, 0x10000049,
        0x1400001c, 0x03020100, 0x07060504, 0x230a0908, 0x0f0e0d0c, 0x13121110,
        0x17161514, 0x1b1a1918, 0x1f1e1d1c, 0x0b222120, 0x59587273, 0x5d5c5b5a,
        0x61605f5e, 0x65646362, 0x69686766, 0x6d6c6b6a, 0x24286f6e, 0x0b277170,
        0x42747a57, 0x47474747, 0x16262547, 0x05050d0d, 0x0808084b, 0x2a2b7d08,
        0x484a3d54, 0x3c3f433d, 0x265f3e47, 0x01698283, 0x8b000129, 0x39400120,
        0xcb0003e0, 0xa8c17bfd, 0xd65f03c0,
    )
    base = 0x100000000
    entry = base + 0x400
    fixups = """__DATA __got 0x100010008 bind libSystem/___error
__DATA __got 0x100010010 bind libSystem/_read
__DATA __got 0x100010018 bind libSystem/_write"""

    def setUp(self):
        self.image = bytearray(0x400) + self.stub * 2
        n = len(self.image)
        struct.pack_into("<8I", self.image, 0, 0xfeedfacf, 0x100000c, 0, 2, 1, 152, 0, 0)
        struct.pack_into("<II16s4Q4I", self.image, 32, 0x19, 152, b"__TEXT",
                         self.base, n, 0, n, 5, 5, 1, 0)
        struct.pack_into("<16s16sQQII", self.image, 104, b"__text", b"__TEXT",
                         self.entry, 2 * len(self.stub), 0x400, 2)

    def test_table(self):
        for entry in (self.entry, self.entry + len(self.stub)):
            table = map_errno.check(self.image, entry, self.fixups)
            self.assertEqual(len(table), 108)
            self.assertEqual((table[35], table[60], table[107]), (11, 110, 1))

    def test_each_linked_byte(self):
        for i in range(108):
            with self.subTest(i=i), self.assertRaisesRegex(ValueError, f"errno {i}:"):
                bad = self.image.copy()
                bad[0x400 + len(self.stub) + 76 + i] ^= 1
                map_errno.check(bad, self.entry + len(self.stub), self.fixups)

    def test_wrong_call_or_bounds(self):
        # _read is one changed bit in the first MOVZ. Changing CMP to
        # #108 or shortening B.HI by one word would allow a load for 108.
        for index, word in [(2, 0xd2800210), (3, 0xf2a00050), (15, 0xf101b01f),
                            (16, 0x540003e8), (17, 0x10000069), (18, 0x1400001b),
                            (47, 0x39400520)]:
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "unexpected write"):
                bad = self.image.copy()
                struct.pack_into("<I", bad, 0x400 + 4 * index, word)
                map_errno.check(bad, self.entry, self.fixups)

    def test_wrong_bindings(self):
        for fixups in (self.fixups.replace("_write", "_pwrite"), self.fixups + "\n" + self.fixups,
                       self.fixups.replace("___error", "_read"), self.fixups.replace("__got", "__data"),
                       self.fixups.replace("0x100010010", "0x100010018")):
            with self.subTest(fixups=fixups), self.assertRaisesRegex(ValueError, "import slot"):
                map_errno.check(self.image, self.entry, fixups)

    def test_malformed_image(self):
        # Bad CPU type, command size, section count, file mapping, zero-fill section.
        for offset, value in [(4, 0x1000007), (36, 64), (96, 2), (152, 0x3fc), (168, 1)]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bad = self.image.copy()
                struct.pack_into("<I", bad, offset, value)
                map_errno.check(bad, self.entry, self.fixups)

    def test_wrong_address_or_truncated_image(self):
        for delta in (-4, 1, len(self.stub) + 4):
            with self.subTest(delta=delta), self.assertRaisesRegex(ValueError, "outside text"):
                map_errno.check(self.image, self.entry + delta, self.fixups)
        with self.assertRaisesRegex(ValueError, "text section"):
            map_errno.check(self.image[:-1], self.entry, self.fixups)


# A successful build is required. A type error or missing tool cannot count
# as a detected fault. Only the Lean model changes, never the native code.
BUGS = [
    ("BL skips the instruction at the return site",
     "30 (s.pc + 4)", "30 (s.pc + 8)", "step failed"),
    ("LDP loses the post-index writeback",
     "if idx.val == 2 then s' else writeRegSP s' rn (base + pairOffset imm)\n  | .str",
     "s'\n  | .str", "sp: spec="),
    ("STP saves the wrong register for FP",
     "addr (readReg s rt)) (addr + 8)", "addr (readReg s rt2)) (addr + 8)", "fp: spec="),
    ("ADD ignores the shift",
     "rd (readReg s rn + (readReg s rm <<< amt))",
     "rd (readReg s rn + (readReg s rm <<< (amt % 1)))", "x0: spec="),
]


def plant():
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "arm64-model"
        # With what is built: each bug then rebuilds only the files that depend on it. Lake compares contents.
        shutil.copytree(HERE.parent, copy, ignore=shutil.ignore_patterns("__pycache__"))
        source = copy / "A64/Exec.lean"
        text = source.read_text(encoding="utf-8")
        for title, before, after, expected in BUGS:
            if text.count(before) != 1:
                sys.exit(f"cannot plant {title}: expected exactly one match")
            source.write_text(text.replace(before, after), encoding="utf-8")
            subprocess.run(["lake", "build", "a64-functions"], cwd=copy, check=True)
            r = subprocess.run([sys.executable, "-I", HERE / "functions.py", "--count", "8",
                                "--functions", "11", "--oracle", copy / ".lake/build/bin/a64-functions"],
                               capture_output=True, text=True)
            if r.returncode != 1 or "DIFFERENCE " not in r.stderr or expected not in r.stderr:
                sys.exit(f"MISSED {title}\n{r.stdout}{r.stderr}")
            print(f"FOUND {title}\n  {r.stderr.strip()}", flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--plant"]:
        plant()
    else:
        unittest.main()
