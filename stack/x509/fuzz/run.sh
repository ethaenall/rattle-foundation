#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Coverage-guided fuzzing of stack/x509, with rustc and the libFuzzer that comes with clang (on Debian or Ubuntu:
# apt install clang libclang-rt-dev). No crate is used.
#   sh fuzz/run.sh certificate [seconds]
set -eu
target=${1:?name a target: certificate}
seconds=${2:-60}
here=$(cd "$(dirname "$0")" && pwd)
# A program is built here and run from here, so no other user may write to it: not a fixed name in /tmp.
umask 077
out=${FUZZ_OUT:-${XDG_CACHE_HOME:-${HOME:?set HOME or FUZZ_OUT}/.cache}/rattle-fuzz-x509}/$target
mkdir -p "$out/corpus" "$out/seeds"
coverage="-Cpasses=sancov-module -Cllvm-args=-sanitizer-coverage-level=4 -Cllvm-args=-sanitizer-coverage-inline-8bit-counters
    -Cllvm-args=-sanitizer-coverage-pc-table -Cllvm-args=-sanitizer-coverage-trace-compares"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name foreign -C opt-level=2 "$here/../../foreign/src/lib.rs" -o "$out/libforeign.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name crypto -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out" --extern foreign="$out/libforeign.rlib" "$here/../../crypto/src/lib.rs" -o "$out/libcrypto.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name tls -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out" --extern crypto="$out/libcrypto.rlib" "$here/../../tls/src/lib.rs" -o "$out/libtls.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name x509 -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage -L "$out" --extern crypto="$out/libcrypto.rlib" --extern tls="$out/libtls.rlib" "$here/../../x509/src/lib.rs" -o "$out/libx509.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 -C opt-level=2 -C debug-assertions -C overflow-checks $coverage -L "$out" --extern x509="$out/libx509.rlib" \
    -C linker=clang -C link-arg=-fsanitize=fuzzer "$here/$target.rs" -o "$out/fuzz"
for curve in prime256v1 secp384r1; do
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:$curve -nodes -keyout /dev/null -days 30 \
        -subj /CN=example.org -addext subjectAltName=DNS:example.org,IP:127.0.0.1 -outform DER -out "$out/seeds/$curve" 2>/dev/null
done
exec "$out/fuzz" -max_total_time="$seconds" -max_len=20000 -timeout=10 -artifact_prefix="$out/" "$out/corpus" "$out/seeds"
