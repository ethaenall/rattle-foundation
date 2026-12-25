# Push a container image to GitHub's registry

Two workflow files. Each runs when you push a tag and pushes `ghcr.io/OWNER/REPO:TAG`. Use one.

| File | The image holds | Set |
|---|---|---|
| [`registry-proved.yml`](registry-proved.yml) | Your proved program and nothing else. The program is proved in a job that can only read, and handed to the job that pushes as a file | `PROGRAM`, in both jobs |
| [`registry.yml`](registry.yml) | What your `Containerfile` builds, such as `stack/cloud/Containerfile` for the `notes` app of [`stack/cloud`](../../cloud/README.md). Nothing is proved | `CONTAINERFILE` |

1. Copy the file to `.github/workflows/registry.yml` in your repository.
2. Set the name in the table.
3. `git tag v1.0.0 && git push origin v1.0.0`

| Know this | |
|---|---|
| Add no step to the job that pushes if it runs your code | That job can write packages and ask for the ID token that signs; every step of it can use both |
| The tag | An image tag can't hold `+`, so a git tag such as `v1.0.0+build.5` fails at the build |
| Who can pull | A new package is private: change it on the package's page |
| The first push | It can be answered `denied` for a new package; the workflow tries once more |
| Attestation (public repositories) | `gh attestation verify oci://ghcr.io/OWNER/REPO:TAG --repo OWNER/REPO` |

## What has run

On 2026-12-25, in a private repository: both files pushed an image, which was pulled again and run (`/health` of `notes` answered `ok`; the proved program printed its line). In the first runs a new package needed the second push. The attestation step was skipped there, so it has not run.
