# Rattle against Rust: a benchmark anybody can run again

This folder measures how long a build takes, how fast the program runs, how big it is and how long the proof takes, for Rattle and for `rustc`, on eight programs that are the same `.rs` file for both compilers. The page "How fast is Rattle compared to Rust?" on the website is made from its results.

```sh
tar -xf rattle-x86_64-linux.tar.xz
bash run.sh rattle-x86_64-linux out --runs 20
```

`run.sh` needs Docker and four processors that nothing else uses, and takes about half an hour. It builds the container from `Dockerfile` (current stable Rust, `perf`, Python), runs `bench.py`, and writes `out/results.json` (every sample), `out/tables.txt` and `out/speed.html`.

| File | What it is |
|---|---|
| `bench.py` | The measuring: builds, sizes, run times, allocator diagnostics, proofs. One command at a time, the order shuffled in every round, a warm-up first |
| `gen.py` | The input files, from fixed seeds |
| `report.py` | `results.json` to tables, or to the tables of the web page |
| `test_report.py` | Tests of `report.py` on made-up results |
| `programs/` | The eight programs, `hello`, and `wordcount_fx` (the same count with a hash function written in the file) |
| `proofs/spikes/` | A package with two functions that have contracts, one with a loop invariant |

What it records: wall clock and CPU time (user plus system) of every run, from `wait4`. It does not record memory: Linux gives a child the peak of the process that started it, so a small program would show the script's. `perf stat` counts instructions and cycles too where the machine lets a program read the processor's counters; virtual machines often don't, and then only time is recorded, and the results file says so. Rust is built the way a user would (`cargo build`, `cargo build --release`) and with the flags the page names. Rattle is built with `rattle build --unproved` and with `-O3`; the proof is timed on its own, with `cargo-rattle prove`. A refused proof stops the script, like a failed build or run.

What is compared, and when:

- Before the builds are timed, all seven builds of every program (the two plain `rustc` builds too) run on a small input, and the script stops if two outputs differ.
- Before each run stage is timed, the builds of that stage run on its input, with the same check.
- "The fastest Rust" in the tables is the fastest of all five Rust builds whose run time is measured, the one with LTO included. The tables say which one it was.
- A ratio counts as a difference only when it is more than 10 percent away from 1 and also farther than the spread of both numbers in its row (`NO_DIFFERENCE` in `report.py`). The spread is the larger distance of the middle half of the runs from the median.
- By default the proof is timed for `hello`, `spikes`, `sha256`, `nbody` and `wordcount`; the page names the programs that were not tried (`--proof-subjects ""` times all of them).

`report.py` writes tables and the facts that follow from the numbers by a rule. It does not explain them: a reason (the allocator, a hash function, machine code) is written by hand next to the numbers that carry it, for the run that is published. `test_report.py` checks that on made-up results, with the standard library only: `python3 -m unittest discover -s rattle/benchmarks/rust -p 'test_report.py'`. CI runs it on every pull request.

`results/` holds one run: `results.json` with every sample, and `tables.txt`. It is the Rattle preview 3 package (commit
`5e4eded2ac55`) on an AMD EPYC 9B45 virtual machine, processors 60 to 63, 20 runs and 5 proofs of each package; the file
records the versions, the processor and the load of the first start. The builds with mimalloc and the proofs come from a
second start on the same machine a few minutes later (`diag_proof_run` in the file), because a mimalloc build failed in
the first. For that second start the file has no load, no version of mimalloc (`mimalloc_lock`) and no output of those
builds (`outputs`).

## Proved programs

`proved/` holds each of the eight programs a second time, as plain Rattle (`.rt`) with its safety proved by
`cargo-rattle prove`: no out-of-bounds index and no overflow, with no run-time check left in the program. The
algorithm is the one of `programs/NAME.rs`. What I changed to make a proof go through is small: `wrapping_add` where
a counter or a sum may wrap by design, `MaybeNan<f64>` for the floats (what `f64` is in the Rust dialect), a limit
on an input that the `.rs` file takes without one (for example `n < 2^32`), an early `exit(2)` on input the `.rs`
file would panic on, and `#[derive(Drop)]` where the plain dialect asks for it. Only `sieve`, `sort` and `matmul`
need a loop invariant (`proofs/Invariants.antt`).

`proved/expert/` has the eight programs written the way an expert would write them for speed in safe Rust:
iterators, `chunks_exact`, `split_at_mut`, a hasher of their own, no `get_unchecked`.

`proved/run_proved.py build` proves every package, builds its verdict again with `-O3` (`cargo-rattle prove`
makes a build without `-O3`), and builds the other variants; `run` checks that every variant prints the same
bytes and times them in shuffled rounds on one processor.

The numbers of a run are not in this commit yet. Until they are, nothing here says that a proof makes a program faster.
