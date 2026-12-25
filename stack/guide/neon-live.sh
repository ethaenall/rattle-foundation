#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# neon-live.sh CONNECTION_FILE [--root FILE] [--no-pooled] [--pooler-port PORT] [--wake] [--wake-pooled]
#
# Runs the checks of the PostgreSQL client and the guide's app against a real Neon project, and prints a table with no
# secret in it (see neon_live.rs for what each row is). CONNECTION_FILE holds the connection string as the Neon
# console shows it, on one line, and nothing else; it is read by the checker alone, never given as an argument or put
# in the environment, and the script refuses a file that other users can read. The root certificate is downloaded
# (ISRG Root X2, with its SHA-256 fingerprint checked) unless --root names a file.
#
# The checks create tables and a schema with names that start with `neon_live_` or `live_`, and remove them again.
# The guide's app makes the tables `users` and `notes`: the script refuses to start if the database has either, and
# removes them at the end, also after a failure. Use a project, or a branch, that you can throw away.
#
# --wake proves that the compute went to sleep (the server's start time has changed) before it says ok: first with
# no connection open for 6 minutes, then with only the app's session open for 6 more; a second 6 minutes is added if
# the compute is still awake. A row that says "not tested" means that it never slept. It needs a database that
# scales to zero, and it takes 13 to 25 minutes.
#
# Needs what test.sh needs (rustc) and curl and python3 for the root.
set -euo pipefail
cd "$(dirname "$0")/../.."
file=${1:-}
[ -n "$file" ] && [ "${file#--}" = "$file" ] || { sed -n '5,5p' "$0" | cut -c3- >&2; exit 2; }
shift
root=
flags=()
while [ $# -gt 0 ]; do
  case $1 in
    --root) root=${2:?--root needs a file}; shift 2 ;;
    --no-pooled | --wake | --wake-pooled) flags+=("$1"); shift ;;
    --pooler-port) flags+=("$1" "${2:?--pooler-port needs a port}"); shift 2 ;;
    *) echo "neon-live: unknown option $1" >&2; exit 2 ;;
  esac
done
[ -f "$file" ] || { echo "neon-live: $file is not a file" >&2; exit 2; }
if [ -n "$(find "$file" -maxdepth 0 -perm /077)" ]; then
  echo "neon-live: other users can read $file; run: chmod 600 $file" >&2
  exit 2
fi
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
if [ -z "$root" ]; then
  root=$work/isrg-root-x2.pem
  curl -fsS -o "$root" https://letsencrypt.org/certs/isrg-root-x2.pem
  python3 -c 'import hashlib, ssl, sys; pem = open(sys.argv[1]).read(); sys.exit(0 if hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == "69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470" else "the root certificate is not ISRG Root X2")' "$root"
fi
out=${STACK_OUT:-$work/out}
mkdir -p "$out"
STACK_RUSTFLAGS="-C opt-level=3" STACK_BUILD_ONLY=1 STACK_OUT="$out" stack/test.sh guide > "$work/build.log" 2>&1 || { cat "$work/build.log" >&2; exit 1; }
rustc --edition 2024 -C opt-level=3 -L "$out" --extern "postgres=$out/libpostgres.rlib" stack/guide/neon_live.rs -o "$out/neon_live"
"$out/neon_live" "$file" "$root" "$out/guide" ${flags[@]+"${flags[@]}"}
