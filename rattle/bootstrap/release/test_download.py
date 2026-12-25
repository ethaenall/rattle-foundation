#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Takes a published release the way a user does: downloads the compiler and the checker for this system,
compares both archives with SHA256SUMS, unpacks them, builds and runs a new program, and checks AnTT's library.

    python3 rattle/bootstrap/release/test_download.py [TAG]

It needs the network, about 1 GB of disk (much more on Linux) and Python 3.11 or newer, so CI does not run it.
x86-64 Linux or Windows.
"""

import hashlib
import os
import platform
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

TAG = "v0.1.0-preview.2"
RELEASES = "https://github.com/rattle-foundation/rattle/releases/download"
WINDOWS = platform.system() == "Windows"


def fetch(tag, name, folder):
    path = folder / name
    with urllib.request.urlopen(f"{RELEASES}/{tag}/{name}", timeout=600) as response, path.open("wb") as out:
        while block := response.read(1 << 20):
            out.write(block)
    return path


def sha256(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def unpack(archive, folder):
    """Called only after the checksum matched."""
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as packed:
            packed.extractall(folder)
    else:
        with tarfile.open(archive) as packed:
            packed.extractall(folder, filter="data")
    return folder / archive.name.removesuffix(".zip").removesuffix(".tar.gz").removesuffix(".tar.xz")


def package(program, sums):
    """The one archive of this program for this system that SHA256SUMS lists. Only the tag of a release says whether it is a .tar.gz or a .tar.xz."""
    start = f"{program}-x86_64-{'windows' if WINDOWS else 'linux'}"
    names = [name for name in sums if name in (f"{start}.zip", f"{start}.tar.gz", f"{start}.tar.xz")]
    if len(names) != 1:
        raise SystemExit(f"SHA256SUMS lists {names} for {start}, not one archive")
    return names[0]


def run(folder, *command):
    done = subprocess.run(command, cwd=folder, capture_output=True, text=True, errors="replace", timeout=3600)
    if done.returncode:
        raise SystemExit(f"{command[0]} exited {done.returncode}:\n{done.stdout[-2000:]}{done.stderr[-2000:]}")
    return done.stdout


def test_download(tag=TAG):
    exe = ".exe" if WINDOWS else ""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        sums = {line.split()[1].lstrip("*"): line.split()[0]
                for line in fetch(tag, "SHA256SUMS", folder).read_text(encoding="utf-8").splitlines() if line}
        unpacked = {}
        for program in ("rattle", "antt"):
            archive = fetch(tag, package(program, sums), folder)
            if sha256(archive) != sums[archive.name]:
                raise SystemExit(f"{archive.name} differs from SHA256SUMS")
            unpacked[program] = unpack(archive, folder)
            print(f"{archive.name}: checksum matches")
        cargo_rattle = str(unpacked["rattle"] / f"cargo-rattle{exe}")
        run(folder, cargo_rattle, "new", "hello")
        out = run(folder / "hello", cargo_rattle, "run")
        if "Hello, Rattle! Twice 21 is 42." not in out:
            raise SystemExit(f"the new program printed:\n{out}")
        print("cargo-rattle new and run: the program prints its greeting")
        run(unpacked["antt"], str(unpacked["antt"] / f"antt{exe}"), "check", "lib")
        print("antt check lib: passes")


if __name__ == "__main__":
    os.environ.pop("RATTLE", None)  # the compiler under test is the downloaded one
    test_download(*sys.argv[1:2])
