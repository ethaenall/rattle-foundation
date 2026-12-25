#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# A file that is saved while a step runs leaves no answer: the step says which file, ends with 4, and writes nothing.
source "$(dirname "$0")/steps.sh"
library=lib

# A writer that replaces a file by a new text, again and again, until it is told to stop. It writes beside the
# file and renames, so that a step never reads half of a text.
rewrite() {
  local count=0
  while [ ! -e "$work/stop" ]; do
    count=$((count + 1))
    printf '%s\n// edit %s\n' "$2" "$count" > "$1.new"
    mv "$1.new" "$1"
  done
}

# edited FILE TEXT STEP CRATE ARGUMENT...: runs the step again and again while FILE changes. A run that ends
# with 0 may have been quicker than the writer, so it only has to end with 4 now and then; and a run that ends
# with 4 says which file, and writes nothing.
edited() {
  local file=$1 text=$2 status caught=0 try
  rm -f "$work/stop"
  printf '%s\n' "$text" > "$file"
  rewrite "$file" "$text" &
  local writer=$!
  sleep 0.2
  for try in $(seq 30); do
    rm -f "$work/$4.$3"
    status=0
    step "${@:3}" 2> "$work/errors" || status=$?
    case $status in
      0) ;;
      4)
        grep -qF "$file" "$work/errors" && grep -q "changed while this step ran" "$work/errors" && [ ! -e "$work/$4.$3" ] || {
          echo "status 4 with no message that names $file, or with an output, from: ${*:3}"
          cat "$work/errors"
          touch "$work/stop"
          exit 1
        }
        caught=1
        break
        ;;
      *)
        echo "expected status 0 or 4 from: ${*:3}, got $status"
        cat "$work/errors"
        touch "$work/stop"
        exit 1
        ;;
    esac
  done
  touch "$work/stop"
  wait "$writer"
  rm -f "$work/stop"
  [ $caught = 1 ] || { echo "no run of ${*:3} noticed that $file changed"; exit 1; }
}

step logic lib "${logic[@]}"
text='pub fn one() -> u8 { 1 }'

# The source of a crate, in each step that reads it.
edited "$work/lib.rt" "$text" interface lib "$work/lib.rt"
edited "$work/lib.rt" "$text" mir lib "$work/lib.rt"

# A step that was told to keep no record of its inputs reads them just as much.
edited "$work/lib.rt" "$text" contracts lib "${logic[@]}" --checked-logic "$work/lib.logic" --untracked "$work/lib.rt"

# A symbolic link is followed, so an edit of what it leads to counts too.
ln -s lib.rt "$work/lib.rt.link.rt"
edited "$work/lib.rt" "$text" interface lib "$work/lib.rt.link.rt"

# Without a writer, the same step is fine.
printf '%s\n' "$text" > "$work/lib.rt"
step interface lib "$work/lib.rt"
step contracts lib "${logic[@]}" --checked-logic "$work/lib.logic" --untracked "$work/lib.rt"

# A pipe gives its text once. What the step was given as a descriptor can't be another now, so it isn't read again.
printf '%s\n' "$text" | step interface lib /dev/stdin || { echo "a source on standard input was refused"; exit 1; }
step interface lib <(printf '%s\n' "$text") || { echo "a source in <(..) was refused"; exit 1; }

# refuses FILE STEP ARGUMENT...: the step ends by itself, with 4, says that FILE is a pipe now, and writes nothing.
refuses() {
  local status=0
  rm -f "$work/lib.$2"
  timeout 100 "$RATTLE" "$2" --crate-name lib --library-crates "$library" --output "$work/lib.$2" "${@:3}" \
    2> "$work/errors" || status=$?
  [ $status = 4 ] && grep -qF "$1, which is a pipe or a device now, may have changed" "$work/errors" &&
    [ ! -e "$work/lib.$2" ] || {
    echo "expected status 4 and that $1 is a pipe now, from: ${*:2}, got $status"
    cat "$work/errors"
    exit 1
  }
}

# At any other path there may have been a file before, so a pipe is no answer, and the step doesn't wait for more text.
mkfifo "$work/pipe.rt"
printf '%s\n' "$text" > "$work/pipe.rt" &
refuses "$work/pipe.rt" interface "$work/pipe.rt"

# The step has read the file, and waits for its antt file, when a pipe takes the file's place.
mkfifo "$work/Lib.antt" "$work/new.rt"
{
  exec 3> "$work/Lib.antt"
  mv "$work/new.rt" "$work/lib.rt"
  echo '-- none' > "$work/saved"
  mv "$work/saved" "$work/Lib.antt"
  echo '-- none' >&3
} &
refuses "$work/lib.rt" contracts "${logic[@]}" --checked-logic "$work/lib.logic" --untracked "$work/lib.rt" \
  --antt "Lib.antt=$work/Lib.antt"
