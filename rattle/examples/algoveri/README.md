# AlgoVeri in Rattle

The 77 tasks of the AlgoVeri benchmark, each as a Rattle package: a contract translated from the
benchmark's specification, a program, and proofs in AnTT. `NOTICE.md` names the source and license.

`./prove-all.sh` proves every package of `Rattle.json` with `cargo-rattle prove`. Packages whose names
end in `common` hold what several tasks share; they are not tasks.

## What a "Proved" says here

The code meets the contracts written in this folder, under the released proof kit and its unverified
checker. All packages are libraries: no program calls them, so there is no machine-code verdict. The
contracts are our translation; the benchmark's authors have not looked at them. Every function is
`#[total]`, and there is no `unproved` and no axiom. The proofs were written with Rattle's
documentation at hand, so this says nothing about how hard the tasks are for a model on its own.

## How the contracts follow the benchmark

The contracts were written from the Dafny and Verus texts, with these differences:

- Machine integers follow Verus (`u64`, `i32`, `usize`); Dafny and Lean use unbounded integers, so
  our domain is smaller there. Text is bytes (`u8`), except in `longest_common_subsequence`, which
  takes `u32`.
- The ring buffer tasks take `T: Copy + Drop`, as Verus takes `T: Copy`; Dafny takes any `T`. The
  stack and queue tasks take any `T`.
- Lean was compared only in places. Its `bellman_ford` `well_formed` allows two equal edges, ours
  does not (as Dafny and Verus); `kruskal` follows Dafny and Verus, not the weaker Lean statement.
- `llrbt_flipcolor`: Verus's unconditional clause cannot hold (a black node 5 with two red children
  5), so the clause is Dafny's `res.is_bst() == node.is_bst()`.
- `maxheap_push` requires that the storage has room for one more value, as Dafny and Verus do; Lean
  does not.
- `push_relabel`: the flow is a function that is zero outside the nodes, not a finite map.
- `jump_game`: `can_reach` is stated as data that contains the path, which is not weaker.
- `splaytree_splay`: Lean omits the last clause of Dafny and Verus; it is proved here.
- The zig, zig-zag and zig-zig specifications do not fix the shape of the result. That is so in the
  benchmark too.

All 77 contracts were read a second time, against the Dafny and Verus texts, by readers who did not
write them. No postcondition was found weaker than theirs, apart from the `llrbt_flipcolor` clause
above. In the first 15 tasks (in alphabetical order) termination was missing in six (ac_automata,
bellman_ford, bfs, bipartite_check, coin_change, cycle_detection) and was added. The stack and queue
tasks asked for `T: Copy + Drop`, which the benchmark does not; the bound was removed.

## Where the program is not the algorithm that the task names

The specifications fix the result, not the method. These programs are simpler or different:

| Task | What the program does |
|---|---|
| ac_automata | plain scan for each pattern, not Aho-Corasick |
| bellman_ford | runs n rounds over all edges |
| bipartite_check | propagates the smallest label, no stack |
| cycle_detection | looks for a walk of n edges, no DFS |
| dijkstra | scans an array, no heap |
| edmond_karp | residual matrix; that the BFS path is shortest is not proved |
| scc_tarjan | not Tarjan: the set each node reaches, then mutual pairs |
| topological_sort | repeatedly takes a node with no unplaced predecessor, O(n²m) |
| max_matching | augmenting paths, one depth-first search for each free node, until a round adds none |
| push_relabel | relabel raises by one; the active node is found by a linear scan |
| kmp | uses the failure table; linear running time is not proved |
| k_smallest | sorts the whole vector, not quickselect |
| kruskal | insertion sort of the edges, quick-find |
| knapsack_01, knapsack_unbounded | one-dimensional table |
| longest_increasing_subsequence | O(n²) |
| longest_palindrome_substring | expands around each center, not Manacher |
| linearsys_gf2 | Gauss-Jordan |
| queue_dequeue | shifts the elements of a vector, O(n) |
| unionfind_find, unionfind_linkroots | path halving; union by rank, flattening if a rank would reach n |
| llrbt_* | the direct operations; delete after Sedgewick |

No running time is part of any contract.

## Wrong programs

A contract that any program meets proves nothing, so wrong programs were given to the prover: three
each for 42 tasks, one each for the other 35, and one more each for segmenttree_build,
segmenttree_modify and the shared sort. All 164 were refused. A refusal alone can come from a hand
proof that no longer fits, so it shows little by itself: of the 35, only 18 are refused with a goal
left open. That the wrong program breaks the contract was shown as follows. In the first 15 tasks,
each was run as plain Rust on small inputs, and breaks its contract on the input in the table below.
For all others, an input was worked out by hand or with a Python model, not with compiled Rattle.
The wrong programs, and the inputs for the other 62 tasks, are not part of this folder.

