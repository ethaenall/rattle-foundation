#!/usr/bin/env bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# make-std.sh SOURCES [OUT]
#
# Builds the standard library for `rattle build`, with the `rattle` binary beside this script (or RATTLE), into OUT
# (default: std/ beside this script). No Bazel, no network, and no proofs. SOURCES is the rattle/ folder of a
# checkout of https://github.com/rattle-foundation/rattle at the commit that the compiler was built from.
#
# For each library crate it writes what the project's Bazel rules write (rattle/bazel/rules.bzl, _compile):
#   NAME.rti  the interface          NAME.rtc  the layouts that other crates' code needs
#   NAME.rtb  the bodies             NAME.rtg  the generic and inline bodies that other crates may copy
#   NAME.rto  the object at -O3      NAME.rts  a link to it, which `rattle build` links
# and contracts.jsonl, the contracts of the traits' methods, which `cargo rattle contracts` copies to each `impl` of them.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
[ $# -ge 1 ] && [ -f "$1/bootstrap/steps.sh" ] || { echo "usage: make-std.sh SOURCES [OUT]   (SOURCES is the rattle/ folder of a checkout)" >&2; exit 2; }
compiler=${RATTLE:-$here/rattle}
out=$(realpath -m "${2:-$here/std}")
libraries=core,os,access,heap,global,alloc,std
mkdir -p "$out"
cd "$1"
# The project's own helpers: `crates` lists a crate and those below it, `dependencies`, `name` and `root` describe one.
source bootstrap/steps.sh
set +u

below=()
: > "$out/contracts.jsonl"
for crate in $(crates library/std); do
  n=$(name "$crate")
  options=()
  for dependency in $(dependencies "$crate"); do
    d=$out/$(name "$dependency")
    options+=(--interface "$d.rti" --codegen-interface "$d.rtc")
  done
  common=(--library-crates "$libraries" --crate-name "$n")
  echo "  $n" >&2
  "$compiler" interface "${common[@]}" --output "$out/$n.rti" --codegen-output "$out/$n.rtc" "${options[@]}" "$(root "$crate")"
  "$compiler" bodies "${common[@]}" --output "$out/$n.rtb" --export-output "$out/$n.rtg" "${options[@]}" "$(root "$crate")"
  "$compiler" object "${common[@]}" --output "$out/$n.rto" -O3 --threads "$(nproc)" "$out/$n.rtb" "${below[@]}" 2> >(sed '/no theorem covers it/d' >&2)
  ln -sfn "$n.rto" "$out/$n.rts"
  below+=("$out/$n.rtb")
  "$compiler" contract-list "${common[@]}" --output "$out/$n.contracts" "${options[@]}" "$(root "$crate")"
  sed -n '/"owner":{"kind":"trait"/p' "$out/$n.contracts" >> "$out/contracts.jsonl"
  rm "$out/$n.contracts"
done
