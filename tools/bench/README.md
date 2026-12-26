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

## Which loop facts might be guessed?

Run from a full checkout. Neither experiment uses a model.

    python3 tools/bench/loop_shapes.py
    python3 tools/bench/loop_shapes.py --rows
    python3 tools/bench/loop_controls.py /path/to/rattle-x86_64-linux

The count is of **written fields**, not loops in the program or successful proofs. Look under
`rattle/` and `stack/` in each `proofs/Invariants.antt` and its submodules. The scanner reads
literal records with `loop` or `loop-*` fields. For other names it looks for a measure in the
same record or a loop label in the crate's sources. These are text matches: shadowing, macros,
computed records, aliases or a name shared with a ghost field can fool them. `--rows` gives the
file, line and classification of each match for inspection.

`unit` is a literal `Unit` or `⊤`, not `loops.Counted … λ i. Unit`, which still says something
about the iterator. The bounds column looks for `i ≤ length xs` or `lo ≤ hi` with `hi ≤ length xs`.
`same length` compares a path with its value on entry. In that order, only the first matching
shape is counted. `plus more` means a bound alone won't reproduce the whole expression.
A difference between locals as a measure needn't mean two moving indices.

The controls run [four loops](loops.rt) separately with `cargo-rattle prove --offline --no-cache`.
First they get **no** `Invariants.antt`. Then the same functions get just the interval and its
width. The written version must prove. Both runs must refuse three bugs, and the written version
must leave the expected goal open: a stalled left or right endpoint fails strict decrease, and
starting one past the length fails initialization. A syntax error or a broken kit doesn't count.
Use `--require-inference` to also fail if any correct loop needs the written facts. These contracts
check bounds, termination and the witness on an early hit, **not** sortedness or the partition
property of a binary search.

## Can a model supply a missing proof?

`proposals.py` is an experiment, not a new `prove` option. Run it on **reviewed** packages and adapters only.
It doesn't edit the checkout, execute the example program or call a model service by default. Use Python 3.11+
and the Linux release with its proof kit. From the repository root, with two adapters, run the command
once to list inputs and stop, then repeat with `--reviewed SHA256` after reading those files:

```sh
python3 tools/bench/proposals.py --kit "$KIT" \
  --model "fixed=printf '%s' '{\"proofs/Lib.antt\":\"grind\"}'" \
  --model "a=$PWD/tools/bench/local_tactic.py /tmp/a.sock" \
  --model "b=$PWD/tools/bench/local_tactic.py /tmp/b.sock" \
  --example rattle/examples/kernel/proofs/Steps.antt \
  --example rattle/examples/ray_tracer/kernel/proofs/Reference.antt \
  --example rattle/examples/zlib/common/proofs/Tables.antt \
  --limit 100 --tries 1 rattle/examples/learn/solutions/0[1-8]-* \
  rattle/benchmarks/rust/proved/sieve > results.jsonl
```

`fixed` uses the system `printf` as a one-line adapter. It ignores the question and always returns
`grind`. Leave out the `a` and `b` lines to run just this control, with no model installed.
Use the `examples: false` rows for its score; the second pass should give the same answers.

For `a` and `b`, first start one local `llama-server` per socket with a model you have, e.g.
`llama-server --offline --model model.gguf --host /tmp/a.sock -c 4096 -np 1`. The optional adapter
uses `curl` and constrains decoding to `grind`, `grind_qf`, `omega` or `refl`. This measures **tactic
selection**, not writing arbitrary proofs. No server or model is needed for ordinary Rattle development.

1. Review the claim first. Check that some input meets the preconditions and that the postconditions rule
   out the wrong results you care about. The experiment checks neither satisfiability nor uniqueness.
   For example, `06-door` permits ignoring every event, `07-packet` permits returning `None` every time,
   and the sieve asks for safe execution, not the right count of primes. These are useful safety
   obligations, not complete functional specifications. The review hash pins the ordered input snapshots,
   not the quality of the claims, the example bank, the adapter or the kit.
2. Each package must have a single root crate depending only on `std` and a top-level default tactic
   like the examples. The original must prove. In a copy, remove the tactic and collect non-`main`
   obligations from the compiler in order. These are goals from finished automatic proofs, not a
   representative sample of difficult handwritten proofs. The limit counts goals, not packages.
3. Give the same goal to each model without and with three examples (or as many as are available).
   Use separate example files outside the test packages. Rank short answers by words shared with the
   generated goal name. Never send the compiler's suggested answer. `--tries N` includes the first
   attempt. Subsequent attempts also see the previous term and the refusal.
4. The driver puts explicit answers next to the original tactic, which handles the other obligations.
   It checks a batch in a fresh copy with `prove --offline --no-cache --no-unfold`. If some terms fail,
   remove them and **prove the remainder again**. A missing import outside an answer, a timeout or a
   broken build stops the experiment. A library success is not a verdict on a linked executable.
   The release kit, checker, local adapter and input package remain trusted.

### Bring your own adapter

`--model NAME=COMMAND` starts a trusted local command without a shell, in an empty directory for each
attempt. Use absolute paths. It runs as you and can see your environment: don't run code supplied by a
model. The adapter receives a JSON object on stdin: `function` (including the contract), `crate`,
`declaration`, `name`, `message`, `facts`, `notes`, `broken_by`, `imports`, `specs`, `answer` (the
left-hand side), `examples` and `previous`. Treat source text as data. Send just one JSON object on
stdout, e.g. `{"proofs/Lib.antt":"grind (known.requires)"}`. The value is **one term**, not file
contents. No other path, declarations, comments, holes or extra lines are allowed. Changing the source,
an invariant, a contract or the name or type of a goal is not an operation the model can request.