| Task | Wrong program 1 | 2 | 3 |
|---|---|---|---|
| ac_automata | `haystack [] patterns [[], []] -> [(0, 1), (1, 1)]` | `haystack [] patterns [[], []] -> []` | `haystack [] patterns [[], []] -> []` |
| bellman_ford | `graph [[(0, 0)]] start 0 -> None` | `graph [[(0, -1)]] start 0 -> Some([Some(-1)])` | `graph [[(1, -1)], []] start 0 -> None` |
| bfs | `graph [[]] start 0 target 0 -> Some(1) (wanted: Some(0))` | `graph [[1], []] start 0 target 1 -> Some(2) (wanted: Some(1))` | `graph [[2], [0], []] start 1 target 2 -> None (wanted: Some(2))` |
| binary_search | `seq [-1] target -1 -> 1` | `seq [-1, 0] target 0 -> 0` | `seq [-1] target 0 -> 0` |
| bipartite_check | `graph [[1], []] -> None` | `graph [[0]] -> Some([true])` | `graph [[0]] -> Some([true])` |
| bracket_matching | `s ")(" -> true` | `s "(" -> true` | `s "(" -> true` |
| bst_delete | `tree Node(1, Empty, Node(2, Empty, Node(4, Node(3, Empty, Empty), Empty))) v 4 -> Node(1, Empty, Node(2, Empty, Empty))` | `tree Node(1, Empty, Empty) v 0 -> Empty` | `tree Node(1, Empty, Node(2, Empty, Empty)) v 1 -> Node(1, Empty, Empty)` |
| bst_insert | `tree Node(1, Empty, Empty) v 0 -> Node(1, Empty, Empty)` | `tree Node(1, Empty, Empty) v 1 -> Empty` | `tree Node(1, Empty, Empty) v 0 -> Node(1, Empty, Empty)` |
| bst_search | `tree Node(1, Empty, Empty) v 0 -> true` | `tree Node(1, Empty, Empty) v 1 -> false` | `tree Empty v 0 -> true` |
| bst_zig | `tree Node(2, Node(1, Empty, Empty), Node(3, Empty, Empty)) -> Node(1, Empty, Node(2, Node(3, Empty, Empty), Empty))` | `tree Node(2, Node(1, Empty, Empty), Empty) -> Node(2, Empty, Node(1, Empty, Empty))` | `tree Node(3, Node(1, Empty, Node(2, Empty, Empty)), Empty) -> Node(1, Empty, Node(3, Empty, Empty))` |
| bst_zigzag | `tree Node(3, Node(1, Empty, Node(2, Empty, Empty)), Node(4, Empty, Empty)) -> Node(2, Node(1, Empty, Empty), Node(3, Node(4, Empty, Empty), Empty))` | `tree Node(3, Node(1, Empty, Node(2, Empty, Empty)), Empty) -> Node(1, Node(1, Empty, Empty), Node(3, Empty, Empty))` | `tree Node(4, Node(1, Empty, Node(3, Node(2, Empty, Empty), Empty)), Empty) -> Node(3, Node(1, Empty, Empty), Node(4, Empty, Empty))` |
| bst_zigzig | `tree Node(3, Node(2, Node(1, Empty, Empty), Empty), Node(4, Empty, Empty)) -> Node(1, Empty, Node(2, Empty, Node(3, Node(4, Empty, Empty), Empty)))` | `tree Node(3, Node(2, Node(1, Empty, Empty), Empty), Empty) -> Node(2, Empty, Node(2, Empty, Node(3, Empty, Empty)))` | `tree Node(4, Node(3, Node(1, Empty, Node(2, Empty, Empty)), Empty), Empty) -> Node(1, Empty, Node(3, Empty, Node(4, Empty, Empty)))` |
| bubble_sort | `v [-1, 0] -> [0, -1]` | `v [0, -1] -> [0, -1]` | `v [0, -1] -> [-1, -1]` |
| coin_change | `coins [1] amount 1 -> -1 (wanted: 1)` | `coins [1] amount 0 -> 1 (wanted: 0)` | `coins [2] amount 1 -> 0 (wanted: -1)` |
| cycle_detection | `graph [[]] -> true` | `graph [] -> true` | `graph [[0]] -> false` |
