# A kernel for AnTT, in Rattle

The aim is a program that decides whether the declarations of a core text are well typed, as AnTT's two Rust kernels do, with a
proof that it accepts only what a written transcription of the rules derives. **Of that proof six parts exist: the fence, levels, substitution, the steps of evaluation that need no type (β, and those at a face), the arithmetic of numerals, and the procedure that decides what cofibrations entail.** It has the
rules of universes and levels, functions, records (literal and declared), data declarations with their eliminators (parameters, indices, several sorts, constructors with dimensions and faces), `let`,
annotations, definitions and axioms; the interval, cofibrations, systems, partial types, cubical subtypes and extension types; `coe` and `hcom` at every type, with `fcoe` and `tcoe`;
V types and composites of types; proposition symbols and sealed constants; and the native extensions `nat`, `char` and `string`, of which it takes nothing on trust.

It stays a separate program. Neither `antt check` nor `antt-core` calls it, and nothing trusts its answers.

| Folder | Contents |
|---|---|
| `src/` | The kernel, in Rattle's Rust dialect: a fault in it aborts, and an abort is no yes |
| `cli/` | The program, `rattle-kernel` |
| `corpus/` | What the two Rust kernels say of each fixture, and of 25,637 mutants of the accept fixtures and of the accepted files of `tests/`. [How it was made](corpus/README.md) |
| `tests/` | Core texts for the rules that the kernel has, each with its verdict in the first line. The Rust kernels agree with every one that they can read: `native/` has some over modules of its own, and `library/` some whose items are partly refused |
| `tools/` | The harness |
| `specs/`, `proofs/` | The rules, transcribed in AnTT, and the proofs of the contracts in `src/` |

| File of `src/` | What it does |
|---|---|
| `lexer`, `parser`, `tree`, `print` | Core text to a tree, and back |
| `fragment` | The fence: refuses a file with any form or declaration that has no rule here, before anything is decided |
| `scope` | Names to numbers: bound variables are indices, and the variables of the context are numbers of their own |
| `class` | The walk of `raw-terms.md`: each place asks for text of one class, under a face that cannot hold too |
| `level`, `term` | Levels in a normal form; terms and substitution |
| `cof` | Cofibrations: what is assumed, what it entails, and the conjunctions that cover a hypothesis |
| `kan` | What `coe`, `hcom` and `tcoe` compute to at each type |
| `universe` | V types and composites of types: when they are formed, what is in them, and `coe` and `hcom` at them |
| `boundary` | The faces of a constructor: their equations, the grammar of the terms on them, and the dependent reading that types the eliminator's methods |
| `eval`, `conv`, `check` | Evaluation by substitution, conversion directed by the type, typing. An answer is kept and found again by a digest of the terms, and it is used only if the terms are the same text under the same context and hypotheses |
| `signature`, `data` | Data declarations: their shape with strict positivity; their typing, the eliminators and how these compute |
| `native` | Literals as constructor terms, and the operations of the extensions |
| `load` | The declarations of a file, one after another, and files that build on each other |

## The comparison

A kernel reads one file and prints one line: `accept` (exit status 0), `reject KIND ITEM` (1), `limit WHAT` (3), or `unsupported WHY ITEM` (4), which is
a refusal too. As with `antt-core`, `--allow-axioms NAME,...` lets the axioms of these names through, and without it a file with an axiom is refused. `--allow-native-ext nat,char,string` reads native literals, and `--library FILE...` checks files that build on each other. Run these from this folder. `ANTT_TOOLS` names the folder of `antt` and `antt-core`.

```sh
python3 tools/reference.py            # asks the Rust kernels about each fixture whose hash is new
python3 tools/reference.py --summary
python3 tools/mutate.py               # the same, about each mutant
python3 tools/mutate.py --summary
python3 tools/compare.py KERNEL [--mutants] [--area AREA] [--why]
python3 tools/library.py KERNEL       # antt/lib, against antt-core
python3 tools/library_mutants.py KERNEL COUNT SEED FILE...   # wrong versions of a library's items
python3 tools/closures.py KERNEL FOLDER FILE.antt...   # modules with all that they rest on, one library
python3 tools/bench.py KERNEL          # time and memory of the three kernels
python3 tools/controls.py BUILD       # plants each of 547 faults in a copy of the kernel
```

