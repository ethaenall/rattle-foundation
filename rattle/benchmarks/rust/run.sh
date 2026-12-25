#!/usr/bin/env bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
# The whole benchmark as one command, from the unpacked Rattle package to the page's tables.
#
#   bash run.sh PACKAGE_DIR OUT_DIR [bench.py options, for example --runs 20]
#
# It builds the container (Rust stable, perf, Python), measures builds, sizes, run times, the allocator diagnostics and
# the proofs, and writes OUT_DIR/results.json (every sample), OUT_DIR/tables.txt and OUT_DIR/speed.html.
# CPUSET (for example 60-63) pins the container to those processors; use four that are quiet.
# CPUS (default 4) is what the container may use. DOCKER (default docker) is the docker command.
# For a package that is already inside a docker volume, set PKG_MOUNT, PKG_IN, BENCH_MOUNT, BENCH_IN, OUT_MOUNT, OUT_IN.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
pkg=${1:?usage: run.sh PACKAGE_DIR OUT_DIR [options]}; out=${2:?usage: run.sh PACKAGE_DIR OUT_DIR [options]}; shift 2
mkdir -p "$out"; pkg=$(cd "$pkg" && pwd); out=$(cd "$out" && pwd)
DOCKER=${DOCKER:-docker}
PKG_MOUNT=${PKG_MOUNT:-$pkg:/pkg:ro}; PKG_IN=${PKG_IN:-/pkg}
BENCH_MOUNT=${BENCH_MOUNT:-$here:/bench:ro}; BENCH_IN=${BENCH_IN:-/bench}
OUT_MOUNT=${OUT_MOUNT:-$out:/out}; OUT_IN=${OUT_IN:-/out}
$DOCKER build -t rattle-bench - < "$here/Dockerfile"
$DOCKER run --rm --name "${NAME:-rattle-bench}" --cpus "${CPUS:-4}" ${CPUSET:+--cpuset-cpus "$CPUSET"} --cap-add PERFMON -v "$PKG_MOUNT" -v "$BENCH_MOUNT" -v "$OUT_MOUNT" rattle-bench bash -c '
  set -e
  python3 "$0/bench.py" --pkg "$1" --work /tmp/work --out "$2/results.json" "${@:4}"
  python3 "$0/report.py" "$2/results.json" > "$2/tables.txt"
  python3 "$0/report.py" "$2/results.json" --page "$2/speed.html"
  cat "$2/tables.txt"
' "$BENCH_IN" "$PKG_IN" "$OUT_IN" _ "$@"
