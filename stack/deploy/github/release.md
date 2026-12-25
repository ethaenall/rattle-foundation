# Publish a release from GitHub Actions

[`release.yml`](release.yml) publishes a release when you push a tag. Your program is proved first: if a contract does not hold, nothing is published. For a Rattle package like [rattle-template](https://github.com/rattle-foundation/rattle-template).

1. Copy `release.yml` to `.github/workflows/release.yml` in your repository.
2. Set `PROGRAM` to the name of your crate with `main`.
3. `git tag v1.0.0 && git push origin v1.0.0`

| You get | |
|---|---|
| `PROGRAM-TAG-x86_64-linux.tar.gz` | The proved program, statically linked. Linux on x86-64 only: the other systems can't prove yet |
| `SHA256SUMS` | `sha256sum -c SHA256SUMS` checks the archive |
| A build attestation (public repositories) | `gh attestation verify ARCHIVE --repo OWNER/REPO` shows that this workflow of your repository built the file |

A tag with a `-` in it, such as `v1.0.0-rc1`, makes a pre-release.

The job that runs your code can only read the repository. The job that can write runs no code of yours. Every action is pinned to a commit.

The attestation needs a public repository, or GitHub Enterprise Cloud. In other private repositories that step is skipped.

## What has run

On 2026-12-25, in a private repository: the tag made a pre-release with both files, and the downloaded archive matched its sum. The attestation step was skipped there, so it has not run.
