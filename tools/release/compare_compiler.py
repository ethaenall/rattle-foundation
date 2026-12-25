#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""Compare a rebuilt Rattle compiler with the compiler in an official release archive."""

import argparse
import gzip
import lzma
import stat
import sys
import tarfile
import zipfile
import zlib


CHUNK = 1 << 20
LINUX = "rattle-x86_64-linux/rattle"
WINDOWS = "rattle-x86_64-windows/rattle.exe"


class Ended(int):
    """The byte where one stream ended while the other went on: `side` is the stream that ended ("released" or
    "rebuilt") and `extra` the number of bytes that the other one still has."""

    def __new__(cls, offset, side, extra):
        self = super().__new__(cls, offset)
        self.side, self.extra = side, extra
        return self


def difference(released, rebuilt):
    """Return the first differing byte (zero based), or None for identical streams. If one stream only ends too early,
    the result is an `Ended` that says which one and by how many bytes."""
    offset = 0
    while True:
        a, b = released.read(CHUNK), rebuilt.read(CHUNK)
        if a != b:
            for index, (left, right) in enumerate(zip(a, b)):
                if left != right:
                    return offset + index
            side, longer, rest = ("released", b, rebuilt) if len(a) < len(b) else ("rebuilt", a, released)
            extra = len(longer) - min(len(a), len(b))
            while chunk := rest.read(CHUNK):
                extra += len(chunk)
            return Ended(offset + min(len(a), len(b)), side, extra)
        if not a:
            return None
        offset += len(a)


def describe(member, mismatch):
    """What to print for a first difference at byte `mismatch` of `member`."""
    if isinstance(mismatch, Ended):
        who, other = ("the released file", "the rebuilt one") if mismatch.side == "released" else (
            "the rebuilt file", "the released one")
        return (f"{member}: {who} is shorter: it ends at byte {int(mismatch)} (zero based) and {other} has "
                f"{mismatch.extra} more byte{'' if mismatch.extra == 1 else 's'}")
    return f"{member} differs at byte {mismatch} (zero based)"


def compare_tar(archive, rebuilt):
    open_compressed = lzma.open if str(archive).endswith(".tar.xz") else gzip.open
    with open_compressed(archive, "rb") as compressed, tarfile.open(fileobj=compressed, mode="r|") as tar:
        seen = False
        mismatch = None
        for member in tar:
            if member.name != LINUX:
                continue
            if seen:
                raise ValueError(f"{LINUX} appears more than once")
            if not member.isfile() or not member.size:
                raise ValueError(f"{LINUX} must be a nonempty regular file")
            seen = True
            with tar.extractfile(member) as released:
                mismatch = difference(released, rebuilt)
        # Finish reading the compressed stream so the decompressor checks its trailer.
        while compressed.read(CHUNK):
            pass
        if not seen:
            raise ValueError(f"archive has no {LINUX}")
        return LINUX, mismatch


def compare_zip(archive, rebuilt):
    with zipfile.ZipFile(archive) as package:
        members = [member for member in package.infolist() if member.filename == WINDOWS]
        if len(members) != 1:
            raise ValueError(f"archive must contain exactly one {WINDOWS}")
        member = members[0]
        kind = stat.S_IFMT(member.external_attr >> 16)
        if member.is_dir() or kind not in (0, stat.S_IFREG) or not member.file_size:
            raise ValueError(f"{WINDOWS} must be a nonempty regular file")
        with package.open(member) as released:
            mismatch = difference(released, rebuilt)
            # Finish reading even on a mismatch so zipfile also checks this member's CRC.
            while released.read(CHUNK):
                pass
        return WINDOWS, mismatch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", help="official Linux .tar.xz or .tar.gz, or Windows .zip package")
    parser.add_argument("rebuilt", help="locally rebuilt rattle or rattle.exe")
    args = parser.parse_args()
    try:
        if args.archive.endswith((".tar.xz", ".tar.gz")):
            compare = compare_tar
        elif args.archive.endswith(".zip"):
            compare = compare_zip
        else:
            raise ValueError("archive must be .tar.xz, .tar.gz, or .zip")
        with open(args.rebuilt, "rb") as rebuilt:
            member, mismatch = compare(args.archive, rebuilt)
    except (OSError, EOFError, ValueError, RuntimeError, tarfile.TarError, zipfile.BadZipFile, zlib.error, lzma.LZMAError) as error:
        print(f"compare-compiler: {error}", file=sys.stderr)
        return 2
    if mismatch is not None:
        print(describe(member, mismatch))
        return 1
    print(f"{member}: same")
    return 0


if __name__ == "__main__":
    sys.exit(main())
