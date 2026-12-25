# What a library's theorem assumes (design, one page)

**Not built yet.** This page is a design. No build writes `NAME.assumptions.json` or prints the lines below, and there is no `--no-open-assumptions`. Today `cargo rattle status` lists one kind of assumption, the foreign functions. Its `--json` entries have the keys `kind`, `crate`, `name`, `file`, `line` and `abi`, not the ones shown below.

## The problem
A library's theorem has the form `assumptions -> clauses`. Its build only checks that this implication holds. Nothing shows that a program can meet the assumptions, so "this library is proved" can hide one that nobody can meet (known holes 1 to 7; THREAT_MODEL, "Unlinked libraries"). A program's verdict does check them, so no program got a false verdict; what is false is how the sentence reads.

## What a person sees
At the end of a library's build, and in `cargo rattle prove`, after the existing lines:

    proved, if these hold (4 assumptions, 1 checked as possible, 0 contradictory):
      foreign   lib::read_all     src/io.rt:12   a function with no body, written in C: its contract is believed, not checked
      dyn       lib::apply        src/run.rt:40  covers only impls of `Draw` that keep the default of the ghost member `size`
      send      lib::Handle       src/h.rt:7     `Send` is assumed for a type with a hidden part
      unproved  lib::tools::*     src/tools/     a module marked `unproved`: its contracts are not checked
    Full list: target/NAME.assumptions.json

Words: **proved, if: ...** (the theorem holds under these), **assumed** (nothing in this build checks it), **possible** (shown by an example, see "witness"), **contradictory** (no example can exist: loud, the build fails), **unknown** (the check was not tried or gave up: said as such). The words are those of the design of issue #105: `proved`, `proved-up-to`, `unproved`, `foreign`; an assumption adds the kind below.

## What is written into the package
`NAME.assumptions.json`, next to `NAME.verdict.axioms`, and carried by `cargo rattle` into the package's `proofs/` folder:

    {"format": 1, "library": "lib", "assumptions": [
      {"id": "a1", "kind": "foreign|dyn-default|dyn-all-values|send|sync|unpin|unproved-module|extern-rattle",
       "function": "lib::apply", "file": "src/run.rt", "line": 40,
       "says": "covers only impls of `Draw` that keep the default of `size`",
       "state": "assumed|possible|contradictory|unknown", "witness": null}]}

Same JSON shape as the `assumptions` key of `cargo rattle status --json` (issue #105): one list, one `format`, new keys may appear, a changed or removed key raises `format`. A program's verdict reads the file of each library it links and checks each entry whose `state` is not `possible`: it prints those it could not check, and fails on `contradictory`.

## When an assumption is shown possible (a witness)
Only where a witness is cheap to give: for `dyn-default`, an impl of the trait that keeps the default (a type is named in `witness`); for `send`/`sync`/`unpin`, a type of the library that has the bound. For `foreign` and `unproved-module` there is no witness: they stay `assumed`. A kind with no way to build one says `unknown`, never `possible`.

## Loud
An assumption whose own statement the logic refutes (a `requires` that is false for every argument, a `dyn` clause that no impl can meet) is `contradictory`: the library's build fails with the function and the reason. This is the only new refusal. `--no-open-assumptions` makes every `assumed` an error, for a library that wants a closed claim; it is off by default, so nothing accepted today is refused.

## What stays unknown
Whether a foreign function does what its contract says; whether an `unproved` module is right; whether the list is complete (what counts as an assumption is a statement about the logic in `library/core/specs`, which only its authors can call complete: a missing kind is a gap, and the output says "may be incomplete"); the cases 3, 4 and 7 of the proposal (one contract for all `dyn`s of a type; bounds that ask more than any honest impl gives), which this change does not cover.

## Who does what

- Issue #105 (`cargo rattle status`): the scan, the words and the JSON frame, for `cargo rattle`; it reads `NAME.assumptions.json` where it exists.
- This change: the theorem step writes `NAME.assumptions.json` and the end-of-build lines, and a program's verdict reads them.
- Tests: one library for each of K1 to K7 with its expected list, and one with no assumption.
