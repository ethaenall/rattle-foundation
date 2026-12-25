#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""One night of random programs for a few minutes, with a new seed, and what to keep when something differs.

    python3 tools/fuzz/night.py --rattle PACKAGE/build.sh [--minutes 12] [--date YYYY-MM-DD | --first-seed N] --out DIR

It prints the first seed at once, so that anybody can repeat the night: `run.py --start SEED --seeds N`. Every seed is built three
ways (the plain build, `-O3`, and `-O3 --whole-program`; every second seed with `-O3`, every fourth with the whole program, as
compilation time allows) and compared with rustc's. A seed that differs is made small with reduce.py (a few minutes each, at most
three seeds), and DIR keeps for each: `p.rs`, `p.rt`, `report.txt` and `reduced/p.rt`. DIR/summary.md says what the night did.
Exit status: 0 nothing differed, 1 a difference or a crash, 2 the night cannot be trusted (nothing was compared, rustc refused
programs only, builds were too slow). It opens and uploads nothing: DIR stays on the machine.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = 10 ** 11        # far above every seed that free_night.py gives to its shards
DAY = 10 ** 6
CHUNK = 8
TABLE = re.compile(r"^\s+(\S.*?)\s+(same|differs|crashed|refused|slow|generator)\s+(\d+)\s*$", re.M)
SEED_LINE = re.compile(r"^seed (\d+): (.*)$", re.M)


def first_seed(date):
    return BASE + (date - datetime.date(2026, 1, 1)).days * DAY


def levels_of(line):
    """[(level, kind)] from the text of a `seed N:` line of run.py."""
    found = re.findall(r"(default|--baseline|-O3 --whole-program|-O3) (same|differs|crashed|refused|slow|generator)", line)
    return [(level, kind) for level, kind in found]


def main(argv=None, runner=subprocess.run, clock=time.monotonic):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rattle", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--minutes", type=float, default=12)
    parser.add_argument("--reduce-minutes", type=float, default=6, help="for each program that differs (default 6)")
    parser.add_argument("--date")
    parser.add_argument("--first-seed", type=int)
    parser.add_argument("--build-timeout", type=int, default=240)
    options = parser.parse_args(argv)
    date = datetime.date.fromisoformat(options.date) if options.date else datetime.datetime.now(datetime.timezone.utc).date()
    start = options.first_seed if options.first_seed is not None else first_seed(date)
    options.out.mkdir(parents=True, exist_ok=True)
    print(f"seeds from {start} on. To repeat: python3 tools/fuzz/run.py --rattle BUILD --start {start} --seeds N "
          f"--o3-every 2 --whole-program-every 4 --out OUT", flush=True)
    began, longest, seeds = clock(), 0.0, 0
    counts, differing, status, log = {}, [], 0, open(options.out / "log.txt", "a", encoding="utf-8", newline="\n")
    while clock() - began + 1.5 * longest < options.minutes * 60:
        t0 = clock()
        done = runner([sys.executable, "-B", str(HERE / "run.py"), "--rattle", str(options.rattle), "--start", str(start + seeds),
                       "--seeds", str(CHUNK), "--o3-every", "2", "--whole-program-every", "4", "--out", str(options.out / "found"),
                       "--build-timeout", str(options.build_timeout)], capture_output=True, text=True)
        longest = max(longest, clock() - t0)
        log.write(done.stdout + done.stderr)
        log.flush()
        if done.returncode not in (0, 1, 2) or (done.returncode and not TABLE.search(done.stdout)):
            print(f"run.py ended with status {done.returncode}: {done.stderr[-300:]}", flush=True)
            status = 2
            break
        for level, kind, n in TABLE.findall(done.stdout):
            counts[f"{level} {kind}"] = counts.get(f"{level} {kind}", 0) + int(n)
        for seed, text in SEED_LINE.findall(done.stdout):
            bad = [(level, kind) for level, kind in levels_of(text) if kind in ("differs", "crashed")]
            if bad:
                differing.append((int(seed), bad[0][0], bad[0][1]))
        seeds += CHUNK
    log.close()
    compared = sum(n for key, n in counts.items() if key.rsplit(" ", 1)[1] in ("same", "differs"))
    for seed, level, kind in differing[:3]:
        folder = options.out / "found" / f"seed-{seed}"
        if kind == "differs" and (folder / "p.rs").exists():
            small = options.out / "found" / f"seed-{seed}" / "reduced"
            done = runner([sys.executable, "-B", str(HERE / "reduce.py"), "--rattle", str(options.rattle), "--file", str(folder / "p.rs"),
                           f"--level={level}", "--out", str(small), "--max-minutes", str(options.reduce_minutes),
                           "--build-timeout", str(options.build_timeout)], capture_output=True, text=True)
            (folder / "reduce.txt").write_text(done.stdout + done.stderr, encoding="utf-8", newline="\n")
    if differing:
        status = 1
    elif status == 0 and (compared == 0 or any(key.endswith(" slow") for key in counts)):
        status = 2
    summary = [f"## Random programs against rustc, {date}", "",
               f"First seed {start}; {seeds} programs; {compared} builds compared with rustc's.",
               "", "| level and kind | builds |", "|---|---|"] + [f"| {key} | {n} |" for key, n in sorted(counts.items())]
    if differing:
        summary += ["", "**A difference.** Seeds: " + ", ".join(f"{s} ({level}, {kind})" for s, level, kind in differing) +
                    ". The folder holds each program, its report, and the reduced program where reduce.py got that far.",
                    f"To repeat one: `python3 tools/fuzz/run.py --rattle BUILD --start {differing[0][0]} --seeds 1 "
                    "--o3-every 1 --whole-program-every 1`."]
    (options.out / "summary.md").write_text("\n".join(summary) + "\n", encoding="utf-8", newline="\n")
    (options.out / "result.json").write_text(json.dumps({"first_seed": start, "seeds": seeds, "counts": counts, "differing": differing,
                                                         "status": status}, indent=1), encoding="utf-8", newline="\n")
    print("\n".join(summary))
    return status


if __name__ == "__main__":
    sys.exit(main())
