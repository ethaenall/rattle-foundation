# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

"""What counts as a link on Windows. A folder that OneDrive keeps (often Documents and Desktop) is a reparse point, and
no link: a project in it builds twice and is cleaned as anywhere else. A junction still is one.

Run: python3 -m unittest discover -s tests -v
"""

import os
import types
import unittest

from test_build import Base
from test_cargo_rattle import cargo_rattle

REPARSE, FOLDER = 0x400, 0x10  # two bits of a file's attributes
JUNCTION, SYMLINK, WSL_LINK = 0xA0000003, 0xA000000C, 0xA000001D
ONEDRIVE, ONEDRIVE_6, DEDUPLICATED = 0x9000001A, 0x9000601A, 0x80000013


def info(attributes, tag):
    return types.SimpleNamespace(st_file_attributes=attributes, st_reparse_tag=tag)


def mark_as_onedrive_does(path):
    """Makes the folder `path` a reparse point that leads nowhere and stays a folder with what is in it. The tag is one
    that belongs to nobody, with the one bit that OneDrive's have for a folder and without the bit of a link."""
    import ctypes
    import struct
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    write, existing, backup_and_reparse = 0x40000000, 3, 0x02200000
    handle = kernel.CreateFileW(str(path), write, 0, None, existing, backup_and_reparse, None)
    data = struct.pack("<IHH", 0x10001234, 4, 0) + bytes(range(16)) + b"mine"
    set_reparse_point, got = 0x000900A4, wintypes.DWORD()
    done = kernel.DeviceIoControl(handle, set_reparse_point, data, len(data), None, 0, ctypes.byref(got), None)
    why = ctypes.get_last_error()
    kernel.CloseHandle(handle)
    if not done:
        raise OSError(why, "the folder could not be marked")


class WhatIsALink(unittest.TestCase):
    def test_a_junction_leads_elsewhere_and_what_onedrive_keeps_does_not(self):
        for tag in (JUNCTION, SYMLINK, WSL_LINK):
            self.assertTrue(cargo_rattle._leads_elsewhere(info(REPARSE | FOLDER, tag)), hex(tag))
        for tag in (ONEDRIVE, ONEDRIVE_6, DEDUPLICATED, 0):
            self.assertFalse(cargo_rattle._leads_elsewhere(info(REPARSE | FOLDER, tag)), hex(tag))
        self.assertFalse(cargo_rattle._leads_elsewhere(info(FOLDER, 0)))


@unittest.skipUnless(os.name == "nt", "reparse points are Windows'")
class AProjectThatOneDriveKeeps(Base):
    def test_it_builds_again_and_is_cleaned(self):
        folder = self.project()
        self.assertEqual(self.build(folder)[0], 0)
        for kept in (folder / "target/debug", folder / "target", folder / "src", folder):
            mark_as_onedrive_does(kept)
            self.assertTrue(os.lstat(kept).st_file_attributes & REPARSE)
            self.assertFalse(cargo_rattle.is_link(kept))
        (folder / "src/main.rt").write_text("fn main() { }\n", encoding="utf-8")
        for argv in (("build",), ("check",)):
            code, _, err = self.run_in(folder, *argv, "--compiler", str(self.compiler))
            self.assertEqual(code, 0, err)
        code, _, err = self.run_in(folder, "clean")
        self.assertEqual(code, 0, err)
        self.assertFalse((folder / "target").exists())
        self.assertTrue((folder / "src/main.rt").is_file())


if __name__ == "__main__":
    unittest.main()
