# Everyday functions

How much of everyday code does Rattle prove when nobody writes a proof? This folder is the beginning of an answer for [#458](https://github.com/rattle-foundation/rattle/issues/458): the first ten of a hundred functions that are in every program. With preview 2 (`af85f4ed9041`) on Linux it is 4 of 10.

```console
$ python3 rattle/benchmarks/everyday/run.py --compiler ~/rattle-x86_64-linux
...
everyday functions: 10
    4  proved by the default tactic alone
    -  proved with a language model's help: not measured
    6  not proved by the default tactic
         5  a loop with no invariant
         1  `while` loops with no measure, so the tactic is not even tried
wrong versions: 10
    4  refused at a clause, with values that the tactic suggests
    0  refused at a clause, without values
    6  not proved, like the right version
    0  NOT PROVED, BUT NO CLAUSE IS REFUSED
    0  PROVED
```

"Alone" means that `proofs/` holds the one line that `cargo rattle new` writes, which turns on the default tactic, and no invariant, lemma or answer. Each function is proved as a library of its own. Some checks run only on a whole program ([what a yes says](../../../stack/cargo-rattle/README.md#prove-a-package)).

| Function | What it is for | Proved alone | The wrong version |
|---|---|---|---|
| [`clamp`](functions/clamp/lib.rt) | Keeps a value between two limits | yes | Compares with the lower limit twice. Suggested: `value = 1, low = 0, high = 2` |
| [`count_words`](functions/count_words/lib.rt) | Counts the words of a text | no | Counts the spaces and adds 1 |
| [`day_of_year`](functions/day_of_year/lib.rt) | The place of a date in its year, from 1 to 366 | yes | Forgets that every 400th year is a leap year. Suggested: 29 February of the year 0 |
| [`has_digit`](functions/has_digit/lib.rt) | Whether a password has a digit in it | no | Misses the digit 9 |
| [`largest`](functions/largest/lib.rt) | The largest number of a list | no | Starts at 0, so a list of frosty days gives 0 |
| [`merge`](functions/merge/lib.rt) | Makes one sorted list out of two | no | Forgets the end of the right list |
| [`parse_number`](functions/parse_number/lib.rt) | Reads the number that somebody typed into a field | no | Takes an empty field for 0 |
| [`reverse_text`](functions/reverse_text/lib.rt) | Turns a text round, character by character | no | Turns the bytes round |
| [`to_clock`](functions/to_clock/lib.rt) | Turns seconds into hours, minutes and seconds | yes | Gives all the minutes, not those after the hours. Suggested: `time = 3600` |
| [`transfer`](functions/transfer/lib.rt) | Moves an amount from one account to another | yes | Takes the amount before it looks for room. Suggested: an account that is full |

Seven of the ten are examples from the issue, and 2 of those are proved: `clamp` and `day_of_year`. I added `to_clock`, `transfer` and `parse_number`. The first two have no loop and are proved, so my choice lifts the 4 of 10.

**What a refusal says.** Only that the tactic ran and found no proof. It refuses a right body with a loop too, and the values that it suggests [are a hint](../../../stack/cargo-rattle/PROVE-JSON.md#broken_by). For the four above I ran the wrong body on the suggested values, and each answer breaks its clause. The other six say nothing about the mistake, since the right version isn't proved either, and in `merge` no goal of either version was even tried. That each wrong version gives another answer shows in `examples.json`: `run.py` runs its call in both bodies and stops if an answer isn't the one written there.

## Why six are not proved

| Function | Goals that stay open | What is missing |
|---|---|---|
| `count_words` | the clause, and that `count` doesn't overflow | What the count has to do with the part of the text that was read |
| `has_digit` | both clauses | That no byte so far was a digit, and that the byte in hand is one of the password's |
| `largest` | `in_list`, `no_larger` | That `most` is in the list, and that no number so far is larger |
| `parse_number` | all three clauses | What the digits so far spell |
| `reverse_text` | the clause | What the text so far is the reverse of |
| `merge` | all 19 | A measure for each of its three `while` loops. Without one, no goal is tried, not even that `left[i]` is in bounds right after `i < left.len()`. Then what the merged part holds |

In four of the five `for` loops, every goal about safety and the end of the loop is closed already. What stays open is what the loop means. So bounds that the tool finds by itself, the first step of [#443](https://github.com/rattle-foundation/rattle/issues/443), should help `merge` on its way, and perhaps `count_words` with its overflow. As far as the open goals show, none of the six would be finished by that alone.

## The rules

`functions/NAME/` holds `lib.rt`, the function with its contract, the contract in words and one line on what it is for; `wrong.rt`, the same contract with a mistake in the body that a tired person could make; and `specs.antt` where the contract needs a word that Rattle doesn't have. There is no place for a proof. `run.py --keep DIR` leaves the packages that it makes in a folder, to try one by hand.

A contract is written before the prover runs on its function. After that it changes only if it says the wrong thing, never because it isn't proved, and each change is listed here with its reason:

- No contract and no body has changed. After the first run, comments in five folders were made more exact: that only ASCII spaces part words (`count_words`), that only ASCII digits count (`has_digit`, `parse_number`), which years `day_of_year` takes, and that turning bytes round is right for all ASCII and not only for English letters (`reverse_text`).

To add a function, commit its two bodies, its contract in words and its example before you run `run.py`. Ask of the contract: which wrong answer would it allow? `run.py --only NAME --goals` then says what stays open.

How `run.py` counts:

- A goal on which the tactic stops at a limit of its own, or that it never tries, is not proved. It is no refusal either: a wrong version beside a proved one needs a clause of its contract that the tactic tried and refused.
- `run.py` ends with 1 if a wrong version is proved, or if it is not proved and no clause of its contract is refused while the right version is proved. Either can mean that the contract is too weak.
- It ends with 2, and no numbers, if anything broke on the way: a contract that doesn't compile, a proof run that crashed, contradicts itself or says something that `run.py` doesn't know.

CI tests this command on every pull request against a stand-in for the compiler (`test_run.py`). No CI job measures the ten functions with a real one: the numbers above are from one machine, by hand.

## Checking a spec against a second one

The first spec of `count_words` walks through the text with the same flag as the body, so a mistake in the idea of a word would be in both. [`spec-checks/src/CountWords.antt`](spec-checks/src/CountWords.antt) has a second spec without a flag: it splits the text at the four bytes that separate words and counts the pieces that aren't empty. `specs_agree` proves that both give the same number for every list of bytes. Which bytes separate words is the same choice in both.

This is a project of its own, so that `run.py` never puts the lemma into the package that it measures. `CountWords/First.antt` is a copy of [the first spec](functions/count_words/specs.antt), and CI compares the two files. The proof is checked by hand, with an unpacked Linux package:

```console
$ ~/rattle-x86_64-linux/antt check --no-cache rattle/benchmarks/everyday/spec-checks/src
```
