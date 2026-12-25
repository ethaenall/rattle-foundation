#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# test.sh [CRATE...]: builds each crate of stack/ with rustc alone, in the
# order of CRATES below, and runs its tests. With no names, every crate.
# A crate with src/main.rs is also built as a program, $STACK_OUT/NAME.
# No Cargo and no crates.io: the code is Rattle's Rust dialect, and each
# crate may use only the crates listed before it.
#
# With names, only they and the crates they use are built (the full run
# checks the others).
#
# STACK_JOBS (a positive integer, default the number of processors, at most 8)
# is how many builds and test programs run side by side: a crate is built once
# the crates it uses are, and tested once its tests are built. (More than 8
# could slow down the tests that watch a clock.) Whatever the number, the
# output is that of a run which builds and tests one crate after the other and
# stops at the first failure. A run that is stopped before that (a signal,
# the time limit of CI) ends what it started; after a signal it also says
# which steps had not ended, with the last lines of what they wrote.
#
# A run that leaves out a test fails: see check_tests below for what it can see.
#
# controls.py tests one planted change at a time, and uses four variables to
# rebuild only what the change can reach:
#   STACK_BUILD_ONLY=1   build every library and run no tests (the clean build)
#   STACK_REUSE=DIR      take a library from DIR, a clean build, unless its
#                        folder is STACK_DIRTY or it depends on a rebuilt one
#   STACK_DIRTY=FOLDER   the folder that holds the change
#   STACK_INCREMENTAL=DIR  where rustc keeps what it compiled, to compile only
#                        what has changed when the next control builds the crate
# A crate named on the command line must be rebuilt: when the change can't
# reach it, the run fails instead of testing the clean code.
#
# Crypto is built with -C opt-level=1: its tests (and those of every crate
# that calls it) spend most of their time in the cipher and hash loops, and
# an unoptimized build runs them several times slower. Debug assertions and
# overflow checks stay on, so a wrong shift or a wrapped add still panics.
# That is for a test run only: with STACK_RUSTFLAGS set (the release image of
# stack/cloud/Containerfile does), crypto is built with those flags alone, as
# every other crate is. test.ps1 builds crypto unoptimized; the speed-up is
# for this script.
set -euo pipefail
cd "$(dirname "$0")"

# folder:crate_name:dependencies (comma separated crate names), in build order
CRATES=(
  "no-panic:no_panic:"
  "foreign:foreign:"
  "ui:ui:"
  "ui-state:ui_state:ui"
  "ui-primitives:ui_primitives:ui"
  "ui-terminal:ui_terminal:ui,ui_state"
  "http:http:"
  "http2:http2:"
  "compress:compress:"
  "ws:ws:http,compress"
  "json:json:"
  "csv:csv:"
  "toml:toml:"
  "ui-web:ui_web:ui,ui_state,json"
  "ui-desktop:ui_desktop:foreign,ui,ui_state,json,ui_web"
  "crypto:crypto:foreign"
  "uuid:uuid:crypto"
  "tls:tls:crypto"
  "x509:x509:crypto,tls"
  "http3:http3:crypto,http2,http"
  "ui-pwa:ui_pwa:json,crypto"
  "image:image:compress"
  "assets:assets:json,crypto,image"
  "datetime:datetime:"
  "jobs:jobs:datetime"
  "runtime:runtime:"
  "server:server:http,http2,runtime"
  "https:https:http,crypto,tls,server,ws"
  "metrics:metrics:http,server,no_panic"
  "client:client:http,ws,server,tls,x509,crypto"
  "load:load:http,server,client"
  "middleware:middleware:http,server,compress,no_panic"
  "object-store:object_store:crypto,client"
  "secrets:secrets:crypto,datetime,json,client,object_store"
  "log:log:http,json,server,datetime"
  "files:files:http,server,datetime,no_panic"
  "app:app:http,json,crypto,assets,server,datetime,files,compress"
  "docs:docs:"
  "bindgen:bindgen:"
  "lsp:lsp:json"
  "session:session:http,crypto,server,no_panic"
  "postgres:postgres:crypto,tls,x509"
  "redis:redis:"
  "mail:mail:"
  "db:db:"
  "migrate:migrate:crypto,postgres,db"
  "auth:auth:http,json,crypto,session,no_panic"
  "notes:notes:ui,http,json,server,crypto,session,db,auth,middleware,https,no_panic"
  "rpc:rpc:http,json,ws,server,client,session"
  "ui-server:ui_server:ui,ui_state,http,server,client,no_panic"
  "ui-live:ui_live:ui,ui_state,ui_web,json,http,ws,server,client"
  "deploy:deploy:"
  "cbindgen:cbindgen:"
  "guide:guide:ui,http,json,server,crypto,session,auth,postgres"
  "serverless:serverless:http,json,server,client"
  "gpu-core:gpu_core:"
  "gpu:gpu:gpu_core"
  "azure-blob:azure_blob:crypto,datetime,client"
  "monitoring:monitoring:crypto,datetime,json,client,object_store"
  "aws:aws:client,json,object_store"
  "aws-live:aws_live:client,json,object_store,secrets,monitoring,postgres,datetime,tls,aws"
  "google:google:client,json,secrets,no_panic"
  "google-live:google_live:client,json,tls,google,secrets"
  "vulkan:vulkan:"
  "stablehlo:stablehlo:"
)
# The crates with a test that works against a clock and needs a good part of its limit on an idle machine. Nothing else
# runs beside the tests of these: they start when all other steps have ended.
ALONE=" json bindgen "

