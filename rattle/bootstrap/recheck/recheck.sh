#!/bin/bash
# Copyright 2026 Anthropic PBC
# SPDX-License-Identifier: Apache-2.0

# recheck.sh PROGRAM OUTPUT CACHE...: makes an executable that meets claims/PROGRAM.antt, with only antt.
#
# Each CACHE is a folder of checked files, which some compiler left as it proved the program. List them
# after those that they use, and the verdict's last. Neither they nor that compiler are trusted.
#
# That compiler must not have been able to change this tree, or antt.
#
# With MIR and LISTING set, to the whole paths of a file of the program's MIR and of compiler/cli/listing's
# executable, it also checks that the proof is of that MIR. With OUTPUT set to -, it only checks.

set -euo pipefail
shopt -s inherit_errexit

here=$(dirname "$(realpath "$0")") root=$(realpath "$here/../..")
program=$1 output=$(realpath -- "$2") caches=()
for cache in "${@:3}"; do caches+=("$(realpath "$cache")"); done
verdict=${caches[-1]}
[ "$2" = - ] || rm -f "$output"
[ -z "$(find "${caches[@]}" ! -type f ! -type d -print -quit)" ] || { echo "error: a cache has a link or a special file" >&2; exit 1; }
[ -z "${MIR:-}" ] || : "${LISTING:?}" "${RUN_UNDER?names what runs LISTING, and may be empty only for a faithful build}"
export LC_ALL=C ANTT=${ANTT:-$root/build/cargo/release/antt} JOBS=${JOBS:-8}
limits=(--step-limit 400000000000 --memory-limit 256GiB)

if [ -z "${ANTT_CORE:-}" ]; then
  env -C "$root/../antt" CARGO_TARGET_DIR="$root/build/cargo" cargo build --release --locked --package antt-core
  ANTT_CORE=$root/build/cargo/release/antt-core
fi
"$root/bootstrap/mounts/generate.sh"
mkdir -p "${WORK:=$(mktemp -d)}" && cd "$WORK"
rm -rf src claim quoted ./*.cache
mkdir src claim quoted

# Excluded middle and choice are declared in antt's own library. The last step fails if anything uses them.
core() {
  "$ANTT_CORE" --kernel "${KERNEL:-proved}" -j "$JOBS" "${limits[@]}" --arena-nodes 4000000000 \
    --allow-native-ext nat,char,string --allow-axioms Prim.Axiom.lem,Prim.Axiom.ac "$@"
}

# check CACHE FILE: starts from an empty cache, which then has all that the file imports.
check() {
  mkdir "$1"
  ANTT_CACHE_DIR=$PWD/$1 "$ANTT" check -j "$JOBS" "${limits[@]}" "$2" > "$1.log" 2>&1 || { cat "$1.log" >&2; exit 1; }
}

# mention NAME LEVEL TYPE TERM: a listing has the definitions that a statement mentions, so this writes one.
mention() {
  echo "\"Listing.$1\" : \"std.Path.◌≡◌\" {$2} ($3) ($4) ($4)"
  echo "\"Listing.$1\" = \"std.Path.refl\" {$2} ($3) ($4)"
}

# project NAME SOURCES FOLDER...: mounts every library that these projects do, and them too.
mounts() {
  local folder
  for folder; do
    printf '"%s": "%s",\n' "$(sed -En 's/^ *"name": "(.*)",/\1/p' "$folder/antt-project.json")" "$folder"
    sed -En 's|^ *"([^"]*)": "(\.\./[^"]*)",?|\1 \2|p' "$folder/antt-project.json" | while read -r name path; do
      printf '"%s": "%s",\n' "$name" "$(realpath "$folder/$path")"
    done
  done | sort -u
}
project() {
  printf '{"name": "%s", "src": "%s", "mounts": {\n%s\n}, "native-extensions": ["nat", "char", "string"]}\n' \
    "$1" "$2" "$(sed '$s/,$//')"
}

echo "the claim, from source" >&2
"$here/claim.sh" "$program" claim
check claim.cache claim/Claim/src/All.antt
mention claim 1 '"RattleLinuxInputs.Inputs.Inputs" → "RattleGuarantees.Guarantee.Claim" {0, 0}' '"Claim.Wanted.claim"' > claim.core.antt
core --show Listing.claim claim.cache claim.core.antt > claim.listing

echo "the MIR, as modules" >&2
# Names from the caches go into commands, so they may have only these characters.
name="[-A-Za-z0-9_.']*"
statement=$(for file in "$verdict"/Program*.oantt; do "$ANTT" print "$file"; done | grep -E "^sealed \"Program$name\.theorem\"")
theorem=$(cut -d'"' -f2 <<< "$statement")
crates=$(grep -oE "Quoted$name" <<< "$statement" | paste -sd' ')
number() { grep -oE "$1"' \(lit nat \[[0-9a-f ]*' <<< "$statement" | sed 's/.*\[//' | tr ' ' '\n' | tac | paste -sd '' | sed 's/^/0x0/'; }
cp "$verdict"/Quoted*.oantt quoted
mounts "$root/bootstrap/proof" "$root/logic/generated" | project Build src > antt-project.json
printf 'pub mod %s\n' Terms Loaded Crates Indices Whole Statics Result All > src/Lib.antt
cp "$here"/{Terms,Result}.antt src
printf 'use Build.Terms\nuse RattleGenerated.Terms as Quoting\nuse RattleGuarantees.Crates\n' > src/Loaded.antt
check terms.cache src/Loaded.antt
code='"RattleGuarantees.Crates.CrateCode"'
mention code 0 "\"std.List.Defs.List\" {0} $code" "$(printf "\"Build.Terms.cons\" $code \"%s\" (" $crates
  echo "\"Build.Terms.nil\" $code $(printf ')%.0s' $crates)")" > quoted.core.antt
core --show Listing.code terms.cache quoted quoted.core.antt | awk -v crates="$crates" -f "$here/quote.awk"

# The modules can also come from a file of MIR. Then the proof is of the file that this leaves in cut.mir.
if [ "${MIR:-}" ]; then
  rm src/Mir*
  sed -i '/Mir/d' src/Lib.antt
  # It runs in a folder of its own, since this one has the statement.
  own=$(mktemp -d)
  cp crates "$own"
  env -C "$own" $RUN_UNDER "$LISTING" file crates < "$MIR" > cut.mir
  env -C "$own" $RUN_UNDER "$LISTING" terms crates < cut.mir > cut.listing
  digits() { sed -E 's/^ *(0x)?0*//'; }
  [ "$(number max_type_depth | digits)" = "$(od -An -tx4 -N4 --endian=little cut.mir | digits)" ] &&
    [ "$(number '\)\)' | digits)" = "$(od -An -tx8 -j4 -N8 --endian=little cut.mir | digits)" ] ||
    { echo "error: the file's limits or main aren't the proof's" >&2; exit 1; }
  awk -v crates="$(grep -oE '^"Quoted-[0-9]+.code' cut.listing | tr -d '"' | paste -sd' ')" \
    -v terms=RattleGenerated.Terms -f "$here/quote.awk" cut.listing
