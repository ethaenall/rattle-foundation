# Notes for coding agents

This is a Rattle package. Rattle looks like Rust, but its contracts (`requires`, `ensures`) and proofs are written in AnTT, a proof language that is neither Rust nor Lean. Before you write a contract or a proof, read the full guide: run `cargo rattle guide`. It is short and its examples are tested.

## The loop

1. `cargo rattle check` reads the code and its types, and checks no contract. `cargo rattle watch` does it at every save.
2. `cargo rattle prove` checks every contract and proof. It prints `Proved` only when all of them hold. Read each open goal and copy the names it prints; do not guess one.
3. `cargo rattle status` lists each function with its contract, or says that it has none. Run it last. In a library it says `unproved` even after `Proved`: only a whole program gets a verdict, so the `Proved` line of `prove` is the answer.

## Three mistakes that everybody makes

1. Rust inside a contract. `==`, `&&`, `xs.len()` and `xs[i]` are Rust. Write `≡`, `×`, `length xs.now` and `get_elem? xs.now i ≡ Some v`.
2. A missing import. Every `.antt` file starts with the import block of the guide, and a `.rt` clause that names `get_elem?` needs a `ghost { from native.List use get_elem? };` line.
3. A loop without an invariant, or with one that forgets a fact. Each loop needs its invariant in `proofs/Invariants.antt`; start there.

## Rules

- Never weaken a contract, strengthen a `requires` or add `unproved` or `axioms` to get a `Proved`. If a claim cannot be proved, say which goal is open and why.
- A contract can be too weak and still prove. Cover every case of the result, then break the code on purpose, in a copy of the file or with a change that you undo at once, check that `prove` refuses it, and put the code back as it was before you go on.
- Edit only the files of this package. The guide's examples show where each kind of file goes.
