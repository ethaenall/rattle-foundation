# Five contracts from AlgoVeri

This first step for [#447](https://github.com/rattle-foundation/rattle/issues/447)
compares five [AlgoVeri](https://arxiv.org/abs/2602.09464) tasks with
their Rattle [contracts](src/lib.rt) and [definitions](specs/Lib.antt).
See [NOTICE](NOTICE) for the source and license.

CI does not prove this folder. Run `cargo-rattle prove` here with Linux
x86-64 [preview 2](https://github.com/rattle-foundation/rattle/releases/tag/v0.1.0-preview.2).
The bodies show that the contracts can be met. Exclude them and their
proofs from future prompts. There is no model run or score.

I chose the first two `*_sort` folders alphabetically to compare algorithms
with identical clauses. The other tasks cover a two-sided bound, a change
of state with a return value and a recursive type.

## What agrees

By inspection, all five ask for the same results as Dafny on inputs
that both languages can represent. The table compares [the pinned tasks], one folder per row,
on inputs all four can represent. There is no formal equivalence proof.

| Task | Dafny | Rattle | Verus | Lean |
|---|---|---|---|---|
| `bubble_sort` | Any sequence. Return a sorted permutation. | Same, slice to new vector. | Same relation on old and new values of one mutable vector. | Same, list to list. |
| `insertion_sort` | Same as bubble sort. | Same. | Same in-place contract. | Same list contract. |
| `linear_search` | Sorted, length at most 2147483647. Return the cut between values below the target and all others. | Same limit, order and cut. | Same, borrowed vector. | Same, array. |
| `stack_pop` | Nonempty. Return the last value and leave exactly the prefix. | Same, generic mutable vector. | Same, vector in a stack. | Same, returns the value and new stack together. |
| `bst_search` | Strict search tree, nonnegative query. Return membership. | Same. | Same membership, unsigned keys and query. | Same membership, also accepts negative queries. |

**Both sorts.** No precondition. For `i < j`, the first value must be
at most the second. Rattle's `IsSorted int_cmp` rules out `Greater`.
Dafny and Verus require equal lengths and one input index per output
position, all in range, none twice. Output `i` must equal input `p[i]`.
Rattle and Lean use `Perm` in opposite directions. Both formulations
preserve every count. Pairing the k-th copy of a value in the output
with its k-th copy in the input gives an index map, and swaps of
neighbors can carry out any such map.

Either sort meets the other's clauses. They specify neither stability
nor running time. AlgoVeri's separate [semantic check] asks whether
the code follows the description. These examples bubble the minimum
to the front in fixed passes and insert into a sorted suffix. Both use
linear stack space. Some prompts describe early stopping or a prefix.

**Lower bound.** Dafny and Verus use `i ≤ j` for input order. The extra
case `i = j` is always true. The result is nonnegative explicitly in
Dafny and by type elsewhere. It cannot exceed the length. Earlier
values must be strictly smaller, all others at least the target.
A successful lookup supplies the index bound in Rattle. Lean's default
value is unreachable. For `[1,2,2]` and `2` only index `1` works.
The Verus prompt mentions both binary and linear search. Either can
meet these clauses.

**Pop.** All three originals define `is_valid` as true. Positive length
makes subtracting one exact. Returning the last element and keeping the entire
prefix is equivalent to Lean's `old = new ++ [value]`. The mutable borrow
identifies the stack that can change, like Dafny's `modifies this`.
Equality of model values says nothing about hidden cell contents.

**Tree.** Empty is valid and contains nothing. Both subtrees must be
valid, with *all* left keys smaller and *all* right keys larger than the
root. Membership checks the root and both subtrees independently of the
search path, like set union in the originals. The Boolean must agree
in both directions.

## Where the guarantees differ

* For sorting and lower bound, Rattle and Verus use `i32`, including the
  search target. Dafny and Lean admit 2147483648. Slices and vectors
  also have machine lengths.
* Tree keys and queries are `i64` here. Dafny and Rattle allow a node with
  key `-1` and query `0`. Verus cannot encode that node but can search for
  9223372036854775808, beyond `i64`. Lean also allows query `-1`.
* Like these Dafny methods, `#[total]` requires termination and rules
  out panic on valid inputs. Arithmetic and indexing need safety proofs.
  Lean requires a total definition. Verus allows executable functions
  that do not terminate, but by default it asks for a `decreases` clause
  on their loops and recursion. Its [guide][Verus guide] calls that a
  lint, since it assumes that callees terminate.
* Rattle assumes no starvation and trusts the proof kit and compiler
  checker. Even `#[total]` permits [resource aborts](../programs/README.md#what-the-claims-dont-say),
  including an explicit call to `std::alloc::out_of_memory()`.

## Which mistakes violate a clause

[Examples.antt](proofs/Examples.antt) rules out concrete answers. For
example, `[1,1,2]` and `[1,2,2]` have equal lengths and sets, but `1`
occurs twice in the first and once in the second. The lemmas test
the predicates, not the headers. They would still pass if an `ensures`
line were deleted, so read the [headers](src/lib.rt) too.

| Task | Wrong answers excluded on valid inputs |
|---|---|
| Both sorts | Return `[2,1]` unchanged or stop after one left-to-right pass on `[3,2,1]` (order). Drop a duplicate, return empty on `[1]` or change a count (permutation). |
| Lower bound | Return zero on `[1],2` (after), the length on `[1],1` or the upper bound on `[2,2],2` (before), or one on empty (bound). |
| Pop | Return the first of `[1,2]` or zero on `[1]` (last). Keep `[1]`, remove both items of `[1,2]` or leave `[2,1]` after popping `3` from `[1,2,3]` (rest). |
| Tree | Always true on empty, always false at the root, testing just the root for a left hit, or skipping a right hit (membership). The example has root 2 and children 1 and 3. |

[Verus guide]: https://github.com/verus-lang/verus/blob/ee52eaca819fcd2198b85fc5a058343fb9dff561/source/docs/guide/src/exec_termination.md
[the pinned tasks]: https://github.com/haoyuzhao123/algoveri/tree/8e313b0e8110a781009d4b67ca93b3771b5dc9db/algoveri_data
[semantic check]: https://github.com/haoyuzhao123/algoveri/blob/8e313b0e8110a781009d4b67ca93b3771b5dc9db/src/eval/prompt/semantic_check_prompt.py
