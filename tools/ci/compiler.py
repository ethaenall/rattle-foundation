#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""The compiler that CI starts from: pinned by sha256, checked before it is used.

    python3 tools/ci/compiler.py status [--pin tools/ci/compiler.json]       # exit 0 when a compiler is pinned
    python3 tools/ci/compiler.py sha256 [--pin ...]                          # print the pinned sum (a cache key is made of it)
    python3 tools/ci/compiler.py fetch --out rattle/build/rattle [--pin ...] # download, check the sum, unpack
    python3 tools/ci/compiler.py stamp [--rev HEAD] [--root .]               # the hash of the trees a compiler is built from
    python3 tools/ci/compiler.py key [--rev HEAD] [--root .] [--pin ...]     # the cache key of a compiler built from that tree
    python3 tools/ci/compiler.py main-sums (--stamp S | --key K) --repo R    # the sums that main published for that tree (GH_TOKEN)
    python3 tools/ci/compiler.py verify (--stamp S | --key K) --repo R --file F   # exit 0 only if main published the sum of F

The pin file (`compiler.json`) holds the address of one release asset and its sha256. Nothing else is
trusted: a download whose sum differs is deleted and the job fails. The pin is read from the BASE of a
change (like the plan), so a pull request cannot point CI at a compiler of its own choosing; a pull request
that changes the pin is judged by the old one until it is merged.

The asset is a `.tar.gz` that holds the compiler as one member (`member`), or the bare executable. Only that
member is unpacked, never a link, never a path outside `--out`.

The stamp: a compiler that main built is stored under the hash of the files it was built from (the git blob ids of every file for which
`is_input` (here) is true, the very rule that decides which pull requests build their own compiler). A job that wants "main's
compiler" asks for the stamp of its own tree and takes nothing else: no entry with that exact stamp means that no compiler of main
knows this tree, which is said and then built, never "the newest one".

What a cache can say, and what only main can: a pull request run reads the entries that its own earlier runs stored before it reads
main's, and an earlier push of the same pull request could have stored a compiler under the very key of main's. So a compiler that comes
out of the cache is used only if main itself published its sum: a run of `compiler.yml` on main uploads two artifacts, `main-compiler-STAMP`
and `main-compiler-sha-STAMP-SUM`, which no other run can make look like that (an artifact says which run made it: the run must be a
push to main of this very repository, of that workflow, and it must have succeeded). `main-sums` finds them through the API of
GitHub, `verify` compares the sum of a file with them.

Standard library only.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tarfile
import subprocess
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_PIN = HERE / "compiler.json"
# Only our own releases (or a fork's, in a test) are a source: a pin that names another host is refused.
URL = re.compile(r"^https://github\.com/[\w.-]+/[\w.-]+/releases/download/[\w.%+-]+/[\w.%+-]+$")
SUM = re.compile(r"^[0-9a-f]{64}$")
# What a compiler is built from: one list for "this change needs a compiler of its own" (plan.py) and for the stamp below.
# What the compiler's executable is made of: the folders of rattle/ that bootstrap.sh and bootstrap/steps.sh read, the model
# of x86 (steps.sh: X86_MODEL), and antt/, which stage 0 builds and the image links (antt's libraries are hashed into the
# compiler as well: `hash_logic`). test_compiler.py reads the scripts and fails when one names a folder that is not here.
INPUT_PREFIXES = ("rattle/compiler/", "rattle/library/", "rattle/bazel/", "rattle/bootstrap/", "rattle/reference/", "rattle/logic/",
                  "rattle/antt/", "rattle/third_party/", "x86-model/", "antt/")
INPUT_FILES = ("rattle/bootstrap.sh",)
# What of antt/ no Cargo target of the linked crates compiles: documents, editor and benchmark files, the fixtures and the
# mathlib port (data that `antt check` reads), helper tools (but not tools/cfg and tools/workspace, which the build reads), and
# the `tests`, `examples` and `benches` targets of a crate (the release build has none of them). Nothing else is left out:
# the two `third_party` folders are inputs, whole, because many sources of the compiler are symlinks into them, and the blob
# of a link is only its target's path: a link whose target the rule refused would let an edit of the target go unseen. Tests
# of test_compiler.py keep this true: they follow every symlink under an input, and scan the includes of the crates.
NOT_COMPILED = re.compile(
    r"^antt/(docs|editors|bench|fixtures|mathlib)/|^antt/tools/(?!cfg/|workspace/)|^antt/[^/]*\.md$|^antt/LICENSE$"
    r"|^antt/(crates/[^/]+|kernels/(judge|proved|proved/(kernel|store|wide)))/(tests|examples|benches)/")


def is_input(path):
    """True when a change to this file (a path from the root of the repository) can change the compiler's executable."""
    return (path.startswith(INPUT_PREFIXES) or path in INPUT_FILES) and not NOT_COMPILED.match(path)


