#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The Rattle package for Windows, made on GitHub's runners by .github/workflows/windows-package.yml.

  windows_package.py host-src OUT
      Copies what bootstrap/image/windows/build.ps1 builds the DLL from into OUT (antt/ and rattle/), with every
      symlink replaced by the file it points to. A Windows runner would check the symlinks out as small text files.
  windows_package.py test-inputs OUT
      Copies what the test on Windows reads: the eight first programs with their expected output (progs/), the sources
      of the seven library crates (lib/), and rattle/tests/windows/build (build/).
  windows_package.py pack --build DIR --launcher EXE --version V --commit C --out DIR [--epoch N] [--note TEXT]...
      Lays out DIR/rattle-x86_64-windows/ from what bootstrap/windows.sh wrote in DIR of --build (rattle.exe,
      rattle_host.dll, std/), the launcher cargo-rattle.exe and this checkout, writes DIR/rattle-x86_64-windows.zip
      and DIR/rattle-x86_64-windows.zip.sha256. The same input gives the same bytes.
  windows_package.py check ZIP
      Reads the zip and fails if it is not laid out like the package in rattle/docs/package-layout.md, or if its
      SHA256SUMS does not match its files.

Standard library only. This is a package for testing a commit: it has no rattle_format.exe and no licenses of the
Rust crates that the compiler links, which the release has, and BUILD-INFO.md says so.
"""
import argparse
import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(os.environ.get("SOURCE_ROOT") or Path(__file__).resolve().parents[2])
NAME = "rattle-x86_64-windows"
CRATES = ("core", "os", "access", "heap", "global", "alloc", "std")
PROGRAMS = ("grades", "game_of_life", "bank", "rpn", "word_frequency", "fraction_arithmetic", "sequences", "life")
# What windows.sh calls each file of std/, and what the package calls it. `optimized` is the object at -O3 that `rattle build -O3` links in
# place of compiling the library again with every program (rts); without it `cargo rattle build --release` takes about a minute.
STD_NAMES = (("interface", "rti"), ("codegen-interface", "rtc"), ("object", "rto"), ("bodies", "rtb"), ("optimized", "rts"))
# What build.ps1 needs, below the checkout's root (the list of the release's own build, kept equal to it).
HOST_SOURCES = (
    "antt/Cargo.toml", "antt/Cargo.lock", "antt/rust-toolchain.toml", "antt/rustfmt.toml", "antt/crates", "antt/kernels",
    "antt/tools/agda2antt", "antt/third_party",
    "rattle/compiler/antt-facade", "rattle/bootstrap/image", "rattle/third_party",
)
REQUIRED = (
    "rattle.exe", "rattle_host.dll", "cargo-rattle.exe", "cargo-rattle", "cargo_rattle.py", "cargo-rattle.cmd", "build.cmd", "hello.rt",
    "VERSION", "README.md", "BUILD-INFO.md", "SHA256SUMS", "LICENSE", "NOTICE",
) + tuple(f"std/{c}.{ext}" for c in CRATES for _, ext in STD_NAMES)


def fail(text):
    sys.exit(f"windows_package.py: {text}")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def copy_following(source, target):
    """Copies a file or a folder; a symlink in it, at any depth, is replaced by the file or folder it points to."""
    if source.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        for child in sorted(source.iterdir()):
            copy_following(child, target / child.name)
    elif source.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    else:
        fail(f"{source} is a link to nothing, or not a file")


def host_src(out):
    out = Path(out)
    for relative in HOST_SOURCES:
        source = ROOT / relative
        if source.exists():
            copy_following(source, out / relative)
        elif relative not in ("antt/rustfmt.toml", "antt/third_party", "rattle/third_party"):
            fail(f"{source} is not there")
    count = sum(1 for p in out.rglob("*") if p.is_file())
    print(f"host-src: {count} files in {out}")


def test_inputs(out):
    out = Path(out)
    for name in PROGRAMS:
        for part in ("src/main.rt", "expected.txt"):
            copy_following(ROOT / "rattle/tests/first_programs" / name / part, out / "progs" / name / Path(part).name)
    for crate in CRATES:
        copy_following(ROOT / "rattle/library" / crate / "src", out / "lib" / crate / "src")
    copy_following(ROOT / "rattle/tests/windows/build", out / "build")
    copy_following(ROOT / ".github/scripts/windows_package_test.ps1", out / "windows_package_test.ps1")
    print(f"test-inputs: {len(PROGRAMS)} programs, {len(CRATES)} library crates")


def crlf(data):
    return re.sub(rb"\r?\n", b"\r\n", data)


def stamp_cargo_rattle(text, version):
    old = 'VERSION = "0.1.0"\n'
    if text.count(old) != 1:
        fail("stack/cargo-rattle/cargo-rattle has no single line `VERSION = \"0.1.0\"` to stamp")
    return text.replace(old, f'VERSION = "{version}"\n')


def write_zip(folder, archive, epoch):
    """FOLDER as a zip whose members start with the folder's name, in sorted order, with the time EPOCH and the owner's mode (executable
    for .exe and .dll): the same input gives the same bytes, as rattle/bootstrap/release/pack.py does it for a release."""
    folder = Path(folder)
    when = time.gmtime(max(epoch, 315532800))[:6]  # a zip cannot hold a time before 1980
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted((p for p in folder.rglob("*") if p.is_file() or p.is_symlink()), key=lambda p: p.relative_to(folder).as_posix()):
            if path.is_symlink():
                fail(f"{path} is a symlink, which a zip does not take")
            info = zipfile.ZipInfo(f"{folder.name}/{path.relative_to(folder).as_posix()}", date_time=when)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (stat.S_IFREG | (0o755 if path.suffix in (".exe", ".dll") else 0o644)) << 16
            z.writestr(info, path.read_bytes(), compresslevel=9)


def readme(version, commit):
    return (
        "# Rattle compiler for Windows x86-64, built by CI\n\n"
        "**This is a build of one commit for testing it. It is not a release.** Nothing in it is proved, and a program\n"
        "made with it comes with no guarantee. A release is made and published by the maintainers, with more in it\n"
        "(`rattle_format.exe` and the licenses of the Rust crates that are linked in).\n\n"
        f"Version {version}, commit {commit}. `BUILD-INFO.md` says which run made it, and `SHA256SUMS` lists every file.\n\n"
        "Unpack the zip anywhere, open a Command Prompt in the folder and run\n\n"
        "    build.cmd hello.rt hello.exe\n    hello.exe\n\n"
        "or make a project with `cargo-rattle new hello` (it needs Python 3.11 or later).\n"
    )


def pack(args):
    build, out, root = Path(args.build), Path(args.out), ROOT
    for needed in ("rattle.exe", "rattle_host.dll"):
        if not (build / needed).is_file():
            fail(f"{build / needed} is not there: run bootstrap/windows.sh first")
    if not Path(args.launcher).is_file():
        fail(f"no launcher at {args.launcher}")
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        fail("--commit is 40 lower-case hex digits")
    short = args.commit[:12]
    package = out / NAME
    shutil.rmtree(package, ignore_errors=True)
    (package / "std").mkdir(parents=True)
    (package / "examples").mkdir()
    shutil.copyfile(build / "rattle.exe", package / "rattle.exe")
    shutil.copyfile(build / "rattle_host.dll", package / "rattle_host.dll")
    shutil.copyfile(args.launcher, package / "cargo-rattle.exe")
    for crate in CRATES:
        for old, new in STD_NAMES:
            source = build / "std" / f"{crate}.{old}"
            if not source.is_file():
                fail(f"{source} is not there")
            shutil.copyfile(source, package / "std" / f"{crate}.{new}")
    release = root / "rattle/bootstrap/release"
    (package / "build.cmd").write_bytes(crlf((release / "build.cmd").read_bytes()))
    shutil.copyfile(release / "hello-windows.rt", package / "hello.rt")
    for example in sorted((release / "examples-windows").glob("*.rt")):
        shutil.copyfile(example, package / "examples" / example.name)
    script = (root / "stack/cargo-rattle/cargo-rattle").read_bytes().decode("utf-8")  # the line ends as they are
    (package / "cargo_rattle.py").write_bytes(stamp_cargo_rattle(script, f"{args.version}+{short}").encode("utf-8"))
    shutil.copyfile(root / "stack/cargo-rattle/starter.py", package / "cargo-rattle")
    shutil.copyfile(root / "stack/cargo-rattle/cargo-rattle.cmd", package / "cargo-rattle.cmd")
    for text in ("LICENSE", "NOTICE"):
        shutil.copyfile(root / text, package / text)
    (package / "VERSION").write_text(
        f"version {args.version}\ncommit {args.commit}\nrepository https://github.com/rattle-foundation/rattle\n", encoding="utf-8")
    (package / "README.md").write_text(readme(args.version, args.commit), encoding="utf-8")
    sums = sorted(
        (p.relative_to(package).as_posix(), sha256(p.read_bytes())) for p in package.rglob("*") if p.is_file())
    notes = "\n".join(f"| {k} | {v} |" for k, v in (n.split("=", 1) for n in args.note))
    info = (
        "# Build information\n\n| | |\n|---|---|\n"
        f"| Package | Rattle compiler for Windows x86-64, with cargo-rattle (nothing is proved) |\n"
        f"| Kind | **a build of one commit by CI, for testing. Not a release.** It has no `rattle_format.exe` and no licenses of the Rust crates that are linked in |\n"
        f"| Version | {args.version} |\n| Source | commit `{args.commit}` of rattle-foundation/rattle |\n"
        + (notes + "\n" if notes else "")
        + "\n## SHA-256 of every file\n\n(`BUILD-INFO.md` cannot hold its own checksum, and `SHA256SUMS` lists every other file.)\n\n```\n"
        + "".join(f"{h} *{n}\n" for n, h in sums)
        + "```\n"
    )
    (package / "BUILD-INFO.md").write_text(info, encoding="utf-8", newline="\n")
    sums = sorted((p.relative_to(package).as_posix(), sha256(p.read_bytes()))
                  for p in package.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    (package / "SHA256SUMS").write_text("".join(f"{h} *{n}\n" for n, h in sums), encoding="utf-8", newline="\n")
    archive = out / f"{NAME}.zip"
    epoch = args.epoch if args.epoch is not None else int(subprocess.run(
        ["git", "-C", str(root), "log", "-1", "--format=%ct", args.commit], capture_output=True, text=True).stdout.strip() or 0)
    write_zip(package, archive, epoch)
    digest = sha256(archive.read_bytes())
    Path(f"{archive}.sha256").write_text(f"{digest} *{archive.name}\n", encoding="utf-8", newline="\n")
    check(archive)
    print(f"{archive.name}: {archive.stat().st_size} bytes, sha256 {digest}")


def check(path):
    problems = []
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        tops = {n.split("/", 1)[0] for n in names}
        if tops != {NAME}:
            fail(f"the folders at the top are {sorted(tops)}, not only {NAME}")
        files = {n[len(NAME) + 1:]: z.read(n) for n in names if not n.endswith("/")}
        for n in names:
            mode = z.getinfo(n).external_attr >> 16
            if (mode & 0o170000) == 0o120000:
                problems.append(f"{n} is a symlink")
            if n.startswith("/") or ".." in n.split("/"):
                problems.append(f"{n} is not a name below the package")
    for needed in REQUIRED:
        if needed not in files:
            problems.append(f"{needed} is missing")
    for exe in ("rattle.exe", "rattle_host.dll", "cargo-rattle.exe"):
        if exe in files and files[exe][:2] != b"MZ":
            problems.append(f"{exe} is not a Windows program (no MZ at the start)")
    if "SHA256SUMS" in files:
        listed = {}
        for line in files["SHA256SUMS"].decode("utf-8").splitlines():
            m = re.fullmatch(r"([0-9a-f]{64}) \*(.+)", line)
            if not m:
                problems.append(f"SHA256SUMS: this line is not `sha256 *name`: {line!r}")
            else:
                listed[m.group(2)] = m.group(1)
        for name, data in files.items():
            if name == "SHA256SUMS":
                continue
            if listed.get(name) != sha256(data):
                problems.append(f"SHA256SUMS does not match {name}")
        for name in listed:
            if name not in files:
                problems.append(f"SHA256SUMS lists {name}, which is not in the zip")
    version = files.get("VERSION", b"").decode("utf-8", "replace").splitlines()
    if len(version) != 3 or not version[0].startswith("version ") or not re.fullmatch(r"commit [0-9a-f]{40}", version[1]):
        problems.append("VERSION is not the three lines `version`, `commit`, `repository`")
    if problems:
        fail("the package is not right:\n  " + "\n  ".join(problems))
    print(f"check: {len(files)} files, layout and SHA256SUMS agree")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("host-src", "test-inputs"):
        sub.add_parser(name).add_argument("out")
    sub.add_parser("check").add_argument("zip")
    p = sub.add_parser("pack")
    p.add_argument("--build", required=True)
    p.add_argument("--launcher", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--commit", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--epoch", type=int)
    p.add_argument("--note", action="append", default=[], help="KEY=VALUE, a row of BUILD-INFO.md")
    args = parser.parse_args()
    {"host-src": lambda: host_src(args.out), "test-inputs": lambda: test_inputs(args.out),
     "check": lambda: check(args.zip), "pack": lambda: pack(args)}[args.command]()


if __name__ == "__main__":
    main()
