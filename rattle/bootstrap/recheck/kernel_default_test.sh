#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# Checks that recheck.sh asks antt-core for its proved kernel unless KERNEL says otherwise.
set -euo pipefail

here=$(dirname "$(realpath "$0")") work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
printf '#!/bin/bash\necho "$@"\n' > "$work/stub"
chmod +x "$work/stub"
# the definition of core(), run against the stub
sed -n '/^core() {$/,/^}$/p' "$here/recheck.sh" > "$work/core.sh"
for kernel in "" both new; do
  said=$(ANTT_CORE=$work/stub JOBS=1 limits=() KERNEL=$kernel bash -c '
    kernel=$KERNEL; unset KERNEL; [ -z "$kernel" ] || export KERNEL=$kernel
    source "$1"; core --show x' _ "$work/core.sh")
  want=${kernel:-proved}
  case " $said " in
    *" --kernel $want "*) ;;
    *) echo "KERNEL=$kernel gave: $said" >&2; exit 1 ;;
  esac
done
