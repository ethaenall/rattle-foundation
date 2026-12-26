#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Single-file counterpart of cargo-rattle build. The Mac package ships source crates.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || $1 != *.rt || ! -f $1 ]]; then
    echo 'usage: build.sh PROGRAM.rt [OUTPUT]' >&2
    exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
lib=$here/library
output=${2:-${1%.rt}}
if [[ -e $output && $output -ef $1 ]]; then
    echo 'choose an output other than the source file' >&2
    exit 2
fi
echo 'macOS build: nothing was proved' >&2
exec "$here/rattle" build --unproved --target arm64-macos --crate-name app --output "$output" \
    --library-crates core,os,global,access,alloc,heap,std \
    "core=$lib/core/src/lib.rt" "os=$lib/os/src/lib.rt,core" "global=$lib/global/src/lib.rt,core" \
    "access=$lib/access/src/lib.rt,core,os" "alloc=$lib/alloc/src/lib.rt,core,global" \
    "heap=$lib/heap/src/lib.rt,core,os,access,alloc" "std=$lib/std/src/lib.rt,core,os,access,heap,global,alloc" \
    "app=$1,core,os,std"
