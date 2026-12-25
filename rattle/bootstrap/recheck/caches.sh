#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# caches.sh FOLDER: lists, in order, the caches that `bazel build //FOLDER` left as it proved that program.

set -euo pipefail
cd "$(dirname "$0")/../.."
source bootstrap/steps.sh
bin=$(realpath "${BIN:-bazel-bin}")

ls -d "$bin"/bazel/checked_linux_logic "$bin"/compiler/*logic 2> /dev/null || :
found=0
for crate in $(crates "$1"); do
  own=$bin/${crate%:*}/$(name "$crate")
  # A verdict type checks its own part of each sliced crate, and takes the typing step of the others.
  for step in contracts theorem $(grep -q "sliced = True" "${crate%:*}/BUILD.bazel" || echo typing) verdict; do
    [ ! -d "$own.$step.cache" ] || { echo "$own.$step.cache"; found=1; }
  done
done
[ $found = 1 ] || { echo "caches.sh: no cache of $1 was kept. Build it without --config=small-disk, which drops them." >&2; exit 1; }