`compare.py` exits with 1 if the kernel accepts a file that the header or any of the three verdicts refuses. Two stubs test it: over the fixtures,
`tools/stub_unsupported.sh` scores 0 `FALSE_YES`, and `tools/stub_accept.sh` 1,181 (before `tests/`
was added), one for each file that is not accepted by all.

| | Files | Agrees: yes | Agrees: no | `unsupported` | Wrong no | Wrong yes |
|---|---:|---:|---:|---:|---:|---:|
| AnTT's fixtures and judge tests | 2,296 | 1,115 | 1,179 | 2 | 0 | 0 |
| `tests/` | 340 | 74 | 266 | 0 | 0 | 0 |
| Mutants | 25,637 | 3,539 | 22,079 | 19 | 0 | 0 |

What is `unsupported`: a declaration that takes a name under `Prim`, which `antt-core` refuses and no rule does (2 files and 13 mutants). Six mutants meet the step limit.

`controls.py` catches 530 of its 547 planted faults. The seventeen survivors change no answer:

- Others stand before four of the checks. No rule asks for the fields of a declared record that lacks a parameter, which is no type. The walk refuses a pretype before
  `hcom` does. A later constructor in a face is out of scope. And two `tcoe` of one line and one argument have the same indices, since the argument's type has them.
- The same holds of four faults in the comparison of two `cap`: their argument is one neutral term, whose type gives the composite.
- Three wrong parts of a `vin` or a `box` that a Kan rule builds are never read: at the face where such a part counts, the type is another, and `coe` or `hcom` is computed anew there.
- A β step that also opened a cube would meet none, since a cube has no function's type. (The proof of `src/steps.rt` does see this one.)
- Typing need not count a constructor's fields, since the walk before it does. Machine arithmetic is asked again after an operation's head is computed. No wrong answer is known from numbers whose
  `suc` takes something else than a number, which are not given any arithmetic.
- An answer about two terms need not keep what is assumed of a variable that only their type has: they have that type only under the assumption, so they are not compared at it without.
- An item that `--library` refuses could stay in the tables, since its name is taken back and nothing else leads to it.

`BUILD SOURCE OUTPUT` is a command that builds the program from a copy of this folder.

```sh
(cd ../..; bazel build //examples/kernel/cli)                      # with its proofs, about 30 seconds after the standard library's
python3 tools/round_trip.py ../../bazel-bin/examples/kernel/cli/cli
```

**What the proofs say so far.** The build's verdict is Rattle's: no undefined behavior, and the contracts of `src/fragment.rt`, `src/level.rt`, `src/cof.rt`, `src/term.rt`, `src/steps.rt`, `src/numerals.rt`, the records' fields in `src/eval.rt`, and two functions of `src/conv.rt`. `fragment` lets a file through only if every node
of every declaration is of a kind that `specs/Fragment.antt` lists with the row of its rule, and every axiom is one that the caller allows. Each function of `level.rt` is proved to do
what its row of section 5 of `theory.md` says (T5.1 to T5.5, transcribed in `specs/Levels.antt`): `equal` and `at_most` say yes only of levels that are equal, or
in order, under every assignment.

`specs/Cofibrations.antt` transcribes the rules for truth of cofibrations (rows J0, C3, C4 and C6 to C10) as a relation with one constructor for each rule. Proved of `cof.rt`:

- When `holds`, `entails` or `equivalent` says yes, the rules derive it from every context that the assumed atoms describe. When it says no, nothing is claimed.
- The conjunctions of `clauses` cover the hypothesis: what is derivable under each of them is derivable under it.
- `for_all` is the quantifier of section 16.2 of `theory.md`, and what it gives holds at every dimension.
- `is_of_symbols` accepts only the shape that row Δ6 asks of a seal's face.

