#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# PROJECT=my-project CALLER=user:you@example.com stack/deploy/live/gcp-functions.sh
#
# Events: one reaches a private Cloud Run service that has no minimum of instances. Pub/Sub pushes a
# message to the notes service, with the token of a service account, and the service's log shows the
# call. No adapter and no code for the function: a server on PORT is all that Cloud Run asks for.
# Needs the Artifact Registry, Cloud Run, Pub/Sub and IAM Credentials APIs. About 5 minutes; under
# 1 US cent at list prices, then everything is removed. See gcp.sh.
source "$(dirname "$0")/gcp.sh"

account push; push=$account
account run; runs_as=$account
account event; sender=$account
repository "$id"
may_write "$id" "$push"
image=$REGION-docker.pkg.dev/$PROJECT/$id/notes:live
build_push "$image" "$push"
service_down "$id"
gc run deploy "$id" --image="$image" --region="$REGION" --service-account="$runs_as" --no-allow-unauthenticated \
  --max-instances=1 --min-instances=0 --memory=256Mi --port=8080 >&2
url=$(gc run services describe "$id" --region="$REGION" --format='value(status.url)')
may_call "$id" "$sender"

later "gone pubsub topics describe $id -- gc pubsub topics delete $id --quiet"
gc pubsub topics create "$id" >&2
later "gone pubsub subscriptions describe $id -- gc pubsub subscriptions delete $id --quiet"
# /api/logout answers 204 to a POST with no session, which acknowledges the message.
gc pubsub subscriptions create "$id" --topic="$id" --push-endpoint="$url/api/logout" \
  --push-auth-service-account="$sender" --push-auth-token-audience="$url" >&2
arrived() {
  gc pubsub topics publish "$id" --message=hello >&2 || return 1
  sleep 20
  # Only this line of the log is printed: others can hold what callers sent.
  line=$(gc run services logs read "$id" --region="$REGION" --limit=50 | grep -m1 -E 'POST +204 .*/api/logout')
}
retry arrived
say "$line"
say "ok: the message reached the service, which answered 204"
