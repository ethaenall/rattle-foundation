#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Coverage-guided fuzzing of stack/http3, with rustc and the libFuzzer that comes with clang (on Debian or Ubuntu:
# apt install clang libclang-rt-dev). No crate is used.
#   sh fuzz/run.sh frame|qpack|packet [seconds]
set -eu
target=${1:?name a target: frame|qpack|packet}
seconds=${2:-60}
here=$(cd "$(dirname "$0")" && pwd)
# A program is built here and run from here, so no other user may write to it: not a fixed name in /tmp.
umask 077
out=${FUZZ_OUT:-${XDG_CACHE_HOME:-${HOME:?set HOME or FUZZ_OUT}/.cache}/rattle-fuzz-http3}/$target
mkdir -p "$out/corpus" "$out/seeds"
coverage="-Cpasses=sancov-module -Cllvm-args=-sanitizer-coverage-level=4 -Cllvm-args=-sanitizer-coverage-inline-8bit-counters
    -Cllvm-args=-sanitizer-coverage-pc-table -Cllvm-args=-sanitizer-coverage-trace-compares"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name foreign -C opt-level=2 "$here/../../foreign/src/lib.rs" -o "$out/libforeign.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name crypto -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out" --extern foreign="$out/libforeign.rlib" "$here/../../crypto/src/lib.rs" -o "$out/libcrypto.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name http2 -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out"  "$here/../../http2/src/lib.rs" -o "$out/libhttp2.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name http -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage "$here/../../http/src/lib.rs" -o "$out/libhttp.rlib"
rustc --edition 2024 --crate-type rlib --crate-name http3 -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out" --extern crypto="$out/libcrypto.rlib" --extern http2="$out/libhttp2.rlib" --extern http="$out/libhttp.rlib" "$here/../../http3/src/lib.rs" -o "$out/libhttp3.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 -C opt-level=2 -C debug-assertions -C overflow-checks $coverage -L "$out" --extern http3="$out/libhttp3.rlib" \
    -C linker=clang -C link-arg=-fsanitize=fuzzer "$here/$target.rs" -o "$out/fuzz"
exec "$out/fuzz" -max_total_time="$seconds" -max_len=20000 -timeout=10 -artifact_prefix="$out/" "$out/corpus" "$out/seeds"
