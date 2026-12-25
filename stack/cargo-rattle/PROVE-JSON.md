# `cargo rattle prove --message-format json`

`cargo rattle prove` prints each open proof goal as text for a person. With `--message-format json` (Cargo's
word for it) it prints the same goals as data: one JSON object per line on standard output, for an editor or
a script. The status lines (`Proving ...`) stay on standard error, as they do in Cargo.

```console
$ cargo rattle prove --message-format json > goals.jsonl
```

Every line has `reason` and `version`. `version` is `1`. A reader skips a line whose `reason` it does not
know, and refuses a `version` that it does not know.

| `reason` | One line for | When |
|---|---|---|
| `goal` | a goal that is not proved | each open goal that the compiler printed |
| `unfold-suggestion` | a verified `unfolding` + `grind` suggestion | after the `goal` lines, for each open goal closed by unfolding one of the top 3 crate specs (`--no-unfold` omits it; `--unfold-seconds` sets the total time budget) |
| `error` | any other error or warning of a step | each one that is not about goals |
| `prove-finished` | the end | always the last line, whatever way `prove` ended |

## A `goal` line

| Field | Holds |
|---|---|
| `id` | The line's number among the `goal` and `error` lines of this run, from 0 |
| `kind`, `severity`, `code` | `"goal"`, `"error"` and `"rattle.open-goal"` |
| `status` | `"open"`: the crate has no tactic or no answer for it. `"refused"`: the tactic ran and did not prove it. `"timed_out"`: the tactic stopped at a limit of its own (its notes say so) |
| `crate` | The crate that the goal is in |
| `declaration` | The function. `declaration_at` is its `line` and `column` |
| `name` | The goal's name, such as `overflow_add-result`. `proofs/` answers it as `FUNCTION-NAME` |
| `message` | What the goal says |
| `file`, `line`, `column` | Where it comes from. `file` is relative to the folder of `Rattle.json`. `line` is the compiler's own. `column` is the first character on that line that is not a blank, from 1, in characters: the compiler prints no column of a goal. Without a line, the place is the function's |
| `facts` | What may be used, in the order printed, each with `name`, `text` and `given` (a `given` line of the compiler). A fact that the compiler says is `no longer known` is not in the list of a later goal |
| `notes` | The lines that the compiler printed under the goal, such as a tactic's reason and the values that break the goal, without their `--` |
| `paste` | The texts that the compiler says to put into `proofs/`, each with `purpose` (`"answer"`, `"default_tactic"`, `"invariants"`, `"other"`), `file` (as the compiler names it: `"proofs/"` stands for any file there) and `text`. An `answer` is only on the goal that it answers |
| `broken_by` | `null`, or the values that the tactic printed for this goal, in the user's names, and what `prove` knows of them (below). `--no-values` leaves it `null` |

