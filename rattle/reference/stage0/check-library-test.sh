#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# check-library.sh must read the intrinsics of library/alloc too: one that the reference lacks is a failure.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/reference/stage0" "$tmp/reference/src/Encoding" "$tmp/bootstrap/backend/src"
for crate in alloc core os std; do mkdir -p "$tmp/library/$crate/src"; done
cp "$here/check-library.sh" "$tmp/reference/stage0/"
: > "$tmp/reference/src/Encoding/Lang.antt"; : > "$tmp/reference/src/Encoding/Vectors.antt"
check() { bash "$tmp/reference/stage0/check-library.sh" > "$tmp/out" 2>&1; }
check || { cat "$tmp/out"; echo "check-library-test: failed with no intrinsics" >&2; exit 1; }
printf '#[intrinsic = "made_up_for_test"]\nunsafe fn made_up_for_test();\n' > "$tmp/library/alloc/src/intrinsics.rt"
if check; then echo "check-library-test: an intrinsic of alloc went unnoticed" >&2; exit 1; fi
grep -q "lacks made_up_for_test" "$tmp/out" || { cat "$tmp/out"; echo "check-library-test: wrong failure" >&2; exit 1; }
echo "check-library-test: ok"
