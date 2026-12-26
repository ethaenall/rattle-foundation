#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The Rattle compiler package for macOS on Apple silicon, made by .github/workflows/rattle-macos-package.yml.

  rattle_macos_package.py stage COMPILER OUTDIR [-j N] --dylib FILE
      One round of the native build of the compiler: COMPILER (a program that has the steps interface, mir, shims and
      arm64-link) compiles the crates of the compiler in the checkout to MIR and links OUTDIR/rattle as an arm64 Mach-O.
      FILE is the libantt_facade.dylib that the link names (on Linux, where a Mach-O library can't be made, an empty
      file stands in: the link only writes its name into the program). The environment VERSION and COMMIT are put
      into the program like the Linux build puts them (`rattle --version`). It is the build of
      rattle/bootstrap/macos/build_rattle.py, with nothing else changed.
  rattle_macos_package.py facade SHIMS OUT
      Builds libantt_facade.dylib (native, with Cargo) from the shims that a round wrote, as build_rattle.py does.
  rattle_macos_package.py macho FILE
      Reads the load commands of a Mach-O file and checks every page hash of its ad hoc signature, with no
      Apple tool, so that it can run on Linux too. Exit status 1 if the file is not an arm64 executable or the
      signature does not hold.
  rattle_macos_package.py pack BINDIR OUTDIR
      Lays out OUTDIR/rattle-aarch64-macos/ (see rattle/docs/package-layout.md) and writes
      OUTDIR/rattle-aarch64-macos.tar.gz and its .sha256. BINDIR holds rattle and libantt_facade.dylib.
      Environment: COMMIT (40 hex), VERSION, VERSION_LINE (first line of `rattle --version`), NOTES (a text file
      with the facts of the build, for BUILD-INFO.md), SOURCE_DATE_EPOCH, SOURCE_ROOT (default: this checkout).

