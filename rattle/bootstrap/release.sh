#!/usr/bin/env bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Packs the compiler for download: rattle-x86_64-linux.tar.gz, and rattle-x86_64-windows.zip if a DLL is given.
#
#   release.sh [--windows DLL] [--out DIR]
#
# Run it on Linux in a tree after bootstrap.sh (build/rattle) and notices.sh (build/notices). Nothing is made by hand: the
# packages come from that tree and from DLL only, and every file in them is listed with its sha256 in BUILD-INFO.md.
#
#   --windows DLL  rattle_host.dll, which bootstrap/image/windows/build.ps1 builds on a Windows machine (see windows.sh). With it
#                  the Windows zip is made as well: windows.sh builds rattle.exe from this tree's compiler.
#   --out DIR      where the packages and SHA256SUMS are written (default build/release)
#
# Each package is made ROUNDS times (default 2) from nothing, and the archives of all rounds have to be the same bytes: if they
# differ, nothing is written and the script says which. The Windows round runs windows.sh again, so rattle.exe is linked twice.
# Not proved: the Linux package's build.sh and everything in the Windows zip are --unproved builds (README of each says so).
#
# Environment: RATTLE (the compiler, default build/rattle); COMMIT and SOURCE_DATE_EPOCH (default: HEAD of the checkout above
# this folder and its time, which a tree without Git has to give); ROUNDS; WORK (default: a new folder in build/, kept).
set -euo pipefail

usage() { echo "usage: release.sh [--windows DLL] [--out DIR]" >&2; exit 2; }
dll=
out=
while [ $# -gt 0 ]; do
  case $1 in
    --windows) [ $# -ge 2 ] || usage; dll=$2; shift 2 ;;
    --out) [ $# -ge 2 ] || usage; out=$2; shift 2 ;;
    *) usage ;;
  esac
done

cd "$(dirname "$0")/.."
here=$PWD
export LC_ALL=C TZ=UTC

fail() { echo "release.sh: $1" >&2; exit 1; }

compiler=${RATTLE:-$here/build/rattle}
out=${out:-$here/build/release}
rounds=${ROUNDS:-2}
[ "$rounds" -ge 1 ] || fail "ROUNDS has to be at least 1"

# 1. Inputs, all named at once.
missing=()
[ -x "$compiler" ] || missing+=("the compiler $compiler (run ./bootstrap.sh first, or set RATTLE)")
[ -d build/notices ] || missing+=("build/notices (run bootstrap/notices.sh: the compiler links Rust crates whose licenses go with it)")
[ -z "$dll" ] || [ -f "$dll" ] || missing+=("the DLL $dll")
command -v python3 > /dev/null || missing+=("python3")
if [ -z "${COMMIT:-}" ] && ! git -C "$here" rev-parse HEAD > /dev/null 2>&1; then missing+=("COMMIT (this tree has no Git)"); fi
if [ -z "${SOURCE_DATE_EPOCH:-}" ] && ! git -C "$here" rev-parse HEAD > /dev/null 2>&1; then missing+=("SOURCE_DATE_EPOCH (this tree has no Git)"); fi
if [ ${#missing[@]} -gt 0 ]; then
  echo "release.sh: missing:" >&2
  printf '  %s\n' "${missing[@]}" >&2
  exit 1
fi
commit=${COMMIT:-$(git -C "$here" rev-parse HEAD)}
epoch=${SOURCE_DATE_EPOCH:-$(git -C "$here" log -1 --format=%ct)}
if [ -z "${COMMIT:-}" ] && [ -n "$(git -C "$here" status --porcelain --untracked-files=no -- "$here/..")" ]; then
  fail "the tree has changes that are not committed, so the commit would not say what was built (set COMMIT to say it anyway)"
fi
compiler=$(realpath "$compiler")
# BUILD-INFO.md says which commit the compiler is of. The compiler knows it from its own build (bootstrap/steps.sh), so the two have to agree.
said=$("$compiler" --version) || fail "$compiler --version failed"
case $said in
  *"(commit $commit, target "*) ;;
  *) fail "the compiler is not one that was built from commit $commit. It says: $said" ;;
