#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# bash step_cache_test.sh: the cases of step_cache.sh, in a temporary folder.
set -u
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
fail=0
check() { if "${@:2}"; then echo "ok   $1"; else echo "FAIL $1"; fail=1; fi; }
cat > "$t/tool" <<'TOOL'
#!/bin/bash
# the stand-in compiler: reads what is in the cache folder, then writes into it
[ -e "$RATTLE_STEP_CACHE/planted" ] && echo planted > "$T_SAW"
echo mine > "$RATTLE_STEP_CACHE/new.oantt"
case ${1:-} in fail) exit 3;; hang) echo $$ > "$T_PID"; sleep 30 & wait;; esac
TOOL
chmod +x "$t/tool"
export T_SAW=$t/saw T_PID=$t/pid RATTLE_STEP_CACHE=$t/out.theorem.cache

mkdir -p "$RATTLE_STEP_CACHE"; echo old > "$RATTLE_STEP_CACHE/planted"
bash "$here/step_cache.sh" "$t/tool" ok; code=$?
check "a good step ends 0" [ $code = 0 ]
check "a planted old cache is not seen by the step" [ ! -e "$t/saw" ]
check "the cache is gone after a good step" [ ! -e "$RATTLE_STEP_CACHE" ]

mkdir -p "$RATTLE_STEP_CACHE"; echo old > "$RATTLE_STEP_CACHE/planted"
bash "$here/step_cache.sh" "$t/tool" fail; code=$?
check "a failing step keeps its exit code" [ $code = 3 ]
check "the cache is gone after a failing step" [ ! -e "$RATTLE_STEP_CACHE" ]

rm -f "$t/pid"
bash "$here/step_cache.sh" "$t/tool" hang & runner=$!
for _ in $(seq 50); do [ -e "$t/pid" ] && break; sleep 0.1; done
check "the cache exists while the step runs" [ -e "$RATTLE_STEP_CACHE/new.oantt" ]
start=$SECONDS; kill -TERM $runner; wait $runner 2> /dev/null; code=$?
check "a stopped step ends at once, with 143" [ $((SECONDS - start)) -lt 5 ] && [ $code = 143 ]
check "the cache is gone after a stopped step" [ ! -e "$RATTLE_STEP_CACHE" ]

# a step killed with SIGKILL leaves its cache, and the next one starts empty
mkdir -p "$RATTLE_STEP_CACHE"; echo leftover > "$RATTLE_STEP_CACHE/planted"
rm -f "$t/saw"; bash "$here/step_cache.sh" "$t/tool" ok
check "a leftover of a killed step is not seen by the next" [ ! -e "$t/saw" ]

# an old cache that cannot be removed: the step must not run beside it
mkdir -p "$t/no" "$RATTLE_STEP_CACHE"; echo old > "$RATTLE_STEP_CACHE/planted"
printf '#!/bin/sh\nexit 1\n' > "$t/no/rm"; chmod +x "$t/no/rm"
rm -f "$t/saw"; PATH=$t/no:$PATH bash "$here/step_cache.sh" "$t/tool" ok 2> /dev/null; code=$?
check "a cache that stays fails the step" [ $code = 1 ]
check "no step runs beside a cache that stays" [ ! -e "$t/saw" ]
rm -rf "$RATTLE_STEP_CACHE"

# the argument words arrive as they are
printf '#!/bin/bash\nprintf "%%s|" "$@" > "$T_SAW"\n' > "$t/echo"; chmod +x "$t/echo"
bash "$here/step_cache.sh" "$t/echo" "a b" --output 'x y.theorem'
check "arguments pass through" [ "$(cat "$t/saw")" = "a b|--output|x y.theorem|" ]

for bad in "" / . .. "$t/dir/"; do
  RATTLE_STEP_CACHE=$bad bash "$here/step_cache.sh" "$t/tool" ok 2> /dev/null; check "refuses '$bad'" [ $? != 0 ]
done
( unset RATTLE_STEP_CACHE; bash "$here/step_cache.sh" "$t/tool" ok 2> /dev/null; check "refuses no variable" [ $? != 0 ] )
exit $fail
