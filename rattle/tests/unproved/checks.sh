#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Checks that an unproved build of plain Rattle checks at run time, as the Rust dialect does: `rattle build --unproved`
# at each level and in a kept session, and the steps when `--checks` names the crate. Each fault stops the program with
# SIGILL and a message that names the file and the line, and `--unchecked` leaves the checks out and says so. A step
# that makes or checks a proof refuses `--checks`. It runs the programs, so it needs a sandbox.
#
# With RATTLE_STD, the folder that `bootstrap/release/make-std.sh` fills, it also tries `panic!`, `assert!`, `unwrap`
# and `expect`, which are in `std`.
set -euo pipefail

rattle=$(realpath -s "$RATTLE")
core=$(realpath -s "$(dirname "$0")/../../library/core/core")
mkdir -p "$1"
cd "$1"

# name|statement|message. The statement is line 6 of the file. Its operands
# are hidden, so that the compiler can't see the fault; the values that come out are never used.
cases=(
    'index|let x = a[black_box(5usize)];|index out of bounds: the len is 3 but the index is 5'
    'slice|let x = &a[black_box(2usize)..black_box(5usize)];|range out of bounds'
    'add|let x = black_box(250u8) + black_box(10u8);|attempt to add with overflow'
    'sub|let x = black_box(3u32) - black_box(4u32);|attempt to subtract with overflow'
    'mul|let x = black_box(1u64 << 40) * black_box(1u64 << 40);|attempt to multiply with overflow'
    'neg|let x = -black_box(i32::MIN);|attempt to negate with overflow'
    'shift|let x = black_box(1u32) << black_box(40u32);|attempt to shift left with overflow'
    'divide|let x = black_box(7u32) / black_box(0u32);|attempt to divide by zero'
    'remainder|let x = black_box(7i64) % black_box(0i64);|attempt to calculate the remainder with a divisor of zero'
    'split|let x = a.split_at(black_box(5usize)).0;|mid > len'
    'split_mut|let mut b = [1u8, 2]; let x = b.split_at_mut(black_box(5usize)).0;|mid > len'
    'smallest|let x = black_box(i32::MIN) / black_box(-1i32);|attempt to divide with overflow'
)

program() {
    cat > "$1.rt" << END
use core::hint::black_box;

fn main() -> u8 {
    let a = [black_box(1u8), 2, 3];
    black_box(&a);
    $2
    black_box(&x);
    0
}
END
}

# stops NAME MESSAGE: the executable ends with SIGILL, and says where and why on standard error.
stops() {
    status=0
    "./$1" > out 2> errors || status=$?
    [[ $status == 132 ]] || { echo "$1 ended with $status, not 132 (SIGILL)"; cat errors; exit 1; }
    [[ ! -s out ]] || { echo "$1 wrote to standard output"; exit 1; }
    grep -q "panicked at .*\.rt:6:" errors || { echo "$1 doesn't name the file and the line:"; cat errors; exit 1; }
    grep -q -- "$2" errors || { echo "$1 gives another message than '$2':"; cat errors; exit 1; }
}

# refuses MESSAGE STEP OPTION...: the step fails with that message.
refuses() {
    if "$rattle" "${@:2}" 2> errors; then
        echo "rattle ${*:2} doesn't fail"
        exit 1
    fi
    grep -q -- "$1" errors || { echo "rattle $2 fails with another message:"; cat errors; exit 1; }
}

for case in "${cases[@]}"; do
    IFS='|' read -r name statement message <<< "$case"
    program "$name" "$statement"
    for level in "" --baseline -O3; do
        "$rattle" build --unproved $level --crate-name app --output "$name$level" "core=$core.rti" app="$name.rt",core 2> notes
        # A program that stops prints no note of what the check says, and says nothing of being unchecked.
        ! grep -q -- '--unchecked' notes || { echo "$name$level: the checked build says it is unchecked"; exit 1; }
        stops "$name$level" "$message"
    done
