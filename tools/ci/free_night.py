#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""What the nights on GitHub's free runners (nightly-fuzz.yml, nightly-packages.yml) share.

    python3 tools/ci/free_night.py queue   --repo OWNER/REPO --own nightly-fuzz.yml [--limit 4] [--github-output FILE]
    python3 tools/ci/free_night.py release --repo OWNER/REPO [--github-output FILE]
    python3 tools/ci/free_night.py install --url URL --sha256 HEX --out DIR [--github-output FILE]
    python3 tools/ci/free_night.py fuzz-shard --rattle BUILD --index I --out DIR [--date YYYY-MM-DD] [--minutes 50] ...
    python3 tools/ci/free_night.py fuzz-sum DIR [--release TAG] [--results "success failure ..."]
    python3 tools/ci/free_night.py seeds [--date YYYY-MM-DD]

`queue` counts the runs of other workflows that wait for a runner and prints `go=false` when there are LIMIT or more: a
night gives way to pull requests. A question that GitHub does not answer is said and counts as "go" (a night is not a guess
about somebody else's work, but it is not worth a red run either).

`release` finds the newest published release (not a draft), its two compiler packages and their sums from `SHA256SUMS`.
`install` downloads one of them, checks the sum and unpacks it; it prints the folder that holds `build.sh` or `build.cmd`.

`fuzz-shard` runs `tools/fuzz/run.py` on one range of seeds, in chunks, until its minutes are used up or the queue is long.
The range follows from the date and the shard: the same date and shard give the same programs, so a find can be repeated at
home with `python3 tools/fuzz/generate.py SEED`. `fuzz-sum` adds up the results of all shards for the run's summary.

Only the standard library and the `gh` program (preinstalled on GitHub's runners).
"""
import argparse
import collections
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path

EPOCH = datetime.date(2026, 1, 1)
SHARDS = 15          # 12 on Linux (0..11), 3 on Windows (12..14)
LINUX_SHARDS = 12
STRIDE = 100_000     # the seeds one shard may use in a night; far more than it can build
CHUNK = 8            # seeds per call of run.py, a multiple of O3_EVERY and of WHOLE_EVERY
O3_EVERY = 4
WHOLE_EVERY = 8      # one seed in a chunk is also built with -O3 --whole-program (the slowest build: the shard's minutes still end it)
ASSETS = {"linux": "rattle-x86_64-linux.tar.xz", "windows": "rattle-x86_64-windows.zip"}
ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------- the date picks the programs

def today():
    return datetime.datetime.now(datetime.timezone.utc).date()


def seed_start(date, shard):
    """First seed of a shard on a night: every date and every shard has a range of its own, far from all others."""
    if not 0 <= shard < SHARDS:
        raise ValueError(f"shard {shard}: there are {SHARDS}")
    day = (date - EPOCH).days
    if day < 0:
        raise ValueError("a date before 2026-01-01")
    return (day * SHARDS + shard) * STRIDE


# ---------------------------------------------------------------- the queue

def gh(*args, runner=subprocess.run):
    done = runner(["gh", *args], capture_output=True, text=True)
    return done.returncode, done.stdout, done.stderr


def waiting_runs(repo, own, runner=subprocess.run):
    """How many runs of OTHER workflows wait for a runner; None if GitHub did not say. `own` is a tuple of file names."""
    code, out, _ = gh("api", f"repos/{repo}/actions/runs?status=queued&per_page=100", "--jq", "[.workflow_runs[].path]", runner=runner)
    if code != 0:
        return None
    try:
        paths = json.loads(out or "[]")
    except ValueError:
        return None
    return sum(1 for p in paths if not str(p).endswith(tuple("/" + f for f in own)))


def give_way(count, limit):
    return count is not None and count >= limit


def say_queue(repo, own, limit, runner=subprocess.run):
    """-> (go, sentence for the summary)."""
    count = waiting_runs(repo, own, runner)
    if count is None:
        return True, "GitHub did not say how many runs wait; going on."
    if give_way(count, limit):
        return False, f"{count} runs of other workflows wait for a runner (the limit is {limit}): this night gives way and did not run."
    return True, f"{count} runs of other workflows wait for a runner (the limit is {limit}): going on."


# ---------------------------------------------------------------- the release

def pick_release(releases):
    """The newest release that is published (not a draft), by its publication date."""
    done = [r for r in releases if not r.get("draft") and r.get("published_at")]
    return max(done, key=lambda r: r["published_at"]) if done else None


def parse_sums(text):
    sums = {}
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9a-f]{64})\s+\*?(\S+)", line.strip())
        if m:
            sums[m.group(2)] = m.group(1)
    return sums


def fetch(url, limit=1 << 30):
    if not url.startswith("https://github.com/"):
        raise ValueError(f"not a GitHub address: {url}")
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "rattle-night/1"}), timeout=120) as r:
        return r.read(limit + 1)


def release_facts(repo, runner=subprocess.run, get=fetch):
    code, out, err = gh("api", f"repos/{repo}/releases?per_page=30", runner=runner)
    if code != 0:
        raise RuntimeError(f"the releases of {repo}: {err[-200:]}")
    release = pick_release(json.loads(out))
    if release is None:
        raise RuntimeError(f"{repo} has no published release")
    base = f"https://github.com/{repo}/releases/download/{release['tag_name']}/"
    sums = parse_sums(get(base + "SHA256SUMS").decode("utf-8", "replace"))
    facts = {"tag": release["tag_name"], "published": release["published_at"]}
    for key, name in ASSETS.items():
        if name not in sums:
            raise RuntimeError(f"{release['tag_name']}: no sum for {name} in SHA256SUMS")
        facts[key + "_url"], facts[key + "_sha256"] = base + name, sums[name]
    return facts


# ---------------------------------------------------------------- install a package of the compiler

def safe_name(name):
    return not (name.startswith(("/", "\\")) or "\\" in name or ".." in name.split("/") or re.match(r"^[A-Za-z]:", name))


def unpack(archive, out):
    out.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for n in z.namelist():
                if not safe_name(n):
                    raise ValueError(f"bad name in the archive: {n!r}")
            z.extractall(out)
    else:
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                if not safe_name(m.name) or m.islnk() and not safe_name(m.linkname) or m.issym() and not safe_name(m.linkname):
                    raise ValueError(f"bad name in the archive: {m.name!r}")
            t.extractall(out)


def find_build(folder):
    for name in ("build.sh", "build.cmd"):
        found = sorted(Path(folder).rglob(name), key=lambda p: len(p.parts))
        if found:
            return found[0]
    return None


def install(url, sha256, out, get=fetch):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    archive = out / url.rsplit("/", 1)[1]
    archive.write_bytes(get(url))
    got = hashlib.sha256(archive.read_bytes()).hexdigest()
    if got != sha256:
        raise ValueError(f"{archive.name}: sha256 {got}, expected {sha256}")
    unpack(archive, out / "pkg")
    archive.unlink()
    build = find_build(out / "pkg")
    if build is None:
        raise ValueError("the package has no build.sh or build.cmd")
    return build


# ---------------------------------------------------------------- the fuzz shard

# a level is `default`, `--baseline`, `-O3` or `-O3 --whole-program` (LEVELS of tools/fuzz/run.py), so it may hold a space
LINE = re.compile(r"^\s+(\S.*?)\s+(same|differs|crashed|refused|slow|generator)\s+(\d+)\s*$", re.M)


def parse_run(stdout):
    """{(level, kind): n} from the table that run.py prints at the end."""
    return {(m.group(1), m.group(2)): int(m.group(3)) for m in LINE.finditer(stdout)}


def empty_result(shard, date, start):
    return {"shard": shard, "os": "linux" if shard < LINUX_SHARDS else "windows", "date": date.isoformat(), "first_seed": start,
            "seeds": 0, "chunks": 0, "counts": {}, "stopped": "", "worst": 0, "seconds": 0}


def merge_counts(result, counts):
    for (level, kind), n in counts.items():
        key = f"{level} {kind}"
        result["counts"][key] = result["counts"].get(key, 0) + n


def fuzz_shard(args, runner=subprocess.run, clock=time.monotonic, queue=None):
    """Runs chunks of seeds until the minutes are used up. Returns (result, exit status): 0 nothing differs, 1 a difference or a
    crash, 2 the run cannot be trusted. Writes OUT/result.json after every chunk, so a kill leaves the count."""
    date = datetime.date.fromisoformat(args.date) if args.date else today()
    start = seed_start(date, args.index)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    result = empty_result(args.index, date, start)
    began, longest, worst_status, generator = clock(), 0.0, 0, []
    log = open(out / "log.txt", "a", encoding="utf-8", newline="\n")
    while result["seeds"] + args.chunk <= STRIDE:
        used = clock() - began
        if used + 1.5 * longest > args.minutes * 60:
            result["stopped"] = "its minutes are used up"
            break
        if queue is not None and result["chunks"] and result["chunks"] % args.queue_every == 0:
            go, said = queue()
            if not go:
                result["stopped"] = said
                break
        first = start + result["seeds"]
        t0 = clock()
        done = runner([sys.executable, "-B", str(ROOT / "tools/fuzz/run.py"), "--rattle", str(args.rattle), "--start", str(first),
                       "--seeds", str(args.chunk), "--o3-every", str(O3_EVERY), "--whole-program-every", str(WHOLE_EVERY), "--out", str(out / "found"),
                       "--build-timeout", str(args.build_timeout)], capture_output=True, text=True)
        longest = max(longest, clock() - t0)
        log.write(done.stdout + done.stderr)
        log.flush()
        got = parse_run(done.stdout)
        merge_counts(result, got)
        result["seeds"] += args.chunk
        result["chunks"] += 1
        result["worst"] = max(result["worst"], round(clock() - t0, 1))
        result["seconds"] = round(clock() - began)
        if done.returncode not in (0, 1, 2) or (done.returncode and not got):
            result["stopped"] = f"run.py ended with status {done.returncode} and no table: {done.stderr[-300:].strip()}"
            worst_status = worse(worst_status, 2)
            break
        status = done.returncode
        if status == 2 and compared_in(got) and not any(kind == "slow" for _, kind in got):
            status = 0  # rustc refused a generated program: a fault of the generator, told in the summary, not red
        generator.extend(re.findall(r"^seed (\d+): .*\bgenerator\b", done.stdout, re.M))
        result["generator_seeds"] = generator[:20]
        worst_status = worse(worst_status, status)
        (out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8", newline="\n")
    log.close()
    result["kept"] = prune_found(out / "found") if (out / "found").is_dir() else 0
    result["seconds"] = round(clock() - began)
    result["status"] = worst_status
    if not compared(result):
        result["status"] = worst_status = worse(worst_status, 2)
        result["stopped"] = "; ".join(x for x in (result["stopped"], "nothing was compared") if x)
    (out / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8", newline="\n")
    return result, worst_status


KEEP = 40  # kept programs per shard: a compiler fault that hits every program must not fill an artifact


def prune_found(found, keep=KEEP):
    """Keeps the first `keep` folders `seed-N` (by N) of what run.py kept; returns how many there were."""
    folders = sorted((p for p in Path(found).glob("seed-*") if p.is_dir()), key=lambda p: int(p.name.split("-")[1]))
    for extra in folders[keep:]:
        for item in sorted(extra.rglob("*"), reverse=True):
            item.unlink() if item.is_file() else item.rmdir()
        extra.rmdir()
    return len(folders)


def compared_in(got):
    return any(kind in ("same", "differs") for _, kind in got)


def worse(a, b):
    """Of two exit statuses the one that matters more: a difference (1) over an untrusted run (2) over nothing (0)."""
    return 1 if 1 in (a, b) else max(a, b)


def compared(result):
    """Builds whose output was compared with rustc's: same and differs."""
    return sum(n for key, n in result["counts"].items() if key.rsplit(" ", 1)[1] in ("same", "differs"))


def fuzz_sum(folder, release="", results="", expected=SHARDS):
    """(markdown, red) for the run: from every result.json below `folder`, and the job results that GitHub names."""
    rows = [json.loads(p.read_text("utf-8")) for p in sorted(Path(folder).rglob("result.json"))]
    total = collections.Counter()
    for r in rows:
        total.update(r["counts"])
    kinds = collections.Counter()
    for key, n in total.items():
        kinds[key.rsplit(" ", 1)[1]] += n
    red = bool(re.search(r"\b(failure|cancelled)\b", results)) or kinds["differs"] > 0 or kinds["crashed"] > 0
    lines = ["## Nightly fuzz", ""]
    if release:
        lines += [f"Compiler: release `{release}` (the newest one when the night started).", ""]
    if not rows:
        lines += ["**No shard ran.** " + ("The queue was long, so this night gave way." if "skipped" in results else "That is a fault of the night."), ""]
        return "\n".join(lines) + "\n", red or "skipped" not in results  # shards that ran and left nothing are no green night
    seeds = sum(r["seeds"] for r in rows)
    lines += [f"**{seeds} programs, {compared({'counts': dict(total)})} builds compared with rustc's** "
              f"({kinds['same']} same, {kinds['differs']} differ, {kinds['crashed']} crashed the compiler, {kinds['refused']} refused, "
              f"{kinds['slow']} slow, {kinds['generator']} rustc refused the program).",
              f"{len(rows)} of {expected} shards reported. Date {rows[0]['date']}.", "",
              "| shard | system | first seed | programs | same | differ | crashed | refused | minutes | stopped |", "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        c = collections.Counter()
        for key, n in r["counts"].items():
            c[key.rsplit(" ", 1)[1]] += n
        lines.append(f"| {r['shard']} | {r['os']} | {r['first_seed']} | {r['seeds']} | {c['same']} | {c['differs']} | {c['crashed']} | "
                     f"{c['refused']} | {r['seconds'] // 60} | {r['stopped'] or '-'} |")
    if kinds["differs"] or kinds["crashed"]:
        where = [f"shard {r['shard']} ({r['os']}), seeds {r['first_seed']} to {int(r['first_seed']) + r['seeds'] - 1}" for r in rows
                 if any(n and key.rsplit(" ", 1)[1] in ("differs", "crashed") for key, n in r["counts"].items())]
        lines += ["", f"**A difference.** It was found in {'; '.join(where)}. The program is not kept as an artifact and the log does not show it: "
                      "a difference in a build with proofs may be a fault of the proof checker, and those are handled privately first (`SECURITY.md`). "
                      "To make the program again at home: `python3 tools/fuzz/generate.py S` for a seed S of that range, then "
                      "`python3 tools/fuzz/run.py --rattle BUILD --start S --seeds 1` (the same seed gives the same program while "
                      "`tools/fuzz/generate.py` is unchanged)."]
    seeds_bad = [x for r in rows for x in r.get("generator_seeds", [])]
    if seeds_bad:
        lines += ["", f"rustc refused {kinds['generator']} generated programs: a fault of `tools/fuzz/generate.py`, not of the compiler, and not red. "
                      f"The first seeds: {', '.join(seeds_bad[:10])}."]
    lines += ["", f"Shards that were not asked or gave way: {expected - len(rows)}."]
    return "\n".join(lines) + "\n", red


# ---------------------------------------------------------------- command line

def write_outputs(path, pairs):
    if path:
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            for k, v in pairs.items():
                f.write(f"{k}={v}\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("queue")
    q.add_argument("--repo", required=True)
    q.add_argument("--own", nargs="+", required=True, help="file names of the night workflows: their own runs do not count")
    q.add_argument("--limit", type=int, default=4)
    q.add_argument("--github-output")
    r = sub.add_parser("release")
    r.add_argument("--repo", required=True)
    r.add_argument("--github-output")
    i = sub.add_parser("install")
    i.add_argument("--url", required=True)
    i.add_argument("--sha256", required=True)
    i.add_argument("--out", required=True)
    i.add_argument("--github-output")
    f = sub.add_parser("fuzz-shard")
    f.add_argument("--rattle", required=True, type=Path)
    f.add_argument("--index", required=True, type=int)
    f.add_argument("--out", required=True)
    f.add_argument("--date")
    f.add_argument("--minutes", type=float, default=50)
    f.add_argument("--chunk", type=int, default=CHUNK)
    f.add_argument("--build-timeout", type=int, default=240)
    f.add_argument("--queue-every", type=int, default=5, help="look at the queue after every N chunks")
    f.add_argument("--repo")
    f.add_argument("--own", nargs="+", default=["nightly-fuzz.yml"])
    f.add_argument("--limit", type=int, default=4)
    s = sub.add_parser("fuzz-sum")
    s.add_argument("folder")
    s.add_argument("--release", default="")
    s.add_argument("--results", default="")
    z = sub.add_parser("seeds")
    z.add_argument("--date")
    a = ap.parse_args(argv)
    if a.cmd == "queue":
        go, said = say_queue(a.repo, tuple(a.own), a.limit)
        print(said)
        write_outputs(a.github_output, {"go": str(go).lower(), "said": said})
        return 0
    if a.cmd == "release":
        facts = release_facts(a.repo)
        print(json.dumps(facts))
        write_outputs(a.github_output, facts)
        return 0
    if a.cmd == "install":
        build = install(a.url, a.sha256, a.out)
        print(build)
        write_outputs(a.github_output, {"build": build})
        return 0
    if a.cmd == "fuzz-shard":
        queue = (lambda: say_queue(a.repo, tuple(a.own), a.limit)) if a.repo else None
        result, status = fuzz_shard(a, queue=queue)
        print(json.dumps(result))
        return status
    if a.cmd == "fuzz-sum":
        text, red = fuzz_sum(a.folder, a.release, a.results)
        sys.stdout.write(text)
        return 1 if red else 0
    date = datetime.date.fromisoformat(a.date) if a.date else today()
    for shard in range(SHARDS):
        print(shard, "linux" if shard < LINUX_SHARDS else "windows", seed_start(date, shard))
    return 0


if __name__ == "__main__":
    sys.exit(main())
