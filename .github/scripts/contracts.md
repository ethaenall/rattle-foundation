# contracts.py

A proof that passes says nothing when the same change made the promise weaker.
`contracts.py` compares the base and the head of a change, as text, and prints a
table of every contract clause, spec definition, axiom and proof switch that was
removed, added or changed. The workflow `.github/workflows/contracts.yml` writes
the table into the run's summary and fails only when a risky kind changed and
the pull request's text has no section `## Contracts` that names it.

    python3 -B -I .github/scripts/contracts.py --base BASE --head HEAD [--merge-base] [--body-file FILE]

It needs no compiler and no checkout: it reads Git objects. Exit 0: nothing risky,
or every risky row is named. Exit 1: a risky row is not named. Exit 2: Git failed.
A change that touches no contract prints nothing.

## What it looks at

| Where | What it compares |
|---|---|
| `.rt` | each function's clauses (`requires`, `ensures`, `always`, `canceled`, `panics_only_if`, `spec`, `total_if`, also those after a `ghost` or `for` clause), split into conjuncts (`P → (A × B)` is `P → A` and `P → B`), so that a rename, a reorder, a reformat or a split in two says nothing; the marks `#[total]`, `#[never_panics]`, `#[partial]`, `#[unconfined]`, `#[ignore]`, `#[test]`, also as `#![..]` for a whole file; each `ghost NAME: { .. }` or `ghost NAME = { .. }`, such as a type's invariant; `macro_rules!` bodies that hold clauses |
| `.rt`, where a contract can be switched off without a clause changing | every function by name, also one with no contract, so a name that lost its promise to a rename is a row; `#[cfg(...)]` and `#[cfg_attr(...)]` on a function, an `impl`, a `trait` or a `mod`; a `mod x;` that left the crate; in a file with contracts, a name that `use` or `mod` binds to something else, a glob import added or removed, a name a contract uses that is bound anew; in any file, a `pub use` that points elsewhere |
| `.antt` in a `specs/` folder or in `rattle/logic` | each top-level definition, as tokens without comments; every `axiom` or `postulate` in any `.antt` |
| `BUILD.bazel` | `srcs`, `root` and `src` of any target (a file or glob that left, `exclude` added, a variable); a library added under the name of an existing one; `proved`, `proves_on_build`, `unproved`, `unproved_tests`, `axioms`, `tags` (`manual`), and for tests `status`, `expected`, `deps`, `srcs`, `data`, `args`; a rule or a list item (`for name in [...]`) taken out |

A changed `specs/` definition lists the contracts that cite it (at most six, and a count), also
through other spec definitions that use it, in this crate or in a crate whose name the citing file
mentions. It reads the base's contracts for that, so a contract that the same change adds is a row of its own.

Spec files also compare their `from M use a, b` lines: an import that now comes from another module, or a local
definition that now shadows an imported name, is a row.

## The table, riskiest first

| Risk | Meaning | Fails without a name |
|---|---|---|
| weaker | an `ensures` removed or shortened, a premise added to one, made trivial; a `requires` added; a mark gained (`partial`, `unconfined`, `ignore`) or lost (`total`, `never_panics`); `proved = False`; `unproved`, `axioms` grew; a new axiom | yes |
| unknown | a clause changed in a way it cannot order; a spec definition that a contract cites, or in `specs/Allows.antt` and `specs/Impls.antt`, which the compiler reads; a clause other than `requires`, `ensures` and `always`; the invariant of a type; a clause of more than 300 conjuncts; a link; a function, test, macro, file or target removed; a file too large or too odd to read | yes |
| note | stronger (a premise dropped, a `requires` removed); a spec nobody cites; an axiom in a test folder or removed | no |
| added | an `ensures` or a function with contracts added | no |

A row is named when the `## Contracts` section of the pull request text says its function or
definition (a whole word), or the file's path, or the folder's. Text in `<!-- -->` does not count,
so the template's comment does not name anything. The run starts again when the text is edited.

## Safe to run on a stranger's change

Files are read as bytes from Git objects, never checked out and never executed; what is behind a link
or a submodule is not read, and a change of one is a row of its own; a file over 2 MiB is reported as unknown, not skipped. The scanner makes one pass with no
recursion and no regular expression, so a deeply nested or unterminated file costs time in proportion to its
size. Every name and text goes through `printable` and `cell` before it is printed: control and
direction characters become `?`, backticks and pipes cannot end a cell, each cell is one line of at most
110 characters, and the output never starts a line with `::`. The workflow takes the script from the base
of the change, and the text of the pull request reaches it through `env`.

## What it cannot see

- **Meaning.** It compares text. `n ≤ 10` to `n < 10`, or a changed constant inside a clause, is a row of
  kind unknown at best. It never proves that a new clause implies the old one.
- **Anything below a definition it does not read.** A spec uses `std.List.take` or a definition in
  `antt/lib`; a change there changes the contract and is not traced. Only the imports of spec files are compared
  (a name that comes from another module), not what the module they name holds. Only `specs/` and `rattle/logic/` are compared as definitions.
- **What a clause means through code that is no clause.** A row needs a changed clause. These change what an
  unchanged clause says, and print nothing: another value of a `const` or a `static` that it names, another type
  alias, parameter or result type of its function, another name brought in by `ghost { from A use P }`, a
  `ghost NAME: P` written without braces, and the `ensures` of a closure that is gone. So a table with no row
  does not say that every promise is the same; the reviewer of proved code still reads the change.
- **A clause's name.** A renamed `ensures` is no row. A renamed `spec` or `canceled` clause is one, as its name says
  which one it is. A ghost edit inside a function body is a row too, which an honest change makes now and then.
