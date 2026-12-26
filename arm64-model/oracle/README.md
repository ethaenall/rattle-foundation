# The A64 model against a processor

`cpu.c` runs one A64 word from a given state of registers, flags and memory on
the processor it is built for and prints the state after it. `compare.py`
makes random cases for every form that the model has, runs them through
`cpu.c`, asks the model through `Main.lean` (the `a64-oracle` executable), and
names the first difference: the word, its text, the state before and both
states after. Issue #136. Where the code comes from: `NOTICE`.

    lake build a64-oracle                          # in arm64-model/
    python3 oracle/compare.py                      # 200 cases per form, seed 1
    python3 oracle/compare.py --form adds_ext --count 5000 --seed 7
    python3 oracle/plant.py                        # four single-instruction faults
    python3 oracle/plant.py --mixed                # BL clears Z (native ARM64)

Run it on a machine whose processor is ARM64: Linux (`cc` builds `cpu.c`
against `linux/libkern/OSCacheControl.h`, which stands in for the Mac header
so that `cpu.c` itself stays as it is) or macOS. The exit status is 0 when
every case agrees. `.github/workflows/arm64-oracle.yml` does this, and runs the
planted bugs, on `ubuntu-24.04-arm` and `macos-15` for every change to `arm64-model/`.

On any other machine, `--cc "aarch64-linux-gnu-gcc -static" --emulator
qemu-aarch64-static` runs `cpu.c` under `qemu-user`. **That is an emulator. It
shows that the harness works and that the model agrees with qemu's reading of
the manual; it is no evidence about a processor.**

## What the single-step test compares

The 22 mnemonics of the model in 38 forms, 64-bit, each with its own edge
values (0, 1, all ones, the sign bit, carry and overflow boundaries, shift
amounts at the width). After one step, `compare.py` compares the pc, NZCV,
x0 to x29 and the 256 bytes of data that stores can reach. `--list` names the
forms; the count per form is printed after each run.

| Forms | Notes |
|---|---|
| `add`, `adds`, `sub`, `subs` as `_imm`, `_reg`, `_ext` | Rn = 31 is SP in `_imm` and `_ext`; Rd = 31 is XZR where NZCV is set (`cmp`, `cmn`), and SP, which cannot be run, where it is not |
| `and`, `orr`, `eor`, `ands` as `_reg`, `_imm` | LSL only; bitmask immediates that name a mask |
| `movz`, `movk` | all four halfwords |
| `ldr`, `str` | unsigned offset, 64-bit, aligned or not; the offset takes any of the 4096 values of `imm12`, the base lies before the data |
| `ldp`, `stp` as `_post`, `_off`, `_pre` | writeback in the two indexed forms |
| `b`, `bl`, `ret` | only the target is seen: `cpu.c` does not report X30 |
| `b_cond`, `cbz`, `cbnz`, `tbz`, `tbnz` | taken and not taken, all sixteen conditions |

SP: `cpu.c` has no SP of its own, so every case that reads SP (`add x0, sp,
#8`) gets the SP of the processor, which `compare.py` learns with one probe
instruction first and hands to the model. Nothing here writes SP, and no
load or store uses it as its base: either would change the stack that
`cpu.c` returns through.

Branch distances are -200 to 200 instructions, because `cpu.c` has 512 slots of
code and a branch must land in one. The higher bits of `imm14` (`tbz`, `tbnz`),
`imm19` (`b.cond`, `cbz`, `cbnz`) and `imm26` (`b`, `bl`) are therefore only
seen as copies of the sign: a bug in a high bit of one of these fields,
which shows only for a far branch, is not found here. (Found in review by
PrivacyOnion.)

Outside the single-step test: 32-bit forms, shifts other than LSL, the inverted logical forms,
other loads and stores, vectors, floating point, and sequences of more than
one instruction. The model decodes none of them, apart from the sequences.

## Whole functions

A single BL can land at the right address and still save the wrong return
address. The single-step harness cannot see this because it uses X30 itself.
Here a callee must return to an addition, and the caller must recover its own
FP and LR from the stack before returning. Each call uses a 16-byte frame.

Run from `arm64-model/` on Apple silicon or AArch64 Linux with Lean and `cc`.

    lake build A64 A64Test a64-oracle a64-functions
    python3 -I oracle/test_functions.py
    python3 -I oracle/functions.py
    python3 -I oracle/test_functions.py --plant

The default run uses 64 functions and 128 pairs of inputs per function.
For a longer run use `python3 -I oracle/functions.py --functions 512 --count 256 --seed 23`.
The seed, function count and input count reproduce the sequence. The
first 36 inputs per function include every pair from six edge values.
The fixed functions include an empty body and 32 nested calls.