fi
# The caches choose this limit, and the claim holds only at it.
depth=${MAX_TYPE_DEPTH:-$(sed -En 's/^pub const DEFAULT_TYPE_DEPTH: u32 = ([0-9]+);/\1/p' "$root/compiler/limits/src/lib.rt")}
[ "$(number max_type_depth | sed -E 's/^0x0*//')" = "$(printf %x "$depth")" ] ||
  { echo "error: the proof isn't for a type depth of $depth; MAX_TYPE_DEPTH chooses another" >&2; exit 1; }
cat > src/Whole.antt << END
from Build.Indices use value as indices
from Prim.Native.Nat use ℕ
from RattleLanguage.Limits use CompilationConfig
from RattleMini.Index use source_of
from RattleMini.Source use Source

abbrev pub limits : CompilationConfig
limits = record { max_type_depth = $(number max_type_depth) }

abbrev pub main : ℕ
main = $(number '\)\)')

abbrev pub value : Source
value = source_of limits indices main
END
! grep -qvxE '[0-9]+' statics || { echo "error: a static has no id" >&2; exit 1; }
source "$root/bootstrap/modules.sh"
list $(< statics) | imports=$root/bootstrap/imports define Statics 'List ℕ'
echo 'use Build.Result' > src/All.antt

echo "the backend's proof, and the MIR" >&2
check build.cache src/All.antt

echo "the program's proof" >&2
target='("RattleSpecs.ThisTarget.targeting" "RattleLanguage.Target.x86_64")'
level=$(sed -En 's/.*main-guarantee" ([0-9]+) ⊔.*/\1/p' <<< "$statement")
proved="($(grep -oE "\"$name\.main-guarantee\"" <<< "$statement") {${level:-0}} $target)"
same=$(< "$here/claims/$program.same")
same=${same//PROVED/"$proved"}
same=${same//TARGET/"$target"}
mkdir claim.only.cache
cp claim.cache/Claim.Wanted.oantt claim.only.cache
{
  echo '"Final.theorem" : "Build.Result.Wanted" "Claim.Wanted.claim"'
  echo "\"Final.theorem\" = \"Build.Result.result\" $proved \"Claim.Wanted.claim\"" \
    "($same) (\"$theorem\" {0})"
  echo '"Final.is_proved" : "Prim.Unit" {0}'
  echo '"Final.is_proved" = let it : "Build.Result.Wanted" "Claim.Wanted.claim" = "Final.theorem" in record {}'
} > final.core.antt
core --show Listing.claim --show Final.is_proved build.cache "${caches[@]}" claim.only.cache {claim,final}.core.antt > final.listing

# The caches have their own copies of the crates' specs, which the claim now cites.
items() {
  sed -n '1,/^native extensions enabled/d; p; /^"Listing.claim" :/q' "$1" | awk -v RS= '{ gsub(/\n/, " ¶ "); print }' | sort
}
[[ $(items claim.listing) == *'"Listing.claim" :'* ]] || { echo "error: the claim has no listing" >&2; exit 1; }
! grep -qF 'its body is not printed' claim.listing || { echo "error: the claim is too large to compare" >&2; exit 1; }
diff <(items claim.listing) <(items final.listing) >&2 || { echo "error: the caches' specs differ from the source's" >&2; exit 1; }

[ "$(grep -c "^-- it rests on .*; axioms: none$" final.listing)" = 2 ] || { echo "error: the proof uses an axiom" >&2; exit 1; }
[ "$2" != - ] || exit 0

echo "the executable" >&2
program_sum() { cat src/{Whole,Statics,Indices,Mir}*.antt build.cache/Build.{Whole,Statics,Indices,Mir}*.oantt | sha256sum; }
sum=$(program_sum)
ANTT_CACHE_DIR=$PWD/build.cache "$root/bootstrap/assemble.sh" made
[ "$sum" = "$(program_sum)" ] || { echo "error: the program has changed" >&2; exit 1; }
mv made "$output"
echo "$output meets $here/claims/$program.antt"