# A typo must not report success without running any tests. Check the
# original argument boundaries before creating the build directory.
for crate in "$@"; do
  for spec in "${CRATES[@]}"; do
    if [[ ${spec%%:*} == "$crate" ]]; then
      continue 2
    fi
  done
  printf 'test.sh: unknown crate %q\n' "$crate" >&2
  exit 2
done

# The grammar that the proof of stack/http uses must be the one of rattle/examples/http (http/specs.py).
if [ -f http/specs.py ] && [ -d ../rattle/examples/http ] && command -v python3 > /dev/null; then
  python3 -B http/specs.py
fi

jobs_limit=${STACK_JOBS:-$(getconf _NPROCESSORS_ONLN 2> /dev/null || echo 4)}
if ! [[ $jobs_limit =~ ^[1-9][0-9]*$ ]]; then
  echo "test.sh: STACK_JOBS must be a positive integer" >&2
  exit 2
fi
if [ -z "${STACK_JOBS:-}" ] && [ "$jobs_limit" -gt 8 ]; then
  jobs_limit=8
fi

out=${STACK_OUT:-$(mktemp -d)}
mkdir -p "$out"
want=" $* "
# The crates to build, by name: the named ones and, walking back through the
# list, whatever each of them uses.
needed=" "
for ((i = ${#CRATES[@]} - 1; i >= 0; i--)); do
  IFS=: read -r folder name deps <<< "${CRATES[i]}"
  if [[ $want == *" $folder "* || $needed == *" $name "* ]]; then
    needed+="$name ${deps//,/ } "
  fi
done

# ---- the steps, in the order in which one after the other would take them: "KIND:FOLDER:NAME:DEPENDENCIES", where KIND is
# lib, test or bin for a rustc, run for the tests that the step before it builds (some of them
# read their own library too), and heads for the check of http's proofs.
steps=()
rebuilt=" "
listed=" "
for spec in "${CRATES[@]}"; do
  IFS=: read -r folder name deps <<< "$spec"
  for dep in ${deps//,/ }; do
    if [[ $listed != *" $dep "* ]]; then
      echo "test.sh: $folder uses $dep, which is not listed before it" >&2
      exit 1
    fi
  done
  listed+="$name "
  if [ $# -gt 0 ] && [[ $needed != *" $name "* ]]; then
    continue
  fi
  stale=
  # Without STACK_REUSE every library is built; with it, only those the change reaches.
  if [ -z "${STACK_REUSE:-}" ] || [ "$folder" = "${STACK_DIRTY:-}" ]; then
    stale=1
  fi
  for dep in ${deps//,/ }; do
    if [[ $rebuilt == *" $dep "* ]]; then
      stale=1
    fi
  done
  if [ -n "$stale" ]; then
    rebuilt+="$name "
  elif [[ $want == *" $folder "* ]]; then
    printf 'test.sh: STACK_DIRTY=%q does not reach %s, so its tests would run on the clean code\n' "${STACK_DIRTY:-}" "$folder" >&2
    exit 2
  fi
  # A control run (STACK_REUSE) that tests one crate builds its library only for what reads it: another crate it
  # builds, the crate's own program, or a test that opens the .rlib. When none does, the library is not built: the
  # tests are, and they decide the control. The full run, with no STACK_REUSE, builds every library.
  unread=
  if [ -n "$stale" ] && [ -n "${STACK_REUSE:-}" ] && [ $# -eq 1 ] && [ "$folder" = "$1" ] \
    && [ -z "${STACK_BUILD_ONLY:-}" ] && [ ! -f "$folder/src/main.rs" ] && ! grep -rqs --include='*.rs' --include='*.py' rlib "$folder"; then
    unread=1
  fi
  if [ -n "$unread" ]; then
    :
  elif [ -n "$stale" ]; then
    steps+=("lib:$folder:$name:$deps")
  else
    ln -sf "$STACK_REUSE/lib$name.rlib" "$out/lib$name.rlib"
  fi
  if [ -n "${STACK_BUILD_ONLY:-}" ]; then
    :
  elif [ $# -eq 0 ] || [[ $want == *" $folder "* ]]; then
    steps+=("test:$folder:$name:$deps" "run:$folder:$name:$name")
  fi
  # The grammar's proofs have to be about the request heads that the tests use (http/README.md).
  # controls.py tests a copy of this folder alone, which has no grammar beside it.
  if [ "$folder" = http ] && [ -d ../rattle/examples/http ]; then
    steps+=("heads:$folder:$name:")
  fi
  # A crate with a src/main.rs is also a program: build it, linked to its library.
  if [ -n "$stale" ] && [ -f "$folder/src/main.rs" ]; then
    steps+=("bin:$folder:$name:${deps:+$deps,}$name")
  fi
done

# do_step STEP: its rustc, its tests or its check
do_step() {
  local kind folder name deps dep externs=()
  IFS=: read -r kind folder name deps <<< "$1"
  for dep in ${deps//,/ }; do
    externs+=(--extern "$dep=$out/lib$dep.rlib")
  done
  # STACK_RUSTFLAGS adds flags, e.g. "-C opt-level=3" for a release build.
  local flags=(--edition 2024 -D warnings -L "$out" ${externs[@]+"${externs[@]}"} ${STACK_INCREMENTAL:+-C "incremental=$STACK_INCREMENTAL"} ${STACK_RUSTFLAGS:-})
  # Crypto's own flags only when the caller gave none: rustc takes the last of
  # two equal -C options, so adding them after the caller's would turn a
  # release build into opt-level 1 with debug assertions.
  if [ "$name" = crypto ] && [ -z "${STACK_RUSTFLAGS:-}" ]; then
    flags+=(-C opt-level=1 -C debug-assertions=on)
  fi
  # (what a step says goes to a file first, so rustc can't see that a terminal will show it)
  if [ -n "$terminal" ]; then
    flags+=(--color always)
  fi
  # (builds give way to the tests that run beside them, since some tests watch a clock)
  case $kind in
    lib) nice rustc "${flags[@]}" --crate-type rlib --crate-name "$name" "$folder/src/lib.rs" -o "$out/lib$name.rlib" ;;
    # (NAME-tests.d is the list of the files that rustc read, for check_tests)
    test) nice rustc "${flags[@]}" --test --emit "link,dep-info=$out/$name-tests.d" --crate-name "$name" "$folder/src/lib.rs" -o "$out/$name-tests" ;;
    run)
      echo "== $folder"
      "$out/$name-tests" -q
      ;;
    heads) python3 -B http/heads.py ;;
    bin) nice rustc "${flags[@]}" --crate-type bin --crate-name "$name" "$folder/src/main.rs" -o "$out/$name" ;;
  esac
}

# check_tests LOG FOLDER NAME: a test program has ended well; were those all the tests of the crate? Its log has to hold a
# result, which counts as many tests as the program lists (the #[ignore]d ones too, and none that a filter took out). And
# each file of the folder that has tests has to be in the program: a file that no `mod` names is not compiled. What this
# can't see: a test that was taken out of its file, that is under a #[cfg] or that became #[ignore]d, and one that passes
# without testing anything.
check_tests() {
  local listed counted file
  listed=$("$out/$3-tests" --list | grep -c ': test$') || :
  counted=$(awk '/^test result: /{ n = $13 == "filtered" && $12 == 0 ? $4 + $6 + $8 + $10 : "too few" } END { print n }' "$1")
  if [ "$counted" != "$listed" ]; then
    echo "test.sh: $2 has $listed tests, and its run ended with ${counted:-no result}" >&2
    return 1
  fi
  while read -r file; do
    if ! grep -qxF "$file:" "$out/$3-tests.d"; then
      echo "test.sh: the tests of $file are not compiled: no \`mod\` leads to it" >&2
      return 1
    fi
  done < <(find "$2" -name '*.rs' -exec grep -l '#\[test\]' {} +)
}

# ---- the steps side by side. One that has ended writes "INDEX STATUS" to a pipe that this loop reads, and what the steps
# said is shown in their order, up to the first that failed. (No `wait -n` and no associative array: macOS has bash 3.2.)
terminal=
if [ -t 2 ]; then
  terminal=1
fi
logs=$(mktemp -d)
mkfifo "$logs/ended"
exec 3<> "$logs/ended"
state=()             # of each step: nothing, "started" or its exit status
pids=()              # of each started step: its process, which leads a process group of its own
pending=" "          # the libraries that are not there yet
last=${#steps[@]}    # the first step that failed: nothing after it is started
running=0
shown=0
tested=" "           # the folders whose tests have all run
for step in ${steps[@]+"${steps[@]}"}; do
  IFS=: read -r kind folder name deps <<< "$step"
  if [ "$kind" = lib ]; then
    pending+="$name "
  fi
done
# What has started and not ended is ended with all its children: a background job ignores SIGINT and hands that on, so
# Ctrl+C alone would leave a test program running. After a signal it is also named, with what it wrote (where a hung
# test says its name). All of it is ended first: a report that nobody reads any more (`| tee`, ended by the same
# Ctrl+C) must not keep this from happening.
stop_unfinished() {
  local n kind folder name deps left=()
  trap '' INT TERM HUP PIPE
  for ((n = 0; n < ${#steps[@]}; n++)); do
    if [ "${state[n]:-}" = started ]; then
      kill -KILL -- "-${pids[n]}" 2> /dev/null || :
      left+=("$n")
    fi
  done
  if [ -n "$signalled" ]; then
    for n in ${left[@]+"${left[@]}"}; do
      IFS=: read -r kind folder name deps <<< "${steps[n]}"
      echo "test.sh: unfinished: $kind $folder, whose last lines are:" >&2 || :
      cat "$logs/$n.out" "$logs/$n.err" 2> /dev/null | tail -n 20 >&2 || :
    done
  fi
  rm -rf "$logs"
}
signalled=
trap stop_unfinished EXIT
trap 'signalled=1; exit 129' HUP
trap 'signalled=1; exit 130' INT
trap 'signalled=1; exit 143' TERM
trap 'exit 141' PIPE
while :; do
  for ((n = shown; n < last && running < jobs_limit; n++)); do
    if [ -n "${state[n]:-}" ]; then
      continue
    fi
    IFS=: read -r kind folder name deps <<< "${steps[n]}"
    if [ "$kind" = run ] && [ "${state[n - 1]:-}" != 0 ]; then
      continue
    fi
    alone=
    if [ "$kind" = run ] && [[ $ALONE == *" $folder "* ]]; then
      if [ $running -gt 0 ]; then
        continue
      fi
      alone=1
    fi
    for dep in ${deps//,/ }; do
      if [[ $pending == *" $dep "* ]]; then
        continue 2
      fi
    done
    # (set -m: the job gets a process group of its own, which holds its children too. It must not read the terminal.)
    set -m
    {
      status=0
      do_step "${steps[n]}" > "$logs/$n.out" 2> "$logs/$n.err" 3>&- || status=$?
      echo "$n $status" >&3
    } < /dev/null &
    pids[n]=$!
    set +m
    state[n]=started
    running=$((running + 1))
    if [ -n "$alone" ]; then
      break
    fi
  done
  if [ $running -eq 0 ]; then
    break
  fi
  read -r n status <&3
  running=$((running - 1))
  state[n]=$status
  IFS=: read -r kind folder name deps <<< "${steps[n]}"
  if [ "$status" -ne 0 ]; then
    if [ "$n" -lt "$last" ]; then
      last=$n
    fi
  elif [ "$kind" = lib ]; then
    pending=${pending/ $name / }
  fi
  while [ "$shown" -lt ${#steps[@]} ] && [ "$shown" -le "$last" ] && [ -n "${state[shown]:-}" ] && [ "${state[shown]}" != started ]; do
    cat "$logs/$shown.out"
    cat "$logs/$shown.err" >&2
    IFS=: read -r kind folder name deps <<< "${steps[shown]}"
    if [ "$kind" = run ] && [ "${state[shown]}" = 0 ]; then
      check_tests "$logs/$shown.out" "$folder" "$name"
      tested+="$folder "
    fi
    shown=$((shown + 1))
  done
done
if [ "$last" -lt ${#steps[@]} ]; then
  exit "${state[last]}"
fi
if [ "$shown" -ne ${#steps[@]} ]; then
  echo "test.sh: not run: ${steps[*]:shown}" >&2
  exit 1
fi
# What is asked for once more, from the command line or the folders themselves: a crate that is not in CRATES or got lost
# on the way here is seen too.
if [ $# -eq 0 ]; then
  set -- */src/lib.rs
fi
for folder in "$@"; do
  folder=${folder%%/*}
  if [ -z "${STACK_BUILD_ONLY:-}" ] && [[ $tested != *" $folder "* ]]; then
    echo "test.sh: the tests of $folder did not run" >&2
    exit 1
  fi
done