[Functions.lean](../test/A64Test/Functions.lean) defines the input language.
Each function takes unsigned 64-bit x and y. Operations change x, with
arithmetic wrapping at 64 bits. The letters in a diagnostic mean

| Letter | Operation |
| --- | --- |
| a, s, x | Add y, subtract y, or XOR with y |
| f | XOR x with x shifted left 13 |
| t | Multiply x by five |
| m | Subtract y shifted left seven |
| c | Call the rest of the program, then add y to the result |
| - | Return x unchanged (empty program) |

For example, `cta` with x = 3 and y = 7 calls a leaf that returns 3 × 5 + 7.
The caller adds 7, restores the frame and returns 29. This is a test in
[test_functions.py](test_functions.py).

### What Lean proves

[Calls.lean](../test/A64Test/Calls.lean) proves `A64Test.Functions.correct`
by induction on the operations. Given the emitted words at the program
counter and enough space below SP, fetching and decoding them with
`A64.step` returns the specified result in X0 at the original return address.
All other registers, SP, flags, code and memory outside the frames are
preserved. `loadedImage` proves the array lookup used by the harness meets
the load condition for every aligned base at which the words fit.

### What the chip tests

[functions.py](functions.py) emits assembly from a fixed vocabulary and
links it with [observe.S](observe.S) and [functions.c](functions.c). The
processor runs only these statically linked functions. The runner reads
the words back from the executable. The driver checks the function name,
case count, input pair and initial flags of each observation against the
request, so a repeated result cannot stand in for a different case.
[The checker](Functions.lean) rejects
any difference from the Lean encoder before replaying the linked words at
their actual addresses. It compares the result, X1, SP, FP, LR, flags and
return destination to the model and the source calculation. Returning
to the observation site is how the runner observes the final PC. It does
not sample intermediate states or read memory below SP after a return.

The test with `--plant` changes only the Lean model in temporary copies.
It requires a mismatch for each change to BL, post-index LDP, STP and
shifted ADD. A build failure does not count.

The theorem covers this integer generator under the A64 model.
Hardware agreement is sampled. The comparison does not establish the
correctness of Rattle's MIR lowering, the system linker, or the processor.

## Conditional branches across calls

A caller compares two registers, then calls a function that branches on
equality. A model that changes the flags on `BL` can land at the right
address and still take the wrong branch.

From `arm64-model/` on ARM64 Linux or macOS with Python 3.9+, `cc` and
the pinned Lean toolchain on PATH, run

    cd oracle
    A64CHECK_MODEL=.. python3 -ESB -m unittest discover -s a64check -t .
    python3 -ESB -m a64check run --model .. --profile mixed --seed 23 --functions 32 --inputs 32 --json
    python3 -I plant.py --mixed

The [runner](a64check/) builds the model and reader from source in a
temporary directory. It checks the linked words, compares the processor
with a Python reference, then runs the same words in Lean. The 1,024 cases
take 19,644 model steps. The step count comes from the reference and Lean.
A mismatch exits 1 before the runner prints JSON.

The last command changes only a temporary copy of the model. It requires
function 16, input 1 to report NZCV 11 instead of 15. The
[workflow](../../.github/workflows/arm64-oracle.yml) runs this control on
Linux and the clean comparison on both processors.

The mixed cases and reader come from Ethan (@ethaenall) and contributors,
[A64 Crosscheck 0.1.0](https://github.com/ethaenall/a64-crosscheck/tree/f129aa7a1f51e968fbae4ca7dfbbd17ad068f4e6),
commit `f129aa7a1f51e968fbae4ca7dfbbd17ad068f4e6`, under Apache-2.0.
This copy requires a model and leaves out recording and playback. Review
updates here alongside the model. CI uses the files in this tree.

## Read back the Mac error table (#459)

Given a Rattle ARM64 Mach-O and the address of its `write` stub, check the
linked bytes without running the executable. On a Mac with Xcode tools,
follow the `bl` from the call to `std::raw_write` in `otool -tvV ./app`.
Use its target (the frame save, before ASLR), which varies with the build.

```sh
# From arm64-model, substituting your call target for this example.
python3 -I oracle/map_errno.py ./app 0x10000c7dc
python3 -I oracle/test_functions.py TestMapErrno
```

The reader checks the two X27-relative calls against the import slots for
`_write` and `___error` reported by `xcrun dyld_info -fixups`. It checks the
instructions around the table and all 108 bytes from `map_errno` in the
Mac backend's `runtime.rt`. For example, byte 60 is 110. The unsigned
branch after `cmp x0, #107` skips the load for 108, so the following
instruction cannot supply an extra byte. The stub negates the result.

This checks one linked stub at the supplied address. It neither runs the
load in the model nor checks what libSystem returns. The portable tests use
a captured stub in a small synthetic Mach-O layout.
