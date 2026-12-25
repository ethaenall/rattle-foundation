# Linux x86-64 bootstrap at 163b03906

On 20 December 2026, a full bootstrap of commit
`163b03906d4975a2dda42ca4547afa9171dc39f6` took **2 h 28 min 17 s**.
The two final O3 builds matched byte for byte. This records one
[roadmap](../../ROADMAP.md) step
"the compiler builds itself on Linux x86-64".

## Build and compare

The host ran Ubuntu 26.04.1 LTS, Linux 7.0.0-48-generic, on an AMD Ryzen 9
7950X3D (16 cores, 32 threads, AVX2) with 60.7 GiB of RAM visible to Linux.
AnTT used the repository's `nightly-2026-08-15` Rust toolchain
(`rustc 1.99.0-nightly d453bdd8f`) with `x86_64-unknown-linux-musl` already
installed. See [building from source](../README.md#building-from-source)
for prerequisites.

All commands start in `rattle/`. The worktree was clean and had no `build/`
directory. The script received no seed compiler. Cargo could reuse downloads.

```bash
mkdir -p build
JOBS=5 CARGO_BUILD_JOBS=6 \
    /usr/bin/time -v -o build/bootstrap.time ./bootstrap.sh >build/bootstrap.log 2>&1
diff --recursive --brief build/stage4 build/stage5
sha256sum build/stage4/rattle build/stage5/rattle build/rattle
```

The script and the separate recursive comparison both exited 0. The comparison
printed nothing. The three SHA-256 sums were identical.

```text
682959599ae40272a77bc2010ae7ebc8ed98d13584a0aed2c50a296424c87163  build/stage4/rattle
682959599ae40272a77bc2010ae7ebc8ed98d13584a0aed2c50a296424c87163  build/stage5/rattle
682959599ae40272a77bc2010ae7ebc8ed98d13584a0aed2c50a296424c87163  build/rattle
```

Approximate stage boundaries came from the start time and the log messages
observed during the run. GNU time measured the whole script.

| Start (UTC) | Stage | Output                                       |
| ----------- | ----- | -------------------------------------------- |
| 19:51:10    | 0     | AnTT and generated sources                   |
| 20:01:33    | 1     | First compiler, built by AnTT                |
| 21:48:20    | 2     | Full compiler with the prover                |
| 22:12:44    | 3     | Development build                            |
| 22:17:10    | 4     | First O3 build                               |
| 22:18:32    | 5     | Second O3 build, comparison and installation |

The run ended at 22:19:27 UTC. Both O3 stages used the same checked-in
profile and shared the image built in stage 2. Equality shows that this
bootstrap reached a fixed point on this host. Commit `163b03906` has no recorded
run on a second machine; `28fcb798e`
[has one](#bootstrap-on-a-second-machine-by-another-person).
**The compiler itself is unverified.** The
[bootstrap](../bootstrap/README.md#what-is-trusted) builds it without
checking its proofs and links AnTT and musl into it.

## Bootstrap again from the release commit, and compare with the package

On 23 December 2026 I ran the same script on commit
`28fcb798e184ec377acef7e7e6002ce86bff252d`, the commit of preview 2, to see
whether the compiler in the published package can be rebuilt from source. The
checkout came from `git archive` into a new, empty volume. It held no `build/`
directory, no compiler binary of the project and no AnTT cache. The only
executable files that are not scripts are three small example programs of the
x86 model (`x86-model/x86-user/examples`), and none of them is a compiler.
`bootstrap.sh` got no argument, so no compiler was given. The first lines of its
log show what it fetched: the `rust-std` component for
`x86_64-unknown-linux-musl` from the Rust project, and ten crates from
crates.io for AnTT, pinned by the lock file. Nothing was copied in from an
earlier run.

The host was a shared Google Cloud machine with an AMD EPYC 9B45 (32 cores, 64
threads, AVX2 and AVX-512) and 125 GiB of memory, running Linux 7.0.0-1021-gcp.
The run was confined to 16 threads (`nproc` printed 16) and 64 GiB of memory, in a
container of Ubuntu 26.04 with `rustc 1.99.0-nightly d453bdd8f` (the same
toolchain as above) and rustup 1.29.4. Other work ran
on the same machine at the time, at lower priority for CPU. The commands were the
ones in the [README](../README.md#building-from-source), run in `rattle/`:

```bash
(cd ../antt && rustup target add x86_64-unknown-linux-musl)
./bootstrap.sh
sha256sum build/rattle build/stage4/rattle build/stage5/rattle
```

The script exited 0 after **2 h 15 min 14 s**. All three sums are the same:

```text
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/rattle
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/stage4/rattle
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/stage5/rattle
```

The package for Linux x86-64 of preview 2 holds a `rattle` with this SHA-256,
so the binary that it ships is, byte for byte, the one that these sources give.
Every line of the log carries the time at which it was printed, which gives the
stages (UTC):

| Start    | Stage | Time       | Output                                       |
| -------- | ----- | ---------- | -------------------------------------------- |
| 06:08:11 | 0     | 12 min  1 s | AnTT and generated sources                  |
| 06:20:12 | 1     | 97 min 36 s | First compiler, built by AnTT alone         |
| 07:57:48 | 2     | 20 min 14 s | Full compiler with the prover               |
| 08:18:02 | 3     |  2 min 10 s | Development build                           |
| 08:20:12 | 4     |  1 min 53 s | First O3 build                              |
| 08:22:05 | 5     |  1 min 18 s | Second O3 build, comparison and installation |

Memory and disk: the `memory.peak` of the container's cgroup was 27.8 GB
(27,834,310,656 bytes). It counts the page cache too, so it bounds the memory
that the processes held from above. `build/` took 7.5 GB at the end (stage 1
4.6 GB, the Cargo build of AnTT 1.4 GB, stages 3 to 5 about 0.4 GB each), the
sources of AnTT 0.5 GB, and the Cargo home 14 MB.

To compare your own build with the package, unpack the package and run, in
`rattle/` after the bootstrap:

```bash
sha256sum build/rattle /path/to/rattle-x86_64-linux/rattle
```

The two lines must show the same sum, which is also the one that the `SHA256SUMS`
inside the unpacked package lists for `rattle` (the one on the release page lists only
the archives). `BUILD-INFO.md` in the package names the
commit that its compiler was built from, `c737249749778e66bc1b32b00922e893c8e2624a`.
Nothing under `rattle/compiler`, `rattle/library`, `rattle/bootstrap`,
`rattle/bazel` or `antt` differs between that commit and `28fcb798e`, so the same sources give the same
bytes. The version and the commit are compiled into `rattle` (the README says how). This
bootstrap had `RATTLE_VERSION` and `RATTLE_COMMIT` unset, since a `git archive` has no
history to read the commit from, and it gave the sum of the package, so the package was
built the same way. Run `rattle --version` of a package first: if it names a version and a
commit, export those two values before you bootstrap, or the sums differ for that reason alone.

I repeated the whole bootstrap, again with no compiler given and no cache, in
another folder (`/o/place/rattle` instead of `/w/tree/rattle`), on 32 threads and
a 96 GiB limit, from commit `af85f4ed9041bf7df397a6970f3e016a6bbbc3bd`, the second
round of preview 2. Nothing that the compiler is built from differs from
`28fcb798e` except three `.md` files, and `build/rattle`, `build/stage4/rattle` and
`build/stage5/rattle` again have the SHA-256 `49a6dd26...9c2f`. The container
was paused for about half an hour during that run, so its wall time of about
2 h is no measurement, and the peak of its cgroup memory was 36.0 GB.

What the comparison shows: stage 1 was made by AnTT alone, with no Rattle
compiler, and every later stage by the stage before it, so the published binary
does not depend on any compiler that this project shipped earlier. You do not
have to trust the binary, only the inputs of the build.

What it does not show. It takes the Rust toolchain, the operating system image,
the crates that AnTT uses and AnTT's own sources as they are, and AnTT is the
checker that the whole chain rests on. The compiler is still not verified:
`bootstrap.sh` builds it without checking its proofs. Equal bytes say that the
build is repeatable, not that the compiler is right. They were reached on one
image and one machine, and by me only. The next section has the same sums from
another person's machine.

## Bootstrap on a second machine, by another person

On 24 and 25 December 2026 I (insalata-fresca, with no part in the runs above) had an
AI agent, Claude Code, build the same commit, `28fcb798e184ec377acef7e7e6002ce86bff252d`,
on a machine of my own, again with no compiler given. The agent ran the commands and
wrote this section. The result is the same file: **`49a6dd26...9c2f`**, the compiler in
the package of preview 2.

The host was a server with two Intel Xeon E5-2680 v4 (AVX2, no AVX-512), running
Linux 7.0.2. The runs above were on AMD. This one had 12 hardware threads (`nproc`
printed 12) and 30 GiB of memory, in a container of Debian 13 with the same toolchain,
`rustc 1.99.0-nightly d453bdd8f`, and rustup 1.29.4. Other work ran on the host at the
same time, so the times below are no measure of the processor.

The source came from `git archive` into an empty folder. The git tree of the unpacked
files was `6e71f7afd3dc464bbb277203ec71dbd5e285257e`, the tree of the commit, before the
build and, without `build/`, after it. By the first bytes of every file, the only ELF
files among them are the three example programs named above.

The run had two steps, so that the build could not fetch anything:

1. With network, and running nothing from the sources: rustup installed the toolchain
   that `antt/rust-toolchain.toml` names, with the musl target, and `cargo fetch --locked`
   in `antt/` got the crates of the lock file.
2. In a container without network, with `RATTLE_VERSION` and `RATTLE_COMMIT` unset, in
   `rattle/`:

```bash
CARGO_NET_OFFLINE=true ./bootstrap.sh
sha256sum build/rattle build/stage4/rattle build/stage5/rattle
```

The script exited 0 after **5 h 20 min 49 s**:

```text
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/rattle
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/stage4/rattle
49a6dd26898f02f8bb9246bb3ecb547da404076d3b396b8555c92532fe9a9c2f  build/stage5/rattle
```

[`compare_compiler.py`](../../tools/release/reproducing-compiler.md) compared the result
with the published archive (SHA-256 `66f6d9ab...9d79`, as on the release page):

```console
$ python3 tools/release/compare_compiler.py rattle-x86_64-linux.tar.xz rattle/build/rattle
rattle-x86_64-linux/rattle: same
```

Given the compiler of stage 3 instead, it named byte 40 as the first difference.

| Start (UTC) | Stage | Time            |
| ----------- | ----- | --------------- |
| 21:07:44    | 0     |     28 min  4 s |
| 21:35:48    | 1     | 3 h 55 min 29 s |
| 01:31:17    | 2     |     43 min 11 s |
| 02:14:28    | 3     |      6 min 20 s |
| 02:20:48    | 4     |      4 min 41 s |
| 02:25:29    | 5     |      3 min  4 s |

The `memory.peak` of the container's cgroup was 20.6 GB (20,638,756,864 bytes, with the
page cache), and `build/` held 7.9 GB at the end.

So the published bytes came out on AMD and on Intel, with AVX-512 and without, and on
Ubuntu and on Debian. What the section above lists as not shown stays open: the Rust
toolchain is the same download each time, and the compiler is still not verified.

## Run two programs with proofs

Bazelisk 1.31.0 ran Bazel 9.3.1 in batch mode. Both targets used their
default proof checks. Each produced a nonempty `.verdict` file, exited 0
and printed exactly `hello` followed by a newline.

```bash
echo hello | /usr/bin/time -v -o build/cat.time \
    bazel --batch run --jobs=3 --lockfile_mode=error //tests/programs/cat \
    >build/cat.out 2>build/cat.log
cmp tests/programs/hello/output build/cat.out
/usr/bin/time -v -o build/hello.time \
    bazel --batch run --jobs=3 --lockfile_mode=error //tests/programs/hello \
    >build/hello.out 2>build/hello.log
cmp tests/programs/hello/output build/hello.out
```

The first invocation (`cat`) took 139.75 s including logic and standard
library checks. The next (`hello`) took 8.46 s with 49 Bazel action cache
hits. Both times include Bazel startup and program execution. The output
comparison tests these runs. The [existing hello](../tests/programs/hello/src/main.rt)
has no contract specifying the text it prints.

## Time a development build of hello

The two compilers read identical `main.rs` files copied from the example
above, omitting only the Rattle dialect attribute. A `.rs` file selects
[Rattle's Rust dialect](GUIDE.md#starting-without-proofs). The edit changed
`"hello\n"` to `"world\n"`. Every binary printed the expected line and exited 0.

Each cell gives the median wall time in milliseconds over 11 trials, with
the minimum and maximum in parentheses. Compiler order alternated by trial.

| Compiler                                        | Cold application build (ms) |  After the edit (ms) |
| ----------------------------------------------- | --------------------------: | -------------------: |
| Rattle, unproved development build              |       102.92 (90.06–123.39) |     1.50 (1.21–2.97) |
| rustc 1.100.1 (20ddd0171), default optimization |         77.30 (70.39–99.35) | 75.57 (64.75–427.14) |

Cold means a fresh process and empty application build directory for each
compiler. Standard libraries were prebuilt and the OS page cache was left
warm. Python's `perf_counter_ns` measured compilation and linking, excluding
source writes, program execution and output checks. Rattle ran until its
first `ok`, then rebuilt in the same process from a newline on stdin until
the next `ok`. Each rustc measurement ran the compiler directly through
process exit, reusing its on-disk incremental cache for the edit.

A second run of 11 trials using the block below gave lower medians for both
compilers. Rattle took 56.07 ms cold and 0.93 ms after the edit, while rustc
took 51.63 ms and 49.76 ms respectively. The edit times include process
startup for rustc alone. Rattle's `--unproved` mode
offers no safety guarantee. These measurements cover a single small program
on a shared host and cannot establish a general speed ratio.

To repeat the timing, run this Bash block from `rattle/`. The library
build precedes the timer. The last four lines give the median and range
in milliseconds.

```bash
set -e
bazel --batch build --jobs=3 --lockfile_mode=error --output_groups=code \
    //library/{core,os,access,heap,global,alloc,std}

python3 - <<'PY'
from pathlib import Path
from statistics import median
from subprocess import PIPE, Popen, check_output, run
from tempfile import mkdtemp
from time import perf_counter_ns

root = Path(mkdtemp(dir="build", prefix="hello-"))
source = Path("tests/programs/hello/src/main.rt").read_bytes()
source = source.replace(b"#![dialect(Rust)]\n", b"")
rustc = check_output(["rustup", "which", "rustc"], text=True).strip()
libs = "core,os,access,heap,global,alloc,std"
deps = [f"{c}=bazel-bin/library/{c}/{c}.rti" for c in libs.split(",")]
times = {"rattle": [[], []], "rustc": [[], []]}

for trial in range(11):
    for tool in (reversed(times) if trial % 2 else times):
        folder = root / str(trial) / tool
        folder.mkdir(parents=True)
        src, exe = folder / "main.rs", folder / "hello"
        if tool == "rattle":
            cmd = ["build/rattle", "build", "--unproved", "--incremental",
                   "--crate-name", "hello", "--output", str(exe),
                   "--library-crates", libs, *deps, f"hello={src},core,std"]
        else:
            cmd = [rustc, "--edition=2024", "--crate-name", "hello",
                   "-C", f"incremental={folder}/cache", "-o", str(exe), str(src)]
        for i, word in enumerate([b"hello", b"world"]):
            src.write_bytes(source.replace(b"hello\\n", word + b"\\n"))
            start = perf_counter_ns()
            if tool == "rustc":
                run(cmd, check=True)
            else:
                if i == 0:
                    proc = Popen(cmd, stdin=PIPE, stdout=PIPE)
                else:
                    proc.stdin.write(b"\n")
                    proc.stdin.flush()
                if proc.stdout.readline() != b"ok\n":
                    raise RuntimeError("Rattle build failed")
            times[tool][i].append((perf_counter_ns() - start) / 1e6)
            if check_output([str(exe)]) != word + b"\n":
                raise RuntimeError(f"Unexpected output from {exe}")
        if tool == "rattle":
            proc.stdin.close()
            if proc.wait() != 0:
                raise RuntimeError("Rattle exited with an error")

for tool, rows in times.items():
    for label, row in zip(("cold", "edited"), rows):
        print(tool, label, f"{median(row):.2f} ({min(row):.2f}–{max(row):.2f})")
PY
```
