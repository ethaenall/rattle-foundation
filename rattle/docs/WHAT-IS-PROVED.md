# What "proved" means

In short: when `cargo rattle prove` prints `Proved`, your program's contracts hold of its MIR (the compiler's intermediate code, the last step before machine code), and no run of that MIR has undefined behavior ([what a yes says](../../stack/cargo-rattle/README.md#prove-a-package)). A second theorem, proved once about the compiler and not by your `prove`, says that an executable built with a verdict does only what that MIR allows, on a model of x86-64 and Linux. This page goes from what you get, to what you have to trust, to the formal statement. Where a line number is named, a number may drift, so search for the name.

## What you get

For an executable that comes with a verdict, if everything under "What you have to trust" is right, then:

- **No undefined behavior,** for any arguments and environment that the loader accepts (under 2 GiB) and any schedule of threads.
- **`main`'s contract holds:** `ensures`, "never panics" if the contract says so, and "ends" if `main` is `#[total]` and no thread is starved.
- **The process does what the MIR could do.** Every fair run that is never killed makes the same system calls, with the same bytes and replies, in the same order, and ends the same way (exit code, panic, or running out of room) as some fair run of the MIR. A run that is killed, or unfair, keeps only safety: each state it reaches is explained by some run of the MIR.

The second theorem is [`IsCompiledFrom`](../compiler/backend/refinement/linux/specs/Executable.antt#L370). [`IsBuiltFrom`](../compiler/backend/codegen/specs/Program.antt#L78) joins the two. Your `prove` run checks only the first. The second was checked with the compiler's own source, so you trust that the `rattle` you run acts as its source does.

## What you have to trust

- **The checker.** AnTT's kernel and elaborator are not themselves verified ([threat model](THREAT_MODEL.md#what-is-trusted), [AnTT overview](../../antt/docs/overview.md)). By default `prove` also takes the proofs of the logic and `std` from the package after a hash check. `--recheck` redoes them from their texts.
- **The front end.** A wrong step from source to MIR gives a proof of another program ([details](THREAT_MODEL_DETAILS.md), lines 7 to 8).
- **The compiler binary.** The backend's source has the theorem, and the `rattle` you run is built without a verdict ([lines 8 and 49](THREAT_MODEL_DETAILS.md)).
- **The definitions.** MIR's semantics ([README](../logic/semantics/README.md)), the claims ([README](../logic/guarantees/README.md)) and the statement below are read, not proved.
- **The processor and system model.** The host needs eleven features (SSE3 to SSE4.2, POPCNT, LZCNT, BMI1, BMI2, AVX, AVX2, FMA), OS support for AVX, and AVX-512 if the build asks. [`CLAIM.md`](../../x86-model/x86-user/docs/CLAIM.md) says how the model is tested: its Lean twin against builds of Linux 6.18, often on an emulated processor, with the AnTT model assumed equal. It is not proved, and it misses some rare runs.
- **The environment.** The world sends only `SIGPIPE`, signals the program subscribed to, and fatal ones; no seccomp filter refuses a usual use of a call the program needs; no open file is the process's own memory (`/proc/self/mem`); descriptors 0, 1 and 2 are open. [`DETAILS.md`](../compiler/backend/refinement/DETAILS.md#what-is-assumed) lists most of it, and `CLAIM.md` the rest.
- **Fairness.** `Run-Fair` asks that no thread is starved and no step is held up forever. That is assumed of the real machine ([`CLAIM.md`](../../x86-model/x86-user/docs/CLAIM.md#fairness)). Under a real-time or deadline scheduling policy one thread can starve another, and then only safety holds.
- **Axioms.** A crate may opt into some, and every verified build prints them ([threat model](THREAT_MODEL.md#with-axioms-in-proofs)).

## What it does not say

- **Resources.** The process may end as `overflowed` at any call that reserves stack, a thread-local or tables ([`runs_out`](../logic/semantics/machine/src/Machine.antt#L58)). So an executable that overflows at once meets every contract. Run it to see that it gets anywhere. Memory and thread requests are bounded only as totals ([`DETAILS.md`](../compiler/backend/refinement/DETAILS.md#limits)).
- **Time.** Nothing bounds how long anything takes.
- **Kills.** `is_allowed` is about runs never killed. A killed process keeps safety, `always` and `main`'s limit, but not `ensures`.
- **Windows.** `is_for_linux` is Linux's. A Windows build has no proof step ([`windows.md`](windows.md), lines 9 and 134).
- **macOS.** An ARM64 verdict from a source build covers MIR. The theorem for x86-64 Linux does not cover the [Mac executable](macos.md#what-works-and-what-does-not).
- **Foreign code.** The link to your contract needs `IsVerified`, which has no foreign code ([`IsBuiltFrom`](../compiler/backend/codegen/specs/Program.antt#L82), [guarantees README](../logic/guarantees/README.md), line 44).
- **Builds with no verdict.** `rattle build`, `--unproved` and linked objects have no theorem ([details](THREAT_MODEL_DETAILS.md), lines 38 and 49). Nothing says that a build succeeds.
- **Your contracts.** `ensures true` is proved by anything, so read `specs/`. The trace holds the bytes that each call sent, not what a file ends up holding.

## Compared with CompCert

[CompCert](https://compcert.org/man/manual001.html) proves in Coq that the assembly made from its C syntax tree shows only behaviors that the source allows, or improves one that has undefined behavior into a defined one. `IsCompiledFrom` has the same shape for the bytes of the executable file, where CompCert's theorem ends at an assembly syntax tree and leaves its assembler and linker outside; and as CompCert's parsing and elaboration are outside its theorem, the front end from source to MIR is outside this one. Both speak only of source with no undefined behavior (`IsSafe` here), and neither bounds time or memory use, though here a run may also end as `overflowed` at any call that reserves stack. A behavior is a trace of input and output with its ending in CompCert; here it is the trace of system-call requests and replies with their whole buffers, and the ending, for every fair run that is never killed. CompCert's semantics of its assembly is read, not proved; here the model of the processor and of Linux is also tested and not proved ([`CLAIM.md`](../../x86-model/x86-user/docs/CLAIM.md)), and the `rattle` you run is built with no verdict.

## The formal statement

Notation: `≡` is equality, `×` is "and", `(x : T) × P` is "some `x` with `P`", `A → B` is "if `A` then `B`", `(x : T) → P` is "for every `x`", and `∥ … ∥₁` is "there is one". [`Executable.antt`](../compiler/backend/refinement/linux/specs/Executable.antt) states it:

```antt
pub record IsCompiledFrom (defaults : RuntimeConfig) (program : Program) (main : FunctionId)
    (file : File) : Type 0 where
  -- Otherwise `IsSafe` could fail with no fault, and then any file would do.
  pub is_for_linux : (program.declarations.target ≡ x86_64) × (program.system_calls ≡ linux_calls)
  pub has_signature : (f : Function)
      → program.functions main ≡ some f
      → (f.generics.parameter_count ≡ 0) × (f.parameters ≡ []) × (f.result ≡ Ty.int u8)
  pub is_executable :
      IsExecutableOf
        (record {
          program = program;
          main = call (record { id = main; generic_args = [] }) [] (scalar (Ty.int u8));
          config = defaults;
        })
        file
```

- `program` is MIR, `main` its entry, `file` the executable's bytes, and `defaults` the build settings such as stack size ([`RuntimeConfig`](../compiler/backend/refinement/behavior/src/Budget.antt)). `is_for_linux` fixes the target to x86-64 and the system calls to Linux's table. `has_signature` makes `main` take nothing and return a `u8`.
- `IsExecutableOf` has the statement of a run:

```antt
  pub runs : (host : Host) (launch : Launch) (may_hang : HangingCalls) (start : Process)
      → IsSafe (launched launch locals_size source)
      → IsHost (launched launch locals_size source) host launch
      → IsStart host may_hang file launch start
      → (allocator : Allocator)
      → RunsAs
          (launched launch locals_size source)
          host.config may_hang start
          (linux_with allocator)
```

  For every launch, host the model covers, choice of which system calls may hang, start of this file, and placement of memory by the allocator: if the MIR, launched with this launch's arguments, has no undefined behavior ([`IsSafe`](../compiler/backend/refinement/behavior/src/Behavior.antt#L169); a panic or running out of room is not a fault), then the process behaves as `RunsAs` says. `IsHost` (`Executable.antt`, lines 152 to 171) lists what the host and launch must be, and `IsStart` that the process is this file, just launched. `loads` and `no_writable_code` (lines 355 and 356) say that the file loads for every valid launch and has no segment that is both writable and executable, or an executable stack. `outside` (line 262) is the world, and `is_unfiltered` (line 163) the seccomp assumption above.
- `RunsAs` has several fields, and two carry the weight:

```antt
  pub is_explained : (now : Process)
      → Reachable x86Isa host linux (outside may_hang) start now
      → MayShow source (snapshot now)
  pub is_allowed : (run : Run x86Isa host linux (outside may_hang) start)
      → Run-Fair run
      → IsNeverKilled run.state
      → Allows source may_hang λ time. snapshot (run.state time)
```

  `is_explained` is safety: at every reachable state, some run of MIR explains what can be seen of the process. `is_allowed` is the whole behavior: every fair run that is never killed has a fair run of MIR whose clock never goes back and never stops ([`Explanation`](../compiler/backend/refinement/behavior/src/Behavior.antt#L146)). At each time the process's snapshot has the status and trace that this run shows at the matching step, and that it asked the system for no more than that run may, and was refused at least as often as that run was.
- A [`Snapshot`](../compiler/backend/refinement/behavior/src/Behavior.antt#L46) is a status (running, deadlocked, panicked, overflowed, exited with a code, crashed), the trace of system-call requests and replies with their whole buffers, and a ledger of what was asked of the system and how often it refused. Time and memory contents beyond those buffers are not in it. The reading of `ensures`, `always` and termination on top is `RunsWell` in [`Claim.antt`](../compiler/backend/refinement/linux/specs/Claim.antt#L59).

## Check it yourself

These two were run with the published Linux package of preview 2, on a new package from `cargo rattle new`:

```console
$ cargo rattle prove --recheck      # checks the logic and std from their texts, then your crate
$ cargo rattle status               # per function: proved, unproved, no-contract or foreign
```

`prove` took 11.8 seconds on four processor cores and printed `Proved` (5 steps); `prove --recheck` took 13 minutes 27 seconds and printed `Proved` after 77 steps (72 of them the logic and `std`). `status` listed the function with a contract as `unproved` before the proof run.

To read the definition of `IsVerified` itself, print it from a checkout (not from the package, whose `prove/source` has no project files, so `antt print` there says `NoModule`):

```console
$ cd rattle/logic/guarantees
$ antt print --standalone src/Verified.antt IsVerified > IsVerified.core.antt
```

Run from `rattle/logic/guarantees`, the second command wrote a core file of 1.8 MB in 2 seconds. The file does not check by itself yet: `antt check` rejects it with `UnboundName: no literals of nat are read here`, because `IsVerified` rests on the native extensions `nat`, `char` and `string`. The `antt-core` of preview 2, given `--allow-native-ext nat,char,string`, refused it with `DuplicateDefinition` of `Prim.Native.Nat.Ordering`. So nobody can yet recheck the statement from that print alone, and the page does not claim it. `IsCompiledFrom` is not in the proof kit's recipe, so printing it needs a checkout, with the mounts that `rattle/bootstrap/mounts/generate.sh` makes.
