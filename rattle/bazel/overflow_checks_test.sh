#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Checks that every crate that antt's kernels use is built with overflow checks, the third-party ones too: Cargo's release
# profile does that for the whole graph, and these rules have to as well.
set -euo pipefail

here=$(dirname "$(realpath "$0")")
for file in antt_src.bzl antt.BUILD.bazel; do
  grep -q -- '-Coverflow-checks=on' "$here/$file" || { echo "$file builds without -Coverflow-checks=on" >&2; exit 1; }
done
# the flags of the third-party rules are the ones on the line that builds them
grep -- 'common = ' "$here/antt_src.bzl" | grep -q -- '-Coverflow-checks=on' \
  || { echo "antt_src.bzl: the third-party crates are built without -Coverflow-checks=on" >&2; exit 1; }