Standard library only. The same input gives the same bytes: members sorted, owner root, times set to SOURCE_DATE_EPOCH."""
import gzip, hashlib, io, json, os, pathlib, re, shutil, struct, subprocess, sys, tarfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = pathlib.Path(os.environ.get("SOURCE_ROOT") or HERE.parents[1])
TEXT = HERE.parent / "release/rattle-macos"
NAME = "rattle-aarch64-macos"
LIBRARIES = ("core", "os", "access", "heap", "global", "alloc", "std")


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---------------------------------------------------------------- stage and facade

def build_module():
    sys.path.insert(0, str(ROOT / "rattle/bootstrap/macos"))
    import build_rattle  # the script of the checkout that is being built
    return build_rattle


def stage(compiler, outdir, jobs, dylib):
    b = build_module()
    version, commit = os.environ.get("VERSION"), os.environ.get("COMMIT")
    run_step = b.run_step

    def with_version(compiler_, out_dir, crate, step, extra_args, deps=None):
        # run_step puts the host target into crate compiler/cli; the version and the commit go beside it, as bootstrap/steps.sh does
        if crate == "compiler/cli" and (version or commit):
            env = []
            if version:
                env += ["--env", f"cli/RATTLE_VERSION={version}"]
            if commit:
                env += ["--env", f"cli/RATTLE_COMMIT={commit}"]
            extra_args = env + list(extra_args)
        return run_step(compiler_, out_dir, crate, step, extra_args, deps)

    b.run_step = with_version
    out, lib = b.build_rattle_stage(pathlib.Path(compiler).resolve(), pathlib.Path(outdir).resolve(), jobs,
                                    dylib_source=pathlib.Path(dylib).resolve())
    print("sha256", sha(out), out)


def facade(shims, out):
    build_module().build_facade_dylib(pathlib.Path(shims).resolve(), pathlib.Path(out).resolve())
    print("sha256", sha(out), out)


# ---------------------------------------------------------------- macho

def macho(path):
    d = pathlib.Path(path).read_bytes()
    magic, cpu, _sub, ftype, n, _size, flags, _ = struct.unpack_from("<IIIIIIII", d, 0)
    print(f"{path}: magic {magic:#x} cpu {cpu:#x} filetype {ftype} flags {flags:#x} bytes {len(d)}")
    ok = (magic, cpu, ftype) == (0xFEEDFACF, 0x0100000C, 2)
    names = {0x19: "SEGMENT_64", 0x1B: "UUID", 0x32: "BUILD_VERSION", 0x80000028: "MAIN", 0xC: "LOAD_DYLIB", 0x1D: "CODE_SIGNATURE"}
    o, sig, libs, minos = 32, None, [], None
    for _ in range(n):
        cmd, size = struct.unpack_from("<II", d, o)
        if cmd == 0xC:
            off = struct.unpack_from("<I", d, o + 8)[0]
            libs.append(d[o + off:o + size].split(b"\0")[0].decode())
        if cmd == 0x32:
            platform, mo, sdk, _nt = struct.unpack_from("<IIII", d, o + 8)
            minos = f"{mo >> 16}.{(mo >> 8) & 255}"
            print(f"  platform {platform} minos {minos} sdk {sdk >> 16}.{(sdk >> 8) & 255}")
        if cmd == 0x1D:
            sig = struct.unpack_from("<II", d, o + 8)
        if cmd in names and cmd not in (0xC, 0x32):
            print("  " + names[cmd])
        o += size
    for lib in libs:
        print("  needs", lib)
    if sig is None:
        print("  NO CODE SIGNATURE")
        return 1
    off, size = sig
    blob = d[off:off + size]
    _m, _l, count = struct.unpack_from(">III", blob, 0)
    good = False
    for k in range(count):
        _t, at = struct.unpack_from(">II", blob, 12 + 8 * k)
        m, _ll = struct.unpack_from(">II", blob, at)
        if m != 0xFADE0C02:
            continue
        _v, sflags, hoff, _idoff, _nsp, ncode, limit = struct.unpack_from(">IIIIIII", blob, at + 8)
        hsize, htype, psize = blob[at + 36], blob[at + 37], 1 << blob[at + 39]
        right = 0
        for p in range(ncode):
            page = d[p * psize:min((p + 1) * psize, limit)]
            if hashlib.sha256(page).digest()[:hsize] == blob[at + hoff + p * hsize:at + hoff + (p + 1) * hsize]:
                right += 1
        print(f"  signature flags {sflags:#x}, hash type {htype}, {right} of {ncode} page hashes right, covers the file up to {limit} of {off}")
        good = right == ncode and limit == off and htype == 2
    return 0 if ok and good else 1


# ---------------------------------------------------------------- pack

LICENSE_FILE = re.compile(r"(?i)^(licen[cs]e|copying|copyright|notice|unlicense|authors|patents)")


def copy_licenses(stage_dir):
    """The license files that lie in the folders named third_party below rattle/ (code that was ported from other projects)."""
    count = 0
    for third in sorted((ROOT / "rattle").rglob("third_party")):
        if not third.is_dir() or "build" in third.relative_to(ROOT).parts:
            continue
        for f in sorted(third.rglob("*")):
            if f.is_file() and LICENSE_FILE.match(f.name) and f.suffix not in (".rs", ".rt", ".c", ".h"):
                to = stage_dir / "licenses/rattle-third-party" / f.relative_to(ROOT / "rattle")
                to.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, to)
                count += 1
    return count


def facade_licenses(stage_dir):
    """licenses/rust-crates: the license files of each crate from outside that libantt_facade.dylib links."""
    manifest = ROOT / "build/macos-facade-dylib/Cargo.toml"
    out = subprocess.run(["cargo", "metadata", "--format-version", "1", "--filter-platform", "aarch64-apple-darwin",
                          "--manifest-path", str(manifest)], cwd=ROOT / "antt", check=True, stdout=subprocess.PIPE).stdout
    data = json.loads(out)
    packages = {p["id"]: p for p in data["packages"]}
    nodes = {n["id"]: n for n in data["resolve"]["nodes"]}
    todo = [i for i, p in packages.items() if p["name"] == "antt-facade-dylib"]
    assert len(todo) == 1, "the package antt-facade-dylib is not there"
    linked = set()
    while todo:
        i = todo.pop()
        if i not in linked:
            linked.add(i)
            todo += [d["pkg"] for d in nodes[i]["deps"] if any(k["kind"] is None for k in d["dep_kinds"])]
    rows = []
    for p in sorted((packages[i] for i in linked if packages[i]["source"]), key=lambda p: (p["name"], p["version"])):
        folder = pathlib.Path(p["manifest_path"]).parent
        files = [f for f in sorted(folder.rglob("*")) if f.is_file() and LICENSE_FILE.match(f.name) and f.suffix not in (".rs", ".c", ".h")]
        if not files:
            sys.exit(f"the crate {p['name']} {p['version']} has no license file")
        for f in files:
            to = stage_dir / "licenses/rust-crates" / f"{p['name']}-{p['version']}" / f.relative_to(folder)
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, to)
        rows.append(f"| {p['name']} | {p['version']} | {p['license']} |")
    (stage_dir / "licenses/rust-crates/README.md").write_bytes((
        "# The Rust crates that `libantt_facade.dylib` links\n\nEach has a folder here with its license files, unchanged.\n"
        "The crates of `antt/` itself are under the licenses of this repository.\n\n"
        "| Crate | Version | License |\n|---|---|---|\n" + "\n".join(rows) + "\n").encode())
    return len(rows)


def pack(bindir, outdir):
    commit, version = os.environ["COMMIT"], os.environ["VERSION"]
    assert re.fullmatch(r"[0-9a-f]{40}", commit), "COMMIT is not a full commit id"
    assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.]+)?", version), "VERSION"
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "0"))
    bindir, outdir = pathlib.Path(bindir), pathlib.Path(outdir)
    stage_dir = outdir / NAME
    shutil.rmtree(stage_dir, ignore_errors=True)
    stage_dir.mkdir(parents=True)
    for exe in ("rattle", "libantt_facade.dylib"):
        shutil.copy2(bindir / exe, stage_dir / exe)
    (stage_dir / "rattle").chmod(0o755)
    # the library as the compiler reads it: its sources. A link that was checked out as a text file would be a dangling copy.
    for lib in LIBRARIES:
        shutil.copytree(ROOT / "rattle/library" / lib / "src", stage_dir / "library" / lib / "src", symlinks=False)
    for f in (stage_dir / "library").rglob("*"):
        if f.is_file() and f.stat().st_size < 300:
            t = f.read_text(errors="replace")
            if t.startswith(("../", "./")) and "\n" not in t.strip():
                sys.exit(f"{f} is a symbolic link that is a text file here")
    for name, to in (("LICENSE", "LICENSE"), ("NOTICE", "NOTICE"), ("rattle/NOTICE", "NOTICE-rattle"), ("antt/NOTICE.md", "NOTICE-antt.md")):
        shutil.copy2(ROOT / name, stage_dir / to)
    third = copy_licenses(stage_dir)
    crates = facade_licenses(stage_dir)
    shutil.copytree(TEXT / "examples", stage_dir / "examples")
    shutil.copytree(TEXT / "expected", stage_dir / "examples/expected")
    shutil.copy2(TEXT / "build.sh", stage_dir / "build.sh")
    # the tool for projects, a Python script: on a Mac it builds whole programs with `rattle build --unproved`, and says that nothing is proved
    shutil.copy2(ROOT / "stack/cargo-rattle/cargo-rattle", stage_dir / "cargo-rattle")
    (stage_dir / "cargo-rattle").chmod(0o755)
    (stage_dir / "build.sh").chmod(0o755)
    shutil.copy2(stage_dir / "examples/hello.rt", stage_dir / "hello.rt")
    (stage_dir / "VERSION").write_bytes(f"version {version}\ncommit {commit}\nrepository https://github.com/rattle-foundation/rattle\n".encode())
    readme = (TEXT / "README.md").read_text(encoding="utf-8")
    size = sum(f.stat().st_size for f in stage_dir.rglob("*") if f.is_file())
    readme = readme.replace("@SIZE@", str((size + 999_999) // 1_000_000))
    (stage_dir / "README.md").write_bytes(readme.replace("@VERSION@", version).replace("@COMMIT@", commit).replace("@SHORT@", commit[:12]).encode())

    def rows(skip):
        return "\n".join(f"{sha(p)} *{p.relative_to(stage_dir).as_posix()}"
                         for p in sorted(stage_dir.rglob("*")) if p.is_file() and p.name not in skip)

    notes = pathlib.Path(os.environ["NOTES"]).read_text(encoding="utf-8").strip()
    info = f"""# Build information

