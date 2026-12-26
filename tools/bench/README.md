# tools/bench

Measure compiler builds and compiled programs in user-space instructions (`perf stat -e instructions:u`),
record proof times and fallback counts per crate, write one JSON file per commit, and compare two commits
to name what moved by more than a limit.

    python3 tools/bench/measure.py --suite SUITE.json --out-dir results/
    python3 tools/bench/compare.py results/BASE.json results/HEAD.json --limit 2.0
    python3 -m unittest discover -s tools/bench -p 'test_*.py'

## A second try at a proof

Run from a checkout with Python 3.11 or newer and an unpacked Linux release, including its proof kit:

    python3 tools/bench/proof_attempts.py /path/to/rattle-x86_64-linux

The experiment uses the release's programs and library, a temporary home and private caches. It prints
the versions and individual times. It fails on disagreement, not on a noisy clock. `--antt-only` runs
just the first experiment. Neither needs `perf`. Each editor reply, watch cycle and fresh check
has its own five-minute timeout. Increasing `--repeats` does not shorten the time for any one reply.

- **AnTT.** One `antt lsp` checks that reversing a list twice gives the original list. Time from
  opening, saving or changing the document to its diagnostics. The second row is an unchanged
  save, which asks for a reload, not a no-op change. `--repeats N` sets the number of such saves.
  Then try a wrong body, a repair, a hole and its filling. Finally weaken just a lemma two imports
  away to `xs ≡ xs`, then put it back. The lemma still checks. The unchanged proof must fail,
  then pass. Compare errors and goals by kind and position with a new `antt report --no-cache`
  at each step. Its elaboration and kernel counters cover the **file**, not the imports. The
  imports-only run includes startup and reporting; it is a control, not a term to add to the total.
  With the lemma restored, move the editor's private cache aside and alternate the bad and good
  bodies 100 times without saving. Compare each answer with the earlier fresh check of that text.
  The last line for AnTT says how many cache files came back and gives the latency distribution.
- **Rattle.** One `cargo rattle watch --prove` sees `double`, a type-correct body that returns
  `x` instead of `x + x`, and the repair. Time from `proving` to the command's answer, not
  from the save. The watch stays up; its compiler processes do not. After it stops, check each
  body with `prove --no-cache` in a new target directory, with unfolding suggestions off.
  Step times are intervals between `-v` lines. Setup includes checking the kit. On success the last
  interval includes the verdict, producing the executable and finishing the command, not just writing
  bytes. The wrong body stops at the theorem step, before the verdict. It produces no executable.
  Only the full fresh run gives the final verdict. It still relies on the release's proof kit.

The peak RSS is the largest child peak reported by Linux, not the sum across processes. Don't compare
the time of a single AnTT goal with the time to prove and write a Rattle program as a speedup.

## Each night

On Linux, with the compiler in `rattle/build/rattle`:

    (cd rattle && bazel build --output_groups=code //library/{core,os,access,heap,global,alloc,std})
    python3 tools/bench/nightly.py --results DIR

This measures `suite.json` (six programs: their builds at `-O3` without proofs, and their runs), compares with the
last night that passed, and ends in `PASS` or `FAIL`. Keep `DIR` from one night to the next. A night fails when
something is more than 2% slower, fails or is gone; after a failure, delete `DIR/baseline.json` to accept the new
numbers. The baseline moves with each night that passes, so several changes below 2% can add up unnoticed.
The suite has no proofs yet.

## Suite file format

A JSON object with optional `builds`, `programs`, and `proofs` maps. Each entry is a command list, a shell
string, or `{"cmd": [...], "cwd": "...", "env": {...}}`. Proof entries may also set `fallback_pattern`
(a regular expression matched against stdout and stderr).

## Exit status

- `measure.py`: `0` all benchmarks succeeded, `1` at least one failed, `2` bad arguments or missing `perf`.
- `compare.py`: `0` nothing moved past the limit (and no failures), `1` something moved past the limit or failed
  (with `--regressions-only`, only regressions and failures exit `1`), `2` unreadable input.

`compare.py` also exits 1 for a benchmark that is in the base file only; `--allow-removed` says that it is meant.
