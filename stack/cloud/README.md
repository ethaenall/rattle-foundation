# cloud

Ships a stack app as a container. [`Containerfile`](Containerfile) tests and builds the [`notes`](../notes/README.md) example in a pinned Rust image, then puts the one static binary in an empty (`scratch`) image: about 300 KB, with no shell, libc or package manager, run as `nobody`. Tracking: [#37](https://github.com/rattle-foundation/rattle/issues/37).

```sh
docker build -f stack/cloud/Containerfile -t notes .
docker run --rm --read-only -v notes-data:/data -p 8080:8080 notes
stack/cloud/smoke.sh notes   # what CI checks
```

| Check in `smoke.sh` | Why |
|---|---|
| `PORT` moves the port, and HTTP/2 with prior knowledge is answered | What Cloud Run and others do with a container |
| `/health`, sign up, a taken name gets 409, a note with no session gets 401, add a note, list it, page shows it escaped, a signed-out page shows none, bad body gets 400, sign out ends the session | The app works over a real network, in the real image |
| Runs read-only with every capability dropped, and a tmpfs at `/data` | The app needs no privilege, and writes only its database folder |
| Image user is `65534:65534` | Never root |
| Image under 5 MB | Nothing but the binary crept in |

CI (`.github/workflows/stack-cloud.yml`) builds and smoke-tests the image on free GitHub runners for Linux x86-64 and arm64. It runs each night if `main` changed since the last green run. It runs on a pull request only if that touches `stack/cloud/` or the workflow file, and it can be started by hand. So a change to `notes`, or to a crate it uses, is not tried in the image before it is merged. Nothing is pushed to a registry yet.

The database is the file `/data/notes.db` (`NOTES_DB`), so mount a volume at `/data` to keep the accounts and notes. Set `NOTES_KEY` (32 bytes or more) to keep sessions across restarts, and `NOTES_SECURE=1` behind a proxy that ends TLS; [`notes`](../notes/README.md) says more. The app reads `PORT` (default 8080), as Cloud Run, Fly.io, Railway and most container hosts set it, so the image runs there unchanged.

Cloud Run stops an instance with `SIGTERM` and kills it 10 seconds later. The server can't catch a signal ([`server`](../server/README.md)). In a plain container it is the first process, which a signal it doesn't catch doesn't end: it goes on answering, and `docker stop` takes the 10 seconds and ends with status 137 (tried in a local container; Google's [runtime contract](https://cloud.google.com/run/docs/container-contract) says what each generation of Cloud Run does). Cloud Run also writes only to memory: what is in `/data` is gone with the instance.

To get a `fly.toml`, a Cloud Run service or a Kubernetes manifest for the image, use [`deploy`](../deploy/README.md).

It speaks plain HTTP. Those hosts end TLS in front of the container, so keep the container's own port off the public network. If you run the image yourself, put a proxy in front and publish the port to this machine only, `-p 127.0.0.1:8080:8080`: see [HTTPS](../server/README.md#https).

To bump the Rust image, take the new tag's index digest (`docker buildx imagetools inspect rust:TAG`) and update the `FROM` line; the edition 2024 crates need Rust 1.85 or newer.
