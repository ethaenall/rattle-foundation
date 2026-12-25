# stack

The libraries for building apps in Rattle: front end, back end and cloud side. Each is a separate crate in its own folder.

**Almost nothing in `stack/` is proved yet.** The parts of `crypto` that its [README](crypto/README.md#read-this-first) names as proved, and the request-head reader and the chunked decoder of `http` (below), have a theorem behind them. See each crate’s README for the exact scope of its checks. `crypto` and `tls` are checked against RFC test vectors and recorded sessions, but no outside reviewer has looked at either, and no machine checks that their running time is independent of secrets. Don't rely on them to protect real data. The rest of what this project proves is under `rattle/`. Proving the crates here, one at a time, is tracked in [#36](https://github.com/rattle-foundation/rattle/issues/36).

## Where to start

| You want | Read |
|---|---|
| A web server | `http` (requests and routes), `server` (the socket), `files`, `middleware`, `session`, `auth`; `https` for TLS. `notes` is an example app that uses most of them |
| A page in a browser, a terminal or a desktop window (macOS only for now) | `ui` and `ui-state`, then one renderer: `ui-web`, `ui-terminal` or `ui-desktop` |
| Storage | `db` (one file), `postgres`, `redis`, `migrate`; `json`, `csv`, `toml` for formats |
| Cryptography | `crypto`, `tls`, `x509`. Read what `crypto` says about its proofs first |
| Command-line tools | `cargo-rattle` (packages), `app`, `docs`, `lsp`, `bindgen`, `cbindgen` |

Every crate below has a README. The table lists each one with the crates it uses.

**New here? Start with [`GUIDE.md`](GUIDE.md):** it builds a small app with a page, a JSON API, a form, a login and PostgreSQL, and runs it with `rustc` and with Rattle in under an hour.

| Crate | What it is | Uses |
|---|---|---|
| [`ui`](ui/README.md) | Element tree, HTML rendering, diff and patch, SVG, the document head set from components, class lists, inline styles and scoped style sheets, CSS modules with per-module class names, fonts and favicon in the head, utility classes with no Node (the core of a UI library) | |
| [`ui-state`](ui-state/README.md) | Signals and the app runtime: messages in, patches out; global signals; typed routes, nested layouts, links, history, scroll restore and redirects | `ui` |
| [`ui-primitives`](ui-primitives/README.md) | Accessible dialog, popover, menu, tabs, accordion, slider, switch, tooltip, select and toast, with keyboard use and screen-reader roles, unstyled | `ui` |
| [`foreign`](foreign/README.md) | Calls into other languages that plain Rust cannot make, each kept in its own module: today `ProcessPrng`, the system's random bytes on Windows, and a window with the system's web view on macOS. Empty on other systems | |
| [`http`](http/README.md) | HTTP/1.1 request parsing, responses and routing, with no I/O | |
| [`http2`](http2/README.md) | HTTP/2 HPACK header compression (RFC 7541) frames and stream flow control (RFC 9113): header blocks and all ten frame types encoded and decoded, stream states and windows kept, one server connection run from bytes to events, pure with no I/O | |
| [`http3`](http3/README.md) | HTTP/3 (RFC 9114) without its connection yet: QUIC version 1 packets read, written and protected (RFC 9000, RFC 9001), loss recovery and congestion control (RFC 9002), QPACK with its dynamic table (RFC 9204), frames, settings, and strict rules on requests and responses. Pure with no I/O | `crypto`, `http2`, `http` |
| [`ws`](ws/README.md) | WebSockets (RFC 6455): both sides of the handshake, a client's masked frames, frames in any split, UTF-8 and close checks, the closing handshake, a socket over any blocking stream | `http`, `compress` |
| [`json`](json/README.md) | JSON values, strict decode and encode, JSON Schema validation (a 2020-12 subset) | |
| [`csv`](csv/README.md) | CSV (RFC 4180) reading and writing in plain Rust, pure with no I/O: a reader over bytes that may arrive in any split, quoted fields with commas, quotes and line breaks, CRLF and LF, a configurable delimiter, an optional header row with lookup by name, limits on the field size, the fields per record and the records, and a writer whose formula guard neutralises spreadsheet formula injection | |
| [`toml`](toml/README.md) | TOML 1.0 reader for configuration files: tables, arrays of tables, inline tables, arrays, all four string forms, integers in four bases with underscores, floats with inf and nan, booleans, and offset and local date-times kept as their text after validation | |
| [`ui-terminal`](ui-terminal/README.md) | Terminal renderer for `ui-state` apps: layout, form controls, keyboard and mouse | `ui`, `ui-state` |
| [`ui-web`](ui-web/README.md) | Browser renderer for WebAssembly apps, with a counter and a size check | `ui`, `ui-state`, `json` |
| [`server`](server/README.md) | The socket: many requests per connection, through `http`, handed over after a `101`, and a `Transport` seam for carrying a connection another way than plain TCP, and HTTP/2, with prior knowledge on the same port or on a connection that a transport says speaks it (ALPN `h2` over TLS); `serve_async` keeps thousands of connections on a few threads with `runtime`, HTTP/1.1 only | `http`, `http2`, `runtime` |
| [`https`](https/README.md) | HTTPS for `server`: a certificate chain and a P-256 key from PEM files, served with TLS 1.3 by `https::serve`, HTTP/2 or HTTP/1.1 by ALPN; tested against `openssl s_client` and `curl`, not proved | `http`, `crypto`, `tls`, `server` |
| [`ui-desktop`](ui-desktop/README.md) | Desktop windows for `ui-state` apps: each app runs as native code and the system's web view shows it, with no port opened. macOS only for now | `foreign` (macOS), `ui`, `ui-state`, `json`, `ui-web` |
| [`metrics`](metrics/README.md) | Counters, gauges and histograms in the Prometheus text format, alive and ready checks, and a wrapper that counts requests by route | `http`, `server` |
| [`client`](client/README.md) | HTTP/1.1 client: `http://`, and `https://` over TLS 1.3 with the roots the caller names (the certificate is checked: chain, name, time); one request per connection, with limits and a deadline; WebSockets over `ws://` and `wss://` | `http`, `ws`, `server` (tests only), `tls`, `x509` |
| [`object-store`](object-store/README.md) | S3-compatible object storage: AWS Signature Version 4 (header signing and presigned URLs) on `crypto`, GET/PUT/HEAD/DELETE over `client`, path-style addressing, percent-encoded keys, errors from the status and the XML `Code` | `crypto`, `client` |
| [`load`](load/README.md) | The `load` command: sends many HTTP/1.1 requests over kept or new connections, closed loop or at a fixed rate (latency counted from when each was due, so a slow answer is not hidden), and reports requests a second, percentiles from a histogram, status codes and failures by kind; `load soak` runs long and fails if the server's memory or open files grow past a bound or requests fail | `http`, `server`, `client` |
| [`secrets`](secrets/README.md) | Cloud secret managers: GCP Secret Manager, AWS Secrets Manager (SigV4 with STS session tokens) and Azure Key Vault over `https://` (loopback-only `http://`), with redacted `Debug` output and strict input validation | `crypto`, `datetime`, `json`, `client`, `object_store` |
| [`rpc`](rpc/README.md) | Server functions called like local ones over HTTP, in JSON, CBOR or MessagePack; client builds leave the server bodies out; streams of server-sent events that resume after a drop; forms with files, with or without a script; typed WebSockets; shared server state beside your own routes; uploads and downloads of any size, read as they arrive, with progress | `http`, `json`, `ws`, `server`, `client`, `session` |
| [`ui-server`](ui-server/README.md) | Serves the pages of a `ui-state` app from the server: each page's own head entries, 404 with the not-found page for an unknown path, a route's own error page with its status; static site generation with incremental regeneration | `ui`, `ui-state`, `http`, `server`, `client` (tests only) |
| [`ui-pwa`](ui-pwa/README.md) | Installable app: a manifest and an offline service worker from the list of the site's files, and updates offered, never forced | `json`, `crypto` |
| [`assets`](assets/README.md) | Static files named by the hash of their content, style sheets rewritten to match, sheets and scripts minified, pictures at several widths with their `srcset`, and an import map for modules, so a browser keeps each for good | `json`, `crypto`, `image` |
| [`ui-live`](ui-live/README.md) | Server-driven pages: the app runs on the server and drives the browser over a WebSocket, reconnecting with its session | `ui`, `ui-state`, `ui-web`, `json`, `http`, `ws`, `server`, `client` (tests only) |
| [`log`](log/README.md) | Structured JSON logs, a sink, one line for each request, and W3C traces | `http`, `json`, `server`, `datetime` |
| [`files`](files/README.md) | Static files: `ETag`, conditional requests, `Range`, nothing outside the folder | `http`, `server`, `datetime` |
| [`app`](app/README.md) | The `app` command: `new` writes a starter app, `serve` serves it on this machine and reloads it hot, `bundle` writes it for a host with hashed assets | `http`, `json`, `server`, `files`, `assets`, `compress` |
| [`docs`](docs/README.md) | The `docs` command: API pages made from a crate's doc comments, one per public module, every word escaped | |
| [`bindgen`](bindgen/README.md) | The `bindgen` command: Rattle's declarations for a C header, with every layout and constant checked by the C compiler | |
| [`lsp`](lsp/README.md) | The `lsp` command: a language server for `.rt` files. It shows the compiler's errors as you type, and answers hover, go to definition and completion by name | `json` |
| [`middleware`](middleware/README.md) | Layers around handlers (a function from handler to handler), CORS, gzip and a rate limit with `429` and `Retry-After` | `http`, `server`, `compress` |
| [`no-panic`](no-panic/README.md) | A scan of a source file for what can panic (`unwrap`, `expect`, panicking macros, indexing), to keep request handlers free of it: a panic aborts a program built with Rattle | |
| [`notes`](notes/README.md) | Example app with accounts: sign up, sign in and out, notes of each account in a database file, a page and a JSON API, a binary | `ui`, `http`, `json`, `server`, `crypto`, `session`, `db`, `auth`, `middleware`, `https` |
| [`cloud`](cloud/README.md) | A container image of `notes`, smoke-tested in CI on x86-64 and arm64 | `notes` |
| [`guide`](guide/README.md) | The app that [`GUIDE.md`](GUIDE.md) builds, step by step: a page, a JSON API, a form, a login with a session and data in PostgreSQL. `notes` grown up | `ui`, `http`, `json`, `server`, `crypto`, `session`, `auth`, `postgres` |
| [`deploy`](deploy/README.md) | Deploy files for Fly.io, Cloud Run, Azure Container Apps and Kubernetes from one app description, non-root and read-only | |
| [`cbindgen`](cbindgen/README.md) | The `cbindgen` command: a C header for the functions that a crate exports, which compiles alone as C and as C++ | |
| [`serverless`](serverless/README.md) | Runs the same router as an AWS Lambda function behind a function URL or API Gateway | `http`, `json`, `server`, `client` |
| [`azure-blob`](azure-blob/README.md) | Azure Blob Storage: get, put, head and delete of a blob signed with the account's Shared Key, and links that read one blob for a while; `https://`, or `http://` on loopback | `crypto`, `datetime`, `client` |
| [`crypto`](crypto/README.md) | SHA-2 (256/512), HMAC-SHA-256, SHA-1 and HMAC-SHA-1 (for one-time codes only), HKDF, PBKDF2, ChaCha20-Poly1305, AES-128-GCM and AES-256-GCM, X25519, ECDSA P-256, random bytes from the OS and constant-time compare | `foreign` (Windows) |
| [`uuid`](uuid/README.md) | UUIDs (RFC 9562): parse and format the canonical 8-4-4-4-12 form in either case, the nil and max UUIDs, version and variant, version 4 from the OS random source, version 7 from a Unix time and random bytes with a monotonic generator | `crypto` |
| [`compress`](compress/README.md) | DEFLATE, gzip and zlib (RFC 1951, 1952, 1950): an encoder, a decoder with a limit on the output, CRC-32 and Adler-32 | |
| [`image`](image/README.md) | PNG and JPEG read and written, and pictures resized in linear light, for the asset pipeline: every PNG layout, baseline and progressive JPEG as libjpeg-turbo reads them, ICC profiles kept, EXIF orientation applied | `compress` |
| [`datetime`](datetime/README.md) | Calendar dates, time zones from zone files and POSIX rules, RFC 3339 and HTTP dates | |
| [`jobs`](jobs/README.md) | Background jobs on worker threads with retries and doubling waits, and cron times in a time zone | `datetime` |
| [`runtime`](runtime/README.md) | An async runtime: a single-thread executor, timers and non-blocking TCP sockets | |
| [`session`](session/README.md) | Cookies (RFC 6265 and its successor) and signed sessions: strict base64url, `Set-Cookie` with safe defaults, HMAC-signed values with expiry and key rotation | `http`, `crypto`, `server` (tests only) |
| [`postgres`](postgres/README.md) | PostgreSQL client: SCRAM-SHA-256 sign-in, parameters apart from the SQL, a blocking connection pool, TLS 1.3 with the certificate checked (`sslmode=verify-full`, never plain text when TLS is asked for) | `crypto`, `tls`, `x509` |
| [`redis`](redis/README.md) | Redis client: RESP2 and RESP3 (`HELLO 3`), an incremental parser with limits on depth, element count, bulk size, line length and reply size, commands as arrays of bulk strings, a blocking connection with deadlines, pipelining, `AUTH` and `SELECT` on connect, typed helpers for `GET`, `SET` with expiry, `DEL`, `INCR` and `EXPIRE`, no TLS | |
| [`mail`](mail/README.md) | Sending e-mail: a message builder (RFC 5322, MIME per RFC 2045-2047) and a blocking SMTP client (RFC 5321), no TLS; AUTH PLAIN only on loopback or with an explicit clear-text opt-in | |
| [`db`](db/README.md) | Embedded SQL database in one file: strict types, `?` parameters, atomic statements and transactions, a commit that survives a crash | |
| [`auth`](auth/README.md) | Password hashes (PBKDF2-HMAC-SHA-256), the `Authorization: Bearer` field and its `401`, HS256 JSON Web Tokens with key rotation, the check of an OpenID Connect ID token (RS256, ES256) with the provider's key set, the settings of ten sign-in providers and of any other through its discovery document, and one-time codes for a second factor (HOTP and TOTP, base32 secrets, the `otpauth://` link) | `http`, `json`, `crypto`, `session` |
| [`tls`](tls/README.md) | TLS 1.3 (RFC 9846): records, handshake messages, a strict `ClientHello` reader, the server's messages and alerts, the key schedule and record protection for ChaCha20-Poly1305 and AES-128-GCM, the record layer of one connection, what a server answers to a hello, a server connection (handshake, with one HelloRetryRequest at most, and data), a client connection that leaves the judging of certificates to the caller, `TlsStream`, that client over a socket as `Read + Write` (an end without `close_notify` is an error; a deadline reaches the socket), and certificates and a P-256 key from PEM. Only the stream does I/O (the socket it wraps); tested against RFC 8448, OpenSSL and recorded real hellos, not proved | `crypto` |
| [`gpu-core`](gpu-core/README.md) | What a launch on an NVIDIA GPU needs and no GPU: its shape, a kernel's parameters read from its PTX, and the check of the arguments | |
| [`gpu`](gpu/README.md) | Runs PTX kernels on NVIDIA GPUs through the CUDA driver, loaded at run time: buffers, pinned memory, streams, events and launches | `gpu-core` |
| [`vulkan`](vulkan/README.md) | Pure-Rust SPIR-V 1.0 compute shader emitter and dynamic Vulkan 1.0 launcher | |
| [`x509`](x509/README.md) | X.509 certificates (RFC 5280): a strict DER reader, a certificate parser, and a check of the chain a server sends (paths, signatures, names, times, CA rules, name constraints), and `RootVerifier`, the certificate check that `tls::client` takes: that chain check and the server's `CertificateVerify` signature, for the roots the caller gives. No I/O; tested against recorded chains, OpenSSL and x509-limbo, not proved | `crypto`, `tls` |
| [`migrate`](migrate/README.md) | Schema migrations for `db` and `postgres`: a list of numbered SQL scripts, applied once each in a transaction of its own, checked by checksum, one process at a time | `crypto`, `postgres`, `db` |
| [`cargo-rattle`](cargo-rattle/README.md) | The package manager's command half: `pack`, `add`, `lock`, `vendor`, `publish`, `search`, `update`, `test`, `bench`, `install` and more, with [a guide](cargo-rattle/GUIDE.md) (a Python script for now; tests in `tests/`) | |
| [`monitoring`](monitoring/README.md) | Cloud logs and metrics ingestion for Google Cloud Monitoring, AWS CloudWatch and Azure Monitor | `crypto`, `datetime`, `json`, `client`, `object-store` |
| [`aws`](aws/README.md) | SQS, DynamoDB, the Redshift Data API and Bedrock: signed calls to the host of the region, one JSON request each | `json`, `client`, `object-store` |
| [`aws-live`](aws-live/README.md) | One check of each AWS client against a real account | the clients it checks |
| [`google`](google/README.md) | Cloud Firestore, BigQuery, Cloud Storage and Pub/Sub: documents, statements with named parameters, objects and messages, with a token that the caller gives or the metadata server renews | `json`, `client`, `secrets`, `no-panic` |
| [`google-live`](google-live/README.md) | One check of each Google Cloud client against a real project | the clients it checks |
| [`stablehlo`](stablehlo/README.md) | StableHLO v1.0 IR, static verifier, MLIR text emitter, `f64`/`i64` host evaluator, and order-independent error bounds | |

`cloud` is build files, not a Rust crate, so `test.sh` doesn't list it.

## Rules for a crate here

| Rule | Why |
|---|---|
| Rattle's Rust dialect (`.rs`), standard library only | rustc and the Rattle compiler (`stack/rattle.sh`) build it today, unproved; with contracts added, Rattle can prove it later |
| A crate uses only the crates listed before it in `test.sh` | Dependencies go one way, with no cycles |
| Pure code apart from I/O, and I/O kept in its own crate | Pure code can be proved; I/O is stated as trusted |
| Each claim in a module's doc has a test in `tests.rs` | Tests now, contracts later |

The SHA-256 of `crypto` is proved: Rattle proves it equal to FIPS 180-4, and `cd stack/crypto && bazel build //:sha256` checks the proof ([`crypto/README.md`](crypto/README.md#sha-256-is-proved), [#36](https://github.com/rattle-foundation/rattle/issues/36)). Its HMAC-SHA-256 is proved too, equal to FIPS 198-1 over that SHA-256, and `cd stack/crypto && bazel build //:hmac` checks it ([`crypto/README.md`](crypto/README.md#hmac-sha-256-is-proved)). Its SHA-512 and SHA-384 are proved too, equal to FIPS 180-4, and `cd stack/crypto && bazel build //:sha512` checks them ([`crypto/README.md`](crypto/README.md#sha-512-and-sha-384-are-proved)). Its HKDF-SHA-256 and PBKDF2-HMAC-SHA-256 are proved too, equal to RFC 5869 and RFC 8018 over that HMAC, and `cd stack/crypto && bazel build //:hkdf //:pbkdf2` checks them (`crypto/README.md`, [HKDF](crypto/README.md#hkdf-sha-256-is-proved) and [PBKDF2](crypto/README.md#pbkdf2-hmac-sha-256-is-proved)). Its ChaCha20 is proved too, equal to RFC 8439, sections 2.1 to 2.4, and `cd stack/crypto && bazel build //:chacha20` checks it ([`crypto/README.md`](crypto/README.md#chacha20-is-proved)). Its Poly1305 is proved too, equal to RFC 8439, section 2.5, and `cd stack/crypto && bazel build //:poly1305` checks it ([`crypto/README.md`](crypto/README.md#poly1305-is-proved)). So is the AEAD built from ChaCha20 and Poly1305, with the constant-time compare, equal to RFC 8439, section 2.8, and `cd stack/crypto && bazel build //:aead` checks it ([`crypto/README.md`](crypto/README.md#chacha20-poly1305-is-proved)). Its AES-128 and AES-256 are proved too, equal to FIPS 197, and so is AES-GCM over them, up to its public functions, equal to SP 800-38D, and `cd stack/crypto && bazel build //:aes //:gcm //:aesgcm` checks them; what TLS does with AES-GCM is tested and not proved (`crypto/README.md` says what else the proof leaves out). The request-head reader of `http` is proved too: `read` in `http/src/head.rt` returns the head that the grammar of `rattle/examples/http` reads from the text, and `cd stack/http && bazel build //:head` checks it ([`http/README.md`](http/README.md)). For chunked bodies, the proof shows that splitting the input preserves the result of the byte model through the first error. The link to successive calls follows by reading the contract of `feed`. What it reads to the end is a chunked body of RFC 9112, but for looser rules on what follows a chunk size, and it reads every such body within its limits. The command `cd stack/http && bazel build //:chunked` checks it ([`http/README.md`](http/README.md) says what that covers). The HTTP proofs do not cover socket I/O. Everything else in `stack/` is tested and not proved.

## Packing and publishing a crate

A stack crate that uses no other stack crate can be a package of [the package index](../rfcs/0000-package-index.md). Its folder holds two small files beside `src/`:

| File | What it says |
|---|---|
| `Rattle.json` | The manifest that [`crates.bzl`](../rattle/bazel/crates.bzl) reads: `name`, `version` and `crates` (the one crate, at `path` `.`, with `deps` `["std"]`) |
| `rattle.toml` | What the index records but no manifest holds: `license`, `description` and `repository` under `[package]`. Only `cargo rattle` reads it |

`json`, `datetime`, `compress`, `http2` and `mail` have them. From a scratch folder (the archive is written to the folder you run in):

```sh
cargo-rattle pack /path/to/stack/json                    # json-0.1.0.zip and its sha256
cargo-rattle publish /path/to/stack/json --index CHECKOUT # the index's entry; nothing is sent
```

Upload the `.zip` as an asset of the release `v0.1.0` of `rattle-foundation/rattle` (not GitHub's archive of the tag), then run the same `publish` with `--submit`. [cargo-rattle](cargo-rattle/README.md) says what is checked. To bump a crate, change `version` in its `Rattle.json`; nothing else names it.

Three limits of the first packages, each with its cause:

| Crate | Why it is not a package yet |
|---|---|
| any crate that uses another (`jobs`, `ws`, `log`, ...) | `crates.bzl` refuses `requires` and has no `deps` entry for a crate of another package, so a dependency can't be written down. `ws` also has a name of two letters, and the index wants three to 32 |
| `http` | `src/tests.rs` has `include_str!("heads.txt")`, and a package makes only `.rs`, `.rt` and `.antt` files visible to the build, so its tests could not build |
| a crate with `tests/` or a `main.rs` | A package takes `src/`, `specs/`, `lemmas/` and `proofs/` and ignores the rest; one library crate per package |

A change to the crates' sources is a new `version`. Their tests are `test.sh`'s: no test here reads `Rattle.json` or `rattle.toml`, and `test.sh`, `rattle.sh` and `controls.py` take their lists from `test.sh`, not from the files in a folder.

## Build and test

```sh
stack/test.sh              # build the stack and run every crate's tests
stack/test.sh ui-state     # build the stack and run only ui-state tests
stack/controls.py          # negative controls: each planted bug must fail its named test
stack/proof_controls.py --package DIR stack/crypto/aead  # plants bugs in proved code and proves it again (see below)
stack/rattle.sh /absolute/path/to/package  # build and test with the Rattle compiler
stack\test.ps1 [CRATE...]  # test.sh on Windows, in PowerShell (see below)
python3 -B stack/app/test.py  # a browser test; stack/chrome.py drives headless Chrome for each
python3 -B stack/image/test.py  # random PNG and JPEG files read here and by Pillow and ImageMagick
python3 -B stack/guide/test.py  # GUIDE.md against the real program (PostgreSQL too when PGHOST is set)
```

You need a stable `rustc` (1.100 worked) and Node.js on your `PATH`: the tests of `ui` and `rpc` run it, and `stack/test.sh` stops at the first crate that fails, so a machine without Node.js stops at `ui`. A test of one crate, such as `stack/test.sh json`, needs only `rustc`.

Pass crate folder names to select which test suites run. The script then
builds only those crates and the ones they use.

On Windows, `stack\test.ps1` does what `test.sh` does with rustc (MSVC target): it reads the crate list from `test.sh`, so there is one list, and takes the same crate names. `STACK_KEEP_GOING=1` goes on after a failure with the crates that do not use the one that failed, and lists all failures at the end. It runs `http/heads.py` only if `python` is on the path, and it has no `STACK_REUSE`, so `controls.py` (which needs `test.sh`) stays on Linux and macOS. The one test that needs Node.js (`rpc`, a form with a file) fails without it, as on Linux. What differs on Windows is handled in the test or the crate: a client's answer that the peer's reset discards (`client`), `SystemTime` that starts in 1601 and counts in 100 ns (`log`), a link that needs a privilege (`assets`), and random bytes (`crypto`).

`stack/rattle.sh PACKAGE` does the same with Rattle in place of rustc. The stack is plain Rust that Rattle takes as it is, so a crate that rustc builds and Rattle refuses, or a test that passes with one and fails with the other, is a fault in the stack, in Rattle's `std` or in the compiler. Pass the absolute path to the folder containing `rattle` and its built `std/` (Linux x86-64). The script changes to `stack/` before it checks that path. Every build is `--unproved`, so nothing it prints is a theorem. Each test runs in a process of its own, as `rattle_test` runs it, and `notes` is started and asked for `/health`.

What does not pass yet is listed at the top of the script, each entry with its reason, and the list has to stay true both ways: a failure that is not listed fails the script, and so does a listed crate or test that now passes. Whoever fixes one deletes its line.

When you add a guard, add a control for it in `stack/controls.py`. Plant the bug a real change could make, such as an off-by-one, a dropped check or a swapped order, and name the one test that must catch it. Where the tests of two modules watch the same behavior, name both: then each of them has to fail.

A crate with contracts has a second question: does its *proof* notice a bug? `stack/proof_controls.py` turns a comparison round, moves an index by one, drops a branch, swaps two operands or leaves a write out, one at a time and in the bodies of functions only, and proves the crate again. It also puts `panic!()` in place of every body at once: a function that this doesn't trouble promises only what holds if it returns. `DIR` is an unpacked Linux package of a release, which has the prover and the proved library. A change that survives isn't a failure of the script: look whether it makes no difference, whether the function promises nothing about it, or whether its contract is too weak. No CI job runs it, since a crate takes minutes.

CI runs `stack/test.sh` and `stack/controls.py` whenever `stack/` changes (the `stack library tests` job). The controls are split over the job's runners: `stack/controls.py --shard 2/3` runs the second of three parts, and the parts together are every control. A control builds again only the crate it changes and the crates that use it, and takes the others from one clean build (see `test.sh`), so its changed file must be in the crate it names or in one that crate uses. No CI job builds the proofs of `crypto` yet: the `bazel build` commands of its "… is proved" sections are run by hand.
