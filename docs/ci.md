# How CI works

CI answers two questions: is something wrong (in about five minutes), and is it safe to merge (once, in the
merge queue, for a whole group of changes). Everything is written down in files you can run yourself.

## On your machine

    python3 tools/check.py            # the first stage, for what your change touches
    python3 tools/check.py --quick    # only the checks that need no build, a minute or two
    python3 tools/check.py --plan     # what your change selects: crates, stack crates, Bazel packages, models
    python3 tools/check.py --only ID  # one step, by the id a failed run names

When a run fails, its summary page lists each failed step with the one command that shows it on your machine.

## Pull requests

| Stage | Jobs | Takes |
|---|---|---|
| plan | which crates, packages and models the change can affect (`tools/ci/plan.py`), from the dependency graph; anything it cannot place selects everything | seconds |
| 1 | formatting, clippy for the affected crates, repository checks (names, links, Windows paths, secrets, project documents), workflow lint (actionlint, zizmor, `tools/ci/workflow_rules.py`), unit tests of the scripts, the tests of the affected stack crates and of the quick antt crates | about 5 minutes |
| 2 | only after stage 1 passed, only for the paths concerned: the remaining antt tests in shards of equal measured time, the release build and `antt check lib` (with the proof in `stack/postgres/src/framing`, so a change to that crate selects them too), the planted bugs (`stack/controls.py`) of the stack crates the change reaches, the x86 runner tests | 5 to 15 minutes |
| 2, Rattle | only once a compiler is pinned (below), only for the Bazel packages and Lean models the change reaches: `rattle-select` asks Bazel which tests and proofs the change reaches, `rattle-tests` runs the tests in shards of even time, `rattle-proofs` the compiler's own proofs after them, `rattle-compiler` builds the compiler from the change when the change is to the compiler, `lean` builds each model whose folder changed | 5 to 120 minutes (estimates) |
| `ci-ok` | the one required check. Green only if every job the plan required succeeded. A required job that was skipped or cancelled fails it | seconds |
| `description` | the pull request text: `## Soundness` for the trusted base, the model declaration, no key or token in a commit | seconds |

A draft pull request runs stage 1 only. Marking it ready starts stage 2.

### Measured

A pull request that touches AnTT and `stack/` (run 51127236268, standard runners with 4 CPUs, cold cache; 32 jobs, none red):

| Part | Minutes |
|---|---|
| plan | under 1 |
| stage 1, the longest job (the quick AnTT crates) | 9 |
| stage 1, everything else | 1 to 3 |
| release build and `antt check lib` | 13 |
| AnTT test shards, 4 of them | 14 to 19 |
| stack planted bugs, 13 parts | 9 to 11 |
| `ci-ok` | under 1 |
| whole run | 29 |

Stage 1 answers in about 9 minutes with a cold cache (a warm one is not measured yet: `main` writes the cache only once this is merged); the whole run is 29. The planted bugs are cut into parts of about 420 seconds, so a change that reaches more `stack/` crates gets more parts and not a longer run. A crate that is new to `stack/` is picked up from `test.sh`, with its controls counted at the mean time per control (`tools/ci/stack_scope.py`).

### Caches

Only a run on `main` can save a cache that other runs read, so `.github/workflows/cache.yml` builds AnTT on every push to `main` (and weekly, because GitHub drops a cache that nothing has read for 7 days) and saves it under the keys that `ci.yml` restores: `antt-release`, `antt-test` and `antt-check`. A push to `main` is never cancelled by a later one; the later run waits, and of several waiting runs only the newest starts. `ci.yml` only restores: its `save-if` is true on `main` only, and it does not run there, so a pull request, a fork's too, writes no cache that `main` or another pull request could read. Until the first run of `cache.yml` has finished on `main`, every run builds AnTT from nothing (about 16 minutes for the release build alone). The caches of the three keys share the 10 GB of the repository with the caches of other workflows; GitHub removes the least recently used first, and `Swatinem/rust-cache` keeps only what it can reuse (no sources of the workspace itself). The size of each cache is not measured yet; the log of `cache.yml` shows it after the first run.

## The merge queue

A pull request that passed is put in the merge queue. The queue builds it merged into the newest `main`, together
with the changes queued before it, and runs stage 1 again, the long landing gate (`devloop.sh --landing`, about an
hour), the macOS release build, and every planted bug of `stack/` if `stack/` changed. Only then does it merge.
Nobody merges `main` into a branch to keep it current, and a merge does not start the other pull requests again.

## Rules every workflow keeps (`tools/ci/workflow_rules.py`)

Every action is pinned to a full commit; `permissions: {}` at the top; no write permission except where named; no
`pull_request_target` or `workflow_run`; no secret and no self-hosted runner in a workflow a pull request starts (one exception, below: the key of BuildBuddy);
a time limit on every job; a concurrency group on every workflow; `persist-credentials: false` on every checkout;
no text a pull request author chose inside a script. The plan and the gate are taken from the base of the change, so
a change cannot loosen the rule that judges it.

A test program that takes more than 400 seconds on the build machine and cannot be cut (the programs that `devloop.sh` already leaves out of its landing gate, for example) is not in a pull request's shards: one program can outlast the job's limit on a 4-CPU runner. The merge queue runs it, in the landing gate.

A long program with many tests is cut instead. `antt-elab`'s unit tests are one program of 6,388 tests that takes 28 minutes on 4 CPUs. `tools/ci/timings.json` counts the tests of each program and names the slow ones; `tools/ci/shards.py` cuts a program above 400 seconds into pieces of about 300 seconds, by test name. A piece lists the tests of the program, sorts the names, gives the slow ones to the emptiest piece first and every other test to the n-th place, and runs its share with `--exact`. Every test runs in exactly one piece, with the same assertions. The pieces are placed on the shards like any other program. `tools/ci/timings.json` holds the times and counts; `python3 tools/ci/timings.py LOG` rebuilds it (run the log with `-- -Zunstable-options --report-time` to keep the slow tests by name).

## Testing a change to the CI itself

The plan and the gate always come from the base of a pull request, so a change to `tools/ci/` or the workflows is judged by the old version: run `ci.yml` by hand on the branch (Actions, ci, Run workflow) to test the new one, and `ci-ok` on such a pull request says so.

