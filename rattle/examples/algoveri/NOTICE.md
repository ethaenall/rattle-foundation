# AlgoVeri in Rattle

The contracts in these packages translate the specifications of the AlgoVeri benchmark
(Zhao, Yang, Li, He, Li, Jin, Veeravalli, Gupta, Arora: "AlgoVeri: An Aligned Benchmark for Verified
Code Generation on Classical Algorithms", ICML 2026, https://arxiv.org/abs/2602.09464), taken from
https://github.com/haoyuzhao123/algoveri at commit 8e313b0e8110a781009d4b67ca93b3771b5dc9db
(`algoveri_data/NAME/dafny_spec.dfy` and `verus_spec.rs`). That repository is licensed under the
Apache License 2.0, as is this one. The preamble predicates and the claims were rewritten from Dafny and
Verus into Rattle contracts and AnTT definitions (a change, as the license asks to be stated); the
programs and the proofs are new work. Nothing here was written or checked by the benchmark's authors.

`./prove-all.sh` proves every package of `Rattle.json`. Every package is a library crate, so it has no
machine-code verdict; see `README.md` for what a "Proved" does and does not say here.
