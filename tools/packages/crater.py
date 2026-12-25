#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Crater for Rattle: build, check and prove every package of a public index with a compiler package.

    python3 crater.py fetch   --out DIR                       # newest version of each package of the index
    python3 crater.py run     --manifest DIR/manifest.jsonl --archives DIR/archives --package-volume VOL \
                              --label preview2 --out preview2.jsonl [--sample 20 --seed 1] [--only NAME ...] [--shard I/N]
    python3 crater.py volume  --name VOL --dir DIR            # DIR/rattle-x86_64-linux of a release, into a Docker volume
    python3 crater.py compare preview2.jsonl preview3.jsonl   # Markdown: counts, differences, causes
    python3 crater.py causes  preview2.jsonl                  # the causes of the refusals, most frequent first

`fetch` reads `search.json` of an index in the layout of rfcs/0000-package-index.md (default
https://maraca.dev/rattle-index/), then `packages/XX/NAME.json` of each name, takes the newest version that is not
yanked and downloads its archive once. One connection, a pause between requests (default 1 second), the client name
`rattle-crater/1`, an address only on the index's own host or on a host of its `hosts.txt`, at most 32 MiB each.
It writes `manifest.jsonl` (name, vers, url, sha256, size, file) and the archives in `archives/`. A file that is
already there with the right hash is not fetched again.

`run` makes, for each package, one container with no network, no capability, no new privileges, a limit of
CPUs, memory and wall time, and with the package of the compiler and the archives mounted read-only. In it:

  1. the SHA-256 of the archive is compared with the index's;
  2. the archive is unpacked by Python with a refusal of absolute names, `..` and links (nothing of the archive runs);
  3. `cargo-rattle check`, `cargo-rattle build` and `cargo-rattle prove` run in the folder, one after the other, each
     with what is left of the time limit. A package's own code runs only in these three steps.

The compiler package is a folder of a Docker volume (--package-volume, --top): `rattle-x86_64-linux/` of a release
archive, unpacked. One line of JSON per package goes to --out: name, version, sha256_ok, one entry for each step
(rc, seconds, verdict `ok`, `refused`, `timeout` or `memory`, the first error, a short log), peak_memory_bytes
(cgroup `memory.peak`), and a `summary`: the verdict of the three steps and the counts that `cargo-rattle` prints.
What the container prints about itself is read from lines with a marker that a package's own code could forge: it
can misstate its own row, nothing else. A package that is refused is a result, not an error of this program.

Docker may be remote: --docker "docker -H ssh://host". A command that starts with `ssh` is refused (ssh joins its
arguments and the far shell reads them again). No host path is mounted: the archives go in on stdin into a volume.
Standard library only; Python 3.9 or newer.
"""
import argparse
import collections
import concurrent.futures
import hashlib
import json
import os
import random
import re
import shlex
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

INDEX = "https://maraca.dev/rattle-index/"
CLIENT = "rattle-crater/1"
MOST_BYTES = 32 << 20
STEPS = ("check", "build", "prove")
NAME = re.compile(r"[a-z][a-z0-9_-]*")
VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
SAFE = ["--rm", "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "-u", "1000:1000", "--pids-limit", "1024",
        "--network", "none", "-e", "HOME=/tmp"]

# Unpacks a zip into a folder, in the container. Python only: no name that is absolute, has `..` or a backslash, no
# more than 5,000 files or 256 MiB, and nothing is created but plain files and folders.
EXTRACT = r"""
import sys, zipfile, os
z = zipfile.ZipFile(sys.argv[1]); dst = os.path.realpath(sys.argv[2]); total = 0
infos = z.infolist()
if len(infos) > 5000: sys.exit("too many files")
for i in infos:
    n = i.filename
    if n.startswith("/") or "\\" in n or ".." in n.split("/") or "\0" in n: sys.exit("bad name: " + repr(n))
    if (i.external_attr >> 16) & 0o170000 == 0o120000: sys.exit("link: " + repr(n))
    total += i.file_size
    if total > 256 << 20: sys.exit("too large")
    p = os.path.realpath(os.path.join(dst, n))
    if p != dst and not p.startswith(dst + os.sep): sys.exit("outside: " + repr(n))
    if n.endswith("/"): os.makedirs(p, exist_ok=True)
    else:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with z.open(i) as s, open(p, "wb") as d: d.write(s.read())
"""

# Runs inside the container. Every line of its own starts with the marker $M, which is new for each run.
CONTAINER = r"""
cd /tmp || exit 3
echo "$M SHA $(sha256sum "/a/$FILE" | cut -d' ' -f1)"
mkdir w && cd w
if ! python3 -I -c "$EXTRACT" "/a/$FILE" /tmp/w 2> /tmp/unzip.err; then echo "$M UNZIP failed"; head -c 300 /tmp/unzip.err; echo "$M PEAK $(cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0) 0"; exit 0; fi
dir=$(find /tmp/w -name Rattle.json -not -path '*/.*' | awk '{print length, $0}' | sort -n | head -1 | cut -d' ' -f2-)
cd "$(dirname "$dir")" || exit 3
python3 -I -c 'import json, os
d = json.load(open("Rattle.json")); p = d.setdefault("packages", {})
for e in json.loads(os.environ["DEPS"]): p.setdefault(e["name"], {"version": e["version"], "url": e["url"], "sha256": e["sha256"]})
json.dump(d, open("Rattle.json", "w"), indent=2)' || echo "$M DEPS failed"
export PATH=/p/$TOP:$PATH
start=$(date +%s)
for step in check build prove; do
  left=$((LIMIT - ($(date +%s) - start)))
  if [ $left -le 0 ]; then echo "$M STEP $step 124 0"; echo "$M LOG $step"; echo "$M END"; continue; fi
  t0=$(date +%s.%N)
  timeout -k 10 $left cargo-rattle $step > /tmp/log.$step 2>&1 < /dev/null
  rc=$?
  t1=$(date +%s.%N)
  echo "$M STEP $step $rc $(awk "BEGIN{print $t1 - $t0}")"
  echo "$M LOG $step"
  if [ "$(wc -l < /tmp/log.$step)" -gt 80 ]; then head -n 30 /tmp/log.$step; echo '[...]'; tail -n 50 /tmp/log.$step; else cat /tmp/log.$step; fi | head -c 8000
  echo
  echo "$M END"
done
oom=$(grep '^oom_kill ' /sys/fs/cgroup/memory.events 2>/dev/null | cut -d' ' -f2)
echo "$M PEAK $(cat /sys/fs/cgroup/memory.peak 2>/dev/null || echo 0) ${oom:-0}"
"""


# ---------------------------------------------------------------- the index

def parse_version(text):
    """The three numbers of a version as a tuple, or None if it is not in the form of the index."""
    m = VERSION.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def package_path(name):
    return "packages/%s/%s.json" % (name[:2], name)


def parse_package_file(text):
    """The records of a package file: one JSON object per line. A line that is not one is an error."""
    records = []
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError as e:
            raise ValueError("line %d: %s" % (number, e))
        if not isinstance(record, dict):
            raise ValueError("line %d: not an object" % number)
        records.append(record)
    return records


def clean(text, limit=160):
    """Text from a package's own output, safe in a summary: one line, no markup, no mention, no link."""
    text = re.sub(r"[^\x20-\x7e]", " ", str(text))
    text = re.sub(r"[`<>|\[\]()@*~#!]", "'", text)
    return " ".join(text.split())[:limit]


def problem(record):
    """What is wrong with the fields that a `version` record gives, or None. The index is written by other people, and one
    odd record must cost one package and not the whole run."""
    for field in ("url", "sha256"):
        if not isinstance(record.get(field), str):
            return "`%s` is not a text" % field
    size = record.get("size")
    if size is not None and (type(size) is not int or size < 0):
        return "`size` is not a number of bytes"
    requires = record.get("requires")
    if requires is not None and (not isinstance(requires, dict) or not all(isinstance(w, str) for w in requires.values())):
        return "`requires` is not a table of names and versions"
    return None


def newest(records):
    """The `version` record with the greatest version that is not yanked (the last yank or unyank of it decides)."""
    yanked = {}
    for r in records:
        if r.get("t") in ("yank", "unyank"):
            yanked[r.get("vers")] = r["t"] == "yank"
    best = None
    for r in records:
        v = parse_version(r.get("vers"))
        if r.get("t") == "version" and v and not yanked.get(r["vers"], False):
            if best is None or v > parse_version(best["vers"]):
                best = r
    return best


class Client:
    """One connection at a time, a pause between requests, a name for itself, a limit of bytes, a few tries."""

    def __init__(self, pause=1.0, tries=3, timeout=60, opener=None):
        self.pause, self.tries, self.timeout = pause, tries, timeout
        self.last = 0.0
        self.opener = opener or urllib.request.build_opener()
        self.requests = 0

    def get(self, url, limit=MOST_BYTES):
        for attempt in range(self.tries):
            wait = self.last + self.pause - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(url, headers={"User-Agent": CLIENT})
            self.requests += 1
            try:
                with self.opener.open(request, timeout=self.timeout) as response:
                    data = response.read(limit + 1)
                self.last = time.monotonic()
                if len(data) > limit:
                    raise ValueError("%s: more than %d bytes" % (url, limit))
                return data
            except urllib.error.HTTPError as e:
                self.last = time.monotonic()
                retry = e.headers.get("Retry-After", "") if e.headers else ""
                e.close()
                if e.code in (404, 410) or attempt == self.tries - 1:
                    raise
                time.sleep(min(int(retry), 120) if retry.isdigit() else 5 * (attempt + 1))
            except (urllib.error.URLError, OSError):
                self.last = time.monotonic()
                if attempt == self.tries - 1:
                    raise
                time.sleep(5 * (attempt + 1))


def host_allowed(url, index_host, hosts):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme in ("https", "http") and parts.hostname in ({index_host} | set(hosts))


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def satisfying(records, want):
    """The greatest version that is not yanked and meets a `requires` entry (same rule as cargo-rattle: at least WANT, with
    the same first number, or the same first two if that is 0), or None."""
    yanked = {r.get("vers"): r["t"] == "yank" for r in records if r.get("t") in ("yank", "unyank")}
    w = parse_version(want)
    best = None
    for r in records:
        v = parse_version(r.get("vers"))
        if r.get("t") != "version" or not v or yanked.get(r["vers"]) or not w or v < w:
            continue
        if (v[:1] == w[:1]) if w[0] > 0 else (v[:2] == w[:2]):
            if best is None or v > parse_version(best["vers"]):
                best = r
    return best


class Source:
    """The package files and archives of an index, each fetched once, kept below a folder."""

    def __init__(self, index, out, client):
        self.index = index if index.endswith("/") else index + "/"
        self.out, self.client = Path(out), client
        self.host = urllib.parse.urlsplit(self.index).hostname
        self.hosts = [h.strip() for h in client.get(self.index + "hosts.txt").decode().split("\n") if h.strip()]
        self.records = {}

    def package(self, name):
        if name not in self.records:
            cache = self.out / "packages" / (name + ".json")
            if cache.exists():
                text = cache.read_text("utf-8")
            else:
                text = self.client.get(self.index + package_path(name), 1 << 20).decode("utf-8")
                cache.parent.mkdir(exist_ok=True)
                cache.write_text(text, "utf-8")
            self.records[name] = parse_package_file(text)
        return self.records[name]

    def entry(self, name, record):
        """The manifest entry of one version, with its archive fetched (an `error` says why not)."""
        wrong = problem(record)
        if wrong:
            return {"name": name, "vers": record["vers"], "requires": {}, "error": "record: " + wrong}
        entry = {k: record.get(k) for k in ("vers", "url", "sha256", "size")}
        entry["requires"] = record.get("requires") or {}
        entry["name"] = name
        entry["file"] = "%s-%s.zip" % (name, record["vers"])
        path = self.out / "archives" / entry["file"]
        if not host_allowed(entry["url"] or "", self.host, self.hosts):
            entry["error"] = "address on a host that the index does not list"
        elif not (path.exists() and sha256_of(path) == entry["sha256"]):
            try:
                path.write_bytes(self.client.get(entry["url"], min(MOST_BYTES, (entry["size"] or MOST_BYTES) + 1)))
            except (urllib.error.URLError, ValueError, OSError) as e:
                entry["error"] = "archive: %s" % e
        return entry


def fetch(index, out, client, limit=None, log=print):
    """Newest non-yanked version of each package of the index, and the versions that they require (the greatest that meets
    each requirement): records in manifest.jsonl, archives in archives/. A package that is only required has `newest: false`."""
    out = Path(out)
    (out / "archives").mkdir(parents=True, exist_ok=True)
    source = Source(index, out, client)
    search = json.loads(client.get(source.index + "search.json").decode("utf-8"))
    names = sorted({e["name"] for e in search if NAME.fullmatch(e.get("name", ""))})
    if limit:
        names = names[:limit]
    log("index %s: %d names, %d hosts" % (source.index, len(names), len(source.hosts)))
    entries = {}
    for i, name in enumerate(names, 1):
        try:
            record = newest(source.package(name))
        except (urllib.error.URLError, ValueError, OSError) as e:
            entries[(name, "")] = {"name": name, "vers": "", "error": "package file: %s" % e, "newest": True}
            continue
        if record is None:
            entries[(name, "")] = {"name": name, "vers": "", "error": "no version that is not yanked", "newest": True}
            continue
        entries[(name, record["vers"])] = dict(source.entry(name, record), newest=True)
        if i % 50 == 0:
            log("%d of %d" % (i, len(names)))
    # what each package requires, with the requirements of those, each as the greatest version that meets it
    for key in sorted(entries):
        entry = entries[key]
        deps, unmet, todo, seen = {}, [], list(entry.get("requires", {}).items()), set()
        while todo:
            dep, want = todo.pop()
            if dep == entry["name"] or dep in deps or (dep, want) in seen:
                continue
            seen.add((dep, want))
            if not isinstance(dep, str) or not NAME.fullmatch(dep):  # a name of a package file, never a path or an address
                unmet.append("%s %s" % (dep, want))
                continue
            try:
                record = satisfying(source.package(dep), want)
            except (urllib.error.URLError, ValueError, OSError):
                record = None
            if record is None:
                unmet.append("%s %s" % (dep, want))
                continue
            if (dep, record["vers"]) not in entries:
                entries[(dep, record["vers"])] = dict(source.entry(dep, record), newest=False)
            deps[dep] = record["vers"]
            todo.extend(entries[(dep, record["vers"])].get("requires", {}).items())
        entry["deps"] = [{"name": n, "vers": v} for n, v in sorted(deps.items())]
        if unmet:
            entry["unmet"] = sorted(unmet)
    manifest = [entries[k] for k in sorted(entries)]
    with open(out / "manifest.jsonl", "w", encoding="utf-8", newline="\n") as f:
        for entry in manifest:
            f.write(json.dumps(entry, separators=(",", ":"), sort_keys=True) + "\n")
    log("%d archives (%d newest), %d requests, %d without archive" % (
        len(manifest), sum(e["newest"] for e in manifest), client.requests, sum("error" in e for e in manifest)))
    return manifest


# ---------------------------------------------------------------- one container

def split_docker(text):
    words = shlex.split(text)
    if not words or words[0] == "ssh" or words[0].endswith("/ssh"):
        raise SystemExit("--docker: a command that starts with ssh is refused (use docker -H ssh://host)")
    return words


def load_volume(docker, image, volume, folder, top):
    """Puts the folder `top` of `folder` into a new Docker volume, through a pipe (no host path is mounted, and the package,
    which is a few GB, is never held in memory)."""
    subprocess.run(docker + ["volume", "create", volume], check=True, stdout=subprocess.DEVNULL)
    with subprocess.Popen(["tar", "cf", "-", "-C", str(folder), top], stdout=subprocess.PIPE) as tar:
        subprocess.run(docker + ["run", "-i", "--rm", "-v", volume + ":/p", "--entrypoint", "tar", image, "xf", "-", "-C", "/p"],
                       stdin=tar.stdout, check=True, stdout=subprocess.DEVNULL)
        tar.stdout.close()
        if tar.wait() != 0:
            raise subprocess.CalledProcessError(tar.returncode, "tar")


def parse_output(text, marker):
    """Reads what CONTAINER printed: sha, unpack verdict, steps with logs, peak memory and oom kills."""
    result = {"steps": {}}
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if not line.startswith(marker + " "):
            continue
        word = line[len(marker) + 1:].split(" ")
        if word[0] == "SHA" and len(word) > 1:
            result["sha256"] = word[1]
        elif word[0] == "UNZIP":
            result["unzip_error"] = " ".join(lines[i:i + 1])[:300]
        elif word[0] == "STEP" and len(word) >= 4:
            try:
                result["steps"][word[1]] = {"rc": int(word[2]), "seconds": round(float(word[3]), 2)}
            except ValueError:
                pass
        elif word[0] == "LOG" and len(word) > 1:
            body = []
            while i < len(lines) and lines[i] != marker + " END":
                body.append(lines[i])
                i += 1
            i += 1
            if word[1] in result["steps"]:
                result["steps"][word[1]]["log"] = "\n".join(body).strip()
        elif word[0] == "PEAK" and len(word) >= 3:
            result["peak_memory_bytes"] = int(word[1]) if word[1].isdigit() else 0
            result["oom_kills"] = int(word[2]) if word[2].isdigit() else 0
    return result


ERROR = re.compile(r"^\s*error(?:\[([A-Za-z0-9_.-]+)\])?:\s*(.*)$")


def first_error(log):
    """(code, message) of the first line that says `error`, or of the last line of the log."""
    for line in log.split("\n"):
        m = ERROR.match(line)
        if m:
            return m.group(1) or "", m.group(2).strip()
    lines = [x.strip() for x in log.split("\n") if x.strip()]
    return "", lines[-1] if lines else ""


def cause(code, message):
    """A key for the reason of a refusal: the code, or the message with names, numbers and paths taken out."""
    if code:
        return code
    text = re.sub(r"`[^`]*`", "`_`", message)
    text = re.sub(r"'[^']*'|\"[^\"]*\"", "'_'", text)
    text = re.sub(r"(/[\w.@+-]+)+(:\d+)*", "/_", text)
    text = re.sub(r"\b\d[\w.]*", "N", text)
    return text[:100]


COUNTS = re.compile(r"of (\d+) functions, (\d+) are proved, (\d+) state a contract that nothing checked")


def verdict_of_step(step, oom):
    rc = step["rc"]
    if rc == 0:
        return "ok"
    if rc in (124, 137) and not oom:
        return "timeout"
    if oom or rc == 137:
        return "memory"
    return "refused"


def judge(entry, out, expected_sha, container_failed=None):
    """The result line of a package from the parsed container output."""
    row = {"name": entry["name"], "version": entry["vers"], "sha256_ok": out.get("sha256") == expected_sha}
    if entry.get("unmet"):
        row["unmet"] = entry["unmet"]
    if container_failed:
        row.update(verdict="error", cause=container_failed)
        return row
    if "unzip_error" in out:
        row.update(verdict="unpack", cause="unpack: " + out["unzip_error"][:100])
        return row
    for name in STEPS:
        step = out["steps"].get(name)
        if not step:
            continue
        step["verdict"] = verdict_of_step(step, out.get("oom_kills"))
        log = step.pop("log", "")
        m = COUNTS.search(log)
        if m:
            step["functions"] = [int(x) for x in m.groups()]
        if step["verdict"] != "ok":
            step["error"] = list(first_error(log))
            step["cause"] = cause(*step["error"]) if step["verdict"] == "refused" else step["verdict"]
            step["log"] = log[-1500:]
    row["steps"] = out["steps"]
    row["peak_memory_bytes"] = out.get("peak_memory_bytes", 0)
    row["verdict"] = "ok" if row["sha256_ok"] and all(s["verdict"] == "ok" for s in out["steps"].values()) and len(out["steps"]) == 3 else "refused"
    if not row["sha256_ok"]:
        row["verdict"], row["cause"] = "sha256", "the archive's hash is not the index's"
    else:
        for name in STEPS:
            s = out["steps"].get(name)
            if s and s["verdict"] != "ok":
                row["cause"] = "%s: %s" % (name, s["cause"])
                if s["verdict"] != "refused":
                    row["verdict"] = s["verdict"]
                break
    row["summary"] = "/".join(out["steps"][n]["verdict"] if n in out["steps"] else "-" for n in STEPS)
    return row


def run_one(docker, args, entry, by_key):
    marker = "@@%s@@" % uuid.uuid4().hex[:12]
    name = "crater-%s-%s" % (args.label, uuid.uuid4().hex[:8])
    cmd = docker + ["run", "--name", name, "--cpus", str(args.cpus), "-m", args.memory, "--memory-swap", args.memory,
                    "--tmpfs", "/tmp:rw,exec,nosuid,size=2g", *SAFE,
                    "-e", "M=" + marker, "-e", "FILE=" + entry["file"], "-e", "TOP=" + args.top, "-e", "LIMIT=%d" % args.limit,
                    "-e", "EXTRACT=" + EXTRACT, "-e", "DEPS=" + json.dumps(dependencies(entry, by_key)),
                    "-v", "%s:/p:ro" % args.package_volume, "-v", "%s:/a:ro" % args.archives_volume,
                    args.image, "bash", "-c", CONTAINER]
    try:
        done = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=args.limit + 180)
        out = parse_output(done.stdout.decode("utf-8", "replace"), marker)
        failed = None if out["steps"] or "unzip_error" in out else "container: " + done.stdout.decode("utf-8", "replace")[-200:]
    except subprocess.TimeoutExpired:
        subprocess.run(docker + ["kill", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run(docker + ["rm", "-f", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out, failed = {"steps": {}}, "timeout of the container"
    return judge(entry, out, entry["sha256"], failed)


def dependencies(entry, by_key):
    """The packages that this one requires, as file:/// archives in the volume: the list of the manifest, in order."""
    found = []
    for d in entry.get("deps", []):
        dep = by_key.get((d["name"], d["vers"]))
        if dep is not None and "error" not in dep:
            found.append({"name": d["name"], "version": d["vers"], "url": "file:///a/" + dep["file"], "sha256": dep["sha256"]})
    return found


def parse_shard(text):
    """`I/N` as (I, N): the I-th of N parts, counted from 0."""
    m = re.fullmatch(r"(\d+)/(\d+)", text or "")
    if not m or not 0 <= int(m.group(1)) < int(m.group(2)):
        raise ValueError("a shard is written I/N with 0 <= I < N, not %r" % (text,))
    return int(m.group(1)), int(m.group(2))


def select(manifest, only=None, sample=None, seed=0, shard=None):
    """The entries to run: those with an archive, the named ones, or `sample` of them chosen at random (seeded). With
    `shard` = (I, N) every N-th of them in the order of their names, starting at I: the N shards together are all of them, each once."""
    entries = sorted((e for e in manifest if "error" not in e and e.get("newest", True)), key=lambda e: e["name"])
    if only:
        entries = [e for e in entries if e["name"] in set(only)]
    if sample and sample < len(entries):
        entries = sorted(random.Random(seed).sample(entries, sample), key=lambda e: e["name"])
    if shard:
        entries = entries[shard[0]::shard[1]]
    return entries


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def run(args):
    docker = split_docker(args.docker)
    manifest = load_jsonl(args.manifest)
    entries = select(manifest, args.only, args.sample, args.seed, parse_shard(args.shard) if args.shard else None)
    done = {r["name"] for r in load_jsonl(args.out)} if args.resume and Path(args.out).exists() else set()
    entries = [e for e in entries if e["name"] not in done]
    if not entries:  # fewer packages than parts, as in a try with a few names: nothing to run, and tar makes no empty archive
        Path(args.out).touch()
        print("running 0 of %d packages" % len(select(manifest)), flush=True)
        return 0
    by_key = {(e["name"], e["vers"]): e for e in manifest}
    needed = sorted({e["file"] for x in entries for e in [x] + [by_key[(d["name"], d["vers"])] for d in x.get("deps", []) if "error" not in by_key.get((d["name"], d["vers"]), {"error": 1})]})
    args.archives_volume = "crater-archives-" + uuid.uuid4().hex[:8]
    subprocess.run(docker + ["volume", "create", args.archives_volume], check=True, stdout=subprocess.DEVNULL)
    try:
        tar = subprocess.run(["tar", "cf", "-", "-C", args.archives, *needed], check=True, stdout=subprocess.PIPE).stdout
        subprocess.run(docker + ["run", "-i", "--rm", "-v", args.archives_volume + ":/a", "--entrypoint", "tar", args.image, "xf", "-", "-C", "/a"],
                       input=tar, check=True, stdout=subprocess.DEVNULL)
        print("running %d of %d packages (%s), %d at once, %s CPUs and %s each" % (
            len(entries), len(select(manifest)),
            "sample of %d, seed %d" % (args.sample, args.seed) if args.sample else "all", args.jobs, args.cpus, args.memory), flush=True)
        lock = threading.Lock()
        mode = "a" if args.resume else "w"
        with open(args.out, mode, encoding="utf-8", newline="\n") as f, concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
            for count, row in enumerate(pool.map(lambda e: run_one(docker, args, e, by_key), entries), 1):
                with lock:
                    f.write(json.dumps(row, separators=(",", ":"), sort_keys=True) + "\n")
                    f.flush()
                if count % 10 == 0 or count == len(entries):
                    print("%d of %d" % (count, len(entries)), flush=True)
    finally:
        subprocess.run(docker + ["volume", "rm", args.archives_volume], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


# ---------------------------------------------------------------- reading results

def counts(rows):
    c = collections.Counter(r["verdict"] for r in rows)
    steps = {s: collections.Counter(r.get("steps", {}).get(s, {}).get("verdict", "-") for r in rows) for s in STEPS}
    return c, steps


def causes(rows):
    """Cause of the first step that failed, with how many packages and which are the first three."""
    found = collections.defaultdict(list)
    for r in rows:
        if r["verdict"] != "ok":
            found[r.get("cause", r["verdict"])].append(r["name"])
    return sorted(found.items(), key=lambda kv: (-len(kv[1]), kv[0]))


def differences(a, b):
    """Packages in both whose verdict of any step differs, and those only in one."""
    a, b = {r["name"]: r for r in a}, {r["name"]: r for r in b}
    diff = []
    for name in sorted(set(a) & set(b)):
        x, y = a[name], b[name]
        if x.get("summary") != y.get("summary") or x["verdict"] != y["verdict"]:
            diff.append((name, x.get("summary", x["verdict"]), y.get("summary", y["verdict"]), x.get("cause", ""), y.get("cause", "")))
    return diff, sorted(set(a) - set(b)), sorted(set(b) - set(a))


def seconds(rows, step):
    values = sorted(r["steps"][step]["seconds"] for r in rows if step in r.get("steps", {}))
    return (values[len(values) // 2], values[-1]) if values else (0, 0)


def report(a, b=None, names=("A", "B")):
    lines = []
    sets = [(names[0], a)] + ([(names[1], b)] if b is not None else [])
    lines += ["| | " + " | ".join(n for n, _ in sets) + " |", "|---|" + "---|" * len(sets)]
    lines.append("| tried | " + " | ".join(str(len(r)) for _, r in sets) + " |")
    for verdict in ("ok", "refused", "timeout", "memory", "sha256", "unpack", "error"):
        if any(any(x["verdict"] == verdict for x in r) for _, r in sets):
            lines.append("| %s | " % verdict + " | ".join(str(sum(x["verdict"] == verdict for x in r)) for _, r in sets) + " |")
    for step in STEPS:
        lines.append("| %s ok | " % step + " | ".join(str(counts(r)[1][step]["ok"]) for _, r in sets) + " |")
        lines.append("| %s median / longest seconds | " % step + " | ".join("%s / %s" % seconds(r, step) for _, r in sets) + " |")
    for n, r in sets:
        lines += ["", "Causes of refusals, %s:" % n, ""]
        lines += ["- %d x `%s` (%s)" % (len(v), clean(k), ", ".join(v[:3])) for k, v in causes(r)] or ["- none"]
    if b is not None:
        diff, only_a, only_b = differences(a, b)
        lines += ["", "Differences (%d): name, %s, %s, causes" % (len(diff), names[0], names[1]), ""]
        lines += ["- `%s`: %s -> %s %s" % (n, clean(x), clean(y), ("(%s | %s)" % (clean(cx), clean(cy))) if cx or cy else "")
                  for n, x, y, cx, cy in diff] or ["- none"]
        if only_a or only_b:
            lines += ["", "Only in %s: %s. Only in %s: %s." % (names[0], ", ".join(only_a) or "-", names[1], ", ".join(only_b) or "-")]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- command line

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--index", default=INDEX)
    f.add_argument("--out", required=True)
    f.add_argument("--pause", type=float, default=1.0, help="seconds between two requests")
    f.add_argument("--limit", type=int, help="only the first N names (a test)")
    r = sub.add_parser("run")
    r.add_argument("--manifest", required=True)
    r.add_argument("--archives", required=True, help="folder with the archives of the manifest")
    r.add_argument("--package-volume", required=True, help="Docker volume with the unpacked package of the compiler")
    r.add_argument("--top", default="rattle-x86_64-linux", help="the package's folder inside the volume")
    r.add_argument("--label", default="run")
    r.add_argument("--out", required=True)
    r.add_argument("--docker", default="docker")
    r.add_argument("--image", default="python:3.12-slim", help="needs bash, coreutils and python3.11 or newer")
    r.add_argument("--jobs", type=int, default=7, help="packages at once")
    r.add_argument("--cpus", type=float, default=2, help="CPUs for each")
    r.add_argument("--memory", default="8g")
    r.add_argument("--limit", type=int, default=900, help="seconds for the three steps of a package")
    r.add_argument("--sample", type=int)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--only", nargs="*")
    r.add_argument("--shard", metavar="I/N", help="only the I-th of N equal parts of the packages (I from 0)")
    r.add_argument("--resume", action="store_true")
    v = sub.add_parser("volume", help="put the compiler package into a Docker volume")
    v.add_argument("--docker", default="docker")
    v.add_argument("--image", default="python:3.12-slim")
    v.add_argument("--name", required=True)
    v.add_argument("--dir", required=True, help="the folder that holds the package's own folder")
    v.add_argument("--top", default="rattle-x86_64-linux")
    c = sub.add_parser("compare")
    c.add_argument("a")
    c.add_argument("b")
    z = sub.add_parser("causes")
    z.add_argument("a")
    args = p.parse_args(argv)
    if args.command == "fetch":
        fetch(args.index, args.out, Client(args.pause), args.limit, lambda m: print(m, flush=True))
    elif args.command == "run":
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?[gm]", args.memory):
            p.error("--memory: like 8g")
        return run(args)
    elif args.command == "volume":
        load_volume(split_docker(args.docker), args.image, args.name, args.dir, args.top)
    elif args.command == "compare":
        sys.stdout.write(report(load_jsonl(args.a), load_jsonl(args.b), (Path(args.a).stem, Path(args.b).stem)))
    else:
        sys.stdout.write(report(load_jsonl(args.a), None, (Path(args.a).stem,)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
