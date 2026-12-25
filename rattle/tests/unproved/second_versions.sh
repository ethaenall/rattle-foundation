#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# The library has a second version of some methods, for a module whose operations are checked or whose comparisons
# have no laws. `rattle build --unproved` checks the operations of plain Rattle, and its comparisons keep their laws.
# So a program that compiles with `--unchecked`, or is proved, has to compile with the checks too, and do the same.
#
# second_versions/calls.rt calls every such method, in generic functions with the weakest bounds that the first version
# allows. This builds and runs it with the checks, without them and at -O3, as plain Rattle and in the Rust dialect.
# It also lists those methods from the library's sources, so that a new one needs a call there.
set -euo pipefail

rattle=$(realpath -s "$RATTLE")
here=$(realpath -s "$(dirname "$0")")
library=$(realpath -s "$here/../../library")
calls=$here/second_versions/calls.rt
mkdir -p "$1"
cd "$1"

libraries=(core os access heap global alloc std)
built=()
for name in "${libraries[@]}"; do
    # Bazel has each crate's files in its folder, and `bootstrap/release/make-std.sh` has all in one.
    built+=("$name=${RATTLE_STD:-$library/$name}/$name.rti")
done

# try PROGRAM OUTPUT [OPTION]...
try() {
    "$rattle" build --unproved --crate-name app --library-crates "$(IFS=,; echo "${libraries[*]}")" --output "$2" \
        "${built[@]}" "app=$1.rt,core,std" "${@:3}" 2> errors
}

# TYPE::NAME of each method in an impl with no trait: of all such impls, or with -v marked=1 of those that are marked
# as the dialect's by `#[lang = "rust_..."]`. A macro's variable is a type like any other.
methods() {
    awk "$@" '
        /^}/ { type = "" }
        /^ *#\[lang = "rust_/ { is_marked = 1 }
        /^ *(unsafe )?impl[ <]/ { header = ""; is_open = 1 }
        is_open {
            header = header " " $0
            if ($0 !~ /\{ *$/) next
            is_open = 0
            gsub(/->|=>/, "", header)
            sub(/^ *(unsafe )?impl/, "", header)
            if (header ~ /^ *</) {
                depth = 0
                for (i = 1; i <= length(header); i++) {
                    letter = substr(header, i, 1)
                    if (letter == "<") depth++
                    if (letter == ">" && --depth == 0) break
                }
                header = substr(header, i + 1)
            }
            sub(/ where .*/, "", header)
            type = header ~ / for / || marked && !is_marked ? "" : header
            sub(/^ +/, "", type)
            sub(/[ <{].*/, "", type)
            sub(/.*::/, "", type)
            is_marked = 0
            next
        }
        type != "" && match($0, /^ *pub (const |unsafe )*fn [a-z_0-9]+/) {
            name = substr($0, RSTART, RLENGTH)
            sub(/.* /, "", name)
            print type "::" name
        }
    ' "${files[@]}"
}

mapfile -t files < <(find -L "$library"/{core,alloc,std}/src/lang -name '*.rt' | sort)
# A type that is declared there has no other version.
own=$(sed -nE 's/^ *pub(\([a-z]+\))? (struct|enum) (\w+).*/^\3::/p' "${files[@]}" | sort -u)
{
    methods | grep -Ev -f <(echo "$own")
    files=("$library/core/src/slice.rt" "$library/core/src/num.rt")
    methods -v marked=1
} | sort -u > listed
[[ $(wc -l < listed) -gt 60 ]] || { echo "only these second versions were found:"; cat listed; exit 1; }

# Plain Rattle has no `strip_circumfix` for slices, so it's called below.
grep -vxF 'RefSlice::strip_circumfix' listed | while read -r name; do
    grep -E '^ *// ' "$calls" | tr ' ' '\n' | grep -qxF -- "$name" ||
        { echo "$name has a second version, and second_versions/calls.rt has no call of it"; exit 1; }
done

cp "$calls" plain.rt
{ echo '#![dialect(Rust)]'; cat "$calls"; } > dialect.rt
for program in plain dialect; do
    for option in "" --unchecked -O3; do
        try $program run ${option:+"$option"} ||
            { echo "second_versions/calls.rt doesn't compile, $program $option:"; cat errors; exit 1; }
        status=0
        ./run || status=$?
        [[ $status == 0 ]] || { echo "answer $status of calls.rt is wrong, $program $option"; exit 1; }
    done
done

# What only the dialect has stays out of plain Rattle, with the checks as without them.
echo 'fn main() -> u8 { let a: &[u8] = &[1, 2, 3]; a.strip_circumfix(&[1], &[3]).is_some() as u8 }' > plain.rt
{ echo '#![dialect(Rust)]'; cat plain.rt; } > dialect.rt
for option in "" --unchecked; do
    ! try plain run $option || { echo "plain Rattle has the dialect's \`strip_circumfix\` $option"; exit 1; }
    grep -q 'no method `strip_circumfix`' errors || { echo "another error than the missing method:"; cat errors; exit 1; }
done
try dialect run || { cat errors; exit 1; }
