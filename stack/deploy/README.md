# deploy

Deploy files for common container hosts, written from one description of the app: Fly.io's `fly.toml`, a Cloud Run service, an Azure Container Apps app and a Kubernetes Deployment with its Service. Pair it with the image from [`cloud`](../cloud/README.md). Tracking: [#37](https://github.com/rattle-foundation/rattle/issues/37).

Set `STACK_OUT` first. Without it, `test.sh` builds into a new temporary folder, and `$STACK_OUT/deploy` is not found.

```sh
export STACK_OUT="$PWD/out"
stack/test.sh deploy                       # builds $STACK_OUT/deploy too
$STACK_OUT/deploy fly notes ghcr.io/you/notes:1.0 > fly.toml && fly deploy
$STACK_OUT/deploy cloud-run notes ghcr.io/you/notes:1.0 > service.yaml && gcloud run services replace service.yaml --region europe-west4
$STACK_OUT/deploy kubernetes notes ghcr.io/you/notes:1.0 | kubectl apply -f -
$STACK_OUT/deploy container-apps notes ghcr.io/you/notes:1.0 > app.yaml && az containerapp create --name notes --resource-group GROUP --environment ENVIRONMENT --yaml app.yaml
$STACK_OUT/deploy ecs notes ghcr.io/you/notes:1.0 > task.json && aws ecs register-task-definition --cli-input-json file://task.json
$STACK_OUT/deploy oci-container notes ghcr.io/you/notes:1.0 > instance.json && oci container-instances container-instance create --compartment-id COMPARTMENT_OCID --availability-domain AD --vnics '[{"subnetId":"SUBNET_OCID"}]' --from-json file://instance.json
$STACK_OUT/deploy iac-gcp notes europe-west4-docker.pkg.dev/PROJECT/notes/notes:1.0 > main.tf   # also iac-aws, iac-azure, iac-oci (pass -var region=... for the target cloud)
$STACK_OUT/deploy cloud-scheduler nightly my-gcp-project "0 2 * * *" https://example.com/run > job.json && curl -fsS -X POST -H "Authorization: Bearer $(gcloud auth print-access-token)" -H "Content-Type: application/json" -d @job.json "https://cloudscheduler.googleapis.com/v1/projects/my-gcp-project/locations/us-central1/jobs"
$STACK_OUT/deploy eventbridge nightly "0 2 * * *" LAMBDA_ARN ROLE_ARN > schedule.json && aws scheduler create-schedule --cli-input-json file://schedule.json
$STACK_OUT/deploy cloudfront docs > site.json && aws cloudformation deploy --template-file site.json --stack-name docs   # then copy the site into the BucketName output
$STACK_OUT/deploy ecs notes IMAGE /data > task.json   # the notes image writes its database: an empty volume at /data (also iac-aws, kubernetes)
```

On ECS, the `cloud` image is `scratch` (no shell or `wget`), so container-level `healthCheck` is omitted. The `ecs` and `iac-aws` files make no load balancer either, so they check no health path. For health checks, add an ALB and point its target group at the app's health path. Use `ecs::task_definition_json_with_logs(&app, execution_role_arn)` when enabling `awslogs`.

From code, set more than the defaults (port 8080, `/health`, 256 MB, one to three instances):

```rust
use deploy::{cloud_run, fly, registry, App, Registry};
let app = App::new("notes", "ghcr.io/you/notes:1.0")?.instances(0, 5)?.region("ams")?;
std::fs::write("fly.toml", fly::fly_toml(&app))?;
// Each host has its own names for regions: this is Cloud Run's in the Netherlands.
let app = app.region("europe-west4")?;
std::fs::write("service.yaml", cloud_run::service_yaml(&app))?;

let reg = Registry::new("my-project", "us-central1", "apps/notes", "1.0")?;
let uri = registry::artifact_registry_uri(&reg);
std::fs::write("artifact-registry.json", registry::artifact_registry_json(&reg))?;
```

The public `cloud_run::service_yaml(&app)` function generates the Cloud Run service YAML from `App` (image, region, port, health path, memory and instance limits), without including a secret. The `registry` module builds container image URIs and repository configs for Artifact Registry (`artifact_registry_uri`, `artifact_registry_json`), ECR (`ecr_uri`, `ecr_lifecycle_json`), ACR (`acr_uri`, `acr_json`) and OCIR (`ocir_uri`, `ocir_json`).

For CI/CD from GitHub Actions without static secrets, `actions` generates OIDC deploy workflows (`permissions: contents: read`, `id-token: write`, full commit-SHA pinned actions, `concurrency` guard, `timeout-minutes: 15`) for Google Cloud (`gcp_workflow_yaml`), AWS (`aws_workflow_yaml`) and Azure (`azure_workflow_yaml`). Each builds the image before it logs in to the cloud and leaves no token in the checkout, so nothing that the `Dockerfile` copies or runs can hold a credential; a base image from a private registry needs a login of its own before that. A run started by hand deploys only the named branch, as a push does. Oracle Cloud OIDC is intentionally omitted until verified against a real tenancy.

