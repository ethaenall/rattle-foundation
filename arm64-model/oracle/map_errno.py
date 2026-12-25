#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Read the error table at a known write stub in a Rattle ARM64 Mach-O executable."""
import argparse
from pathlib import Path
import struct
import subprocess
import sys

# runtime.rt, LINUX_ERRORS in Darwin errno order. Keep the individual bytes
# here so that packing a word in the wrong order is visible.
LINUX_ERRORS = bytes([
      0,   1,   2,   3,   4,   5,   6,   7,   8,   9,  10,  35,
     12,  13,  14,  15,  16,  17,  18,  19,  20,  21,  22,  23,
     24,  25,  26,  27,  28,  29,  30,  31,  32,  33,  34,  11,
    115, 114,  88,  89,  90,  91,  92,  93,  94,  95,  96,  97,
     98,  99, 100, 101, 102, 103, 104, 105, 106, 107, 108, 109,
    110, 111,  40,  36, 112, 113,  39,  11,  87, 122, 116,  66,
     71,  71,  71,  71,  71,  37,  38,  22,  13,  13,   5,   5,
     75,   8,   8,   8,   8, 125,  43,  42,  84,  61,  74,  72,
     61,  67,  63,  60,  71,  62,  95,  38, 131, 130, 105,   1,
])


def read_stub(data, entry):
    """Resolve a preferred virtual address in __TEXT,__text. Never search for a matching table."""
    if len(data) < 32:
        raise ValueError("truncated Mach-O header")
    magic, cpu, subtype, kind, count, size, _, _ = struct.unpack_from("<8I", data)
    if (magic, cpu, subtype, kind) != (0xfeedfacf, 0x100000c, 0, 2):
        raise ValueError("expected a thin ARM64 Mach-O executable")
    pos, end = 32, 32 + size
    section = None
    for _ in range(count):
        if pos + 8 > end or end > len(data):
            raise ValueError("truncated load commands")
        tag, length = struct.unpack_from("<II", data, pos)
        start, pos = pos, pos + length
        if length < 8 or length % 8 or pos > end:
            raise ValueError("bad load command size")
        if tag != 0x19:  # LC_SEGMENT_64
            continue
        if length < 72:
            raise ValueError("short segment")
        name, vm, span, file, file_size, _, prot, n = struct.unpack_from("<16s4Q3I", data, start + 8)
        if length != 72 + 80 * n:
            raise ValueError("bad section count")
        if name.rstrip(b"\0") != b"__TEXT":
            continue
        for i in range(n):
            name, parent, addr, text_size, off, flags = struct.unpack_from(
                "<16s16sQQI12xI", data, start + 72 + i * 80)
            if name.rstrip(b"\0") != b"__text":
                continue
            if (section is not None or parent.rstrip(b"\0") != b"__TEXT" or not prot & 4
                    or flags & 0xff or off < end or not file <= off <= off + text_size <= file + file_size <= len(data)
                    or file_size > span or vm + span > 2**64 or addr - vm != off - file
                    or (addr | off | text_size) % 4):
                raise ValueError("invalid or duplicate text section")
            section = vm, addr, off, text_size
    if pos != end or section is None:
        raise ValueError("missing text section or inconsistent command size")
    base, addr, off, length = section
    if entry % 4 or not addr <= entry <= addr + length - 51 * 4:
        raise ValueError("write stub outside text or misaligned")
    return base, struct.unpack_from("<51I", data, off + entry - addr)


def import_slots(fixups):
    slots = {}
    for line in fixups.splitlines():
        row = line.split()
        if len(row) == 5 and row[:2] == ["__DATA", "__got"] and row[3] == "bind":
            addr = int(row[2], 16)
            if addr in slots:
                raise ValueError(f"duplicate import slot at {addr:#x}")
            slots[addr] = row[4]
    return slots


def import_call(base, slots, symbol):
    # call_import loads an offset from X27 (image base) with MOVZ and MOVK.
    offsets = [addr - base for addr, name in slots.items() if name == "libSystem/" + symbol]
    if len(offsets) != 1 or offsets[0] % 8 or not 0 <= offsets[0] < 2**32:
        raise ValueError(f"expected one import slot for {symbol}")
    offset = offsets[0]
    return (0xd2800010 | (offset & 0xffff) << 5, 0xf2a00010 | (offset >> 16) << 5,
            0x8b100370, 0xf9400210, 0xd63f0200)  # ADD X16,X27,X16; LDR X16,[X16]; BLR X16


def check(data, entry, fixups):
    base, words = read_stub(data, entry)
    slots = import_slots(fixups)
    before = (0xa9bf7bfd, 0x910003fd, *import_call(base, slots, "_write"),
              0xb100041f, 0x54000521,  # CMN X0,#1; B.NE to frame restore
              *import_call(base, slots, "___error"), 0xb9400000,  # LDR W0,[X0]
              0xf101ac1f, 0x54000408,  # CMP X0,#107; B.HI past the load
              0x10000049, 0x1400001c)  # ADR X9,+8; B over 108 bytes
    after = (0x8b000129, 0x39400120,  # ADD X9,X9,X0; LDRB W0,[X9]
             0xcb0003e0, 0xa8c17bfd, 0xd65f03c0)  # NEG; LDP; RET
    if words[:len(before)] != before or words[-len(after):] != after:
        raise ValueError(f"unexpected write stub at {entry:#x}")
    table = struct.pack("<27I", *words[len(before):-len(after)])
    for i, expected in enumerate(LINUX_ERRORS):
        if table[i] != expected:
            raise ValueError(f"errno {i}: linked byte {table[i]}, expected {expected}")
    return table


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("entry", type=lambda x: int(x, 0), help="write stub address before ASLR")
    args = parser.parse_args()
    try:
        path = args.binary.resolve(strict=True)
        data = path.read_bytes()
        fixups = subprocess.check_output(["xcrun", "dyld_info", "-fixups", path], text=True)
        if data != path.read_bytes():
            raise ValueError("executable changed while reading fixups")
        table = check(data, args.entry, fixups)
    except (OSError, ValueError, struct.error, subprocess.CalledProcessError) as e:
        sys.exit(f"map_errno: {e}")
    print(f"write at {args.entry:#x}: {len(table)} bytes agree, 60 maps to {table[60]}, guard skips index 108")


if __name__ == "__main__":
    main()