- **Clause words.** A word of the seven starts a clause only when `{`, `*` or a name follows it, so that a path or a
  type with the same word is none. No file of this repository is written otherwise.
- **Proofs.** Theorem statements under `proofs/` (for example a `main_contract`) are not compared; only
  axioms are, by their own text. `axiom trust : claim` with another definition of `claim` in the same or another
  file of `proofs/`, another import or another parameter of its `mod` prints nothing, and a false `claim` makes
  the axiom false. Read the definitions that an axiom names.
- **Contracts that are not written as clauses.** A contract made by a macro call, by a `#[cfg]` that
  chooses between two, inherited from a trait to its impl, or one that a macro with no clause in its body
  generates. A macro that holds clauses is a row when its body changes, but nothing says what it expands to.
- **Build settings outside the file.** `.bazelrc` and command-line flags, defaults in `rattle/bazel/*.bzl`
  (a changed default of `proved`), and a CI step that no longer runs the proofs. A rule built by a
  Starlark function or a variable is compared by its written text: `proved = P2` is a note, whatever `P2` is.
- **Citations.** A name is matched as a word, so a common name can cite too much and a contract that
  reaches a spec through a crate that is two steps away, or beyond the search limits (150 definitions, 3000
  files, three steps), is missed. The row stays unknown; the citation list is help, not proof.
- **Contracts that stay but stop applying.** A trait method overridden in an `impl` without the trait's
  contract, a default method replaced, an `impl` that a `#[path = "..."]`, `include!` or a generated file
  hides, and a function called through a macro (the function that went is a row; what the macro makes is not
  read). A `use` that binds a name in a file with no contract is read only where it is public.
- **A `mod` that a macro wraps and drops.** A `mod x;` written inside a macro body, or a macro call that
  stops producing it, is not read as a module declaration.
- **A `srcs` computed outside the file.** A name that the file assigns at top level is read with its value;
  one that a `load()`ed `.bzl` file defines, or a function's result, is compared by its written text only.
  Any new `select`, `+`, `for` or `allow_empty` in `srcs` is a row, and so is a pattern that left or an
  `exclude` entry that came, but a pattern that only widens (`*.rt` to `**/*.rt`) is a row too.
- **Names that resolve across files.** Only the files a change touches are read. A glob or a `pub use` in an
  untouched file that starts to win over a name, a second crate of the same name that is not a `rattle_library`
  or lives outside a `BUILD.bazel`, and a spec definition shadowed through a chain of re-exports are not seen.
- **Renames.** A function whose name and contract both change shows as removed and as added. A function
  that only changes name is matched by its clauses, unless its old name still exists in the crate: then the old
  name lost its promise, and that is a row.
- **The guard itself.** The workflow runs from the change (`pull_request`), so a change to `contracts.yml` can
  skip the step, and the script cannot print a row about its own removal. What protects it is CODEOWNERS:
  `/.github/` has the core team as its owner, so such a change needs its review and a `## Soundness` section.
  The script itself runs from the base of the change, so a change cannot weaken the script that judges it.
- **The pull request text.** It is a person's word, and the script checks that it names the row, not that the reason is good.
- **Anything over the limits**: files over 2 MiB, more than 4000 relevant files (the rest is reported as one row).

## Measured

Over the 150 newest commits of the tree that touch `.rt`, `.antt` or `BUILD.bazel` (each against its parent,
two minutes in all): 63 print a table and 87 print nothing. Of the 63, 52 hold only notes and additions and pass.
11 hold a risky row and would fail without a `## Contracts` section. By hand: 2 add a `requires`
to a function that had none (the weakenings), 4 change a spec that contracts cite, 2 rewrite contract text
(a premise's type, a rule's word), 1 deletes six test crates with their contracts, 2 add a library with
`proved = False`, 1 is a false alarm (a `BUILD.bazel` whose base had two rules run together). No `ensures` was
removed from code that stayed, and no `#[total]`, `#[never_panics]` or axiom list changed, in those 150.

After the closures of the ways past it (a name that lost its contract to a rename, a module or file that left
the crate, a changed `srcs` or `root`, `#[cfg]`, a `use` that binds a name elsewhere, a second library of one
name, a shadowed spec import), the newest 150 commits again: 65 tables (63 before), 14 risky (11 before).
The three new ones are a `mod captures;` taken out of a test crate, a name that a contract uses bound by
another `use`, and a library added under the name of one in another folder.

Planted in real files of the tree as commits that were never on a branch: 20 weakenings (an `ensures`
removed, one conjunct dropped, a premise added, made trivial, replaced by a weaker one, a `requires` added or
conjoined, a clause split with one half dropped, a clause renamed and weakened, `#[total]` to `#[partial]`,
`#[unconfined]` added, `#[never_panics]` dropped, a cited spec changed, a spec in another crate changed, `proved = False`,
`unproved`, `axioms`, a new axiom, a target taken out of a test list, a macro's clause weakened): 20 are risky rows.
10 harmless edits (a reformatted clause, a comment, a body, clauses reordered, a label renamed, a clause split
with nothing lost, a function moved inside its file, a spec's spacing, a BUILD comment, a prose file): 0 rows.
The planter wrote the tool too, so these 30 show that the shapes it was built for work, not that no other
shape gets past it. `test_contracts.py` plants the same 30 shapes in small copies of our files.

## Others' ideas that this took

AlphaProof Code's held-out spec copy, Lean's comparator and the Verus cheat checks (a weaker
postcondition, a stronger precondition, a changed definition below the statement); `rattle-assure`
(diff mode: a mark dropped, a new trust assumption, `requires` added; a table of findings with
file and line); `rattle-diff` (merge base, a policy of what fails, reading Git objects only); a
pinned spec lock that names changed declarations. No code was taken from any of them.