```rust
use deploy::{actions, App, CiDeploy};
let app = App::new("notes", "ghcr.io/you/notes:1.0")?.region("us-central1")?;
let ci = CiDeploy::new(
    app,
    "us-central1-docker.pkg.dev/my-proj/apps",
    "projects/123/locations/global/workloadIdentityPools/gh/providers/gh",
)?;
let workflow = actions::gcp_workflow_yaml(&ci);
```

| Each file | Why |
|---|---|
| Names the image, gives the app `PORT`, and probes the health path (the `ecs` and `iac-aws` files don't probe it) | The host only sends traffic to a healthy instance |
| Kubernetes: non-root user 65534, read-only root, every capability dropped, no service-account token | The host runs whatever the pod asks for, so the manifest asks for the least |
| Fly and Cloud Run: TLS ends in front, `min 0` lets them stop when idle | These hosts run the image's own user, which `cloud` makes non-root |
| A name, image, path or region that could break out of its place is refused | Nothing from a caller can add a key to the file |
| Every name, image, path and region is written in double quotes | YAML would read a bare `true`, `null` or `12345` as a boolean, null or number, and refuse a bare `-` or `x:` |

## A scheduled call of a private service

`deploy cloud-scheduler` takes a service account as a fifth word, `Schedule::oidc` from code. The job then calls with that account's identity token; give it `roles/run.invoker` on the service. Without it a private Cloud Run service refuses the call. On 2026-12-25 [`live/gcp-scheduler.sh`](live/gcp-scheduler.sh) did this on Google Cloud: a job without a token was refused (code 7), and the job with the account in the file got through to the private service. The job was made with `gcloud scheduler jobs create http` from the values in the file; the file itself has not been sent to the Cloud Scheduler API.

## What has run on AWS

On 2026-12-22, in `eu-north-1`, with the `notes` image of [`cloud`](../cloud/README.md), run from a fork's GitHub Actions with an OIDC role (no stored key):

| File | What happened |
|---|---|
| `iac-aws notes IMAGE /data` | `tofu apply` made the ECR repository, ECS cluster, task definition and service |
| `aws_workflow_yaml` | built the image, pushed it to ECR and moved the service to it; `/health` answered 200 |
| `kubernetes notes IMAGE /data` | applied to a one-node EKS cluster; the rollout finished and `/health` answered 200 |
| `eventbridge` | the schedule invoked a Lambda function every minute |

The workflow ran as it was written on that day, with secrets in place of the registry and the role, and one more `env` line so that GitHub masks the account number. It builds the `Dockerfile` at the repository's root, which this repository does not have: what ran was a copy of [`cloud/Containerfile`](../cloud/Containerfile) there. The OpenTofu file keeps its state where it runs: give it a remote backend before a second `apply`. CloudFront has not run, nor has the workflow since it builds the image before the login and checks the branch.

No file here ever holds a secret. Keep secrets in the host (`fly secrets`, Secret Manager, a Kubernetes Secret).

## What has run on Google Cloud

On 2026-12-25, in `europe-west4`, with the `notes` image of [`cloud`](../cloud/README.md), by [`live/gcp-cloud-run.sh`](live/gcp-cloud-run.sh):

| File or step | What happened |
|---|---|
| Artifact Registry | by [`live/gcp-registry.sh`](live/gcp-registry.sh): the image was pushed to a new repository by a service account that may write to that repository alone, and was there under its digest. The JSON of `registry::artifact_registry_json` has not been applied |
| `cloud-run` | `gcloud run services replace` took the file; `/health` answered, a sign up, a note and reading it back worked, and a caller with no token got 403 |

The script changes three things in the file before it applies it: no instance when idle (`minScale: "0"`), one at most, and an account of its own (`serviceAccountName`). Before you use the file as it is, know what it says:

- It names no account, so the service runs as the project's default compute account, which can have wide rights. Add `serviceAccountName` under `spec.template.spec`.
- It allows up to three instances. Cloud Run's file system is memory, so each instance of `notes` has a database of its own, and it is lost when the instance stops.
- The service is private. `gcloud run services add-iam-policy-binding NAME --member=allUsers --role=roles/run.invoker --region europe-west4` opens it to everybody.

```sh
PROJECT=my-project CALLER=user:you@example.com stack/deploy/live/gcp-cloud-run.sh    # under 1 US cent, removes what it made
```

## The setup on Google Cloud

The `main.tf` of `iac-gcp` passes `tofu validate` and `tofu plan` (OpenTofu 1.10, provider `hashicorp/google` 6). **It has not been applied to a real project.** [`live/gcp-iac.sh`](live/gcp-iac.sh) would do that and destroy it again; it turns APIs on and uses your own account, so run it in a project that you may throw away.

The image has to be in the repository before the service can be made, so apply in two steps: `tofu apply -target=google_artifact_registry_repository.NAME`, push the image there, `tofu apply`. The service is private. The image's address has the form `REGION-docker.pkg.dev/PROJECT/NAME/IMAGE:TAG`, where `NAME` is the app's name, which the repository takes, and `REGION` is the one you pass to `tofu`. (Cloud Run also takes public images from Docker Hub and `ghcr.io`, but this file makes the repository to push to.)

The file names no account and allows up to three instances, as the Cloud Run file does; the live check changes it to one instance and an account of its own.

## Run the tests

```sh
stack/test.sh deploy
```