The names `id`, `kind`, `severity`, `code`, `declaration` and `message` are those of an entry in
[the diagnostic index](../../rfcs/0000-diagnostic-index.md), so that a producer inside the compiler can fill the
same entries one day. This is not that document: it has no `schema`, and a place is a line and a column, not bytes.
The compiler prints goals only as text, and this reads that text. Lines of it that no field holds (a note on
what a loop's invariant is until `Invariants.antt` gives it) are not in the line: run without the flag to see them.

An `unfold-suggestion` line is emitted after the `goal` lines of a failed `theorem` step (so editors see goals
immediately before unfolding probes run), one line per goal closed by unfolding one of the top 3 `unfoldable pub`
specs of the crate. It has `goal_id` (the `id` of the preceding `goal` line), `crate`, `declaration`, `name`,
`spec` (the spec function unfolded), `module` (its AnTT module), `file` (`"proofs/Lib.antt"`), and `text`
(the exact pasteable proof block checked by the compiler).

An `error` line has `id`, `kind` (`"error"`), `severity` (`"error"` or `"warning"`), `code` (or `null`), `crate`,
`message` (the first line), `file`, `line` and `column` (or `null`), and `rendered`, the compiler's whole text for it.
Text that is not in an `error:` or `warning:` block, such as `found 1 error`, goes to standard error.

## `broken_by`

A refused goal often carries values at which everything known holds and the goal fails (`grind_qf` and `omega`
print them). `broken_by` is those values under the user's names, with one sentence for a person. It is `null` for a
goal with no values (the default tactic prints none for many goals about lists), for one that a tactic gave up on,
and with `--no-values`.

| Field | Holds |
|---|---|
| `how` | `"ran"`: only with `--run-values`; the function was built with `rattle build --unproved` and run on the values, and `ran` says what came back. `"fits"`: the values fit everything that is known at this point, nothing more. It is a hint that the code is wrong there, or that an invariant or a `requires` is missing, and never a counterexample: a weak loop invariant gives values that the program never reaches |
| `function`, `place`, `what` | The function, `file:line` of the goal, and what the goal asks, in words |
| `values` | Each with `name` (as the contract names it: `a`, `balance.old`, `x.new`, `v.len()`, `now.i` for a loop's state, a bare name for what a step made), `value` (a number as text), `prover` (the prover's own term) and `group` (`"arg"`, `"loop"` or `"step"`) |
| `caveat` | `null`, or what the tactic itself says makes the values a weaker claim (it left out facts, or did not read some) |
| `claim` | For a goal that is only about the arguments (an overflow, a bound): `claim`, the goal in the user's names, and `numbers`, with the values put in. Only when it computes to false |
| `ran` | `null`, or the run: `call` (`midpoint(2147483648, 2147483648)`), `outcome` (`"returned"`, `"panicked"`, `"ended"`), `returned` (what it printed, or `null`), `after` (a `&mut` parameter as the call left it), `clause` (the `ensures` clause that the goal is about), `holds` (`true` or `false` if `prove` could compute the clause on the run, else `null`), `expected` (for `result ≡ E`, the value of `E`) and `numbers` (the clause with the numbers put in) |
| `text` | The sentence that `prove` prints under the place of the function |

A run is made only for a goal of an `ensures` clause, of a plain `pub fn` at the top of a library crate whose
parameters are whole numbers, bools and `&mut` of them, with a value for each, and whose `requires` is computed true
on them. The build checks each index, sum, division and shift as it runs, so on numbers that make a sum overflow
`outcome` is `"panicked"`, and `returned`, `clause` and `holds` are `null`.
When `holds` is `true` the values are no run of the program: the facts lack something that the code never does.

## The last line

`verdict` is `"proved"`, `"refused"` (a step failed: goals or errors came before), `"timed_out"` (a step ran for
more than an hour) or `"failed"` (`prove` could not start or was stopped: `message` says why). `exit_status` is
the status of `cargo rattle prove`. `goals` and `errors` count the lines above. Nothing is proved unless the verdict
is `"proved"`; a stream that ends with no `prove-finished` line was cut off. When the verdict is `"proved"` and the program declares foreign functions, the line also has `assumed`, the names of those functions: a proof is then "proved up to assumptions", as `status` says, because the contracts of foreign functions are taken on trust. Without foreign functions the key is not there. The names come from a scan of the source, which does not look into macros: when a macro of the package or of its dependencies holds the word `extern`, or a file could not be read, the line also has `assumed_may_lack` (`true`), and there may be foreign functions that `assumed` does not name. `alone` names the libraries that were proved and that no proved program uses: some checks run only on a whole program, so a yes says less of them. It is there only if there is one. `--check-kit` prints no JSON.

## Example

`src/main.rt`:

```rattle
/// The number halfway between `a` and `b`.
#[total]
fn midpoint(a: u32, b: u32) -> u32
    requires { a ≤ b }
    ensures lower { a ≤ result }
    ensures upper { result ≤ b }
{
    (a + b) / 2
}
```

What the compiler prints for it, as text:

```text
error: `midpoint` has goals that its tactic doesn't prove
 --> src/main.rt:3:1
  |
3 | fn midpoint(a: u32, b: u32) -> u32
  | ^
      this-call : ThisCall
      args : { a : ℕ; b : ℕ; }
      requires : ⟦a ≤ b⟧ where a = args.a, b = args.b
      ranges : { a : args.a < (2 ^ 32); b : args.b < (2 ^ 32); }
    goal overflow_add-result, line 8 : (args.a + args.b) < (2 ^ 32)
      -- change the statement, or bring in a hypothesis that rules out the values shown — `grind_qf`: the goal does not follow.
      -- The hypotheses hold, and the goal fails, where it asks for `Prim.Native.Nat.◌<◌ (Prim.Native.Nat.◌+◌ known.args.a known.args.b) (Prim.Native.Nat.◌^◌ 2 32)`, at `known.args.a`
      -- = `2147483648`, `known.args.b` = `2147483648`
    if a goal is false, fix the code, its contract or an invariant
    otherwise answer each goal in proofs/, like this:
      from RattleGenerated.Prelude use ThisTarget
      mod proofs ⦃this_target : ThisTarget⦄ where
      from Rattle.mid.crate.needs use midpoint-overflow_add-result-goal
      pub midpoint-overflow_add-result {𝓁} : midpoint-overflow_add-result-goal {𝓁}
      -- A tactic sees inside an `unfoldable` spec only with the line `unfolding NAME` here.
      midpoint-overflow_add-result known = grind_qf
```

What `prove --message-format json` prints for that, one object on each line:

```json
{"reason":"goal","version":1,"id":0,"kind":"goal","severity":"error","code":"rattle.open-goal","status":"refused","crate":"mid","declaration":"midpoint","declaration_at":{"line":3,"column":1},"name":"overflow_add-result","message":"(args.a + args.b) < (2 ^ 32)","file":"src/main.rt","line":8,"column":5,"facts":[{"name":"this-call","text":"ThisCall","given":false},{"name":"args","text":"{ a : \u2115; b : \u2115; }","given":false},{"name":"requires","text":"\u27e6a \u2264 b\u27e7 where a = args.a, b = args.b","given":false},{"name":"ranges","text":"{ a : args.a < (2 ^ 32); b : args.b < (2 ^ 32); }","given":false}],"notes":["change the statement, or bring in a hypothesis that rules out the values shown \u2014 `grind_qf`: the goal does not follow.","The hypotheses hold, and the goal fails, where it asks for `Prim.Native.Nat.\u25cc<\u25cc (Prim.Native.Nat.\u25cc+\u25cc known.args.a known.args.b) (Prim.Native.Nat.\u25cc^\u25cc 2 32)`, at `known.args.a`","= `2147483648`, `known.args.b` = `2147483648`"],"paste":[{"purpose":"answer","file":"proofs/","text":"from RattleGenerated.Prelude use ThisTarget\nmod proofs \u2983this_target : ThisTarget\u2984 where\nfrom Rattle.mid.crate.needs use midpoint-overflow_add-result-goal\npub midpoint-overflow_add-result {\ud835\udcc1} : midpoint-overflow_add-result-goal {\ud835\udcc1}\n-- A tactic sees inside an `unfoldable` spec only with the line `unfolding NAME` here.\nmidpoint-overflow_add-result known = grind_qf\n"}],"broken_by":{"how":"fits","function":"midpoint","place":"src/main.rt:8","what":"\"`+` stays in range\"","values":[{"name":"a","value":"2147483648","prover":"known.args.a","group":"arg"},{"name":"b","value":"2147483648","prover":"known.args.b","group":"arg"}],"caveat":null,"ran":null,"claim":{"claim":"(a + b) < (2 ^ 32)","numbers":"(2147483648 + 2147483648) < (2 ^ 32)"},"text":"values at this goal: in `midpoint` (src/main.rt:8), \"`+` stays in range\" does not follow. a = 2147483648, b = 2147483648 fit everything that is known here, and the claim `(a + b) < (2 ^ 32)` is false for them ((2147483648 + 2147483648) < (2 ^ 32)). Either the code is wrong there, or an invariant or a `requires` is missing."}}
{"reason":"prove-finished","version":1,"verdict":"refused","exit_status":101,"goals":1,"errors":0,"message":null}
```