esac
patch="with no patch"
[ -z "${COMMIT:-}" ] || patch="as the variable COMMIT named it: whether the tree had changes that are not committed was not checked"
[ -z "$dll" ] || dll=$(realpath "$dll")
mkdir -p "$out"
out=$(realpath "$out")
work=${WORK:-$(mktemp -d "$here/build/release-work.XXXXXX")}
mkdir -p "$work"
work=$(realpath "$work")
root=$(realpath "$here/..")
compiler_sha=$(sha256sum "$compiler" | cut -d' ' -f1)
dll_sha=
[ -z "$dll" ] || dll_sha=$(sha256sum "$dll" | cut -d' ' -f1)
echo "release.sh: commit $commit, compiler $compiler_sha, $rounds round(s) in $work"

# The licenses of the repository: LICENSE, NOTICE and the files that NOTICE points to, at their paths, then build/notices.
copy_licenses() {
  local to=$1
  mkdir -p "$to"
  cp "$root/LICENSE" "$root/NOTICE" "$to/"
  (
    cd "$root"
    find . \( -path ./rattle/build -o -path ./.git -o -name target -o -name 'bazel-*' \) -prune -o -type f \
      \( -name 'LICENSE*' -o -name 'LICENCE*' -o -name 'COPYRIGHT*' -o -name 'NOTICE*' -o -name 'COPYING*' \) -print |
      sed 's|^\./||' | sort | grep -vx -e LICENSE -e NOTICE > "$work/license-files.txt" || true
    tar -hcf - -T "$work/license-files.txt" | tar -xf - -C "$to"
  )
  cp -r "$here/build/notices" "$to/rust-crates"
}

# info FOLDER TITLE COMMANDS: writes BUILD-INFO.md with the sha256 of every file but SHA256SUMS and BUILD-INFO.md itself.
write_info() {
  local folder=$1 title=$2 commands=$3
  {
    printf '# Build information\n\n| | |\n|---|---|\n'
    printf '| Package | %s |\n' "$title"
    printf '| Source | commit `%s` of rattle-foundation/rattle (the folder `rattle/` and what it needs), %s |\n' "$commit" "$patch"
    printf '| Compiler that built it | `build/rattle` of that tree, sha256 `%s` (the compiler of the Linux package) |\n' "$compiler_sha"
    [ -z "$dll_sha" ] || printf '| rattle_host.dll | built on Windows with `bootstrap/image/windows/build.ps1`, sha256 `%s` |\n' "$dll_sha"
    printf '| Made by | `rattle/bootstrap/release.sh`, which made it %s time(s) from nothing and checked that the archives are the same bytes |\n\n' "$rounds"
    printf 'Commands:\n\n```\n%s\n```\n\n' "$commands"
    printf 'The licenses of the Rust crates under `licenses/rust-crates/` come from `bootstrap/notices.sh` of that commit.\n\n'
    printf '## SHA-256 of every file\n\n(`BUILD-INFO.md` cannot hold its own checksum; `SHA256SUMS` beside the archive, on the release page, has that of the whole archive.)\n\n```\n'
    (cd "$folder" && find . -type f ! -name BUILD-INFO.md ! -name SHA256SUMS | sed 's|^\./||' | sort | xargs -d '\n' sha256sum | sed 's/  / */')
    printf '```\n'
  } > "$folder/BUILD-INFO.md"
  (cd "$folder" && find . -type f ! -name SHA256SUMS | sed 's|^\./||' | sort | xargs -d '\n' sha256sum | sed 's/  / */' > SHA256SUMS)
}

