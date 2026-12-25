# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# What the live checks on Google Cloud share. Each gcp-*.sh sources this, makes things whose names start with
# rattle-test- in the project $PROJECT, calls them, and removes them again, also when a step fails. It exits 1
# if a check fails or something could not be removed. It gives no right on the project. Only gcp-iac.sh turns
# APIs on, itself and through its main.tf, and they stay on afterwards.
#
#   PROJECT  a project with billing and the APIs that the script names turned on
#   CALLER   who runs the script, as a member: user:you@example.com. Gets the right to act as the script's own
#            service account, which alone pushes the image and calls the service
#   REGION   default europe-west4
#   GCLOUD   a script that is run with gcloud's words, default: gcloud itself
#   DOCKER   the same for docker; the image is built and pushed with it, so it may be on another machine
#
# No token is an argument of a program: it goes to docker and curl by their input. Docker keeps its login in
# $DOCKER_CONFIG_DIR (default under /dev/shm, which is memory) until the script logs out. The project's ID is
# printed as PROJECT.
set -euo pipefail
: "${PROJECT:?set PROJECT to a project in which you may throw things away}"
REGION=${REGION:-europe-west4}
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
id=rattle-test-$(date +%m%d%H%M%S)
work=$(mktemp -d)
export CLOUDSDK_CORE_PROJECT=$PROJECT CLOUDSDK_CORE_DISABLE_PROMPTS=1 G_TIMEOUT=900
exec 3>&1
caller=${CALLER:-user:CALLER}
exec > >(sed -u -e "s/$PROJECT/PROJECT/g" -e "s/${caller#user:}/CALLER/g" -e 's/[0-9]\{11,\}/NUMBER/g') 2>&1
mask=$!

say() { echo "== $*" >&2; }
gc() { if [ -n "${GCLOUD:-}" ]; then bash "$GCLOUD" "$@"; else gcloud "$@"; fi | tr -d '\r'; }
dk() { if [ -n "${DOCKER:-}" ]; then bash "$DOCKER" "$@"; else docker "$@"; fi; }

