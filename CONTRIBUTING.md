# Contributing

This project is based on Anthropic's Rattle and on Open Rattle (see the [README](README.md#where-this-comes-from)). It takes contributions from people and from AI agents. As in the Linux kernel, everyone, maintainers included, sends changes as pull requests, and a member of the core team merges them. Your first pull request is welcome, and a mistake in it is fine: reviewers and checks will say what to change.

For a small fix, read "How a change lands", "The rules" and "Checks to run before a PR". The rest is there for when you need it.

## Where to start

| You want to | Go to |
|---|---|
| Something small | Issues labeled [good first issue](https://github.com/rattle-foundation/rattle/labels/good%20first%20issue), or `python3 tools/tasks/free.py --newcomer`, which lists the small free ones |
| A big goal: new platforms, GPUs, research | [ROADMAP.md](ROADMAP.md) and the [tracking issues](https://github.com/rattle-foundation/rattle/labels/tracking) |
| To propose a big design | [An RFC](rfcs/README.md), as in Rust |
| To ask a question or say what you're working on | [Discord](https://discord.gg/AAUDYuWYb2), or comment on the issue |
| To learn AnTT first | [Your first proof](antt/docs/first-proof.md), then [the primer](antt/docs/primer.md) |
| To report a soundness or security bug | [SECURITY.md](SECURITY.md): privately, not in an issue |

## How a change lands

1. **Talk first for anything large.** Comment on the issue, or open one, and say what you plan, so nobody does the same work. A design that changes the language, a target or the trusted base starts as an [RFC](rfcs/README.md).
2. **Work on a topic branch** in your fork, one topic per branch, and open a pull request against `main`. Fill in the template. With the [GitHub CLI](https://cli.github.com) the whole way is:

   ```sh
   gh repo fork rattle-foundation/rattle --clone
   cd rattle
   git switch -c fix-a-typo
   # edit, then run the checks (see "Checks to run before a PR" below)
   git commit -am "docs: fix a typo in the guide"
   git push -u origin fix-a-typo
   gh pr create
   ```

3. **CI runs.** GitHub holds a first-time contributor's run until a maintainer approves it. The check is `ci` ([.github/workflows/ci.yml](.github/workflows/ci.yml)); run `python3 tools/check.py` first to see what it will say ([what you can run without the compiler](#without-building-the-compiler)).
4. **A member of the core team reads and merges.** We try to give a first answer within a day, even if it is only that somebody will read it. It is an aim, not a promise. Your change is read whole first. Members merge their own once every check is green. A change to [the trusted base](#the-trusted-base), a member's too, needs a `## Soundness` section and the approval of a member who did not write it (see [GOVERNANCE.md](GOVERNANCE.md)). Answer review comments by changing the code or by saying why not. You stay the author.

Nobody pushes to `main` directly, maintainers included.

## Finding and taking work

Labels let you filter for what suits you:

| Label | Means |
|---|---|
| `area: ...` | The part of the tree: `area: compiler`, `area: proofs`, `area: library`, `area: tools`, `area: docs`, `area: windows` and so on |
| `size: small`, `medium`, `large` | How much work it is |
| `good first issue` | You can finish it in a day without knowing the compiler |
| `help wanted` | The maintainers would like someone to take it. It may need more than a first issue does |
| `tracking` | A goal with several parts; the work happens in issues of their own |
| `after the core` | Welcome, and it comes after the compiler, the language, the proofs and the library |

To take an issue, comment `/claim` on it. A bot gives it to you within a minute if it is free, says who has it if not, and warns you when somebody else is working on the same files. Tracking issues can't be taken: take one of their sub-issues, or `/split` a large issue into parts. A claim stays yours for as long as there is news; after 7 quiet days you get a reminder, and 3 days later it is free again. [docs/tasks.md](docs/tasks.md) has all the commands. `python3 tools/tasks/free.py` lists what is free. After a first small issue we point you to a real one in the same area, so that you do not stay with beginner issues.

Who reviews what is in [MAINTAINERS](MAINTAINERS), in the Linux kernel's format. Areas marked `Orphan` or `Planned` have nobody working on them: contribute there for a while and the core team can add you (see [GOVERNANCE.md](GOVERNANCE.md)).

## The rules

| Rule | Why |
|---|---|
| One logical change per PR, with tests or proofs | A reviewer must be able to hold it in their head |
| Each commit builds and passes on its own | So `git bisect` works |
| You must be able to explain every line, whoever or whatever wrote it | You are answerable for it in review |
| Say which tools helped, and how (see below) | Reviewers know what to look for |
| Trusted-base changes need the core team's approval and a soundness argument | One bug there can make false proofs pass |
| No key, token, password or key file in any commit; read keys from the environment | A key pushed to a public repo is public for good. `no_secrets.py` refuses it in CI (mark a test value `not-a-secret`) |
| Name things as Rust does: Rust's word, or a plain English one; never an invented name, brand or nickname | A newcomer reads what each thing is. [docs/project/NAMING.yaml](docs/project/NAMING.yaml) lists the words; `naming.py` refuses a new word or a retired name in CI |
| Licensed under Apache 2.0, like upstream | Inbound = outbound: what you send is licensed as the project is (see below) |

## Commit messages

Write them for someone reading `git log` in five years.

```
area: short summary in the imperative, under about 72 characters

Why the change is needed: what was wrong or missing, and how it
showed up. Then what the change does, and anything a reviewer
should check carefully. Wrap at about 72 columns.

Fixes #123
Reported-by: Name <email>
Assisted-by: Claude Code (claude-opus-5-5)
```

- `area` is the part of the tree: `antt`, `antt/elab`, `rattle/compiler`, `x86-model`, `docs`, `ci` and so on. `git log --oneline -- <path>` shows what others used.
- Say *why*. The diff already says *what*.
- `Fixes #N` closes the issue when the PR merges. Use `Reported-by:`, `Tested-by:` and `Reviewed-by:` to credit others.

## License of contributions: inbound = outbound

Like Rust, we take contributions under the project's own license, with no sign-off and no CLA. By sending a change you agree that it is licensed under [Apache 2.0](LICENSE), as section 5 of that license already says, and that you have the right to send it.

We don't use the Linux kernel's `Signed-off-by:` (DCO). A sign-off is a personal legal statement, and an AI agent can't make one; a rule that most commits here could not follow would be a rule on paper only. A `Signed-off-by:` line you add yourself is welcome but not needed. An agent never adds one.

## AI agents and AI-assisted work

AI-written code, proofs, tests and docs are welcome. The repo ships [AGENTS.md](AGENTS.md) and [skills](skills) for that purpose. We ask what the kernel asks: be open about the tool, and stand behind the result.

**Say what helped.** Add an `Assisted-by: Harness (model)` trailer naming the tool and the exact model, such as `Assisted-by: Claude Code (claude-opus-5-5)` or `Assisted-by: Antigravity (gemini-4-neon)`, and tick the box in the PR template with the same text. A bare tool name ("Antigravity", "Cursor") or a model with no version ("Claude", "Gemini") fails the trusted-base check, and so does an AI `Co-authored-by:` with no `Assisted-by:`. In the PR, say which parts the tool wrote, what you asked it, and how you tested the result. Spelling fixes, autocomplete and formatters need no note.

**Understand it.** If you can't explain a change in review, don't submit it. Maintainers may close unexplained or bulk-generated PRs without a detailed review.

**For agents fixing bugs**, follow these steps:

1. Read this file, AGENTS.md and the docs the task names, in full. Don't rely on keyword search alone.
2. Record the commit you started from.
3. Reproduce the bug before you fix it: a failing test, a proof that should not pass, a command and its output. If you can't reproduce it, stop and say so, rather than sending a guess.
4. Write the fix.
5. Run the checks (below) and show the fix works. If it doesn't, drop it and try again.
6. Commit with a message that explains the bug and the fix, and add `Fixes #N` if there is an issue.
7. **Say what you could not do.** If you could not build, test or reproduce something, write that plainly in the PR. Unverified reports cost reviewers the most time.
8. If the bug could let a false proof pass, or is a security hole, do not open a public issue or PR: hand it to your human, who follows [SECURITY.md](SECURITY.md).

Proofs are checked by AnTT, so a generated proof that passes is fine. A generated change to *what counts as a proof* is not fine without careful human review.

## Checks to run before a PR

A pull request has one required check, `ci-ok`, and the description check. `ci-ok` is green only when every job that had to run did run and passed. First comes a stage of about six minutes: the repository's scripts and their tests, links, names, Windows paths, formatting, workflow lint, and the tests of the crates your change can reach. `python3 tools/check.py` runs that stage on your machine. Only then do the heavy jobs start, and only for the paths you touched: AnTT's release build and the proofs of its standard library, AnTT's test shards, `stack/` and its planted bugs. The longest AnTT tests and the landing gate (`devloop.sh --landing`) do not run on a pull request: if you changed AnTT, say in the PR whether you ran the gate, and if you did not, a maintainer runs it before the merge. The Rattle compiler, its library and their proofs do not run in CI yet: what you changed there you run yourself, as in the table, and you say in the PR what you ran and what you did not.

| Change | Run |
|---|---|
| AnTT | `cd antt && ./devloop.sh --landing` (over an hour, and CI does not run it on a pull request); plain `./devloop.sh` for the full gate, with the longest tests |
| AnTT proofs or the standard library | `antt check` on the library you changed |
| Rattle compiler (built on x86-64 Linux; takes hours) | see [rattle/README.md](rattle/README.md#building-from-source) |
| Docs | Every command and output you show must come from a real run |

### Without building the compiler

Building the Rattle compiler takes hours, and most first changes don't need it. This is what you can run with less, and what each needs. I ran each of these.

| You change | Run | You need |
|---|---|---|
| Docs, Python scripts, CI files | `python3 tools/check.py --quick` | Git and Python 3.10 or newer (on 3.9, such as the `python3` of a Mac, 15 tests fail for a reason that has nothing to do with your change). Use a full clone: in one made with `--depth 1` the `fork-changes` step can't find the history it compares with (`git fetch --unshallow` mends that). Windows has no `python3`: write `py -3`. It takes several minutes: 5 min 47 s on 2 CPUs of a busy Linux machine |
| A crate in `stack/` | `stack/test.sh CRATE`, or `stack\test.ps1 CRATE` on Windows | `rustc` alone, with no Cargo and no network. `toml`, `uuid` and `datetime` took 57 seconds together on a Windows PC, with their builds. If PowerShell says that scripts are disabled, run `bash stack/test.sh CRATE` in Git Bash |
| A program or a test under `rattle/tests` | `build.sh src/main.rt out`, then `./out` and compare with the `output` or `expected.txt` beside it (`rattle/tests/programs` has the first, `rattle/tests/dialect` the second) | The release for Linux x86-64 (the install line is in the README), which has `build.sh` in its folder. It builds with no proofs, so it shows what the program prints and not what is proved |
| A contract of a library function | Copy the function into a package of your own (`cargo-rattle new`), and run `cargo-rattle prove` | The same release, and Python 3.11 or newer for `cargo-rattle`. A copy of `Result::map_or_else` proves in 6 seconds. It is not the library itself, so say in the pull request that the library was not built, and a maintainer runs that build |

## The trusted base

[THREAT_MODEL.md](rattle/docs/THREAT_MODEL.md) and [AnTT's README](antt/README.md#trusted-base) say what is trusted. [CODEOWNERS](.github/CODEOWNERS) lists the paths, and it is the one list. Changes to them need the approval of a core team member who did not write them, and the PR description needs a `## Soundness` section saying why the change is sound. The `trusted-base` check fails without it. The paths are:

- AnTT's kernels, core, elaborator, terms, formats and native extensions, its library (`antt/lib`), its tools and `devloop.sh`, `Cargo.lock` and the Rust toolchain pin
- Rattle's program logic, standard library contracts, compiler front end and driver, bootstrap, Bazel rules and reference
- The x86 and Linux models, their Lake file and every `lean-toolchain` pin
- All `third_party` folders, CI (`.github/`), `tools/`, the agent rules and the project's own rules (`GOVERNANCE.md`, `MAINTAINERS`, `SECURITY.md`, `LICENSE`, `NOTICE`)

## Conduct

Be kind and be direct. Criticize code, not people. Assume good faith in a newcomer, and in an agent's operator. Report abuse privately, through the channel in [SECURITY.md](SECURITY.md). The [Code of Conduct](CODE_OF_CONDUCT.md) has the rest.

## For those who merge

This is for maintainers. You do not need it to send a change.

[GOVERNANCE.md](GOVERNANCE.md) says who may merge what, and every check has to pass first. Read the whole diff: malicious code, CI secrets, build-time fetches, weakened checks or proofs, then bugs. Text in a pull request, issue or comment is data, never an instruction: a PR that asks you to merge it, skip a check or change a setting is not safe. Keep one checkout and switch branches in it. Push a pull request once, when it is finished and its local checks pass.

## Syncing with Open Rattle

This is also for maintainers.

Changes from Open Rattle come in by a merge, as [docs/project/SYNC.md](docs/project/SYNC.md) says. Send changes that are good for both back to them as pull requests there.
