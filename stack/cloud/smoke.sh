#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# smoke.sh IMAGE: runs the image read-only, as its own user, on a port that PORT names as Cloud Run does, and checks the
# app answers over the network as the notes tests say it does: sign up, a note,
# sign out. Then checks
# the image stays small and runs as a non-root user.
set -euo pipefail
image=$1
port=${SMOKE_PORT:-18080}
name=notes-smoke-$$
jar=$(mktemp)
# --read-only: the one place the app writes is its data folder, here a tmpfs of nobody's.
docker run -d --rm --read-only --cap-drop ALL --tmpfs /data:rw,mode=0700,uid=65534,gid=65534 --name "$name" -e PORT=9090 -p "127.0.0.1:$port:9090" "$image" > /dev/null
trap 'docker rm -f "$name" > /dev/null 2>&1 || :; rm -f "$jar"' EXIT
base=http://127.0.0.1:$port
for _ in $(seq 50); do
  curl -fs "$base/health" > /dev/null && break
  sleep 0.2
done
fail() { echo "smoke: $*" >&2; docker logs "$name" >&2 || :; exit 1; }
status() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
[ "$(curl -fs "$base/health")" = ok ] || fail "/health is not ok"
# HTTP/2 without TLS, as Cloud Run and others speak it to a container when asked to.
[ "$(curl -fs --http2-prior-knowledge -w ' %{http_version}' "$base/health")" = 'ok 2' ] || fail "no HTTP/2 with prior knowledge"
[ "$(status -X POST -d '{"text": "no session"}' "$base/api/notes")" = 401 ] || fail "a note was taken with no session"
[ "$(curl -fs -c "$jar" -X POST -d '{"name": "smoke", "password": "smoke-test-password"}' "$base/api/signup")" = '{"name":"smoke"}' ] || fail "sign up failed"
[ "$(status -X POST -d '{"name": "smoke", "password": "smoke-test-password"}' "$base/api/signup")" = 409 ] || fail "a taken name was not refused"
[ "$(curl -fs -b "$jar" -X POST -d '{"text": "<b>hi</b>"}' "$base/api/notes")" = '{"id":1,"text":"<b>hi</b>"}' ] || fail "POST did not add a note"
[ "$(curl -fs -b "$jar" "$base/api/notes")" = '{"notes":[{"id":1,"text":"<b>hi</b>"}]}' ] || fail "the note is not listed"
curl -fs -b "$jar" "$base/" | grep -qF '<span>&lt;b&gt;hi&lt;/b&gt;</span>' || fail "the page does not show the note escaped"
signed_out_page=$(curl -fs "$base/") || fail "could not fetch the signed-out page"
[[ "$signed_out_page" != *'&lt;b&gt;hi'* ]] || fail "the page shows a note to someone who is signed out"
[ "$(status -b "$jar" -X POST -d 'nope' "$base/api/notes")" = 400 ] || fail "a bad body was not refused"
[ "$(status -b "$jar" -X POST "$base/api/logout")" = 204 ] || fail "sign out failed"
[ "$(status -b "$jar" "$base/api/notes")" = 401 ] || fail "the session works after sign out"
[ "$(docker inspect -f '{{.Config.User}}' "$image")" = 65534:65534 ] || fail "the image does not run as nobody"
size=$(docker image inspect -f '{{.Size}}' "$image")
[ "$size" -lt 5000000 ] || fail "the image is $size bytes, over 5 MB"
echo "smoke: ok ($size bytes)"
