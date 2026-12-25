#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Takes COMPILER ARGUMENT.., and runs the compiler with them. $RATTLE_STEP_CACHE is the folder that antt keeps its cache in
# while the step runs (the step's output with .cache after it, which the compiler makes up itself).
#
# antt takes what a cache holds at its word, so a step must never meet one that another step, or an earlier run of this
# one, left. This empties the folder before the step, and removes it after, whether the step ends well, fails, or is
# stopped by a signal. Only SIGKILL leaves it, and the next run empties it first. Bazel's sandbox would drop it too,
# but a build without a sandbox (--spawn_strategy=local) keeps whatever an action leaves.
set -u
cache=${RATTLE_STEP_CACHE:?RATTLE_STEP_CACHE is not set}
case $cache in
  ''|/|.|..|*/) echo "step_cache.sh: not a cache folder: $cache" >&2; exit 1;;
esac
rm -rf -- "$cache" || { echo "step_cache.sh: the old cache could not be removed: $cache" >&2; exit 1; }
mkdir -p -- "$cache" || exit 1
trap 'rm -rf -- "$cache"' EXIT
# The step runs as a child that this waits for, so a signal is handled at once, and passed on.
"$@" &
child=$!
trap 'kill -TERM "$child" 2> /dev/null; wait "$child" 2> /dev/null; exit 143' HUP INT TERM
wait "$child"
