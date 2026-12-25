# secrets

Cloud secret manager clients for Google Cloud Secret Manager, AWS Secrets Manager and Azure Key Vault, built over `client`, `json` and `object_store::sigv4` with zero external dependencies.

## Read this first

This is plain Rust, **tested and not proved**, and it has had **no outside review**.

**What is tested and how:** every property below is tested in `src/tests.rs` against loopback fake servers (`http://127.0.0.1:...` and a loopback TLS ClientHello check with `client::Options.tls`), plus the official AWS SigV4 documentation test vector and independent wire-level SigV4 verification. Against a live account: the AWS client read a secret from Secrets Manager in `eu-north-1` with `aws-live secrets` on 2026-12-22. The GCP client read a secret from Secret Manager with `google_live secret` on 2026-12-25, through `GcpConfig::renewed` and with a short-lived token of a service account that could read that secret only: `latest`, version `1`, and 404 for a version that is not there. The secret and the account were deleted afterwards. Renewing a token has not been tried there. **The Azure client has not been tried against one.**

**Tokens:** `GcpConfig::new` takes one access token, which is not renewed. `GcpConfig::renewed` takes a function that gives the value of `Authorization` before each request, such as `move || tokens.get().ok().map(|token| token.header())` with `google::token::Tokens`. A token that the service refuses before its time is not replaced early, and a request is not tried again.

**Transport security:** endpoints must include an explicit scheme (`https://host` or `http://host`). Production endpoints use `https://` over TLS 1.3 via `client::Options.tls` (`client::Roots`); plain `http://` is accepted **only** for loopback addresses (`localhost`, `127.0.0.1`, `[::1]`) and refused before connecting for every other host.

**Not here yet:** OCI Vault requires RSA HTTP request signing (`(request-target)`, `host`, `date`), which `crypto::rsa` does not yet implement (it verifies only). OCI Vault will follow in a separate PR once RSA signing is available.

## What is here

| Module | What it owns |
|---|---|
| `secret` | `SecretValue` (whose `Debug` always prints `"[redacted]"`), size limits (`MAX_NAME`, `MAX_ENDPOINT`, `MAX_SECRET_SIZE`) and strict input/endpoint validation (`https://` or loopback-only `http://`). |
| `error` | `Error`: input validation, date, size limit, HTTP status, transport, JSON and Base64 errors without leaking secret values. |
| `base64` | Pure standard Base64 (RFC 4648) encoder and decoder. |
| `gcp` | `GcpClient` (`access_secret_version`: `GET /v1/projects/{project}/secrets/{name}/versions/{version}:access` with Bearer auth, Base64-decodes `payload.data` and refuses it if `payload.dataCrc32c` does not match). |
| `aws` | `AwsClient` (`get_secret_value`: `POST /` with `X-Amz-Target: secretsmanager.GetSecretValue`, `Content-Type: application/x-amz-json-1.1`, signed via `object_store::sigv4::sign`, with optional `X-Amz-Security-Token` for STS/OIDC temporary credentials). |
| `azure` | `AzureClient` (`get_secret`: `GET /secrets/{name}/{version}?api-version=7.4` with Bearer auth). |

## The properties it keeps

Tested in `src/tests.rs` over loopback sockets against fake servers:

- secret values, bearer tokens, AWS secret keys and STS session tokens never appear in `Debug` output or in errors;
- empty names, control characters, quotes, `.` / `..` traversal segments and non-loopback `http://` endpoints are refused before any network request is sent;
- `https://` endpoints pass `client::Options.tls` roots through to `client` and initiate a TLS handshake without sending tokens in the clear;
- names, endpoints and secret payloads are size-bounded;
- wire requests, response parsing and AWS SigV4 signatures (both long-lived keys and temporary STS/OIDC session tokens) are verified against loopback fake servers and the AWS SigV4 documentation vector.
