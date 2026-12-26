#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Check a trusted Rattle Mac download without a checkout. See rattle_macos_archive.md."""

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unicodedata
import uuid
from pathlib import Path

import rattle_macos_cases

NAME = "rattle-aarch64-macos"
LIBRARIES = ("core", "os", "access", "heap", "global", "alloc", "std")
EXECUTABLES = ("rattle", "cargo-rattle", "build.sh")
REQUIRED = (*EXECUTABLES, "libantt_facade.dylib", "README.md", "VERSION", "BUILD-INFO.md",
            "LICENSE", "NOTICE", "NOTICE-antt.md", "NOTICE-rattle", "licenses/rust-crates/README.md",
            "hello.rt", "examples/hello.rt", "examples/expected/hello.txt",
            *(f"library/{name}/src/lib.rt" for name in LIBRARIES))
SCHEMA = 1


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as data:
        for block in iter(lambda: data.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def unpack(archive, destination, digest):
    """Only the directory and regular file entries written by pack, in a fresh directory."""
    if not re.fullmatch("[0-9a-f]{64}", digest) or sha(archive) != digest:
        raise ValueError("archive SHA-256 mismatch")
    seen = set()
    size = 0
    with tarfile.open(archive, "r:gz") as tar:
        for entry in tar:
            parts = entry.name.split("/")
            key = unicodedata.normalize("NFD", entry.name).casefold()
            if (parts[0] != NAME or any(p in ("", ".", "..") for p in parts)
                    or key in seen or "\\" in entry.name or not (entry.isdir() or entry.isreg())):
                raise ValueError(f"unexpected archive member: {entry.name!r}")
            seen.add(key)
            size += entry.size
            if size > 1024 ** 3 or len(seen) > 50000 or entry.size < 0:
                raise ValueError("archive exceeds package size limit")
            target = destination.joinpath(*parts)
            if entry.isdir():
                if entry.mode != 0o755 or entry.size:
                    raise ValueError(f"invalid package directory: {entry.name}")
                target.mkdir()
                continue
            relative = "/".join(parts[1:])
            mode = 0o755 if relative in EXECUTABLES else 0o644
            if entry.mode != mode:
                raise ValueError(f"wrong file mode: {relative}")
            with tar.extractfile(entry) as src, target.open("xb") as dst:
                for block in iter(lambda: src.read(1 << 20), b""):
                    dst.write(block)
            target.chmod(mode)
    return destination / NAME


def inspect_package(package, commit):
    checksums = {}
    for line in (package / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition(" *")
        if not name or name in checksums or not re.fullmatch("[0-9a-f]{64}", digest):
            raise ValueError(f"invalid checksum entry: {name!r}")
        checksums[name] = digest
    actual = {p.relative_to(package).as_posix() for p in package.rglob("*") if p.is_file()} - {"SHA256SUMS"}
    if actual != checksums.keys():
        raise ValueError(f"file set differs from SHA256SUMS: {min(actual ^ checksums.keys())}")
    for name in REQUIRED:
        if name not in actual or not (package / name).stat().st_size:
            raise ValueError(f"missing or empty package file: {name}")
    for name, digest in checksums.items():
        if sha(package / name) != digest:
            raise ValueError(f"file SHA-256 mismatch: {name}")
    if checksums["hello.rt"] != checksums["examples/hello.rt"]:
        raise ValueError("the two copies of hello.rt differ")
    version = re.fullmatch(r"version (\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)\ncommit ([a-f0-9]{40})\n"
                           r"repository https://github\.com/rattle-foundation/rattle\n",
                           (package / "VERSION").read_text(encoding="utf-8"))
    if not version or (commit is not None and version[2] != commit):
        raise ValueError("wrong VERSION or unexpected commit")
    info = (package / "BUILD-INFO.md").read_text(encoding="utf-8").splitlines()
    for label, value in (("Version", version[1] + " |"), ("Source", f"commit `{version[2]}` "),
                         ("Compiler inside", f"sha256 `{checksums['rattle']}` "),
                         ("Library inside", f"sha256 `{checksums['libantt_facade.dylib']}` ")):
        rows = [line for line in info if line.startswith(f"| {label} | ")]
        if len(rows) != 1 or not rows[0].startswith(f"| {label} | {value}"):
            raise ValueError(f"missing or incorrect BUILD-INFO.md row: {label}")
    return {"version": version[1], "commit": version[2], "files_checked": len(actual),
            "compiler_sha256": checksums["rattle"], "facade_sha256": checksums["libantt_facade.dylib"],
            "source_sha256": checksums["hello.rt"]}


def clean_environment(root):
    env = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "en_US.UTF-8"}
    for key in ("HOME", "TMPDIR", "CARGO_HOME"):
        path = root / key
        path.mkdir()
        env[key] = str(path)
    return env


def invoke(argv, cwd, env, timeout, interact):
    # An incremental build holds stdin open across edits. Limit the whole conversation,
    # including a blocked read, and reap the compiler and any helpers on failure.
    with subprocess.Popen(argv, cwd=cwd, env=env, text=True, encoding="utf-8",
                          stdin=subprocess.PIPE if interact else subprocess.DEVNULL, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1) as proc:
        expired = threading.Event()

        def stop():
            expired.set()
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

        timer = threading.Timer(timeout, stop)
        timer.start()
        try:
            out, err = interact(proc) if interact else proc.communicate()
            code = proc.wait()
        finally:
            timer.cancel()
            timer.join()
            if expired.is_set():
                raise ValueError(f"timed out after {timeout}s")
            if proc.poll() is None:
                stop()
        return subprocess.CompletedProcess(argv, code, out, err)


def runner(work, env, records):
    def run(name, argv, *, cwd=None, fail=False, timeout=120, interact=None):
        record = {"name": name, "expected": "error" if fail else "success"}
        records.append(record)
        start = time.monotonic_ns()
        try:
            result = invoke(argv, cwd or work, env, timeout, interact)
        finally:
            record["ms"] = round((time.monotonic_ns() - start) / 1e6, 3)
        record["exit"] = result.returncode
        if result.returncode < 0 or bool(result.returncode) != fail:
            raise ValueError(f"{name} exited {result.returncode}: {(result.stdout + result.stderr)[-1000:]}")
        return result
    return run


# Broad CI ceilings catch stalls. A baseline from the same model of Mac can
# detect smaller changes, with a fixed noise allowance for each measurement.
BUDGETS = {"startup": (1000, 20), "compile": (60000, 500)}


def compare(report, baseline):
    if baseline is not None:
        if (not isinstance(baseline, dict) or baseline.get("status") != "passed"
                or any(k not in baseline or baseline[k] != report[k] for k in ("schema", "machine", "source_sha256"))
                or not isinstance(baseline.get("timings"), dict)):
            raise ValueError("baseline must be a passing report for the same machine type, OS and example")
    slow = []
    for name, (limit, noise) in BUDGETS.items():
        measured = report["timings"][name]
        if baseline is not None:
            previous = baseline["timings"].get(name)
            samples = previous.get("samples_ms") if isinstance(previous, dict) else None
            if (not isinstance(samples, list) or len(samples) < 3
                    or any(type(x) not in (int, float) or not 0 < x <= 120000 for x in samples)):
                raise ValueError(f"bad baseline samples for {name}")
            median = statistics.median(samples)
            measured["baseline_ms"] = median
            limit = min(limit, max(median * 1.5, median + noise))
        measured["limit_ms"] = round(limit, 3)
        if measured["median_ms"] > measured["limit_ms"]:
            slow.append(name)
    if slow:
        raise ValueError(f"median above budget: {', '.join(slow)}")


def measure(package, work, run, report, count):
    version = f"rattle {report['version']} (commit {report['commit']}, target arm64-macos)\n"
    hello = (package / "examples/expected/hello.txt").read_text(encoding="utf-8")
    for name in BUDGETS:
        samples = []
        for i in range(count + 1):
            label = f"{name}-{i}" if i else name + "-warmup"
            if name == "startup":
                result = run(label, [package / "rattle", "--version"], timeout=15)
                rattle_macos_cases.output(label, result, version)
            else:
                dest = work / f"hello {i}"
                run(label, [package / "build.sh", package / "hello.rt", dest])
            if i:
                samples.append(report["commands"][-1]["ms"])
            if name == "compile":
                rattle_macos_cases.native(run, label, dest)
                rattle_macos_cases.output(label, run(label + "-run", [dest]), hello)
        report["timings"][name] = {"samples_ms": samples, "median_ms": statistics.median(samples)}


def browser_download(archive, root, report, env):
    """Check a marked copy without launching a quarantined compiler or altering the download."""
    folder = root / "Browser download"
    folder.mkdir()
    copy = folder / (NAME + ".tar.gz")
    shutil.copyfile(archive, copy)
    if sha(copy) != report["archive_sha256"]:
        raise ValueError("download changed before the browser test")
    key = "com.apple.quarantine"
    mark = f"0083;{int(time.time()):x};Safari;{str(uuid.uuid4()).upper()}"
    run = runner(folder, env, report["commands"])
    run("browser-mark", ["/usr/bin/xattr", "-w", key, mark, copy])
    if run("browser-read-mark", ["/usr/bin/xattr", "-p", key, copy]).stdout.strip() != mark:
        raise ValueError("could not mark the test download")
    run("browser-unpack", ["/usr/bin/tar", "-xzf", copy.name])
    package = folder / NAME
    run("browser-checksums", ["/usr/bin/shasum", "-a", "256", "--quiet", "-c", "SHA256SUMS"], cwd=package)
    inspect_package(package, report["commit"])
    for name in ("rattle", "libantt_facade.dylib"):
        if not run("browser-mark-" + name, ["/usr/bin/xattr", "-p", key, package / name]).stdout.strip():
            raise ValueError(f"quarantine missing on {name}")
    doctor = runner(folder, dict(env, RATTLE_COMPILER=str(package / "rattle")), report["commands"])
    answer = doctor("browser-doctor", [sys.executable, "-I", "-B", package / "cargo-rattle", "doctor"],
                    fail=True, timeout=45)
    diagnostic = answer.stdout + answer.stderr
    if (answer.returncode != 101 or str(package / "rattle") not in diagnostic
            or "macOS has marked the compiler as downloaded from the internet" not in diagnostic
            or "not tried: macOS holds the compiler back" not in diagnostic):
        raise ValueError("doctor did not diagnose the browser download and skip the compiler")
    report["browser"] = {"quarantine": "simulated", "compiler_and_facade_marked": True,
                         "doctor_refused": True}


def verify(args, root, report):
    archive = args.archive
    line = archive.with_name(archive.name + ".sha256").read_text(encoding="ascii")
    match = re.fullmatch(r"([a-f0-9]{64}) \*" + re.escape(archive.name) + r"\n?", line)
    if not match or (args.sha256 is not None and args.sha256 != match[1]):
        raise ValueError("missing or incorrect checksum for the named download")
    digest = match[1]
    package = unpack(archive, root, digest)
    report["archive_sha256"] = digest
    report["phase"] = "contents"
    report.update(inspect_package(package, args.commit))
    if sys.platform != "darwin" or platform.machine() != "arm64" or sys.version_info < (3, 11):
        raise ValueError("use native Python 3.11 or newer on Apple silicon")
    work = root / "Project Ω"
    work.mkdir()
    env = clean_environment(root)
    run = runner(work, env, report["commands"])
    report["phase"] = "prerequisites"
    clang = run("developer-tools", ["/usr/bin/xcrun", "--find", "clang"]).stdout.strip()
    if not clang or not Path(clang).is_file():
        raise ValueError("install the Xcode Command Line Tools")
    report["developer_tools"] = "clang found by xcrun"
    report["phase"] = "browser"
    browser_download(archive, root, report, env)
    report["phase"] = "binaries"
    cpu = run("cpu", ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]).stdout.strip()
    report["machine"] = {"cpu": cpu, "arch": platform.machine(), "macos": platform.mac_ver()[0]}
    rattle_macos_cases.native(run, "compiler", package / "rattle")
    lib = package / "libantt_facade.dylib"
    run("facade-signature", ["/usr/bin/codesign", "--verify", "--strict", lib])
    rattle_macos_cases.deployment(run, "facade", lib)
    arch = run("facade-arch", ["/usr/bin/lipo", "-archs", lib])
    if arch.stdout.strip() != "arm64":
        raise ValueError("expected an arm64 dynamic library")
    linkage = run("linkage", ["/usr/bin/otool", "-L", package / "rattle"])
    if "\t@loader_path/libantt_facade.dylib (" not in linkage.stdout:
        raise ValueError("compiler must load the adjacent facade")
    report["phase"] = "example"
    measure(package, work, run, report, args.samples)
    report["phase"] = "projects"
    rattle_macos_cases.exercise(package, work, run)
    report["phase"] = "performance"
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    compare(report, baseline)
    report.update(status="passed", phase="complete")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--sha256", help="also match this trusted digest against the .sha256 file")
    parser.add_argument("--commit", help="expected full source commit")
    parser.add_argument("--samples", type=int, choices=range(3, 12, 2), default=5)
    parser.add_argument("--baseline", type=Path, help="a passing JSON report from comparable hardware")
    args = parser.parse_args(argv)
    report = {"schema": SCHEMA, "status": "failed", "phase": "download", "commands": [],
              "python": platform.python_version(), "timings": {}}
    with tempfile.TemporaryDirectory(prefix="Rattle 安装 ") as tmp:
        root = Path(tmp).resolve()
        try:
            verify(args, root, report)
        except (OSError, ValueError, tarfile.TarError, EOFError, subprocess.SubprocessError) as exc:
            report["error"] = str(exc).replace(str(root), "<install>").replace(str(Path.home()), "~")
            print(f"{report['phase']}: {report['error']}", file=sys.stderr)
        finally:
            args.report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Mac archive: {report['status']} ({len(report['commands'])} commands)")
    return int(report["status"] != "passed")


if __name__ == "__main__":
    sys.exit(main())