# 2. The Linux package.
linux_package() {
  local round=$1 pkg=$work/round$1/rattle-x86_64-linux
  mkdir -p "$pkg"
  cp "$compiler" "$pkg/rattle"
  cp bootstrap/release/build.sh bootstrap/release/make-std.sh "$pkg/"
  cp bootstrap/release/hello-linux.rt "$pkg/hello.rt"
  cp bootstrap/release/README-linux.md "$pkg/README.md"
  chmod 755 "$pkg/rattle" "$pkg/build.sh" "$pkg/make-std.sh"
  chmod 644 "$pkg/hello.rt" "$pkg/README.md"
  echo "std for Linux (round $round)" >&2
  RATTLE=$compiler bash bootstrap/release/make-std.sh "$here" "$pkg/std" 2> "$work/round$round/make-std.log" ||
    { cat "$work/round$round/make-std.log" >&2; fail "make-std.sh failed"; }
  copy_licenses "$pkg/licenses"
  write_info "$pkg" "Rattle compiler for Linux x86-64" "bash rattle/bootstrap.sh                        # the compiler, build/rattle
bash rattle/bootstrap/notices.sh                  # build/notices
bash rattle/bootstrap/release.sh                  # this package: make-std.sh with that compiler, then pack.py"
  python3 bootstrap/release/pack.py tar.gz "$pkg" "$work/round$round/rattle-x86_64-linux.tar.gz" "$epoch"
}

# 3. The Windows package.
windows_package() {
  local round=$1 pkg=$work/round$1/rattle-x86_64-windows w=$work/round$1/windows
  rm -rf "$w"
  mkdir -p "$pkg/std" "$pkg/examples"
  RATTLE=$compiler OUT=$w bash bootstrap/windows.sh "$dll" > "$work/round$round/windows.log" 2>&1 ||
    { cat "$work/round$round/windows.log" >&2; fail "windows.sh failed"; }
  cp "$w/rattle.exe" "$w/rattle_host.dll" "$pkg/"
  for crate in core os access heap global alloc std; do
    cp "$w/std/$crate.interface" "$pkg/std/$crate.rti"
    cp "$w/std/$crate.codegen-interface" "$pkg/std/$crate.rtc"
    cp "$w/std/$crate.object" "$pkg/std/$crate.rto"
    cp "$w/std/$crate.bodies" "$pkg/std/$crate.rtb"
  done
  sed 's/$/\r/' bootstrap/release/build.cmd > "$pkg/build.cmd"
  cp bootstrap/release/hello-windows.rt "$pkg/hello.rt"
  cp bootstrap/release/examples-windows/*.rt "$pkg/examples/"
  cp bootstrap/release/README-windows.md "$pkg/README.md"
  copy_licenses "$pkg/licenses"
  cp "$pkg/licenses/LICENSE" "$pkg/licenses/NOTICE" "$pkg/"
  find "$pkg" -type f -exec chmod 644 {} +
  chmod 755 "$pkg/rattle.exe" "$pkg/rattle_host.dll"
  write_info "$pkg" "Rattle compiler for Windows x86-64 (nothing is proved)" "bash rattle/bootstrap.sh                        # the compiler, build/rattle
bootstrap/image/windows/build.ps1 -Shims antt.shims   # on Windows: rattle_host.dll (shims from bootstrap/image/windows/write-shims.sh)
bash rattle/bootstrap/windows.sh rattle_host.dll  # rattle.exe, and std\\ for Windows
bash rattle/bootstrap/release.sh --windows rattle_host.dll   # this package: pack.py"
  python3 bootstrap/release/pack.py zip "$pkg" "$work/round$round/rattle-x86_64-windows.zip" "$epoch"
}

archives=(rattle-x86_64-linux.tar.gz)
[ -z "$dll" ] || archives+=(rattle-x86_64-windows.zip)
for round in $(seq 1 "$rounds"); do
  mkdir -p "$work/round$round"
  linux_package "$round"
  [ -z "$dll" ] || windows_package "$round"
done

# 4. The same bytes in every round, then the result.
for archive in "${archives[@]}"; do
  for round in $(seq 2 "$rounds"); do
    cmp -s "$work/round1/$archive" "$work/round$round/$archive" ||
      fail "$archive differs between round 1 and round $round (see $work): nothing was written to $out"
  done
done
for archive in "${archives[@]}"; do cp "$work/round1/$archive" "$out/$archive"; done
(cd "$out" && sha256sum "${archives[@]}" | sed 's/  / */' | tee SHA256SUMS)
echo "release.sh: $rounds round(s) gave the same bytes. Packages are in $out"