# later COMMAND: run it when the script ends, the last one first.
cleanups=()
later() { cleanups+=("$*"); }
finish() {
  code=$?
  set +e
  trap '' INT TERM
  for ((i = ${#cleanups[@]} - 1; i >= 0; i--)); do
    say "clean up: ${cleanups[i]}"
    eval "${cleanups[i]}" || { echo "NOT REMOVED: ${cleanups[i]}" >&2; code=1; }
  done
  rm -rf "$work"
  [ "$code" = 0 ] && say "ok" || say "FAILED ($code)"
  exec >&3 2>&3
  wait "$mask"
  exit "$code"
}
trap finish EXIT
trap 'exit 130' INT TERM
cd "$work"

# gone DESCRIBE... -- DELETE...: deletes, then describes, and prints the answer, which has to be "not found".
# So a thing that was never made is no error, and an answer that says something else (no access, say) is one.
# Google answers for a service account that is gone with "denied ... (or it may not exist)": that counts when
# the delete before it worked.
gone() {
  local look=() answer deleted=no tries=0
  while [ "$1" != -- ]; do look+=("$1"); shift; done
  shift
  if "$@" >&2; then deleted=yes; fi
  # Google may go on describing for some seconds what it has just deleted.
  while answer=$(gc "${look[@]}" 2>&1); do
    tries=$((tries + 1))
    [ "$tries" -lt 6 ] || { echo "still there: ${look[*]}" >&2; return 1; }
    sleep 10
  done
  printf '%s\n' "$answer" >&2
  grep -q -i -E 'not.?found|cannot find|could not be found|does not exist' <<< "$answer" ||
    { [ "$deleted" = yes ] && grep -q 'or it may not exist' <<< "$answer"; }
}

expect() { # expect WHAT WANTED GOT
  [ "$2" = "$3" ] || { echo "$1: wanted '$2', got '$3'" >&2; exit 1; }
  say "ok: $1"
}

# account SHORT: a service account $id-SHORT with no rights, which $CALLER may act as; sets $account.
account() {
  : "${CALLER:?set CALLER to user:you@example.com}"
  account=$id-$1@$PROJECT.iam.gserviceaccount.com
  later "gone iam service-accounts describe $account -- gc iam service-accounts delete $account --quiet"
  gc iam service-accounts create "$id-$1" >&2
  gc iam service-accounts add-iam-policy-binding "$account" --member="$CALLER" --role=roles/iam.serviceAccountTokenCreator > /dev/null
}

# retry COMMAND...: a new right takes a minute or two until Google knows it.
retry() {
  for _ in $(seq 23); do "$@" && return 0; sleep 10; done
  "$@"
}

# build_push IMAGE ACCOUNT [CONTAINERFILE]: builds the file (default: the notes image of stack/cloud) and pushes it
# with a token of ACCOUNT, which needs the right to write to the repository.
build_push() {
  local host=$REGION-docker.pkg.dev conf=${DOCKER_CONFIG_DIR:-/dev/shm/$id}
  say "build and push"
  (cd "$root" && tar -cf - stack) | dk build -q -f "${3:-stack/cloud/Containerfile}" -t "$1" - >&2
  later "dk rmi $1 > /dev/null"
  # The folder that held the login, where the docker of DOCKER runs.
  [ -n "${DOCKER_CONFIG_DIR:-}" ] || later "dk run --rm --network none --memory 256m --cpus 1 -v /dev/shm:/shm rust:1.98.0-bookworm rm -rf /shm/$id"
  later "dk --config $conf logout $host >&2"
  login() { gc auth print-access-token --impersonate-service-account="$account_push" | dk --config "$conf" login -u oauth2accesstoken --password-stdin "$host" >&2; }
  account_push=$2
  retry login
  retry dk --config "$conf" push -q "$1" >&2
}

# deploy WORDS...: builds stack/deploy and prints what `deploy WORDS...` writes.
deploy() {
  (cd "$root" && tar -cf - stack) | dk run -i --rm --name "$id-deploy" --cpus 4 --memory 8g rust:1.98.0-bookworm \
    bash -c 'mkdir /w && cd /w && tar -xf - && STACK_BUILD_ONLY=1 STACK_OUT=/out stack/test.sh deploy >&2 && /out/deploy "$@"' deploy "$@"
}

# repository NAME: a Docker repository in Artifact Registry, removed at the end with what is in it.
repository() {
  later "gone artifacts repositories describe $1 --location=$REGION -- gc artifacts repositories delete $1 --location=$REGION --quiet"
  gc artifacts repositories create "$1" --location="$REGION" --repository-format=docker >&2
}

# may_write REPOSITORY ACCOUNT
may_write() {
  gc artifacts repositories add-iam-policy-binding "$1" --location="$REGION" --member="serviceAccount:$2" --role=roles/artifactregistry.writer > /dev/null
}

# service_down NAME
service_down() {
  later "gone run services describe $1 --region=$REGION -- gc run services delete $1 --region=$REGION --quiet"
}

# may_call NAME ACCOUNT
may_call() {
  gc run services add-iam-policy-binding "$1" --region="$REGION" --member="serviceAccount:$2" --role=roles/run.invoker > /dev/null
}

# token_for ACCOUNT: sets $idtoken, an identity token of ACCOUNT for the service at $url.
token_for() {
  mint() { idtoken=$(gc auth print-identity-token --impersonate-service-account="$1" --audiences="$url" --include-email); }
  retry mint "$1"
}

# signed CURL_ARGS...: a request with that token.
signed() { printf 'header = "Authorization: Bearer %s"\n' "$idtoken" | curl -sS -K - "$@"; }

# notes_works: signs up, writes a note and reads it back at $url.
notes_works() {
  expect "sign up" '{"name":"smoke"}' "$(signed -c jar -X POST -d '{"name": "smoke", "password": "smoke-test-password"}' "$url/api/signup")"
  expect "write a note" '{"id":1,"text":"hello"}' "$(signed -b jar -X POST -d '{"text": "hello"}' "$url/api/notes")"
  expect "read it back" '{"notes":[{"id":1,"text":"hello"}]}' "$(signed -b jar "$url/api/notes")"
}