Use the results only after a zero exit. Each line reports the input snapshot, package, model, whether
examples were shown, total time and `closed` out of `goals`. `attempts` records each term, rejection,
adapter wall time and request/reply bytes. Bytes aren't token counts or money. Keep outputs private:
diagnostics and terms can contain project details. For the real-package test, set `RATTLE_PROPOSAL_KIT`
to the unpacked release directory and run `python3 -m unittest discover -s tools/bench -p test_proposals.py`.

## Generating a program and a proof with AlgoVeri

`algoveri.py` uses the [77 reviewed libraries](../../rattle/examples/algoveri/README.md).
Unlike `proposals.py`, the model must write the **program too**. The reference bodies and proofs are
not examples. This measures whether the library meets the stated contract, not performance, machine
code, or whether a sort called `bubble_sort` really uses bubble sort. Review the successful programs
separately for that. See [the paper](https://arxiv.org/abs/2602.09464) and
[the upstream evaluator](https://github.com/haoyuzhao123/algoveri/tree/8e313b0e8110a781009d4b67ca93b3771b5dc9db/src/eval).

On Linux x86-64 with Python 3.11+, `bwrap` and `KIT` set to an unpacked preview 3 release,
run from the repository root. The control needs neither a model nor a second checkout:

```sh
python3 tools/bench/algoveri.py --kit "$KIT" --grind --out control
```

This takes the reference source, removes the task's entire `proofs/` including invariants, asks the
compiler for open goals, and writes explicit `grind` answers. Rattle's `default_tactic` would also try
`grind_qf`. The reference program can use its original shared dependencies, including `sort_common`
and tree operations. This control measures how much proof work the reference **task** needs, not
whether a model can invent a solution. It is never included in a model's score.

For generation get the descriptions at the [licensed revision](../../rattle/examples/algoveri/NOTICE.md):

```sh
git clone https://github.com/haoyuzhao123/algoveri.git /tmp/algoveri
git -C /tmp/algoveri checkout 8e313b0e8110a781009d4b67ca93b3771b5dc9db
python3 tools/bench/algoveri.py --kit "$KIT" --data /tmp/algoveri/algoveri_data \
  --local "$BUNDLE" --model "$MODEL" --out experiment --rounds 15
```

The offline bundle is a trusted directory containing weights and an executable `run`. It is mounted
read-only at `/model` inside a fresh network namespace with `/usr`, `/dev`, `/proc` and an empty
`/tmp`, **not** the repository. `run` reads a UTF-8 prompt from stdin and prints one JSON object
with `model` (same name), `answer` (text), `input_tokens` and `output_tokens` (integers).
The checker runs separately without the network, on a fresh copy with only the kit and package inputs.
Never run generated programs. Only use trusted kits, model bundles and a reviewed checkout.

For a **hosted** experiment instead of an offline one, replace `--local "$BUNDLE"` with
`--transport omp` or `--transport codex`. These launch a trusted CLI from an empty directory with
tool use disabled, using the OpenAI Codex provider at high reasoning effort. This explicitly opts into
sending the task and conversation to a provider and can consume subscription quota or incur charges.
The transport needs a connection; this isn't evidence of network isolation at the provider. Don't mix
hosted and offline results. Neither CLI is needed to build Rattle.

Run `RATTLE_PROPOSAL_KIT="$KIT" python3 -m unittest discover -s tools/bench -p test_algoveri.py`
to exercise the network and checkout isolation, all 15 turns and real acceptances and refusals.
The tests never call a hosted provider.

- Append task names for a subset. Omit them to run all 77. `--jobs` defaults to one.
- The input includes the original Verus description, the fixed Rattle signature, preconditions,
  postconditions, types and predicate definitions. The Rattle version takes precedence on differences.
  The harness follows the predicates needed by the contract, including re-exports. Unused predicates,
  helper-only ghost imports, solution comments and task proofs are removed from the package itself,
  not just the prompt. Shared recursive types keep their own `Drop` proofs.
  The generation arm drops the shared sort and exposes the red-black tree type without its operations.
- The model gets at most 15 attempts **including the first**. Unlike the original prompts, the first
  turn asks for the program with the supplied `auto` ruleset. The compiler names the remaining goals
  and suggests proof headers. Subsequent turns can replace the proof files. Each attempt has the previous responses
  and checker feedback, limited to 12,000 characters per refusal. The model supplies a function body,
  optional total helper functions and AnTT proof files, never the contract or a manifest. A format error
  costs a turn. Only a clean `prove --no-cache` counts, not an unproved build or a plausible answer.
- Use a new output directory outside the checkout. `run.json` describes the arm. Each task has a JSONL
  log of attempts, including the model answer and diagnostic text. Treat these as private. `summary.json`
  gives the denominator, first-turn and final successes, times, tokens and the five most frequent final
  failure categories, based on the first diagnostic, not inferred root causes. Checking a submitted
  program and proof has a 300 s limit. Exceeding it costs one turn and the model gets feedback.
  A timeout on the reference control or a transport, kit or
  sandbox failure stops the run without a summary. Do not score incomplete runs.
- Report the model, effort, transport, revisions, task set and round budget. The translations have
  [known domain differences](../../rattle/examples/algoveri/README.md). A different model or budget
  does not provide a head-to-head comparison with the published Dafny, Lean or Verus scores.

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
