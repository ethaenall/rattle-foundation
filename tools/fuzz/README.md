# tools/fuzz: look for miscompilations with random programs

`generate.py` writes a small program from a seed. `run.py` builds it with rustc (overflow checks on) and with a Rattle
compiler, runs both, and compares what they print and how they end.

    python3 tools/fuzz/run.py --rattle PACKAGE/build.sh --seeds 50 --o3-every 10 --baseline-every 5
    python tools\fuzz\run.py --rattle %USERPROFILE%\.rattle\current\build.cmd --seeds 50 --o3-every 10
    python3 tools/fuzz/generate.py 17                                    the program of seed 17
    python3 tools/fuzz/generate.py 17 floats,slices                       only these groups of constructs
    python3 -m unittest discover -s tools/fuzz -p 'test_*.py'            no Rattle compiler needed

It needs Python 3.12 or newer, rustc, and a Rattle package. Builds run one at a time. Every seed is built as a plain (dev)
build, called `default` in the output. `--baseline-every N` also builds every Nth seed with `--baseline`, `--o3-every N` with
`-O3` and `--whole-program-every N` with `-O3 --whole-program`; the last two take much longer than the default build.

## What a run says

| Word | Meaning |
|---|---|
| `same` | same output, same end |
| `differs` | a miscompilation, or a difference that nobody has written down yet |
| `crashed` | the compiler failed without refusing the program |
| `refused` | Rattle says no to a program that rustc accepts. A gap in the dialect, counted apart |
| `slow` | a build passed `--build-timeout` |
| `generator` | rustc refused the program: a fault of `generate.py` |

A seed that is not `same` is kept in `fuzz-out/seed-N/`: `p.rt`, `p.rs` and `report.txt`. The same seed gives the same program
as long as `generate.py` is unchanged, so keep the files, not only the number.

Exit status: `0` no difference, `1` a difference or a crash, `2` the run cannot be trusted (`generator`, `slow`, or nothing
compared).

## The one difference that is expected

A panic ends a rustc program with status 101 and a Rattle program with `SIGILL` on Linux or `0xC000001D` on Windows
([REFERENCE.md](../../rattle/docs/REFERENCE.md#a-panic-aborts)). `run.py` takes these as equal when both report the same
message at the same line. It does not compare the column. The report of a panic in 128-bit arithmetic names no place
(`panicked: attempt to add with overflow`); `run.py` takes that as the same panic when the message is the same, and counts it.

## What the programs have

The base: integers from 8 to 64 bits, with the wrapping, checked, saturating and overflowing methods, bit operations, shifts and
`as`; `if`, `match` (ranges, `|`, guards), `for`, `while`, `loop` with a value, labeled `break` and `continue`, `return`; arrays,
`Vec`, structs, enums, and calls that pass structs by value and by `&mut`. About one seed in five may panic.

On top of it come groups of constructs. A seed takes each group by chance (half of the seeds have it), so a construct that Rattle
refuses spoils only the seeds that have it. `--features a,b` limits a run to those groups (`none` for the base alone); with the
same list a seed gives the same program again. `generate.py` has the list, `FEATURES`.

| Group | What it adds |
|---|---|
| `ints` | `u128`, `i128`, `usize`, `isize` |
| `intops` | `leading_zeros`, `swap_bytes`, `from_be_bytes`, `abs_diff`, euclidean division, `checked_pow`, shifts with `checked_` and `overflowing_`, `signum`, `try_from`, `From`, `clamp`, `cmp`, `div_ceil`, `ilog` |
| `floats` | `f32` and `f64`: `+ - * / %`, `sqrt`, rounding, `mul_add`, `from_bits`, comparisons, casts both ways; literals with more digits than the type holds; a NaN is made one value before `to_bits`; printed as bits and with `{}`, `{:?}`, `{:.3}`, `{:e}` |
| `refs` | references in variables (`let r = &mut x`), reborrows, `mem::swap` and `replace`, `get_mut`, `split_at_mut` |
| `slices` | `&v[lo..hi]` and `&mut`, slice patterns (`[a, .., b]`, `[x, rest @ ..]`), array patterns, sorting, rotating, filling, chunks and windows |
| `strings` | `String`, `&str`, `char` (also not ASCII), the `str` methods, `parse`, `match` on a string |
| `fmt` | width, fill, alignment, sign, `#`, `x`, `o`, `b`, `e` on integers; `{:?}` and `{:#?}` of arrays, tuples, `Option`, ranges, `Rc`, `RefCell`, derived `Debug` |
| `closures` | iterator chains with closures, closures that change what they capture, `move`, functions that take or return closures |
| `traits` | generics, associated types and consts, default methods, operators, derived `Ord` and `Hash`, a user `Iterator` |
| `dyn` | `Box<dyn Trait>`, supertraits, `Rc`, `Weak`, `RefCell`, `Cell` |
| `drop` | `Drop` with the order of the drops in scopes, temporaries, moves, `match`, loops and `return` (never in a seed that may panic: Rattle aborts on a panic, rustc unwinds) |
| `order` | the order in which operands, arguments and fields are evaluated, shadowing |
| `consts` | `const`, `const fn`, `static`, const generics, wrapping arithmetic in constants |
| `atomics` | the atomic integers with every operation |
| `collections` | `HashMap` (read in sorted order), `BTreeMap`, `VecDeque`, `BinaryHeap`, sets, big sorts that must be stable |
| `unsafe` | raw pointers, `ptr::copy`, unaligned reads and writes, `alloc`, `MaybeUninit`, `Vec::set_len` |
| `layout` | `size_of`, `align_of` and `offset_of!` of `repr(C)` types, `repr(u8)` enums, `transmute` |
| `patterns` | enums with payloads of many shapes, and matches with nested patterns, `x @ 1..=5`, or-patterns, ranges, guards, a tuple of scrutinees, binding by reference |
| `abi` | functions with up to 14 parameters (integers to 128 bits, floats, arrays, tuples, structs, `Option`, `Result`, `&mut`) and results of those shapes, called directly, through a function pointer and a closure, and recursion with big values |
| `kernels` | loops of 20 to 700 rounds that an optimizer works on: division and remainder by constants of every integer type (powers of two, one off a power of two, primes, the largest values), wrapping induction variables, 128-bit multiplication and division, modular powers, sieves, three sorts, 4 by 4 matrices, prefix sums, bit counting, float iterations and casts |
| `counted` | iterator chains over arrays and `Vec`s (`map`, `filter`, `zip`, `scan`, `flat_map`, `map_while`, `step_by`, `take_while` and others, with fourteen kinds of end) whose closures with an effect count when they run, and the program prints the counts, so that the order and the number of calls show |
| `captures` | closures that capture a variable or one field of a struct, with `move` or by reference, called twice, with the other fields printed beside |

In `counted`, `zip` comes before any closure with an effect, since Rattle's may take one item more than Rust's
([THREAT_MODEL_DETAILS.md](../../rattle/docs/THREAT_MODEL_DETAILS.md)).

Not yet: threads, `async`, unions (Rattle refuses them), integer overflow in constants that rustc rejects, anything that reads a file or
the clock. Nothing shrinks a failing program, and Rattle's interpreter is not compared.