done

# A session that is kept for the next build checks as well.
IFS='|' read -r name statement message <<< "${cases[0]}"
program kept "$statement"
echo | "$rattle" build --unproved --incremental --crate-name app --output kept "core=$core.rti" app=kept.rt,core > /dev/null 2>&1
stops kept "$message"

# The steps check in the crate that `--checks` names, and only there.
below=(--crate-name app --interface "$core.rti" --codegen-interface "$core.rtc")
program steps "$statement"
"$rattle" bodies --checks app "${below[@]}" --output steps.rtb steps.rt
"$rattle" object --crate-name app --output steps.rts steps.rtb "$core.rtg"
"$rattle" link --unproved --crate-name app --output steps "$core.rts" steps.rts
stops steps "$message"
"$rattle" bodies "${below[@]}" --output plain.rtb steps.rt
! cmp -s plain.rtb steps.rtb || { echo "--checks changes no code"; exit 1; }
"$rattle" bodies --checks app "${below[@]}" --output again.rtb steps.rt
cmp again.rtb steps.rtb || { echo "the checked bodies differ between two runs"; exit 1; }

# `--unchecked` leaves them out, and the note says so. The sum wraps, as it did, and nothing is printed.
program wraps 'let x = black_box(250u8) + black_box(10u8);'
"$rattle" build --unproved --unchecked --crate-name app --output wraps "core=$core.rti" app=wraps.rt,core 2> notes
grep -q -- '--unchecked' notes || { echo "an unchecked build doesn't say so:"; cat notes; exit 1; }
./wraps > out 2> errors || { echo "the unchecked sum didn't run"; exit 1; }
[[ ! -s out && ! -s errors ]] || { echo "the unchecked sum printed something"; exit 1; }

# A step that makes or checks a proof refuses `--checks`, and the options that don't fit are refused.
for step in logic contracts theorem typing verdict; do
    refuses "takes no \`--checks\`" $step --checks app "${below[@]}" --output x steps.rt
done
refuses "isn't a crate of this build" build --unproved --checks ap --crate-name app --output x \
    "core=$core.rti" app=steps.rt,core
refuses "only \`build\` takes \`--unchecked\`" bodies --unchecked "${below[@]}" --output x steps.rt
refuses "doesn't go with \`--checks\`" build --unproved --unchecked --checks app --crate-name app --output x \
    "core=$core.rti" app=steps.rt,core
refuses "names a library crate" build --unproved --checks app --library-crates app --crate-name app --output x \
    "core=$core.rti" app=steps.rt,core

# `std`'s panics need its crates.
[[ -n ${RATTLE_STD:-} ]] || exit 0
std=$(realpath -s "$RATTLE_STD")
libraries=core,os,access,heap,global,alloc,std
built=()
for library in ${libraries//,/ }; do built+=("$library=$std/$library.rti"); done
std_cases=(
    'panic|panic!("boom {}", black_box(7));|boom 7'
    'assert|assert!(black_box(1) == 2);|assertion failed'
    'unwrap|let x: u8 = black_box(None::<u8>).unwrap();|called `Option::unwrap()` on a `None` value'
    'expect|let x: u8 = black_box(None::<u8>).expect("no value");|no value'
    'vector|let x = vec![1u8, 2, 3][black_box(5usize)];|index out of bounds: the len is 3 but the index is 5'
)
for case in "${std_cases[@]}"; do
    IFS='|' read -r name statement message <<< "$case"
    cat > "$name.rt" << END
use core::hint::black_box;

#[unconfined]
fn main() -> u8 {
    black_box(0u8);
    $statement
    black_box(&0u8);
    0
}
END
    for level in "" -O3; do
        "$rattle" build --unproved $level --crate-name app --library-crates "$libraries" --output "$name$level" \
            "${built[@]}" app="$name.rt",core,std 2> notes
        stops "$name$level" "$message"
    done
done
