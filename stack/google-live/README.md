# google-live

One check of each client of `google` against a real project: it writes, reads back, removes, and says so in one line per step.

```sh
STACK_OUT=out ./test.sh google-live
export GOOGLE_CLOUD_PROJECT=my-project
export GOOGLE_ACCESS_TOKEN="$(gcloud auth print-access-token)"
export GOOGLE_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt
out/google_live firestore notes
out/google_live bigquery rattle_live
out/google_live storage my-bucket
out/google_live pubsub rattle-live
out/google_live pubsub-exchange my-topic my-subscription
GOOGLE_SECRET_VALUE=... out/google_live secret my-secret
```

Without `GOOGLE_ACCESS_TOKEN`, the check asks the metadata server of the machine for a token.

| Check | What it needs | What it does |
|---|---|---|
| `firestore COLLECTION` | the Firestore database `(default)`, in Native mode | puts a document, reads it, deletes it, finds it gone |
| `bigquery DATASET` | the BigQuery API; a dataset name that is not taken | creates the dataset, a table from a query, queries it with a parameter, drops the dataset |
| `storage BUCKET` | a billing account and a bucket that exists | writes a new object, looks at it, reads it, finds a second write and an upload with a wrong checksum refused, deletes it, finds it gone |
| `pubsub NAME` | the Pub/Sub API; a name that is not taken | makes a topic and a subscription of this name, publishes a message, pulls it, acknowledges it, deletes both |
| `pubsub-exchange TOPIC SUBSCRIPTION` | a topic and a subscription of it that exist, and the rights to publish and to pull | publishes a message, pulls it, acknowledges it |
| `secret NAME` | the Secret Manager API; a secret with one version, its value in `GOOGLE_SECRET_VALUE`, and the right to read it | reads `latest` and `1` with the client of [`secrets`](../secrets/README.md), compares both with the value, finds a version that is not there refused |

`firestore` and `bigquery` need no billing account: Firestore has a free quota, and BigQuery has its sandbox. A check removes what it made also when a step fails; if the removal fails too, what was made stays.

On 2026-12-22 both passed against a real project on the free Spark plan of Firebase, with no billing account: Firestore in `eur3`, BigQuery in its sandbox, with a token from Cloud Shell.

On 2026-12-25 `storage` passed against a real bucket in Cloud Storage, with a token of a service account that had `roles/storage.objectUser` on that bucket only. The bucket and the account were deleted afterwards. On the same day `pubsub-exchange` passed against a real topic and subscription, with a token of a service account that could only publish to the one and pull from the other. All of them were deleted afterwards. `secret` passed that day too, against a real secret that was deleted with its account afterwards. `pubsub` has not run against the real service.
