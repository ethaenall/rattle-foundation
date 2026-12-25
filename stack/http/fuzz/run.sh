#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Coverage-guided fuzzing of the readers of bytes from the network, with rustc and the libFuzzer that comes with
# clang (on Debian or Ubuntu: apt install clang libclang-rt-dev). No crate is used.
#   sh fuzz/run.sh request|chunked [seconds]
set -eu
target=${1:?name a target: request or chunked}
seconds=${2:-60}
here=$(cd "$(dirname "$0")" && pwd)
# A program is built here and run from here, so no other user may write to it: not a fixed name in /tmp.
umask 077
out=${FUZZ_OUT:-${XDG_CACHE_HOME:-${HOME:?set HOME or FUZZ_OUT}/.cache}/rattle-fuzz}/$target
mkdir -p "$out/corpus" "$out/seeds"
coverage="-Cpasses=sancov-module -Cllvm-args=-sanitizer-coverage-level=4 -Cllvm-args=-sanitizer-coverage-inline-8bit-counters
    -Cllvm-args=-sanitizer-coverage-pc-table -Cllvm-args=-sanitizer-coverage-trace-compares"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name http -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage "$here/../src/lib.rs" -o "$out/libhttp.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 -C opt-level=2 -C debug-assertions -C overflow-checks $coverage --extern http="$out/libhttp.rlib" \
    -C linker=clang -C link-arg=-fsanitize=fuzzer "$here/$target.rs" -o "$out/fuzz"
case $target in
request)
    printf 'GET /a?b=1 HTTP/1.1\r\nHost: example.org\r\n\r\n' > "$out/seeds/get"
    printf 'POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 3\r\n\r\nabc' > "$out/seeds/post"
    printf 'PUT /x HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\nExpect: 100-continue\r\n\r\n' > "$out/seeds/chunked"
    ;;
chunked)
    printf '\0034\r\nWiki\r\n5;a=b\r\npedia\r\n0\r\nExpires: never\r\n\r\n' > "$out/seeds/rfc"
    printf '\0001\0015\r\nhello\r\n0\r\n\r\nrest' > "$out/seeds/short"
    ;;
esac
exec "$out/fuzz" -max_total_time="$seconds" -max_len=20000 -timeout=10 -artifact_prefix="$out/" "$out/corpus" "$out/seeds"