`proofs/Truth.antt` gives the relation a model in two values, so it does not derive everything, and applies the theorem to an example that meets its premises. The proofs do not
cover that the assumed atoms describe the context of the checker, that each symbol carries the bound it was declared with (a premise, `Fits`), nor that `for_all`'s caller names the right variable.

In `term.rt`, `is_same_text` says yes only of equal terms. An answer that is found again by its digest rests on it, whatever the digest is. So does `Kept`, which keeps one copy of equal terms of the items.

Substitution (`instantiate`, `replace_free`, `bind` and their like) gives the term that `specs/Substitution.antt` defines, form by form, binders counted. The numbers that a node keeps, how far
its variables reach, are an invariant of the type, and `proofs/Substitution.antt` proves that a term out of reach is unchanged, which the code uses to go around it. One thing is left out: whether a value has loose
variables of its own, which would need renumbering and which no caller but `beta` is proved to avoid. `at_levels` gives a term at the levels of an instance (T5.6): under every assignment, what it gives is
the term at the values of those levels, as `specs/Instances.antt` reads both.

`specs/Computes.antt` transcribes the β rules (P1, P3, P4, J5, J6) and those of `let` and `the` (Δ2) as a relation between terms. In `src/steps.rt`, β at any number of arguments, a field of a
literal, a cube at dimensions, `out_s` of an `in_s`, `let` and `the` are proved to be such steps. It is a claim about terms without their types.

`specs/Faces.antt` transcribes what a term is where a cofibration is true: a system (X1), `coe` and `hcom` where `r = s` or on a tube (H1, H2), `fcoe` and `tcoe` (N5, N6), and V types and composites with their
elements (P6.1 to P6.6, P7.3 to P7.6). `at_face` in `src/steps.rt` is the one place where the kernel uses these rules on a term, and each of its answers is proved to be by one of them, from the
assumed atoms by the theorem on cofibrations above. (The boundary of an extension type and of a cubical subtype is not among them, since it needs the type of the term.) Not proved: evaluation as a whole, which puts these steps together, finds head forms again in a table, unfolds
definitions, and has the Kan operations' and the eliminators' rules besides.

`specs/Records.antt` transcribes which type a record's field has: in a literal, after the elements before it (M2), and in an element, after its projections (P3). `Fields` in `src/eval.rt` is
proved to give those types, and to build a record from the elements for its fields.

`specs/Rows.antt` transcribes the boundary of an extension type at dimensions (P4) and a composite's sides at one (H1), and `rows_at` and `tubes_at` in `src/conv.rt` are proved to be those.

`specs/Tables.antt` says what the kernel's tables hold: the type and the body of a definition, a record's type, and the types of a sort and its eliminator are closed terms, and each field of
a record names only the parameters and the fields before it. It is an invariant of the tables' types, so no code can break it. This is about scope only, and says nothing of typing.

Head forms and answers of conversion are kept for one item, and found again under the same context. A context has a number, which another gets only if its variables have the same types and
values. A term is kept with those assumed equations that are about variables no later than its own: each equation says what a variable is by earlier ones, so the others are never looked at. This
has no theorem. Fourteen of the planted faults are in it.

`specs/Judgments.antt` transcribes the typing rules for universes, functions, records and definitions, with checked example
derivations in `proofs/Examples.antt`. **No theorem connects the typing code to those rules yet**, so nothing proved says that an accepted file is well typed. Only
tests say that. For the reader: on all fixtures and mutants, what the reader takes prints back to the same tree, and what it refuses `antt check`
refuses as `Parse`.

## Native literals

`\nat 5` is read as `suc (suc (suc (suc (suc zero))))` over the declarations of the extension's own module, and a text as the list of its characters. The file, or one before
it, holds that module as core text, and it is checked like any other. An operation of the module is a sealed constant. At literals it is what its own checked term computes to
under its seal, which is the reading that `sealed.md` gives for a checker that does not trust the extension.

