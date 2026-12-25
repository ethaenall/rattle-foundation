#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Check thread count and fixture and core source paths separately with fresh builds.
set -euo pipefail

here=$(dirname "$(realpath -s "$0")")
rattle=$(realpath -s "$RATTLE")
core=$(realpath -s "${RATTLE_CORE:-$here/../../library/core/src/lib.rt}")

# Keep high above the compiler's sharing thresholds with real, called work:
# 258 functions, each compiled separately even when the caller is optimized.
append_parallel_work() {
    local file=$1 i
    {
        for ((i = 0; i < 258; i++)); do
            printf '\n#[inline(never)]\nfn work_%03d(value: u8) -> u8 { value ^ %d }\n' "$i" "$((i & 255))"
        done
        printf '\npub fn exercise(mut value: u8) -> u8 {\n'
        for ((i = 0; i < 258; i++)); do
            printf '    value = work_%03d(value);\n' "$i"
        done
        printf '    value\n}\n'
    } >> "$file"
    # Session::is_small uses limits::MIN_SHARED_SOURCE_BYTES (16 KiB).
    if (( $(wc -c < "$file") <= 16 * 1024 )); then
        echo 'high fixture no longer exceeds the shared source size threshold' >&2
        return 1
    fi
}

mkdir -p "$1"
work=$(mktemp -d "$(realpath "$1")/reproducibility.XXXXXX")
for folder in short "longer work tree"; do
    run="$work/$folder"
    mkdir -p "$run/source" "$run/results"
    cp "$here"/fixture/*.rt "$run/source/"
    append_parallel_work "$run/source/high.rt"
    # Bazel may supply the source tree as runfile symlinks. Copy their contents.
    cp -RL -- "$(dirname "$core")" "$run/core"
    local_core="$run/core/$(basename "$core")"
    # Hold the absolute source and output paths fixed when changing only threads.
    for threads in 1 32; do
        (
            cd "$run/source"
            test ! -e program
            "$rattle" build --unproved --library-crates core --threads "$threads" --crate-name app --output program \
                "core=$local_core" low=low.rt,core high=high.rt,core app=app.rt,core,low,high
            test -s program
            mv program "$run/results/$threads"
        )
    done
done

# A failing comparison prints the differing paths and first byte, even under CI.
reference="$work/short/results/1"
for variant in "short/results/32" "longer work tree/results/1" "longer work tree/results/32"; do
    cmp "$reference" "$work/$variant"
done
"$reference"
