# bisect

`find_fault.py` finds the pass of the MIR optimizer, and the function, that a fault in an `-O3` build needs: a program that is wrong, crashes or is slow only when optimized.

Write a script that builds the program with the options it is given, runs it, and exits 0 if the fault shows or 1 if it doesn't:

```sh
#!/bin/sh
# check.sh
rattle build --unproved -O3 "$@" --crate-name app --output app app=main.rt,core,alloc,std ... || exit 125
timeout 10 ./app > out.txt || exit 0    # a crash or a hang shows the fault too
! cmp -s out.txt expected.txt
```

It takes a program that ends with status 0 when nothing is wrong. Its status is asked for on its own line, since a pipe into `cmp` would lose it. Add your libraries' `NAME=PATH` words as your own build has them. Then:

```sh
python3 tools/bisect/find_fault.py ./check.sh
```

It tries at most 30 builds, and ends with the pass, the function and the two sets of options on either side of the fault. The last four builds ask again on each side of both limits. If an answer has changed, the script says that CHECK is not steady and names nothing: a fault that shows only now and then needs a CHECK that runs the program several times.

A status of CHECK other than 0 and 1, such as the 125 above, stops the search. Without the `timeout` above, a program that hangs would never end. `find_fault.py --timeout SECONDS ./check.sh` stops the search if one CHECK takes longer than that.

## If the build fails

When a try at `-O3` fails, the compiler builds the program again with less, says so in a note, and succeeds. So the script above finds no fault. `--no-fallback` makes the compiler stop at the first failure, and CHECK then asks for that:

```sh
#!/bin/sh
# check.sh
! rattle build --unproved -O3 --no-fallback "$@" --crate-name app --output app app=main.rt,core,alloc,std ...
```

An error in the program itself fails with every limit, and the script then says that the fault shows with no function optimized.

## How it works

`--opt-functions COUNT` has the MIR optimizer treat only the functions whose hash, one of 1048576, is below `COUNT`, and `--notes` then names the function at the last of those hashes. `--opt-passes COUNT` gives that function only the first `COUNT` kinds of step: inlining, then the passes in the order of `Pass::rank`. Both are searched by halving.

## What it can't tell

- The limit holds back inlining and the passes of `compiler/backend/passes/optimize`. It does not hold back specializing, the finishing of each function, the smaller passes after the optimizer or the code generator. A fault of theirs shows with no function optimized, and the script says so.
- The answer is where the fault first shows. The pass may be right and only set up a later one, and a function's result may matter only where a caller inlines it.
- A fault can need two functions, such as one that is inlined into the other. The script names only the one with the higher hash, so it says "at least this function".
- Two functions can have one hash. Then both are named.
- The hash of a function changes with `--crate-name` and `--whole-program`. Keep them as they are in the build with the fault, and use a limit only with the build it was found for.
