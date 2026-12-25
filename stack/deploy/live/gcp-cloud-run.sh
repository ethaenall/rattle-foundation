#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# PROJECT=my-project CALLER=user:you@example.com stack/deploy/live/gcp-cloud-run.sh
#
# Containers on Cloud Run: builds the notes image, pushes it to Artifact Registry, applies the file that
# `deploy cloud-run` writes and calls the service. Needs the Artifact Registry, Cloud Run and IAM Credentials
# APIs. About 5 minutes; under 1 US cent at list prices, then everything is removed. See gcp.sh.
#
# The service is private, runs as a service account without rights, and has at most one instance. With
# BY_FLAGS=1 it is made with `gcloud run deploy` and flags instead of the file, which tries the image alone.
source "$(dirname "$0")/gcp.sh"

account push; push=$account
account run; runs_as=$account
repository "$id"
may_write "$id" "$push"
image=$REGION-docker.pkg.dev/$PROJECT/$id/notes:live
build_push "$image" "$push"
service_down "$id"
if [ "${BY_FLAGS:-}" = 1 ]; then
  gc run deploy "$id" --image="$image" --region="$REGION" --service-account="$runs_as" --no-allow-unauthenticated \
    --max-instances=1 --min-instances=0 --memory=256Mi --port=8080 >&2
else
  # The file as `deploy` writes it, with one instance at most and an account of its own.
  deploy cloud-run "$id" "$image" | sed -e 's|minScale: "1"|minScale: "0"|' -e 's|maxScale: "3"|maxScale: "1"|' \
    -e "s|^      containerConcurrency: 80\$|&\n      serviceAccountName: \"$runs_as\"|" > service.yaml
  # One line each: under `set -e` a failing left side of `&&` stops nothing.
  grep -q 'maxScale: "1"' service.yaml
  grep -q serviceAccountName service.yaml
  gc run services replace service.yaml --region="$REGION" >&2
fi
url=$(gc run services describe "$id" --region="$REGION" --format='value(status.url)')

expect "a caller with no token is refused" 403 "$(curl -sS -w '\n%{http_code}' "$url/health" | tail -n 1)"
may_call "$id" "$push"
token_for "$push"
healthy() { [ "$(signed "$url/health")" = ok ]; }
retry healthy
say "ok: GET /health"
notes_works