def load(path=DEFAULT_PIN):
    """The `seed` object of the pin file, or None when there is no file or it cannot be read."""
    try:
        seed = json.loads(Path(path).read_text(encoding="utf-8"))["seed"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return seed if isinstance(seed, dict) else None


def problems(seed):
    """Why a pin cannot be used; an empty list means it can. A pin with both fields empty is 'not pinned yet', not wrong."""
    if seed is None:
        return ["the pin file cannot be read"]
    url, digest, binary = seed.get("url", ""), seed.get("sha256", ""), seed.get("binary_sha256", "")
    if not url and not digest and not binary:
        return []
    out = []
    if not URL.match(url or ""):
        out.append(f"the address {url!r} is not a github.com release download")
    if not SUM.match(digest or ""):
        out.append("the sha256 is not 64 lowercase hex digits")
    if not SUM.match(binary or ""):
        out.append("binary_sha256 (the compiler inside the archive) is not 64 lowercase hex digits")
    return out


def pinned(seed):
    """True only for a complete, valid pin: this is the switch that turns the compiler jobs on."""
    return seed is not None and bool(seed.get("url")) and bool(seed.get("sha256")) and not problems(seed)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def unpack(asset, member, out):
    """Puts the compiler at `out`. A .tar.gz gives only `member` (a regular file, no link); anything else is the executable."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if tarfile.is_tarfile(asset):
        with tarfile.open(asset) as tar:
            hits = [m for m in tar.getmembers() if m.name.split("/")[-1] == member and m.isreg()]
            if len(hits) != 1:
                raise SystemExit(f"the archive has {len(hits)} regular files named {member!r}, not exactly one")
            src = tar.extractfile(hits[0])
            with open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
    else:
        shutil.copyfile(asset, out)
    out.chmod(0o755)


def download(url, dest):
    """https only; GitHub redirects release assets to its own storage, which urllib follows."""
    if not url.startswith("https://"):
        raise SystemExit("only https downloads")
    with urllib.request.urlopen(url, timeout=120) as r, open(dest, "wb") as f:  # noqa: S310 (scheme checked above)
        shutil.copyfileobj(r, f)


def fetch(seed, out, fetcher=download, cache=None):
    """Download, check the sums, unpack. Returns the sha256 of the compiler that was put at `out`.
    `cache` is a folder that an earlier run may have filled with the compiler alone (the archive is 640 MB, the
    compiler 110): a file there is used only if its own sha256 is the pinned one, and a download is stored there."""
    bad = problems(seed)
    if bad or not pinned(seed):
        raise SystemExit("no usable compiler is pinned: " + ("; ".join(bad) or "tools/ci/compiler.json is empty"))
    if cache:
        kept = Path(cache) / "rattle"
        if kept.is_file() and sha256_of(kept) == seed["binary_sha256"]:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(kept, out)
            Path(out).chmod(0o755)
            return seed["binary_sha256"]
    with tempfile.TemporaryDirectory() as tmp:
        asset = Path(tmp) / "asset"
        fetcher(seed["url"], asset)
        got = sha256_of(asset)
        if got != seed["sha256"]:
            raise SystemExit(f"the download has sha256 {got}, the pin says {seed['sha256']}: refused")
        unpack(asset, seed.get("member", "rattle"), out)
    got = sha256_of(out)
    if got != seed["binary_sha256"]:
        Path(out).unlink()
        raise SystemExit(f"the compiler in the archive has sha256 {got}, the pin says {seed['binary_sha256']}: refused")
    if cache:
        Path(cache).mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out, Path(cache) / "rattle")
    return got


def tree_entries(rev, root="."):
    """[(blob id, path)] of every file of the tree at `rev` that a compiler is built from."""
    done = subprocess.run(["git", "ls-tree", "-r", "-z", rev, "--", "rattle", "antt", "x86-model"], cwd=root, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True)
    out = []
    for entry in done.stdout.split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and parts[1] == "blob" and is_input(path):
            out.append((parts[2], path))
    return sorted(out, key=lambda e: e[1])


def stamp(rev="HEAD", root="."):
    """The hash of the files that a compiler is built from, at `rev`. Empty tree: still a hash, never an empty string."""
    h = hashlib.sha256()
    for blob, path in tree_entries(rev, root):
        h.update(f"{blob} {path}\n".encode())
    return h.hexdigest()


def cache_key(seed, rev="HEAD", root="."):
    """The key a compiler of main is stored under, and the only key a pull request asks for: the seed that built it and the
    stamp of the tree it was built from. Two trees with the same inputs share a compiler; any other tree finds nothing."""
    if not pinned(seed):
        raise SystemExit("no compiler is pinned, so there is no key")
    return f"rattle-compiler-{seed['binary_sha256']}-{stamp(rev, root)}"


API = "https://api.github.com"
STAMP = re.compile(r"^[0-9a-f]{64}$")
REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
KEY = re.compile(r"^rattle-compiler-[0-9a-f]{64}-([0-9a-f]{64})$")
PUBLISHER = ".github/workflows/compiler.yml"
PAGES = 20


def api_get(url, token):
    """One GET of the API of GitHub, as JSON. Nothing else is asked, and the token goes nowhere else."""
    if not url.startswith(API + "/"):
        raise SystemExit("only the API of GitHub is asked")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:  # noqa: S310 (host checked above)
        return json.load(r)


def stamp_of_key(key):
    m = KEY.match(key or "")
    if not m:
        raise ValueError(f"not the key of a compiler of main: {key!r}")
    return m.group(1)


def named(name, repo, token, get, enough):
    """The artifacts of `repo` with this name, newest first. Anyone's pull request can upload some under any name, and a page holds
    100: so the next page is read too, until a page isn't full, `enough()` says so at the end of one, or PAGES were read."""
    for page in range(1, PAGES + 1):
        found = get(f"{API}/repos/{repo}/actions/artifacts?name={name}&per_page=100&page={page}", token).get("artifacts", [])
        yield from found
        if len(found) < 100 or enough():
            return


def main_sums(stamp, repo, token, get=api_get):
    """The sha256 sums of the compilers that main published for the trees with this stamp: the artifacts `main-compiler-STAMP` of
    runs that are a successful push to the default branch of `repo` itself, in the workflow that publishes, and the sums that the same
    runs name in `main-compiler-sha-STAMP-SUM`. Nothing that a pull request, a fork or another workflow uploads is looked at."""
    if not STAMP.match(stamp) or not REPO.match(repo):
        raise ValueError("a stamp is 64 hexadecimal digits and a repository is OWNER/NAME")
    sums, seen = set(), set()
    for artifact in named(f"main-compiler-{stamp}", repo, token, get, lambda: sums):
        run = artifact.get("workflow_run") or {}
        if artifact.get("expired") or run.get("head_branch") != "main" or run.get("head_repository_id") != run.get("repository_id"):
            continue
        rid = run.get("id")
        if not isinstance(rid, int) or rid in seen:
            continue
        seen.add(rid)
        info = get(f"{API}/repos/{repo}/actions/runs/{rid}", token)
        if (info.get("event"), info.get("path"), info.get("head_branch"), info.get("status"), info.get("conclusion")) != ("push", PUBLISHER, "main", "completed", "success"):
            continue
        if (info.get("head_repository") or {}).get("full_name") != repo:
            continue
        for other in get(f"{API}/repos/{repo}/actions/runs/{rid}/artifacts?per_page=100", token).get("artifacts", []):
            m = re.match(rf"^main-compiler-sha-{stamp}-([0-9a-f]{{64}})$", other.get("name", ""))
            if m and not other.get("expired"):
                sums.add(m.group(1))
    return sums


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["status", "sha256", "fetch", "stamp", "key", "main-sums", "verify"])
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--root", default=".")
    ap.add_argument("--pin", default=str(DEFAULT_PIN))
    ap.add_argument("--out")
    ap.add_argument("--stamp", help="for main-sums and verify: the stamp of the trees")
    ap.add_argument("--key", help="for main-sums and verify: the cache key, which holds the stamp")
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    ap.add_argument("--file", help="for verify: the compiler to check")
    ap.add_argument("--cache", help="a folder that holds the compiler alone, from an earlier run")
    args = ap.parse_args(argv)
    if args.command == "stamp":
        print(stamp(args.rev, args.root))
        return 0
    if args.command in ("main-sums", "verify"):
        try:
            trees = args.stamp or stamp_of_key(args.key)  # not `stamp`, which is the function that the command `stamp` calls
            sums = main_sums(trees, args.repo, os.environ.get("GH_TOKEN", ""))
        except (ValueError, OSError) as e:
            print(f"cannot ask what main published: {e}", file=sys.stderr)
            return 2
        if args.command == "main-sums":
            print("\n".join(sorted(sums)))
            return 0 if sums else 1
        if not args.file:
            ap.error("verify needs --file")
        mine = sha256_of(args.file)
        if mine in sums:
            print(f"verified: main published {mine} for the trees {trees}")
            return 0
        print(f"NOT verified: {mine} is not a compiler that main published for the trees {trees} ({len(sums)} published)", file=sys.stderr)
        return 1
    seed = load(args.pin)
    if args.command == "key":
        print(cache_key(seed, args.rev, args.root))
        return 0
    if args.command == "status":
        bad = problems(seed)
        if bad:
            print("; ".join(bad), file=sys.stderr)
            return 2
        print("pinned" if pinned(seed) else "not pinned")
        return 0 if pinned(seed) else 1
    if args.command == "sha256":
        if not pinned(seed):
            print("no compiler is pinned", file=sys.stderr)
            return 1
        print(seed["binary_sha256"])
        return 0
    if not args.out:
        ap.error("fetch needs --out")
    print(f"compiler sha256 {fetch(seed, args.out, cache=args.cache)} -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
