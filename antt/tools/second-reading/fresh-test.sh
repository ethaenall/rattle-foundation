#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# fresh.sh must fail when `antt check` fails, even if both runs leave the same cache behind.
# A stand-in for antt answers the flip probe, writes two identical cache files and exits 1.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/dir"
cat > "$tmp/antt" <<'STUB'
#!/bin/bash
if [ "${ANTT_FLIP:-}" = none-such ]; then echo "no flip is called none-such"; exit 1; fi
mkdir -p "$ANTT_CACHE_DIR"; echo same > "$ANTT_CACHE_DIR/a.oantt"; echo same > "$ANTT_CACHE_DIR/b.oantt"
exit 1
STUB
chmod +x "$tmp/antt"
if bash "$here/fresh.sh" "$tmp/antt" "$tmp/work" "$tmp/dir" > "$tmp/out" 2>&1; then
  cat "$tmp/out"; echo "fresh-test: a failed check passed the gate" >&2; exit 1
fi
grep -q "check failed" "$tmp/out" || { cat "$tmp/out"; echo "fresh-test: the failure was not reported" >&2; exit 1; }
echo "fresh-test: ok"
