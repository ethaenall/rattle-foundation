#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Coverage-guided fuzzing of HTTP/2 frames and HPACK, with rustc and the libFuzzer that comes with clang (on
# Debian or Ubuntu: apt install clang libclang-rt-dev). No crate is used.
#   sh fuzz/run.sh frame|block|encode|primitives [seconds]
set -eu
target=${1:?name a target: frame, block, encode or primitives}
seconds=${2:-60}
here=$(cd "$(dirname "$0")" && pwd)
# A program is built here and run from here, so no other user may write to it: not a fixed name in /tmp.
umask 077
out=${FUZZ_OUT:-${XDG_CACHE_HOME:-${HOME:?set HOME or FUZZ_OUT}/.cache}/rattle-fuzz-http2}/$target
mkdir -p "$out/corpus" "$out/seeds"
coverage="-Cpasses=sancov-module -Cllvm-args=-sanitizer-coverage-level=4 -Cllvm-args=-sanitizer-coverage-inline-8bit-counters
    -Cllvm-args=-sanitizer-coverage-pc-table -Cllvm-args=-sanitizer-coverage-trace-compares"
# shellcheck disable=SC2086
rustc --edition 2024 --crate-type rlib --crate-name http2 -C opt-level=2 -C debug-assertions -C overflow-checks \
    $coverage "$here/../src/lib.rs" -o "$out/libhttp2.rlib"
# shellcheck disable=SC2086
rustc --edition 2024 -C opt-level=2 -C debug-assertions -C overflow-checks $coverage --extern http2="$out/libhttp2.rlib" \
    -C linker=clang -C link-arg=-fsanitize=fuzzer "$here/$target.rs" -o "$out/fuzz"
case $target in
frame)
    # The size of the pieces and the limit, then SETTINGS, HEADERS and a padded DATA.
    printf '\003\000\000\000\006\004\000\000\000\000\000\000\003\000\000\000\144' > "$out/seeds/settings"
    printf '\001\000\000\000\003\001\005\000\000\000\001\202\206\204' > "$out/seeds/headers"
    printf '\005\000\000\000\006\000\011\000\000\000\001\002abc\000\000' > "$out/seeds/data"
    ;;
block)
    # The limits, then the two request blocks of RFC 7541 appendix C.3.
    printf '\360\100\024\202\206\204\101\017www.example.com\016\202\206\204\276\130\010no-cache' > "$out/seeds/rfc"
    ;;
encode)
    printf '\001\003\004name\005value\000\001\020\004\004name\005other\002\006cookie\003a=1\000' > "$out/seeds/list"
    ;;
primitives)
    printf 'www.example.com' > "$out/seeds/text"
    printf '\361\343\302\345\362\072\153\240\253\220\364\377' > "$out/seeds/coded"
    printf '\037\232\012' > "$out/seeds/integer"
    ;;
esac
exec "$out/fuzz" -max_total_time="$seconds" -max_len=20000 -timeout=10 -artifact_prefix="$out/" "$out/corpus" "$out/seeds"
