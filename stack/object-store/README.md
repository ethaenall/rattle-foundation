# object-store

A client for S3-compatible object storage: AWS Signature Version 4 (header
signing and presigned URLs) built on `crypto`, and GET, PUT, HEAD, DELETE of
an object over `client`, with path-style addressing.

## Read this first

This is plain Rust, **tested and not proved**, and it has had **no outside
review**. The signatures match two examples of the Amazon S3 documentation,
a signed `GET` and a presigned one. On 2026-12-22, `aws-live s3` ran PUT, GET,
HEAD and DELETE against Amazon S3 in `eu-north-1`; no other store has been tried.

An endpoint that starts with `https://` is reached over TLS 1.3, with the
roots that the caller gives in `Store::with_options`. A bare host such as
`localhost:9000` is `http://`: use that on a private network, never across
the internet. Credentials with a session token are refused over `http://` unless
the host is this machine, so that the token does not travel in clear text.
A presigned URL made with such credentials carries the token, as
`X-Amz-Security-Token`, and stops working when they expire, even if `expires`
is later.

## What is here

| Module | What it owns |
|---|---|
| `sigv4` | AWS Signature Version 4: `sign` (header signing) and `presign` (presigned URLs). Pure: the date is given by the caller, never read from the clock. The `Debug` of `Credentials` hides the secret key. |
| `encode` | Percent-encoding of object keys (each `/`-separated segment encoded on its own) and query parameters (sorted by encoded key then value), as SigV4 requires. |
| `error` | `Error` and `ServerError`: errors carry the HTTP status and the XML `Code` element (such as `NoSuchKey` or `AccessDenied`). |
| `store` | `Store`: GET, PUT, HEAD, DELETE of an object. Path-style addressing (`endpoint/bucket/key`). An empty key, a control character or a `.` or `..` segment is refused before anything is sent. Size limits on keys and bodies. |

## The properties it keeps

Tested in `src/tests.rs` over loopback sockets against a scripted fake
server:

- the two documented signatures, and that of a presigned `GET` with a session
  token, which botocore 1.45.8 makes too;
- an empty key (it would name the bucket), a control character and a `.`
  or `..` segment are refused before anything is sent; spaces and non-ASCII
  bytes are percent-encoded;
- keys are percent-encoded as SigV4 requires (unreserved characters kept,
  everything else `%XX` uppercase);
- errors are read from the HTTP status and the XML `Code` element;
- keys (1024 bytes) and bodies (10 MiB) have size limits;
- secrets never appear in `Debug` output or in any error.

## Status

Build and test: `stack/test.sh object-store`. Negative controls:
`stack/controls.py object-store`. They break the choice of `https://`, the
refusal to send a session token over `http://`, the token in a presigned URL,
and how repeated headers and runs of spaces are signed. The other properties
above have no control.