For `+ * - / % ^ min max compare` that would take a step for each unit. Machine arithmetic answers instead, but only after conversion has found that the checked term has the equations
of the operation at `zero` and at `suc m`, with variables for the numbers. By induction the two then agree at all numerals: `proofs/Numerals.antt` proves it for
each of these operations, in any type with a zero and a successor, and `src/numerals.rt` is proved to give the numbers that `specs/Numerals.antt` names. That conversion is right about the equations is not proved. In
27 tests of `tests/native` one equation of a module is wrong; there the module's value is taken and not the machine's.

A number of more than 64 bits is `unsupported`.

This part had a wrong yes, which no fixture showed. A literal took its constructors by name, and only the reader counted a constructor's fields. So over a module of one's own whose `suc` also
has a dimension, `\nat 1` left that dimension out, and a closed proof of the empty type followed. The walk over each term now counts the fields, as `raw-terms.md` asks
(`ConstructorArity`), and `tests/native/reject/AProofOfTheEmptyTypeFromANumeral` is that proof.

## A library

`tools/library.py` prints each module of `antt/lib` as core text and gives all of them to one run of each kernel, the ones that others rest on first. `antt-core` has the names under `Prim` built in; this
kernel gets them as one more file.

| `antt/lib` | |
|---|---:|
| Modules | 293 |
| Items that `antt-core --kernel new` accepts | 21,653, all |
| Items accepted here, with 432 under `Prim` | 22,051 of 22,085 |
| Items that are ill typed by this kernel and not by `antt-core` | 0 |
| Modules accepted here whole | 285 |
| `unsupported wide-numeral`, or resting on such an item | 34 items |

`antt/port` passes too, item by item: 161 modules of `cubical` (7,971 items), and 218 of `collections` and `seplogic` (13,665 items), with no refusal.

**Mathlib.** Printing each of its modules would take about 50 hours of processor time, so `tools/closures.py` takes some modules with everything that they rest on (`antt print --standalone`) and makes one library of them.

| Closures, core text | Items | Accepted here | Time and memory here | `antt-core --kernel new` |
|---|---:|---:|---:|---:|
| `Geometry.Euclidean.Angle.Incenter`, `Probability.BorelCantelli`, `CategoryTheory.Abelian.FreydMitchell`; 1.4 GB | 119,864 | all | 258 s, 2.4 GB | passed, 181 s, 5.5 GB |
| these and `RepresentationTheory.Homological.TateCohomology.Basic`, `InformationTheory.KullbackLeibler.DataProcessing`, `LinearAlgebra.RootSystem.GeckConstruction.Basis`, `NumberTheory.ModularForms.EisensteinSeries.QExpansion`; 3.5 GB | 204,587 | all | 596 s, 3.9 GB | passed in four runs of 121 to 181 s, 4.7 to 5.5 GB |

Of 4,000 wrong versions of items of the first three closures (`tools/library_mutants.py`) this kernel accepts 103, and `antt-core` accepts these too: the change was one that keeps them well typed.
Of 8,000 of `antt/lib` it is 369.

In one run over all seven, `antt-core` finds its table of terms full, so it had the first three together and the others in three runs. `antt` itself cannot print the closure of `ElladicCohomology`: it has more than 5,000,000 nodes.

## Time

The median of five runs of `tools/bench.py`, one job, on a machine of 32 cores whose load was 36: seconds of processor time, and the most memory of a process.

| | This kernel | `--kernel new` | `--kernel proved` |
|---|---:|---:|---:|
| AnTT's 1,116 fixtures in `accept`, a process each | 2.48, 68 MB | 18.30, 20 MB | 18.44, 37 MB |
| `std.Sorted`, with what it rests on | 0.20, 32 MB | 0.30, 52 MB | 0.31, 48 MB |
| `std.Former` | 0.14, 28 MB | 0.19, 39 MB | 0.21, 43 MB |
| `solver.Order` | 0.52, 60 MB | 0.46, 65 MB | 0.49, 67 MB |
| `native.Bits` | 0.35, 59 MB | 0.42, 62 MB | 0.38, 70 MB |
| `antt/lib` | 9.06, 407 MB | 4.16, 212 MB | 5.14, 234 MB |

`antt-core` starts slowly, which is most of its time on the fixtures. All three refuse two of the 1,116, whose names stand under `Prim`.
