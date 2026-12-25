# Rechecking a verdict

A verdict is normally checked by the compiler's own binary. `recheck.sh` checks it again with only AnTT, and then has the small backend compile the MIR that was proved. So the executable meets its claim even if the compiler that made the proofs was wrong. If you don't trust the proofs' author, or the compiler that made their caches, set `KERNEL=both`. A hostile compiler also must not be able to change this tree or AnTT, so run it in a sandbox, or recheck in a fresh checkout that is given only its caches.

1. AnTT checks the claim, from `claims/` and the crates' `specs/`.
2. The verdict's MIR is written out as modules, with search trees for the backend.
3. AnTT checks the logic, the model of x86, the backend's proof, those modules and `Result.antt`, whose `Wanted` is the statement.
4. `antt-core` checks all of that and the compiler's files again, and then a term of that type. The compiler's copies of what the claim cites have to print as those of step 1 do.
5. `../assemble.sh` runs the backend on the modules.

With `MIR` and `LISTING` set, step 2 takes the modules from a file of MIR. That shows that the proofs are of the MIR that a given front end makes, and leaves the proved part of the file in `cut.mir`.

The proof has to be for the compiler's default type depth, unless `MAX_TYPE_DEPTH` names another.

Set `KERNEL=both` for a release too. By default only AnTT's proved kernel runs, whose theorem doesn't cover sealing. `both` adds the kernel that AnTT itself uses, so that proofs or caches crafted against a fault in one of them do not pass. `KERNEL=new` runs that other kernel alone.

## From source to a proved compiler

```sh
./bootstrap.sh
bazel build --define checked=off //compiler/cli/verified
bootstrap/recheck/listing.sh build/listing
bootstrap/recheck/mir.sh build/listing compiler/cli/verified > build/verified.mir
caches=$(bootstrap/recheck/caches.sh compiler/cli/verified) &&
  MIR=$PWD/build/verified.mir LISTING=$PWD/build/listing RUN_UNDER= \
  bootstrap/recheck/recheck.sh verified build/verified $caches
```

Build `verified` without `--config=small-disk` (see [Less disk](../../README.md#less-disk)): that option drops the caches that `caches.sh` lists, and it refuses to list none.

Each step has passed, but with other scripts in place of Bazel and `listing.sh`. These commands use no sandbox. To rule out a hostile stage, set `KERNEL=both`, set `RUN_UNDER` to a sandbox for steps 1, 4 and 5, and run step 2 in one. It has to end all of a step's processes before it returns. Even so, Cargo runs outside the sandbox on two files that stage 1 writes, `antt.shims` and `rattle.imports`. So a hostile stage 1 can have the compiler's binary include any file that you can read.

| Step | What it gives | What it trusts, besides the list below |
|---|---|---|
| 1 | Stage 1, which acts as its MIR does, and later stages that it builds | The reference front end, and that its MIR never faults |
| 2 | Proofs of `verified`, by the last stage | That no stage could change this tree or AnTT |
| 3 | `listing`, which has the front end, and is built as stage 1 is | The same as step 1, but its own source has no proof of safety |
| 4 | `verified`'s MIR, by `listing` | The front end's source |
| 5 | A check that those proofs are of that MIR, and a proved compiler | The source of `cli/listing` and `quote`, and `quote.awk`, which turn that MIR into modules |

So `verified`'s source is proved, with all three backends, and `build/verified` meets its claim, with no more trust than that in a binary that they built. **That doesn't cover stages 2 to 5.** They are compiled a crate at a time and linked with an image, by code that has no theorem. `rattle` also links AnTT as foreign code.

Step 3 takes as long as stage 1. The last step takes about 35 minutes on 16 cores, and 33 GB. With `KERNEL=both` it needs about 41 GB.

## What is trusted

- AnTT, `antt-core`, and the toolchain that builds them.
- The logic's definitions, the model of x86-64 and Linux, and [the statement of the backend's theorem](../../compiler/backend/refinement/DETAILS.md#reading-order).
- The claim, the specs that it cites, and `types/`. The compiler makes those types from a crate's source, so read them beside it.
- `Result.antt`, `Meets` in the proof's `Index`, and [what the backend's theorem trusts](../BACKEND.md#what-is-trusted), but for the reference.
- These scripts, with `../assemble.sh`, `../modules.sh`, `../steps.sh` and `../mounts/generate.sh`. `quote.awk` counts only with a file of MIR.

## What a compiler's claim leaves out

- It says nothing unless the exit status is 0, so check that. A compiler that always fails or never ends meets it.
- An output that overflows at once counts as compiled.
- The output is right only if the input's MIR has all that it names, gives each static a value of its type and never faults, at the limits in the file. Step 5 shows that of `cut.mir`.
- `verified` claims nothing of its step `mir`.
- Only a claim at the lowest levels, `Claim {0, 0}`, can be rechecked, and only of a program with no `async` code, `asm fn` or foreign function.
