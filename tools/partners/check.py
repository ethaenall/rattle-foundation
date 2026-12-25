#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Build partner projects with a published compiler package, twice, and say whether the products are the same.

    python3 tools/partners/check.py --package rattle-x86_64-linux.tar.xz --out results.jsonl
    python3 tools/partners/check.py --package P.tar.gz --out r.jsonl --only bob
    python3 tools/partners/check.py --table results.jsonl      # the Markdown table of docs/partners.md

The package may be a .tar.gz or a .tar.xz: Python reads it as a stream, refuses a name that is absolute or has
`..` and a link that leads out of the folder `rattle-x86_64-linux`, and hands a plain tar to the container.

For each project of projects.json it makes, in Docker volumes of its own:

  1. a checkout of this repository at the commit that BUILD-INFO.md of the package names (only `rattle/`,
     `antt/` and `x86-model/`), with the package's `rattle` at `rattle/build/rattle`: the Bazel module that
     the projects ask for as `third_party/rattle` or `../rattle`. It is mounted read-only into every project;
  2. the project at its pinned commit (git only: no hook, no submodule, no code of the project runs);
  3. a volume with the pinned Bazelisk and the Bazel that the project's `.bazelversion` names, mounted
     read-only afterwards (with BAZELISK_SKIP_WRAPPER=1: a project's `tools/bazel` is never run), and a repository
     cache of the project's own. Every run of a target gets new volumes for the sources, the repository cache, the
     output and the product, and checks out and fetches again, so the second build has nothing of the first one
     to read: it costs one more download. Only the Bazel binary is shared, and builds mount it read-only.

WHAT RUNS WHERE. `bazel fetch` runs with network and DOES evaluate the project's MODULE.bazel and its repository
rules, which can run any program (`repository_ctx.execute`). It runs as an ordinary user with no capabilities,
sees only the volumes of that one project, holds no credential, and can write neither the checkout of this
repository nor the Bazel binary. Every build runs without network, with the same limits, and limits of CPUs
and memory. Nothing of a partner's runs outside a container. Hashes and sizes of the products and of Bazel are
taken afterwards in a container that runs none of the project's code.

Each target is built twice, each time from an empty Bazel output folder (the downloaded repositories are
kept), and one line of JSON per target goes to --out:

    project, commit, target, compiler_sha256, package_sha256, bazel_sha256, exit [2 values], seconds [2],
    peak_memory_bytes [2], size, sha256 (a list when the two differ), identical, differing_bytes, files,
    differing_files

The product of a target is every file that `bazel cquery --output=files` names for its labels (a folder with all
that is in it); `files` is how many there are and `size` their sum. `sha256` is the hash of the file, or, when
there are several, the hash of their `sha256  path` lines, sorted by path. `identical` is false as soon as
`differing_files` names one, also when only a path differs and the hashes are the same. Lines of older results lack `files`
and `differing_files` (they compared only the first file), and `--table` reads them too.

`peak_memory_bytes` is the largest sum of the resident sizes of all processes of the container, sampled
every two seconds, and `seconds` the wall time of `bazel build`; both are read inside the container, so a
project's own code could misstate them. A build that exits 0 but leaves no output file, or not every one that
it names, counts as a failure (exit 70).
Exit status of this script: 0 all built and the products are the same, 1 a build failed, 2 two products differ.
Docker may be remote: --docker "docker -H ssh://host" (Docker itself speaks ssh). A command that starts with `ssh` is
refused: ssh joins its arguments with spaces and the far shell reads them again, so half of a script would run on the
host, outside the container. No host path is ever mounted; files go in on stdin.
Standard library only; Python 3.9 or newer.
"""
import argparse
import hashlib
import json
import re
import posixpath
import shlex
import subprocess
import sys
import tarfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOUNDATION = "https://github.com/rattle-foundation/rattle.git"
# Bazelisk, pinned by hash: it fetches the Bazel version that a project names.
BAZELISK = ("https://github.com/bazelbuild/bazelisk/releases/download/v1.28.0/bazelisk-linux-amd64",
            "1d03e564dab205d7da72fbbf506679931ab2b33bc2bc92d1dc886dfedb6ef8a7")
TOP = "rattle-x86_64-linux"
SAFE = ["--rm", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-u", "1000:1000", "--pids-limit", "8192",
        "-e", "HOME=/tmp"]
# Bazelisk must not take its Bazel from a place that a project's .bazeliskrc names.
BAZEL_ENV = {"BAZELISK_SKIP_WRAPPER": "1", "BAZELISK_HOME": "/b/home/bazelisk", "BAZELISK_BASE_URL": "https://github.com/bazelbuild/bazel/releases/download",
             "HOME": "/o/home", "PATH": "/b:/usr/local/bin:/usr/bin:/bin"}

# Runs inside the build container (no network). Prints one line `@@RUN@@ key=value ...`.
BUILD = r"""
cd /w/$NAME || exit 3
mkdir -p /o/home
( m=0; while sleep 2; do s=$(ps -eo rss= | awk '{s+=$1} END{print s+0}'); [ "$s" -gt "$m" ] && { m=$s; echo $m > /tmp/peak; }; done ) &
sp=$!
t0=$(date +%s.%N)
bazel --output_user_root=/o/$ROOT build $MODULE_FLAG $LABELS --repository_cache=/c/repo --jobs=$JOBS --local_resources=cpu=$JOBS --local_resources=memory=$MEM --noshow_progress > /tmp/log 2>&1
rc=$?
t1=$(date +%s.%N); kill $sp 2>/dev/null
if [ $rc = 0 ]; then
  ex=$(bazel --output_user_root=/o/$ROOT info $MODULE_FLAG execution_root --repository_cache=/c/repo 2>/dev/null)
  if bazel --output_user_root=/o/$ROOT cquery $MODULE_FLAG "$OUTPUTS" --repository_cache=/c/repo --output=files > /tmp/files 2>/dev/null; then
    # all of them or none: HASH reads nothing without the mark /p/complete, so a part is never the product
    rm -rf /p/files /p/complete
    whole=1
    while IFS= read -r f; do
      [ -e "$ex/$f" ] && mkdir -p "/p/files/$(dirname "$f")" && cp -RLT "$ex/$f" "/p/files/$f" || { whole=; break; }
    done < /tmp/files
    # the folders that Bazel makes are read-only, and the copy keeps that: rm could not empty them
    chmod -R u+w /p/files 2>/dev/null
    if [ -n "$whole" ]; then touch /p/complete; else rm -rf /p/files; fi
  fi
fi
echo "@@RUN@@ rc=$rc t0=$t0 t1=$t1 peak=$(cat /tmp/peak 2>/dev/null || echo 0)"
[ $rc = 0 ] || { echo "@@LOG@@"; tail -n 25 /tmp/log; }
"""

# Runs in a container that runs none of the project's code: hashes of what came out, and of Bazel.
HASH = r"""
cd /p || exit 3
python3 -I -c '
import hashlib, json, os
def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()
found = {}
for folder, _, names in os.walk("files") if os.path.exists("complete") else []:
    for name in names:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            found[os.path.relpath(path, "files")] = [os.path.getsize(path), digest(path)]
print("@@FILES@@ " + json.dumps(found))
'
echo "@@BAZEL@@ $(cat /b/bazel $(find /b/home/bazelisk -type f -name 'bazel*' -size +1M 2>/dev/null | sort) | sha256sum | cut -d' ' -f1)"
"""

# Runs in a container with the two product folders, with the files that differ as arguments: how many bytes differ
# inside the parts that both have, and where the first ones are.
CMP = r"""
total=0
first=
for f in "$@"; do
  [ -f "/p1/files/$f" ] && [ -f "/p2/files/$f" ] || continue
  n=$(cmp -l "/p1/files/$f" "/p2/files/$f" 2>/dev/null | wc -l)
  total=$((total + n))
  [ -n "$first" ] || [ "$n" = 0 ] || first=$(echo "$f:"; cmp -l "/p1/files/$f" "/p2/files/$f" 2>/dev/null | head -10)
done
echo "@@COUNT@@ $total"
echo "@@FIRST@@"
[ -z "$first" ] || printf '%s\n' "$first"
"""

ADDRESS = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]+)?/[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*")
MEMORY = re.compile(r"[0-9]+(\.[0-9]+)?g")


def memory_ok(text):
    return bool(MEMORY.fullmatch(text)) and float(text[:-1]) > 0


def differing_bytes(count, size1, size2):
    """Bytes that differ: the bytes that `cmp -l` lists in the part both files have, and the extra bytes of the longer one."""
    return count + abs(size1 - size2)


def parse_cmp(output):
    """Reads the output of CMP: the number of differing bytes inside both files, and the first lines."""
    m = re.search(r"@@COUNT@@ (\d+)", output)
    if not m or "@@FIRST@@" not in output:
        raise ValueError("the container that compares the two products gave no count: " + output[-300:])
    return int(m.group(1)), output.split("@@FIRST@@\n", 1)[1].splitlines()


def module_flag(project):
    """Use the package we mounted at /t, even if MODULE.bazel pins another compiler."""
    return "--override_module=rattle=/t/rattle" if project["layout"] == "module" else ""


def validate(doc):
    """Returns the projects of a parsed projects.json, or raises ValueError that says what is wrong."""
    names = set()
    for p in doc["projects"]:
        for key in ("name", "address", "commit", "layout", "targets"):
            if key not in p:
                raise ValueError(f"{p.get('name', '?')}: no {key}")
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", p["name"]) or p["name"] in names:
            raise ValueError(f"{p['name']}: the name must be lower case, plain and unique")
        names.add(p["name"])
        if not re.fullmatch(r"[0-9a-f]{40}", p["commit"]):
            raise ValueError(f"{p['name']}: commit must be 40 hex digits, not a branch")
        if not ADDRESS.fullmatch(p["address"]):
            raise ValueError(f"{p['name']}: address must be a plain https address of a repository")
        if not p["targets"]:
            raise ValueError(f"{p['name']}: targets is empty, so nothing would be built")
        if p["layout"] not in ("third_party", "sibling", "module"):
            raise ValueError(f"{p['name']}: layout is third_party, sibling or module")
        for target in p["targets"]:
            if not isinstance(target, list) or not target or not all(re.fullmatch(r"//[A-Za-z0-9_/.-]*:?[A-Za-z0-9_.+-]*", t) for t in target):
                raise ValueError(f"{p['name']}: {target} has to be a list of Bazel labels")
    return doc["projects"]


def build_info_commit(text):
    m = re.search(r"commit `([0-9a-f]{40})`", text)
    if not m:
        raise ValueError("BUILD-INFO.md of the package names no 40-digit commit")
    return m.group(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def run_line(output):
    """Reads the `@@RUN@@` line of a build container: a dict with rc, seconds, peak and the log tail."""
    line = next((l for l in output.splitlines() if l.startswith("@@RUN@@")), None)
    if line is None:
        return {"rc": 125, "seconds": 0.0, "peak": 0, "size": None, "sum": None, "log": output[-1500:]}
    kv = dict(w.split("=", 1) for w in line.split()[1:] if "=" in w)
    log = output.split("@@LOG@@\n", 1)[1][-1500:] if "@@LOG@@" in output else ""
    return {"rc": int(kv.get("rc", 125)), "seconds": round(float(kv["t1"]) - float(kv["t0"]), 1),
            "peak": int(kv.get("peak") or 0) * 1024, "size": None, "sum": None, "log": log}


def hashes(output):
    """Reads the output of HASH: {path: (size, sha256)} of the output files, and the hash of Bazel."""
    files, bazel = {}, None
    for l in output.splitlines():
        w = l.split()
        if l.startswith("@@FILES@@ "):
            files = {path: tuple(v) for path, v in json.loads(l[len("@@FILES@@ "):]).items()}
        elif l.startswith("@@BAZEL@@") and len(w) == 2:
            bazel = w[1]
    return files, bazel


def product(files):
    """The size and the hash of all output files together. One file keeps its own hash, as in older results."""
    size = sum(s for s, _ in files.values())
    if len(files) == 1:
        return size, next(iter(files.values()))[1]
    listing = "".join(f"{files[path][1]}  {path}\n" for path in sorted(files))
    return size, hashlib.sha256(listing.encode("utf-8", "surrogateescape")).hexdigest()


def differing_files(one, two):
    """The paths that only one build has, or whose size or hash differs."""
    return sorted(path for path in one.keys() | two.keys() if one.get(path) != two.get(path))


def result_line(project, commit, target, compiler, package, runs, differing=None, bazel=None):
    """One line of the results: the two runs of one target, as a dict."""
    sums = [r["sum"] for r in runs]
    one, two = (r.get("files") for r in runs)
    differ = differing_files(one, two) if one and two else None
    # one file keeps its plain hash, which says nothing of its path: a file under another name is a difference too
    same = None if None in sums else sums[0] == sums[1] and not differ
    return {"project": project, "commit": commit, "target": " ".join(target), "compiler_sha256": compiler,
            "package_sha256": package, "bazel_sha256": bazel, "exit": [r["rc"] for r in runs], "seconds": [r["seconds"] for r in runs],
            "peak_memory_bytes": [r["peak"] for r in runs], "size": runs[0]["size"],
            "sha256": sums[0] if same else sums, "identical": same, "differing_bytes": differing,
            "files": len(one) if one else None, "differing_files": differ}


def table(lines):
    """The Markdown table of docs/partners.md from the lines of a results file."""
    rows = ["| project | target | exit | seconds (run 1, 2) | peak memory | size | same bytes twice | compiler |",
            "|---|---|---|---|---|---|---|---|"]
    for d in lines:
        peak = max(d["peak_memory_bytes"]) / 2**30
        size = "-" if d["size"] is None else f"{d['size'] / 1e6:.2f} MB"
        count = "number unknown" if d["differing_bytes"] is None else f"{d['differing_bytes']} bytes differ"
        files = d.get("files") or 1  # older lines have no count: they compared one file
        of = f" ({files} files)" if files > 1 else ""
        differ = d.get("differing_files")  # None unless both builds left files
        where = f", {len(differ)} of {files} files" if differ and files > 1 else ""
        same = {True: "yes" + of, False: f"no ({count}{where})", None: "no product"}[d["identical"]]
        rows.append(f"| {d['project']} | `{d['target']}` | {d['exit'][0]}, {d['exit'][1]} | "
                    f"{d['seconds'][0]:.0f}, {d['seconds'][1]:.0f} | {peak:.1f} GiB | {size} | {same} | `{d['compiler_sha256'][:12]}` |")
    return "\n".join(rows) + "\n"


def check_member(m):
    """Refuses a package member that is not a plain file, folder or link inside the folder of the package.
    A link may not use `..`, so no chain of links can lead out of the folder."""
    name = posixpath.normpath(m.name)
    parts = name.split("/")
    if m.name.startswith("/") or ".." in m.name.split("/") or "\\" in m.name or parts[0] != TOP:
        raise ValueError(f"the package has a name outside {TOP}/: {m.name!r}")
    if m.issym() or m.islnk():
        target = posixpath.normpath(posixpath.join(posixpath.dirname(name) if m.issym() else "", m.linkname))
        if (m.linkname.startswith("/") or ".." in m.linkname.split("/") or "\\" in m.linkname
                or target.split("/")[0] != TOP):
            raise ValueError(f"the package has a link that is absolute, uses `..` or leaves the folder: {m.name!r} -> {m.linkname!r}")
    elif not (m.isreg() or m.isdir()):
        raise ValueError(f"the package has a member that is not a file, folder or link: {m.name!r}")


def repack(src, dst):
    """Reads a package (.tar.gz, .tar.xz, ...) as a stream and writes a plain tar of it to dst, refusing unsafe members.
    Returns the number of members."""
    count = 0
    with tarfile.open(src, mode="r|*") as tin, tarfile.open(fileobj=dst, mode="w|", format=tarfile.PAX_FORMAT) as tout:
        for m in tin:
            check_member(m)
            m.uid = m.gid = 1000
            m.uname = m.gname = ""
            m.mode &= 0o755
            tout.addfile(m, tin.extractfile(m) if m.isreg() else None)
            count += 1
    return count


class Docker:
    def __init__(self, command, image, cpus, memory):
        self.command, self.image, self.cpus, self.memory = shlex.split(command), image, cpus, memory
        if not self.command or posixpath.basename(self.command[0].replace("\\", "/")).lower() in ("ssh", "ssh.exe"):
            raise ValueError('--docker may not start with ssh: use "docker -H ssh://host" (ssh would run half of a script on the host)')

    def run(self, args, stdin=None, check=True):
        p = subprocess.run(self.command + args, stdin=stdin, capture_output=True, text=True, errors="replace")
        if check and p.returncode:
            raise RuntimeError(f"docker {' '.join(args[:6])} ... failed ({p.returncode}): {(p.stdout + p.stderr)[-800:]}")
        return p.stdout + p.stderr

    def volume(self, name):
        self.run(["volume", "create", name])
        self.run(["run", "--rm", "-u", "0", "-v", f"{name}:/v", self.image, "chown", "1000:1000", "/v"])

    def args(self, mounts, network, env, limits, stdin):
        args = ["run"] + (["-i"] if stdin else []) + SAFE
        if not network:
            args += ["--network", "none"]
        if limits:
            args += ["--cpus", str(self.cpus), "--memory", self.memory]
        for k, v in (env or {}).items():
            args += ["-e", f"{k}={v}"]
        for vol, path, ro in mounts:
            args += ["-v", f"{vol}:{path}{':ro' if ro else ''}"]
        return args

    def box(self, mounts, script, network=False, env=None, limits=False, stdin=None, check=True, argv=()):
        args = self.args(mounts, network, env, limits, stdin) + [self.image, "bash", "-c", script, "box"] + list(argv)
        return self.run(args, stdin=stdin, check=check)

    def unpack(self, volume, package):
        """Streams the package, checked member by member, into /p of the volume."""
        args = self.args([(volume, "/p", False)], False, None, False, True) + [self.image, "tar", "x", "-C", "/p"]
        proc = subprocess.Popen(self.command + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            repack(package, proc.stdin)
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.stdin.close()
        out = proc.stdout.read().decode(errors="replace")
        if proc.wait():
            raise RuntimeError("unpacking the package failed: " + out[-500:])


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--package", help="rattle-x86_64-linux.tar.xz (or .tar.gz) of a release")
    ap.add_argument("--list", default=str(HERE / "projects.json"))
    ap.add_argument("--out", default="results.jsonl")
    ap.add_argument("--only", action="append", help="only this project (repeat for more)")
    ap.add_argument("--docker", default="docker", help='the docker command, for example "docker -H ssh://host" (a command that starts with ssh is refused)')
    ap.add_argument("--image", default="python:3.13-bookworm", help="the image of every container (needs git, gcc, python3)")
    ap.add_argument("--cpus", type=int, default=4)
    ap.add_argument("--memory", default="12g")
    ap.add_argument("--table", metavar="RESULTS", help="print the Markdown table of a results file and stop")
    ap.add_argument("--keep", action="store_true", help="keep the volumes (and the products, for `cmp`)")
    a = ap.parse_args(argv)
    if a.table:
        with open(a.table, encoding="utf-8") as f:
            print(table([json.loads(l) for l in f if l.strip()]), end="")
        return 0
    if not a.package:
        ap.error("--package is needed")
    a.memory = a.memory.lower()
    if not memory_ok(a.memory):
        ap.error("--memory is a number of gigabytes above 0 with a g, as 12g")
    with open(a.list, encoding="utf-8") as f:
        projects = validate(json.load(f))
    if a.only:
        unknown = sorted(set(a.only) - {p["name"] for p in projects})
        if unknown:
            ap.error("--only names no project of the list: " + ", ".join(unknown))
        projects = [p for p in projects if p["name"] in a.only]
    if not projects:
        ap.error("the list has no project")
    try:
        d = Docker(a.docker, a.image, a.cpus, a.memory)
    except ValueError as e:
        ap.error(str(e))
    tag = "partners-" + uuid.uuid4().hex[:8]
    shared = {n: f"{tag}-{n}" for n in ("pkg", "dl", "tree")}
    own = {p["name"]: {"b": f"{tag}-b-{p['name']}"} for p in projects}
    allv = list(shared.values()) + [v for m in own.values() for v in m.values()]
    made = []  # volumes that exist now
    status = 0
    try:
        for v in allv:
            d.volume(v)
            made.append(v)
        package_sha = sha256_file(a.package)
        d.unpack(shared["pkg"], a.package)
        pkg = [(shared["pkg"], "/p", True)]
        compiler = d.box(pkg, "sha256sum /p/rattle-x86_64-linux/rattle").split()[0]
        commit = build_info_commit(d.box(pkg, "cat /p/rattle-x86_64-linux/BUILD-INFO.md"))
        print(f"package {package_sha[:12]}, compiler {compiler[:12]}, commit {commit[:12]}", file=sys.stderr)
        # Network on, no project code: the pinned Bazelisk, and this repository's checkout.
        d.box([(shared["dl"], "/d", False)],
              f"curl -fsSL -o /d/bazel {BAZELISK[0]} && echo '{BAZELISK[1]}  /d/bazel' | sha256sum --check --strict && chmod +x /d/bazel",
              network=True)
        git = "git -c core.hooksPath=/dev/null -c protocol.file.allow=never -c protocol.ext.allow=never"
        d.box([(shared["tree"], "/t", False), (shared["pkg"], "/p", True)],
              f"cd /t && {git} init -q . && {git} remote add origin {FOUNDATION} && "
              f"{git} sparse-checkout set --no-cone '/rattle/' '/antt/' '!/antt/mathlib/' '/x86-model/' && "
              f"{git} fetch -q --depth 1 --filter=blob:none origin {commit} && {git} checkout -q FETCH_HEAD && "
              "mkdir -p rattle/build && cp /p/rattle-x86_64-linux/rattle rattle/build/rattle && rm -rf .git", network=True)
        with open(a.out, "w", encoding="utf-8") as out:
            for p in projects:
                n, v = p["name"], own[p["name"]]
                link = ("mkdir -p third_party && ln -sfn /t third_party/rattle" if p["layout"] == "third_party"
                        else "ln -sfn /t /w/rattle")
                for ti, target in enumerate(p["targets"]):
                    runs, vol = [], {}
                    for i in (1, 2):
                        # new volumes for everything a build can write, and a new checkout and fetch: nothing of run 1 is there in run 2
                        vol[i] = {k: f"{tag}-{k}-{n}-{ti}-{i}" for k in ("w", "c", "o", "p")}
                        for x in vol[i].values():
                            d.volume(x)
                            made.append(x)
                        d.box([(vol[i]["w"], "/w", False)],
                              f"mkdir -p /w/{n} && cd /w/{n} && {git} init -q . && {git} remote add origin {shlex.quote(p['address'])} && "
                              f"{git} fetch -q --depth 1 origin {p['commit']} && {git} checkout -q FETCH_HEAD && rm -rf .git && {link}",
                              network=True)
                        if ti == 0 and i == 1:
                            # Bazelisk fetches the Bazel that .bazelversion names (the file is only read; the project's tools/bazel is never run),
                            # into a volume that every build mounts read-only.
                            d.box([(v["b"], "/b", False), (shared["dl"], "/d", True), (vol[i]["w"], "/w", True)],
                                  f"cp /d/bazel /b/bazel && cd /w/{n} && /b/bazel --version", network=True, env=BAZEL_ENV | {"HOME": "/tmp"})
                        mounts = [(vol[i]["w"], "/w", False), (shared["tree"], "/t", True), (v["b"], "/b", True), (vol[i]["c"], "/c", False),
                                  (vol[i]["o"], "/o", False), (vol[i]["p"], "/p", False)]
                        env = BAZEL_ENV | {"MODULE_FLAG": module_flag(p), "NAME": n, "ROOT": "run",
                                           "LABELS": " ".join(target), "OUTPUTS": " + ".join(target), "JOBS": a.cpus,
                                           "MEM": int(float(a.memory.rstrip("g")) * 1000 * 0.9)}
                        # network on: evaluates the project's MODULE.bazel and repository rules, which can run programs (see the top)
                        args = " ".join(filter(None, [module_flag(p), *target]))
                        d.box(mounts, f'mkdir -p /o/home && cd /w/{n} && bazel --output_user_root=/o/run fetch {args} '
                                      "--repository_cache=/c/repo 2>&1 | tail -3", network=True, env=BAZEL_ENV, check=False)
                        run = run_line(d.box(mounts, BUILD, env=env, limits=True, check=False))
                        files, bazel = hashes(d.box([(vol[i]["p"], "/p", True), (v["b"], "/b", True)], HASH, check=False))
                        for k in ("w", "c", "o"):
                            d.run(["volume", "rm", "-f", vol[i][k]], check=False)
                            made.remove(vol[i][k])
                        if files:
                            run["files"] = files
                            run["size"], run["sum"] = product(files)
                        elif run["rc"] == 0:
                            run["rc"] = 70
                            run["log"] = "bazel exited 0 but did not leave every output file of " + " ".join(target)
                        runs.append(run)
                        if run["rc"]:
                            print(f"{n} {' '.join(target)} run {i}: exit {run['rc']}\n{run['log']}", file=sys.stderr)
                    differing = None
                    if runs[0]["sum"] and runs[1]["sum"] and differing_files(runs[0]["files"], runs[1]["files"]):
                        one, two = runs[0]["files"], runs[1]["files"]
                        paths = differing_files(one, two)
                        o = d.box([(vol[1]["p"], "/p1", True), (vol[2]["p"], "/p2", True)], CMP, argv=paths, check=False)
                        print(f"{n} {' '.join(target)}: these output files differ: {', '.join(paths)}", file=sys.stderr)
                        try:
                            count, first = parse_cmp(o)
                            differing = count + sum(differing_bytes(0, one.get(x, (0,))[0], two.get(x, (0,))[0]) for x in paths)
                            print(f"{n} {' '.join(target)}: the products differ at {differing} bytes (sizes {runs[0]['size']} and {runs[1]['size']}); "
                                  "first offsets (1-based, bytes in octal):\n" + "\n".join(first), file=sys.stderr)
                        except ValueError as e:
                            print(f"{n} {' '.join(target)}: the products differ, but {e}", file=sys.stderr)
                    line = result_line(n, p["commit"], target, compiler, package_sha, runs, differing, bazel)
                    out.write(json.dumps(line) + "\n")
                    out.flush()
                    print(json.dumps(line))
                    status = max(status, 1 if any(runs[i]["rc"] for i in (0, 1)) else 2 if line["identical"] is False else 0)
    finally:
        if not a.keep:
            for v in made:
                d.run(["volume", "rm", "-f", v], check=False)
        else:
            print("kept volumes: " + " ".join(made), file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
