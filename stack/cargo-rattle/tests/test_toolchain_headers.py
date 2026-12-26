# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""A header of a toolchain's archive says how long a long name or a list of attributes is, and tarfile reads
that much at once. So the size is checked before: an archive with a header that is too large installs nothing.

Run: python3 -m unittest discover -s tests -v
"""

import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from test_cargo_rattle import cargo_rattle, interface_package


def archive(file, first=(), packed="gz"):
    """A toolchain that is as small as one can be, after the entries (type, size in the header, bytes)."""
    with tarfile.open(file, "w:" + packed, format=tarfile.GNU_FORMAT) as tar:
        for kind, size, data in first:
            info = tarfile.TarInfo("x")
            info.type, info.size = kind, size
            tar.fileobj.write(info.tobuf(tarfile.GNU_FORMAT))
            tar.fileobj.write(data + b"\0" * (-len(data) % 512))
        for name in ("rattle", "std/std.rti"):
            info = tarfile.TarInfo(name)
            info.mode, info.size = 0o755, 1
            tar.addfile(info, io.BytesIO(b"x"))


class Headers(unittest.TestCase):
    def unpack(self, *first, packed="gz"):
        with interface_package(), tempfile.TemporaryDirectory() as tmp:
            file, stage = Path(tmp) / "x.tar.gz", Path(tmp) / "stage"
            archive(file, first, packed)
            stage.mkdir()
            return cargo_rattle.unpack_toolchain(file, stage).name

    def test_a_header_with_a_size_that_no_reader_can_take(self):
        for kind in (tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK, tarfile.XHDTYPE, tarfile.XGLTYPE):
            with self.subTest(kind=kind):
                with self.assertRaises(SystemExit) as end:
                    self.unpack((kind, 1 << 70, b"x"))
                self.assertIn("nothing was installed", str(end.exception))

    def test_a_header_of_two_mebibytes(self):
        record = b"%d comment=" % (2 << 20)
        record += b"x" * ((2 << 20) - len(record) - 1) + b"\n"
        with self.assertRaises(SystemExit) as end:
            self.unpack((tarfile.XHDTYPE, len(record), record))
        self.assertIn("nothing was installed", str(end.exception))

    def test_thousands_of_long_names_in_a_row(self):
        with self.assertRaises(SystemExit) as end:
            self.unpack(*[(tarfile.GNUTYPE_LONGNAME, 5, b"abcd\0")] * 20000)
        self.assertIn("nothing was installed", str(end.exception))

    def test_an_ordinary_header_is_read(self):
        for packed in ("", "gz", "bz2", "xz"):
            with self.subTest(packed=packed):
                self.assertEqual(self.unpack(packed=packed), "stage")
                self.assertEqual(self.unpack((tarfile.XHDTYPE, 13, b"13 comment=x\n"), packed=packed), "stage")


if __name__ == "__main__":
    unittest.main()
