#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
#
# PROJECT=my-test-project CALLER=user:you@example.com stack/deploy/live/gcp-iac.sh
#
# Setup as code on Google Cloud: applies the main.tf that `deploy iac-gcp` writes with OpenTofu (the repository
# first, then the image, then the rest), calls the service and destroys it all. The IAM Credentials API must be
# on. A few minutes; under 1 US cent at list prices. Only in a project in which you may throw things away: it
# uses your own token, and it turns the Service Usage, Artifact Registry and Cloud Run APIs on, which stay on.
# The state is in the Docker volume $id-tofu, which is kept if `destroy` fails. See gcp.sh.
#
# The service runs as a service account without rights and has at most one instance.
source "$(dirname "$0")/gcp.sh"

tf() {
  { gc auth print-access-token; cat main.tf; } | dk run -i --rm --name "$id-tofu" --cpus 2 --memory 4g -v "$id-tofu:/w" -w /w \
    --entrypoint sh ghcr.io/opentofu/opentofu:1.10 -c 'IFS= read -r GOOGLE_OAUTH_ACCESS_TOKEN; export GOOGLE_OAUTH_ACCESS_TOKEN; cat > main.tf; tofu "$@"' tofu "$@" >&2
}
apply() { tf apply -auto-approve -input=false -no-color -var "project_id=$PROJECT" -var "region=$REGION" "$@"; }
destroy() {
  tf destroy -auto-approve -input=false -no-color -var "project_id=$PROJECT" -var "region=$REGION" &&
    dk volume rm "$id-tofu" >&2
}

image=$REGION-docker.pkg.dev/$PROJECT/$id/notes:live
# The file as `deploy` writes it, with one instance at most and an account of its own.
account run; runs_as=$account
deploy iac-gcp "$id" "$image" | sed -e 's|min_instance_count = 1$|min_instance_count = 0|' \
  -e 's|max_instance_count = 3$|max_instance_count = 1|' -e "s|^  template {\$|&\n    service_account = \"$runs_as\"|" > main.tf
# One line each: under `set -e` a failing left side of `&&` stops nothing.
grep -q 'max_instance_count = 1$' main.tf
grep -q service_account main.tf
# The provider itself needs this one to be on.
gc services enable serviceusage.googleapis.com >&2
later destroy
tf init -input=false -no-color
apply "-target=google_artifact_registry_repository.$id"
account push; push=$account
may_write "$id" "$push"
build_push "$image" "$push"
apply
url=$(gc run services describe "$id" --region="$REGION" --format='value(status.url)')
may_call "$id" "$push"
token_for "$push"
healthy() { [ "$(signed "$url/health")" = ok ]; }
retry healthy
notes_works