| | |
|---|---|
| Package | Rattle compiler for macOS on Apple silicon (arm64), with no proofs |
| Version | {version} |
| Source | commit `{commit}` of rattle-foundation/rattle |
| Version line | `{os.environ.get("VERSION_LINE", "(not recorded)")}` |
| Compiler inside | sha256 `{sha(stage_dir / "rattle")}` |
| Library inside | sha256 `{sha(stage_dir / "libantt_facade.dylib")}` (`libantt_facade.dylib`, built from the shims of this compiler and the Rust crates of `antt/`) |

{notes}

The licenses of {third} files in folders named `third_party` are under `licenses/rattle-third-party/`, and those of the {crates} Rust crates
that the library links are under `licenses/rust-crates/`. The files of `library` that are symbolic links in the repository are copies of their targets here.

## SHA-256 of every file

(`BUILD-INFO.md` cannot hold its own checksum, and `SHA256SUMS` lists every other file; the checksum of the whole archive is beside the download.)

```
{rows(("BUILD-INFO.md", "SHA256SUMS"))}
```
"""
    (stage_dir / "BUILD-INFO.md").write_bytes(info.encode())
    (stage_dir / "SHA256SUMS").write_bytes((rows(("SHA256SUMS",)) + "\n").encode())

    archive = outdir / f"{NAME}.tar.gz"
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in [stage_dir] + sorted(stage_dir.rglob("*")):
            ti = tar.gettarinfo(str(path), arcname=path.relative_to(outdir).as_posix())
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = ""
            ti.mtime = epoch
            ti.pax_headers = {}
            ti.mode = 0o755 if path.is_dir() or path.name in ("rattle", "build.sh", "cargo-rattle") else 0o644
            if path.is_file():
                with open(path, "rb") as f:
                    tar.addfile(ti, f)
            else:
                tar.addfile(ti)
    with open(archive, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, compresslevel=9, filename="") as z:
        z.write(buffer.getvalue())
    digest = sha(archive)
    (outdir / f"{archive.name}.sha256").write_bytes(f"{digest} *{archive.name}\n".encode())
    print(archive, archive.stat().st_size, digest)


def main(args):
    if args[:1] == ["stage"] and len(args) >= 3:
        jobs, dylib = 3, None
        rest = args[1:]
        i = 0
        pos = []
        while i < len(rest):
            if rest[i] == "-j":
                jobs = int(rest[i + 1]); i += 2
            elif rest[i] == "--dylib":
                dylib = rest[i + 1]; i += 2
            else:
                pos.append(rest[i]); i += 1
        if len(pos) != 2 or dylib is None:
            sys.exit(__doc__)
        stage(pos[0], pos[1], jobs, dylib)
    elif args[:1] == ["facade"] and len(args) == 3:
        facade(args[1], args[2])
    elif args[:1] == ["macho"] and len(args) == 2:
        sys.exit(macho(args[1]))
    elif args[:1] == ["pack"] and len(args) == 3:
        pack(args[1], args[2])
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