**The base of a pull request.** The plan is made from the base, so `ci-ok` is only an answer about the branch the pull request was checked against.
`ci-ok` is red for any base but the default branch, with a sentence that says why. After the base was changed to the default branch (by a person,
or by GitHub when the base branch is merged and deleted) that red answer stays until the checks run again: close and reopen the pull request, or push.
`ci.yml` does not run on `edited`. GitHub judges a required check by the latest run of each workflow on the head commit
([troubleshooting required status checks](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)),
so a run that an edit of the title or the text started, and that made no `ci-ok`, hid the passed one and left the pull request blocked
(#549, 25 December 2026). Running it again does not help, and neither does running the older run again. For the same reason every run of a workflow
that a required check comes from makes that check, under its own name and with no condition on the job.

The one exception is the pull request that brings `tools/ci/` itself: its base has no such folder, so `plan` and `ci-ok` take the change's own copy and say so in their summary. That can happen once.

## The compiler

Rattle's tests and proofs need a Rattle compiler, and building one from nothing takes about 2.5 hours on 16 cores
(`rattle/docs/bootstrap-linux.md`): too long for a runner that has 4 CPUs and 16 GB. CI therefore starts from a compiler
that somebody built before. There are three sources, and each trusts something different:

| Source | Trusts | Used for |
|---|---|---|
| the seed: one release asset, named with its sha256 in `tools/ci/compiler.json` | whoever can publish a release of this repository and whoever reviewed the pull request that wrote the sum | the first build, and the fallback |
| the cache that only `main` writes: the compiler that `compiler.yml` (every push to `main`) built from the trees of that commit (`actions/cache`, key `rattle-compiler-SEED-STAMP`) | that workflow on `main`, which only a merged change can alter. A pull request run reads this cache, and an entry of it is used only if main published its sum (below) | tests of a change that does not touch the compiler |
| built in the run: `bootstrap.sh` given the cache's compiler (or the seed), stages 4 and 5 compared byte for byte | the given compiler, and the tree under test | a change to `rattle/compiler`, `rattle/bootstrap` or `rattle/reference` (job `rattle-compiler`) |

**Who can write what the cache holds.** A pull request cannot write main's entries: what a pull request run stores is scoped to its own merge
ref. But that ref is searched first when a later run of the same pull request restores, so an earlier push could have stored a compiler under
the very key of main's, and the name of an entry says nothing about who stored it. For that reason a run of `compiler.yml` on main uploads two
artifacts for each compiler it stores (`main-compiler-STAMP`, and `main-compiler-sha-STAMP-SUM` for its sha256), and a pull request uses a
compiler out of the cache only if `tools/ci/compiler.py verify` finds its sha256 among them. Where an artifact comes from is part of what the
API says about it, so only a successful push to the default branch of this repository, in `compiler.yml`, counts: nothing that a pull request,
a fork or another workflow uploads. `rattle-stamp` calls an entry fresh only if such a sum exists (otherwise the run builds its own compiler);
the Bazel action and the compiler action compare again before they use what they restored. An entry that was stored before the sums were
published has none: the next run of `compiler.yml` on main reads it once and publishes its sum. What still catches a wrong compiler that gets
past this: the night on `main` (`nightly.yml`) and the proof run before each release. The check is made for `pull_request` and `merge_group`
runs only: on `main` and in the night the caches that can be read are main's own.

**Which compiler judges a pull request.** The stamp is the hash of the git blob ids of every file that can change the compiler's
executable (`is_input` in `tools/ci/compiler.py`, the one rule that also decides which change builds its own compiler; `plan.py`
calls it). That is `rattle/compiler`, `library`, `bazel`, `bootstrap`, `reference`, `logic`, `antt` (the Bazel package),
`third_party` and `rattle/bootstrap.sh`; `x86-model/`, which `steps.sh` reads; and `antt/`, because stage 0 builds it, the image links its crates and
its libraries are hashed into the compiler. Of `antt/` these are left out, because no Cargo target of the linked crates compiles
them: `docs`, `editors`, `bench`, `fixtures`, `mathlib`, `tools` (but not `tools/cfg` and `tools/workspace`, which
the build reads), the top-level documents, and the `tests`, `examples` and `benches` of a crate or kernel. Both `third_party`
folders (`rattle/third_party`, `antt/third_party`) are inputs, whole, although most of what is in them is not compiled: many sources
of the compiler are symlinks into them, and the blob of a link is only its target's path, so a link to a folder that the rule left out
would hide an edit of the target. A few builds more than needed is the price. Three tests keep the rule true. One reads
`bootstrap.sh` and `steps.sh` and fails when one names a folder that is not an input. One walks the tree in git, resolves every
symlink under an input (chains too) and fails when a target is not an input itself. One reads every non-test Rust source of antt
and fails on any `include_str!`, `include_bytes!`, `include!` or `#[path]` whose target is not an input, and on every form it cannot
read (a path that is computed, for instance); a file that only a `#[cfg(test)]` module mounts is skipped.

A change that touches an input builds its own compiler (`rattle-compiler`, 35 to 48 minutes on a runner, beside the shards,
once per push), and the plan says so in its summary. For `antt/` that is many pull requests; it is what keeps a fix to the
checker from being judged by a compiler that does not have it.

`python3 tools/ci/compiler.py key` prints the cache key, the seed's sum and the stamp. A push to `main` runs `compiler.yml`, which
asks the cache for that key and builds and stores the compiler only if it is not there (a push that changes none of those files
finds it, so that run takes a minute). A pull request's job `rattle-stamp` computes the key of the base's tip and looks it up,
nothing more. Three cases, and the first line of the job summary says which:

| Case | What the run does |
|---|---|
| fresh: an entry under the exact key | the tests and proofs restore it by that key |
| stale: only entries of other trees, for instance main has moved on and `compiler.yml` has not finished | `rattle-compiler` builds one in this run, and the tests use that artifact |
| seed only: no compiler of main yet | the same: built in this run |

The tests never take "the newest compiler of main": a restore with `compiler-key` has no `restore-keys`, and a miss stops the
job. Only `rattle-select`, which asks Bazel questions and runs no test, still takes the newest one. A change that touches those
trees builds its own compiler in every case. The cache is dropped after seven days without a read, and a push to `main` that
finds its compiler reads it again; `workflow_dispatch` on `compiler.yml` rebuilds after an eviction.

No source is a proof: the compiler is not verified, like every build of it. The pin is read from the base of a change, so a
pull request cannot name a compiler of its own for its own run. A download whose sha256 differs from the pin is refused.

**The pin.** `tools/ci/compiler.json` names release `v0.1.0-preview.1`: the archive `rattle-x86_64-linux.tar.gz` (643 MB, `sha256`)
and the compiler inside it (`binary_sha256`), built from the sources of `main` at 57318d650 in `rattle/compiler`, `rattle/library`
and `rattle/bootstrap`. A run needs only the one file of 112 MB, so a run on `main` keeps it under the key `rattle-seed-BINARY_SHA256`
(the nightly `compiler` job saves it, a pull request only restores it); a file taken from that cache is used only if its own
sha256 is the pinned one, and a download is checked twice, the archive and the compiler in it. With the pin empty, the plan does
not require the Rattle jobs, says `NOT RUN` in its summary and in `ci-ok`'s, and the nightly run says so on its first line;
`python3 tools/ci/compiler.py status` says which state a checkout is in.

A compiler can build only a tree whose language it knows. A change that adds a language feature the cached compiler does not have
cannot be built by it: `rattle-compiler` then tries the seed, and if that fails too, the change needs a newer seed first.

## BuildBuddy: the same targets on remote machines, off until a switch is turned

A pull request like the rollup needs about 53 minutes until the compiler is built, and then 28 jobs of 30 to 60 minutes for the
tests and proofs. BuildBuddy's remote executors ran `//compiler:proved` (307 tests) in 16 minutes from a 4-CPU client, so the
job `rattle-remote` of ci.yml runs the targets that `rattle-select` found on them. It is **off**: it runs only when the repository
variable `BUILDBUDDY` is `on` (every pull request from this repository) or the number of one pull request, and the secret `BUILDBUDDY_API_KEY` exists (the command is at the end of this section).

**When it runs.** For a pull request from this repository, after `rattle-select`, `rattle-stamp` and, when the change needs its own
compiler, `rattle-compiler`. A fork's pull request gets no secret from GitHub and keeps today's jobs. A draft, the merge queue,
a push to main and the nightly run do not use it: the nightly run (below) judges `main` again on GitHub's own runners with no
remote cache, and a release is proved on machines that we run.

**What it replaces.** Only the shards of `rattle-tests` and `rattle-proofs` (up to 28 jobs). The compiler is still built by
`rattle-compiler` (the bootstrap) when the change needs one, or is main's from the cache: the job takes the compiler that the
shards would have used, so the tests judge the compiler of the change, not preview 2's. The job runs on a runner like the shards
and takes the compiler the way they do; only its last step, the Bazel client, runs in the image of the remote machines
(`docker run`, pinned by digest). A job container would not find main's compiler: the cache keys an entry by its path and its
compression tool, the image has no `zstd`, and paths differ inside a container. Whether Bazel on BuildBuddy could build
the compiler as well was measured on two trees, from a 4-CPU client, with the preview 2 compiler as the given one:

| tree | `//compiler/cli/rattle:rattle` built by the given compiler | built again by that result |
|---|---|---|
| main at `bc4574bdf` | 976 s on an empty cache, exit 0 | 645 s, exit 0, **the same bytes** |
| the rollup (#365) | 646 s, then exit 1: `rattle theorem` got `--then-typing`, which the older compiler does not know | not reached |

So where the given compiler knows every option that the tree's rules use, Bazel builds the compiler remotely in about a quarter of
an hour and the second build reproduces the first byte for byte (what stages 4 and 5 of the bootstrap compare). Where a change adds
an option and uses it in the same tree, which is what the rollup does, only the bootstrap can build it, and a try would cost
11 minutes before it fails. The bootstrap therefore stays on GitHub; moving it to BuildBuddy is a separate change that needs
a rule that decides which of the two a change needs.

**How it says yes.** `tools/ci/remote.py` calls Bazel once for all targets of the selection (the ones that did not fit a shard
as well) and writes `outcome=pass` only for exit status 0. `failed`, `unavailable` (a refusal, a limit, a missing key, a
machine that is gone, or Bazel's own warning about the remote service: with a key that BuildBuddy refuses, Bazel measured exit 0 after running on the client), `timeout` and `skipped` (a selection that reaches another workspace, had errors or holds a test that needs the source tree) all say no. The job
never fails by itself (`continue-on-error`), so a dead run cannot hide the jobs below. `rattle-tests` and `rattle-proofs` run
unless the run succeeded **and** said `pass`; `ci-ok` excuses them being skipped only then (`gate.py`, `remote_passed`). Nothing
else is excused: not the compiler job, not any other job, not a pass without a count of targets. If BuildBuddy is down, over its
limit or refuses the key, the answer is `unavailable` and the shards run as today, so a run is slower by the time that the
attempt took, never green by accident. The planted bugs in the block of `controls.py` that is headed BuildBuddy guard this.

**Tests that need the source tree.** A remote machine has a target's declared inputs and nothing else. A test that walks the tree
when it runs would check a part of it there and pass, and `ci-ok` would accept that. `//compiler/syntax/tests/roundtrip`, which
parses every `.rt` and `.rs` file of `rattle/` outside folders named `build`, is such a test: 8,823 files with the checkout, 1,009 with its declared inputs.
`remote.py` names it in `NEEDS_TREE` and answers `skipped` for every selection that reaches it, so the shards on GitHub run all of
that change. The test itself now fails when one file of each part of the tree is not among those it found. A new test of this kind
has to be added to the list; to find one, run the tests once as the shards do and once with
`--experimental_use_hermetic_linux_sandbox` (only declared inputs) and compare what they print.

**The key.** It is in the environment of one step, handed to the client's container by name (`--env BUILDBUDDY_API_KEY`), and
reaches Bazel through a credential helper (`tools/ci/buildbuddy-helper`), not through `--remote_header`: Bazel writes every header
into the build event files and into `java.log` of the output base. `remote.py` refuses `--build_event*`, `--bes_*`,
`--execution_log*` and any header flag, passes no results page, removes `java.log*` when it ends and counts the run as failed when
the key is found in any file of the output base. It does this after a timeout as well: Bazel's server is shut down with a time of its
own, and the folders are searched on disk. A run whose cleanup can't be confirmed is not a `pass`. `workflow_rules.py` keeps the one exception to "no secret in a pull request's
workflow": the job `rattle-remote` of ci.yml, with `github.event_name == 'pull_request'`,
`github.event.pull_request.head.repo.full_name == github.repository` and
`contains(format(',on,{0},', github.event.pull_request.number), format(',{0},', vars.BUILDBUDDY))` as terms of its `if:` and one
`env:` line that reads the secret. A pull request from this repository runs the workflow file of its own merge commit, so its
author can change that job: anyone with write access can read this key, as they can read every secret of the repository.

**No verdict from a cache.** The job doesn't rely on what the key may do or on what a cache holds. A pass rests on actions that ran for
this call:

| What `remote.py` passes | What it does |
|---|---|
| `--noremote_accept_cached` | Bazel does not look into the action cache, and tells the server with each action to run it (`skip_cache_lookup`). This covers tests, proofs and every action that builds their inputs, the compiler's own steps included |
| `--modify_execution_info=.*=+no-remote-cache` | Every action is marked `do_not_cache`. BuildBuddy otherwise merges identical actions that are running at the same time, so that one call gets the answer of an execution that another one started. It neither merges nor stores a marked action |
| `--disk_cache=`, `--noexperimental_remote_repo_contents_cache` | No result from a folder, and no repository rule answered by the remote cache |
| `--remote_instance_name=pr-NUMBER-` and 128 random bits | A cache name that no earlier run used, in case one of the above is ever not enough |

`test_workflow_rules.py` fails when one of the first three is dropped, `test_remote.py` when the name repeats, and `remote.py`
does not call a run a pass when Bazel reports a cache hit all the same. The controls plant each. The price: nothing is shared
between runs, so every push runs every target that it reaches, and builds what they need, from nothing.

**What stays possible.**

| Who | What they could still do |
|---|---|
| BuildBuddy, or somebody who controls their service | answer anything. A `pass` is their word; we do not check it. `BUILDBUDDY_COMPARE=on` shows both answers side by side |
| somebody who has the key | use up our quota; run programs of their own on the executors that also run ours. That one action cannot reach into another is BuildBuddy's isolation, which we have not tested. Whatever else the key is allowed to do in our BuildBuddy organization, they can do too: its permissions are not checked here |
| somebody with write access | edit `ci.yml` or `tools/ci` in their branch and make its run say anything, as before this change. `.github/` and `tools/` need the review of `@rattle-foundation/core` |
| somebody who changes an rc file or a target of the workspace | change what a test runs, as they can for the shards on GitHub. An rc file can also speak to the remote run alone (`test:buildbuddy ...`), which the shards would not show: a review has to see it |

What still catches a false pass after a merge: the nightly run (below), which runs every test and proof of `main` on GitHub's own
runners with no remote cache, at the latest the night after (it runs only when `main` changed since its last green night), and the
full proof run on our own machine before each release.

**Limits and price.** The free plan allows 80 Linux cores and 100 GB of cache transfer a month and sets no hard stop (BuildBuddy
says it will get in touch). The trial used about 0.3 GB of transfer for a run of all 4,494 tests and 17.6 core-hours of executor time;
`//compiler:proved` alone was 5,733 core-seconds and about 0.8 GB up. After the plan's limits the service answers with a refusal, which is `unavailable`: the shards run
on GitHub as before. Nothing is bought automatically. Those numbers are from single runs; with no cache every run costs as much
as a first one.

**Switch.** The repository variable `BUILDBUDDY` is the one word. Unset, empty or anything else: off. `on`: every pull request from this
repository. A pull request's number (`398`): that one only. The second variable `BUILDBUDDY_COMPARE=on` makes `rattle-tests` and
`rattle-proofs` run as today even after a pass, so that both answers can be compared; it changes nothing else.
`tools/ci/compare_remote.py run.log` (the log of `gh run view RUN --log`) lists, per target, what only one side ran and where the
verdicts differ.
Off: `gh variable delete BUILDBUDDY --repo rattle-foundation/rattle` (the secret can stay; no job reads it then).

**Who can read the key.** Everybody with write access to the repository (see "The key" above), and anybody the key is
given to. Fork pull requests get no secret. Off: `gh variable delete BUILDBUDDY --repo rattle-foundation/rattle`; to remove the key
as well, `gh secret delete BUILDBUDDY_API_KEY --repo rattle-foundation/rattle` and revoke it at BuildBuddy.

## What a hosted runner has, and what that decides

For a public repository a standard Linux runner has 4 CPUs, 16 GB of memory and a disk that the documentation puts at 14 GB (the runner of the night of 23 December had 145 GB, 89 GB of it free, and 108 GB free after the cleaning below), a job may run 6 hours, 20 jobs run at
once on the free plan, a matrix has at most 256 entries, and the cache holds 10 GB (entries unused for 7 days are dropped)
(GitHub's runner and limits pages, 22 December 2026). The full Bazel run needs 12 CPUs, 100 GB of disk and about 135 minutes on
12 CPUs (`rattle/README.md`). So: the targets a pull request reaches are cut into at most 16 shards of about 45 minutes of
work (`--budget 2700 --max-shards 16` in `ci.yml`) for the tests and 16 for the proofs; the night cuts shards of 90 minutes, at most ten; what does not fit is listed in the summary as `NOT RUN here` and left to the nightly
run (`tools/ci/bazel_select.py`, timings in `tools/ci/bazel_timings.json`). Nothing is dropped without being named.

### Proofs within the disk of a runner

One full Bazel proof run writes about 81 GB (the build machine's number). A runner has 89 GB free when it starts (measured, 23 December; the documentation says 14 GB, so the step does not rely on it) and
more once `.github/actions/bazel` has removed what is preinstalled (.NET, Android, GHC, CodeQL; it prints `df` before and after).
A shard with 30 GB or more free runs its targets in one call; on a smaller disk it does not run its targets in one call: `bazel_select.py run` takes one package after the other,
prints how much each wrote and how much is free, and runs `bazel clean` when less than 6 GB are free (with more room one call is
faster, since each call costs seconds to start). The next package then builds what it needs again, which
costs time and not correctness. What is known and what is not:

| Measured, 4 CPUs and 16 GB in a container, tree of `57318d650`, the pinned seed | Time | On disk |
|---|---|---|
| the compiler built with `bootstrap.sh` (older tree, matching seed) | 40 min | 2.9 GB |
| `bazel build //library/core` | 6 min | 8.1 GB with Bazel's state |
| tests, shard 1 of 6 (80 targets, all passed) | 31 min | 11.6 GB (tree, build folder, Bazel's state) |
| proofs, shard 1 of 6 (20 targets, all passed) | 45 min | 11.1 GB more |
| `select --all` (Bazel queries over the whole workspace) | 97 s | |
| the pinned seed: first download, and from the kept file | 34 s, 1 s | 112 MB kept |

The container shared its disk with other work, so the sizes are what `du` says about the tree and Bazel's state, not what the free-space
counter did. A shard of either kind therefore fits the disk of a runner once the preinstalled toolchains are removed, and both
kinds in one runner (23 GB) would not fit 14 GB: that is why tests and proofs are separate jobs.

The other shards are not measured: the first runs print `wrote N GB` for every package, and that is the table to put here and in
`tools/ci/bazel_timings.json`. A package that alone needs more than the runner has fails with Bazel's out-of-disk message,
and the summary then names it; it is not counted as passed. On a pull request, a package that does not fit is listed in the
summary as `NOT RUN here`. The ways not taken: `--remote_download_minimal` (there is no remote), a capped `--disk_cache` (it holds
the same outputs once more), and `cargo rattle prove` without Bazel (not a path the repository has yet).

### Measured on GitHub runners

Night run 51218570719 (23 December 2026, on the branch of the first pull request, with a compiler of an earlier run) and `ci.yml` by
hand on the same branch (run 51223177244, everything selected):

| What | Time | Disk |
|---|---|---|
| the compiler built from the tree (`rattle-compiler`) | 34 min (a cold cache: 48 min in the night) | |
| `select --all` (all three workspaces, one without a lock file) | 2 min | |
| tests, a shard of 552 targets (the night: 8 shards) | 44 to 61 min; one shard 140 min | 11 to 27 GB written |
| tests, a shard of 156 targets (`ci.yml`: 16 shards) | 20 to 33 min | 11 GB |
| proofs of `rattle`, a shard of about 103 targets (3 shards) | 72, 134, 146 min | 55, 74, 79 GB written; 28 GB left of 108 |
| proofs of `stack/http` and `stack/crypto` (2 shards, built, not tested) | 12 min each | |
| Lean: x86; ptx, arm64 and win | 6 min; 1 min each | |

Pull request 240, run 51236800267 (`ci.yml`, 16 proof shards of 19 or 20 targets, limit 120 minutes):

| Shard | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| minutes | 34 | 33 | 66 | 31 | 38 | 25 | 25 | 51 | 29 | 36 | 36 | 42 | 32 | 96 | 41 | stopped at 120 |

The 14 shards without a verdict test took 25 to 66 minutes, 39 on average for 19 or 20 targets: **about 120 seconds a proof, set-up
included**. Shard 14 held `//compiler/cli/bootstrap:bootstrap_verdict_test` (96 minutes), shard 16 held
`//compiler/cli/rattle:rattle_verdict_test` (stopped at the limit with no failed target). Such a test needs the proofs of the whole
compiler, and a shard starts without the results of the others, so it costs the whole closure again; in the night the same target
sat in a shard of 102 proofs that took 134 minutes.

**Which weights are measured and which are scaled.** GitHub gives the time of a job, not of a target: a test line says
`PASSED in 0.0s` because the proof is checked in the build, and the build prints no time per target. So every weight in
`bazel_timings.json` comes from the time of whole shards, and it falls when a shard holds more targets (the closures are shared
inside a shard): a proof costs 120 seconds in a shard of 19, 56 to 114 in a shard of 77 to 102; a test 8 to 12 seconds in a shard of
156, 4.3 to 7 in a shard of about 450 (the by-hand run 51258369794 of this change, 10 shards: 32, 36, 40, 41, 42, 47, 51, 52 and 54 minutes for the nine that finished; the tenth was cancelled after more than 55; the red one failed only on `//compiler/cli/tests/recursion:rattle_test`, a known red of `main`) and 5 to 6.6 in a shard of 552. The defaults (100 seconds a proof, 4 a test) are scaled to the shard sizes that a pull request
cuts and are not a measurement of one target; `packages` stays empty. `targets` has the 49 slowest tests with times of their own,
from the machine that builds the releases, so that they go to different shards: four of them met in one shard of pull request 424,
which then ran into its limit of 120 minutes. A profile of another run, on a larger machine
shared with other work, gives the own time of each theorem check (the longest: 651, 603, 368 and 334 seconds), but five theorems were
red there, so it has no verdict test, and its seconds are inflated by the sharing: it was not used for weights.

**Heavy proofs.** What costs is a verdict: it needs the theorems of everything below it, where a theorem test asks for the theorem
of one crate. The package graph alone does not tell them apart: `driver_tests_test` reaches as many packages as
`bootstrap_verdict_test` (277), `cli_test` 276 and `lemmas_test` 320, and shards 7, 4 and 13 of pull request 240 that held them
took 25, 31 and 31 minutes; shard 14 with `bootstrap_verdict_test` took 96 and shard 16 with `rattle_verdict_test` was stopped at
120. So `select` takes as candidates the targets of the rule `_verdict_test` (`kind("_verdict_test rule", ...)`) and what
`reach.built_not_tested` returns (`//compiler:verdicts`), asks Bazel once for the dependency graph of the selected proofs
(`--output=graph --nograph:factored`, nothing is built; a failing or empty answer stops the run instead of meaning "nothing is
heavy"), and counts the packages that each candidate reaches. A candidate that reaches at least a third of all the packages the
selection reaches, and at least 50 (`HEAVY_SHARE`, `HEAVY_MIN_PACKAGES`), is **heavy: all of them are one shard of their own, first
in the list, with a limit of 300 minutes** (150 expected, the night's shard of 102 proofs with one of them took 134). On a full run
that should be `bootstrap`, `rattle`, `verified` and `//compiler:verdicts`; the summary names the ones it found, so look there
when a run is slow. They are found by the kind of rule and by what they depend on, never by name, so a new verdict lands there
without anyone listing it. Not yet seen on GitHub: the first run with this rule.

A profile of another run (on a larger machine, shared with other work, five theorems red) cannot show the cost of the big verdicts
either: it has no verdict action of `rattle`, `bootstrap` or `verified`, only small ones (25 to 65 seconds of own time each) because it
counted every theorem once, from a warm cache. What stands out there are single theorem checks (`proof_terms` 651 seconds,
`simplify` 603, `core` 368, `std` 334). Both fit: a verdict's own action is short, and what a cold shard pays is the theorems below
it.

**A shard says when it is late.** `run` writes a build event file and, at 80 percent of the limit of the shard (the matrix gives
`limit`), adds to the job summary which targets have a result and which are left. A shard stopped at its limit then shows what was
missing, instead of "which of the 19 were done" being unknowable from the log.

The proofs of a pull request no longer wait for its tests: a shard that needs hours should start at once, and red tests hid
nothing before either.

A runner of this plan had a disk of 145 GB with 89 GB free at the start and 108 GB after the cleaning, not the 14 GB of the
documentation, so a shard runs in one call and `bazel clean` between packages was never needed. The estimate that these numbers
replace was 211 minutes for a test shard (it is now about 50) and 231 for a proof shard (it is now 72 to 146). The two red tests of
that night, `//compiler/backend/tests:steps_test` and `//compiler/cli/tests/recursion:rattle_test`, were red on `main` itself.

A whole night is about 900 runner minutes (without the compiler job). The first night took 13 shards at once and 2 hours
30 minutes on the clock; the plan has 20 jobs at once, so a pull request that was opened meanwhile waited for slots.

- **The scheduled night (02:23 UTC) always runs.** It takes at most 8 of the 20 jobs (`max-parallel: 4` for the tests and 4 for
  the proofs, shards of 90 minutes), and 4 more while the planted bugs of `stack/` run (`stack-controls`, `max-parallel: 4`, 14 parts
  of about 9 minutes, so about 125 runner minutes more), so pull requests keep at least 8, and at least 12 outside that hour. Estimate, not measured: 900 runner minutes at 8 at a time
  is about two hours, plus the compiler (35 to 48 minutes) and the selection, so it should be through by about 06:00 UTC, well
  before the morning.
- **A night started by hand looks first.** The job `changed` asks `lanes.py busy` whether a pull request that changes `rattle/`
  or `antt/` has a run that is queued or going (or a run that names no pull request, or whether GitHub does not answer; a run of the job with only
  `actions: read` and `contents: read` read the files of a pull request, so no more permission is asked for). If so, the night does not start, the summary says so, and the run
  ends **red on purpose**. A green run would count as the night of this commit, and the scheduled night would find it and skip.
  Start it again when the pull requests are through.

What each way of starting does (the steps of the job `changed` run with bash and a fake `gh` in
`tools/ci/test_night.py`, class `Chain`, so this table is tested; change one and the other):

| Start | A pull request that touches `rattle/` runs | Colour of the run | `changed` output | `report` (the issue) | What the next scheduled night sees |
|---|---|---|---|---|---|
| by hand | yes | **red** (step `busy` stops the job) | none | does not start: no issue | no green run for this commit: it runs |
| by hand | no | green when the night is | `true` | starts, reports the real result | this commit is checked: it says "not changed" |
| scheduled | yes | green when the night is | `true` | starts, reports the real result | as above |
| scheduled, main unchanged since the last green night | either | green (every other job is skipped) | `false` | does not start | still "not changed" |

The step `busy` stands **before** `ask`. The runner reads the outputs of a job that failed too, so if `ask` had written
`changed=true` first, a night that waits would start `report` and open the issue "CI lane red: nightly".

## Renewing the seed

The seed in `tools/ci/compiler.json` is one release asset of this repository. It is renewed by a pull request that a code owner
reviews, when a change to the language (a new lang item, a new attribute) needs a compiler that knows it, and at the latest
when the pinned release is older than the language of `main` (`rattle-compiler` then fails with `unknown lang item` and says so).
Before the sum is written, whoever renews it runs `./bootstrap.sh NEWSEED` and `./bootstrap.sh OLDSEED` on the same commit and
compares the two compilers byte for byte; if they differ, the pull request says why and the owner decides. The pull request
changes only `compiler.json`, so that the diff is the address and the sum. A seed is never taken from a cache or from a pull
request run.

## The Windows package

A workflow that runs by hand and once a week on `main`, not on a pull request (it tests a commit, not a change, and the queue of pull requests is full). It has `permissions: {}` at the top, `contents: read` in each job, no secret, and a test job that plants faults, so that a test that can no longer fail is seen. `tools/ci/test_windows_package_workflow.py` keeps this shape, and `tools/ci/controls.py` plants a bug against each part of it.

**`windows-package.yml` builds `rattle-x86_64-windows.zip` from the tree and uses it.** It is four jobs in a chain, because the compiler is written in
Rattle and has a Rust half for Windows ([`rattle/docs/windows.md`](../rattle/docs/windows.md)):

| Job | Runs on | What it does | Measured, 4 CPUs and 16 GB |
|---|---|---|---|
| `compiler` | `ubuntu-24.04` | builds the compiler as `rattle-compiler` does (`.github/actions/compiler`), writes the shims and the sources that the DLL is built from (symlinks resolved, so nothing is checked out on Windows), and hands `windows.sh` what it reads of the build | the compiler 37 min from the preview 2 compiler, 9.6 GB of memory at most (stages 4 and 5 equal); the shims 5 s; the hand-over 197 MB |
| `host` | `windows-2025` | `build.ps1` builds `rattle_host.dll` and checks it against the shims; `rustc` builds the launcher `cargo-rattle.exe` | 19 min on 4 of the processors of a loaded Windows Server 2025 |
| `package` | `ubuntu-24.04` | `bootstrap/windows.sh` cross-builds `rattle.exe` and the library, `.github/scripts/windows_package.py` lays out the package, zips it and checks its layout and sums | `windows.sh` 31 s, 2.7 GB of memory; the zip is 51 MB |
| `test` | `windows-2025` | `.github/scripts/windows_package_test.ps1` unpacks the zip as a person would: the sums, `rattle.exe --version`, `rattle/tests/windows/build` (the eight first programs at `--baseline` and `-O3`), `cargo-rattle new`, `run` and `build --release`, a program with an error that must be refused, and then three planted faults that the test must refuse | 2.8 min |

The zip and its sha256 are an artifact of the run (30 days). It is a build of one commit for testing: it has no `rattle_format.exe` and no licenses of the
Rust crates that are linked in, and its `BUILD-INFO.md` names the run. It is not a release and nothing publishes it: a release package is made and published by the
maintainers. Signing the zip, and a release page that takes its Windows file from a run, need a package that GitHub builds, and this is the first step to one.

## The nightly run, and the lanes that run by themselves

`nightly.yml` runs on `main` once a night, only if `main` changed since its last green run: the compiler built from the tree
(and stored in the cache), every test of Rattle in shards of about 90 minutes, and every Lean model. The proofs run too, a
package at a time (below). `platforms.yml`
(AnTT on Linux arm64, macOS and Windows) and `stack-cloud.yml` (the notes container on x86-64 and arm64) run nightly in the same way, and on
a pull request only if it changes their own files. A red lane that counts opens or updates one issue, titled `CI lane red: NAME`,
with the label `ci-red`; the run that is green again closes it (`tools/ci/lanes.py`). The Windows lanes of `platforms.yml` are
experimental and open no issue. The job that writes issues has `issues: write` and nothing else, and does not run for a pull request.

The job `unproved` of the night builds each test program as `rattle build --unproved` does, which no Bazel test does: once with the
checks at run time and once with `--unchecked` (`rattle/tests/unproved/both_modes.py`). A program that compiles without the checks has to compile
with them, and has to end the same. What it can't build that way (foreign code, generated sources) is counted in the summary with the reason.
By hand it takes a compiler and the folder that `rattle/bootstrap/release/make-std.sh` fills.

What the nightly run does not check (and where it is checked) is in the summary of each run, never silently left out.

## `cargo-rattle prove` from the download

A workflow that runs by hand and once a week on `main`, not on a pull request (it tests what was published, not a change). It has `permissions: {}` at the top, `contents: read` in its job, no secret, and a step that plants a fault for each of the three packages, so that a check that can no longer fail is seen. `tools/ci/test_prove_package_workflow.py` keeps this shape, and `tools/ci/controls.py` plants a bug against each part of it.

**`prove-package.yml` runs `cargo-rattle prove` from the published Linux package, with no checkout.** One job on `ubuntu-24.04` takes the newest published release that holds
a Linux package, checks the download against the release's `SHA256SUMS` and against the digest that GitHub holds for the asset, unpacks it, and runs
`cargo-rattle prove` from an empty folder with only the system's folders on the path and an empty home, on three packages that `cargo-rattle new --lib` makes:
the template (must be proved, exit status 0), the template with a contract that its code does not keep (must be refused with status 101, with the goal named),
and the template with an answer `double-returns known = ?` (must be refused with status 101, with the hole named). Three planted faults (the true package gets the
false contract, the false one keeps the true contract, the hole is not written) must each make the check fail. Measured on the preview 2 package, 4 CPUs and 16 GB:
download and unpacking 29 s (311 MB), the three runs 4.5, 5.5 and 4.8 s. A new release can reword a message that the check looks for; then the run is
red, and that is what it is for.

## Shared steps

The steps that every job repeated are composite actions in `.github/actions/`: `setup` (Python, the pinned Rust toolchain,
the cache that only `main` writes), `bazel` (pinned Bazel, a compiler), `compiler` (builds it) and `lean` (the pinned Lean
release). `workflow_rules.py` reads them as well: pins, `persist-credentials`, no input inside a script, a `shell:` on every step.

## What a job checks out

A full checkout writes some 63,000 files (890 MB on disk; `antt/mathlib` is 45% of it), and a job that needs one folder
waits for all of them. So a job that reads a small, known part of the repository names it under `sparse-checkout:`;
git then fetches only those files. A job that walks the whole tree (`stage1-repo`, `stage1-scripts`), runs Bazel or AnTT
over most of it, or runs `tools/ci/plan.py` (it searches the build files and reads every symlink, and with a file missing it
would select too little and say nothing) checks out everything. When a step starts to read another folder, add the folder
to the list. A missing file fails the step, unless a tool skips what it does not find: the list of `stack-tests` names the one case.

## Which tools judge a pull request, and what may not be skipped

The planner, the gate and the Bazel tools are taken from the tip of the branch the pull request aims at (`base.ref`), not from
`base.sha` of the event: that is the tip when the pull request was opened, and a pull request that is a day old would be judged
by tools without everything that was merged since (pull request 191 ran with the plan of before the Bazel jobs, and all of its
`rattle-*` jobs were skipped, though it changed 66 files of the compiler). The changed files are the diff to the first parent
of the merge commit that GitHub checks out.

`rattle/MODULE.bazel`, its lock file, `.bazelrc`, `.bazelversion` and `rattle/third_party/` select every test and proof, but they
use the compiler that `main` built: `bootstrap.sh` does not call Bazel, so they cannot change the compiler.

The plan job resolves that tip once and gives it out as `tools_sha`. Every later job that needs the tools, and the gate, check out
exactly that commit, so a merge into `main` during a run cannot give the plan and the gate two different versions of the rules.
The gate also lists the keys of the plan that the workflow reads (`PLAN_KEYS` in `gate.py`; a test keeps the list equal to what
`plan.py` writes and to what `ci.yml` reads) and is red when the plan lacks one: a plan from another version of the planner is
never read as "nothing is required".
The gate also stops when the plan job could not name the commit of the tools (`tools_sha` empty): the job fails before it hands
out an empty value, and `ci-ok` itself falls back to the base branch, never to the change's own checkout. When `rattle-select` is
required, its count of left-out targets (`not_run`) must be a number; a missing one is red, not 0.

Tests and proofs are two jobs that always start, each with at least one shard. A change that reaches only proofs gets an empty
test shard that passes by saying so; a change that reaches only tests the same for the proofs. A skipped one is red in `ci-ok`.

A change under `rattle/compiler`, `rattle/library`, `rattle/bazel`, `rattle/bootstrap`, `rattle/reference` or `rattle/bootstrap.sh`
requires the job `rattle-compiler`: the compiler is built from the change, and the tests and proofs use that one. `ci-ok` is red
when that job was skipped, and red when targets that the change reaches did not fit the shards (`rattle-select` says how many):
it never says yes to a check that did not run. With the measured times the shards of a pull request (45 minutes, 16 of each
kind) hold everything.

## What `ci-ok` does not check

`not_run` in the plan, printed by the summary and by `ci-ok`, names what a change reaches and no job runs: Rattle's proofs when no
compiler is pinned, everything of Rattle and the Lean models in the merge queue, and the proofs that a change to `antt/` or
`x86-model/` reaches (`tools/proofs/reach.py` says every proof) or that a change to any file of `stack/http` or `stack/crypto`
reaches (the proofs of that workspace: every file belongs to one of its Bazel packages). A run of all of them is the nightly run's.
A night that was started for a commit and ran no job of Rattle's while a compiler is pinned is red, and so is its run.
The `stack/` jobs build with the `rustc` that the runner image carries, not with a pinned release: `stack/` has no toolchain file,
and the version that builds it cleanly is not recorded anywhere yet. A new Rust release can therefore turn a `stack/` job red
without a change here. Each job prints `rustc --version` first, so the log says which one it was. Pinning it is one
`rustup toolchain install` line and an environment variable once a version is chosen on purpose.

## Who approves

The ruleset asks for a pull request, the required checks (`ci-ok`, `description`, `contracts`), no deletion, no force push and the merge queue. It does not say who approves: that is in GOVERNANCE.md, and the approval settings of the ruleset are off. Enforcing it for the trusted paths is the open step: a small change of its own after the governance change, because `CODEOWNERS` has to lose its `*` line first; then `require_code_owner_review` can be turned on in `rulesets/main.json`.

## Settings on GitHub

The settings that cannot live in a file are `.github/rulesets/*.json` and the commands below, which a repository
administrator runs once (replace OWNER/REPO):

    gh api -X PUT repos/OWNER/REPO/actions/permissions -F enabled=true -f allowed_actions=selected -F sha_pinning_required=true
    gh api -X PUT repos/OWNER/REPO/actions/permissions/selected-actions -F github_owned_allowed=true -F verified_allowed=false \
      -f 'patterns_allowed[]=Swatinem/rust-cache@*' -f 'patterns_allowed[]=zizmorcore/zizmor-action@*'
    gh api -X PUT repos/OWNER/REPO/actions/permissions/workflow -f default_workflow_permissions=read -F can_approve_pull_request_reviews=false
    gh api -X PUT repos/OWNER/REPO/actions/permissions/fork-pr-contributor-approval -f approval_policy=all_external_contributors
    gh api -X POST repos/OWNER/REPO/rulesets --input .github/rulesets/main.json
    gh api -X POST repos/OWNER/REPO/rulesets --input .github/rulesets/tags.json

### What the ruleset has to require

Three checks, by name: `ci-ok`, `description` and `contracts` (`.github/rulesets/main.json` says so; `contracts` shows what a change took from our own proofs and fails when it did not say so, and it reports in the merge queue at once), and the merge queue, because `landing`
(`devloop.sh --landing`) is a job of the merge queue only and `ci-ok` is red for a merge group in which `landing` did not
succeed (`tools/ci/plan.py` lists it as required for `merge_group`). The compiler's proofs (`rattle-compiler`, `rattle-tests`,
`rattle-proofs`) and the Lean models are required by `ci-ok` as well, once a compiler is pinned: no further name has to be
listed. Without the merge queue, `ci-ok` on a pull request is all that stands between a change and `main`. The file is what the ruleset should be: the ruleset on GitHub is set by an administrator, and a change to the file takes effect when it is applied there (on 25 December 2026 GitHub's ruleset had no merge queue and asked for `ci-ok` and `description` only).

## Nights on free runners

GitHub's standard runners cost nothing for a public repository, so what can be cut into small pieces runs there at night, and the build machine keeps its cores for the large proofs. What GitHub says (docs.github.com, 23 December 2026):

| Runner | CPUs | Memory | Disk | Label |
|---|---|---|---|---|
| Linux x86-64 | 4 | 16 GB | 14 GB | `ubuntu-latest`, `ubuntu-24.04` |
| Linux arm64 | 4 | 16 GB | 14 GB | `ubuntu-24.04-arm` |
| Windows x86-64 | 4 | 16 GB | 14 GB | `windows-latest` |
| Windows arm64 | 4 | 16 GB | 14 GB | `windows-11-arm` |
| macOS Intel | 4 | 14 GB | 14 GB | `macos-15-intel` |
| macOS arm64 | 3 | 7 GB | 14 GB | `macos-latest` |

A job may run 6 hours. An organization on the Team plan may run 60 jobs at once, of which 5 on macOS; a free one 20, a Pro one 40. One run may have 256 matrix jobs. The terms allow Actions "to develop and test your application(s)" and forbid, among other things, cryptomining, use as a content network or remote desktop, a service built on Actions, and "any other activity unrelated to the production, testing, deployment, or publication of the software project" of the repository (GitHub Terms for Additional Products and Features). Testing this project's own compiler and the packages that people write for it is what these nights do; they run nothing else.

| Workflow | When | Jobs | What |
|---|---|---|---|
| `nightly-fuzz.yml` | every night, 01:23 UTC (02:23 in Berlin in winter, 03:23 in summer), and by hand | 12 on Linux, 3 on Windows, 50 minutes of work each | `tools/fuzz` against rustc with the newest published release; plain and -O3 builds, one program in eight also -O3 --whole-program |
| `nightly-packages.yml` | Sunday 00:41 UTC, and by hand | 1 to fetch, 20 to check, build and prove, 1 to report | every newest package of the public index |

**Fuzz.** The date picks the programs: shard `i` of a night starts at seed `(days since 2026-01-01 * 15 + i) * 100000`, so no night and no shard repeats another's programs, and the same date and shard give the same programs (`python3 tools/ci/free_night.py seeds --date YYYY-MM-DD` lists the first seed of each; a hand start takes a `date` to repeat a night). A shard builds chunks of 8 seeds with `tools/fuzz/run.py`, every fourth with `-O3`, until 50 minutes are used, and writes how many it compared. A difference or a compiler crash makes the shard and the run red and is named in the summary with the range of its seeds. The program is not kept as an artifact and the log does not show it: a difference in a build with proofs may be a fault of the proof checker, and those are handled privately first (`SECURITY.md`); whoever maintains the night makes the program again at home from the seed. A program that rustc itself refuses is a fault of the generator: it is listed with its seed in the summary and is not red. The summary of the run says how many programs and builds were compared.

**Packages.** One job fetches `search.json` and each package file and archive once, with a pause of a second between requests and the client name `rattle-crater/1` (`tools/packages/crater.py fetch`), and hands the archives on as plain files. Twenty jobs each take every twentieth package by name, put the newest release's compiler into a Docker volume (checked against the release's `SHA256SUMS`), and run `cargo-rattle check`, `build` and `prove` for each package in a container with no network, no capability, no new privileges, 2 CPUs, 6 GB and 15 minutes. The jobs that run these packages have `permissions: {}`, no token, no secret and no cache; nothing from an earlier run or another workflow is executed, only the archives of this run, which the container unpacks with Python and which are checked against the index's sum first. The last job joins the rows, compares with the last run that left its numbers (`packages-merged`, 90 days) and lists by name what passed then and does not now. A failure listed there may well be ours, and the text says so.

**Giving way.** Both start by counting the runs of other workflows that wait for a runner. At 4 or more they stop with a note in the summary and are green (`tools/ci/free_night.py queue`); the fuzz asks again after every 40 programs. Each has a concurrency group of its own. A pull request starts neither: when its own files change, only `selftest` runs (one job, 5 minutes). On a Sunday they overlap for a while and use about 40 of the 60 jobs; the nightly Rattle run (`nightly.yml`, 02:23 UTC) takes 8 more, and a pull request's own plan has up to 20.

`tools/ci/test_free_night.py` tests the script and reads the two workflows (shapes, guards, permissions); `tools/packages/test_*.py` test the runner and the weekly summary; their planted bugs are in `tools/ci/controls.py`.
