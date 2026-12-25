# serverless

Runs a stack app as an AWS Lambda function, behind a Lambda function URL or an API Gateway HTTP API. You keep the `Router<Handler>` you pass to `server::serve` and hand it to `serverless::run`, which serves it at the runtime API that Lambda names in `AWS_LAMBDA_RUNTIME_API`. Tracking: [#37](https://github.com/rattle-foundation/rattle/issues/37).

```rust
fn main() {
    let router = build_router(); // your app's Router<Handler>
    if std::env::var_os("AWS_LAMBDA_RUNTIME_API").is_some() {
        serverless::run(&router).expect("the runtime API failed");
    } else {
        server::serve(std::net::TcpListener::bind("0.0.0.0:8080").unwrap(), router).unwrap();
    }
}
```

Build the binary for Linux, name it `bootstrap`, zip it and deploy it with the `provided.al2023` runtime. There is no TLS, because Lambda talks to the function over its own local runtime API.

Each event is written as an HTTP/1.1 request, answered by `server::handle` in memory, and read back. Routing, 404 and 405, the body limit and `HEAD` work exactly as they do behind a socket. So does a handler that panics: built with rustc it gets 500, but a program built with Rattle aborts on a panic. Wrap a handler that can fail in [`server::fallible`](../server/src/fallible.rs) and return `Err`: that is a 500 under both.

| What it keeps | Why |
|---|---|
| A method, path, query, header or cookie that could end its line is refused, and the app never sees it | A crafted event cannot add a header such as `X-Admin` |
| The client's `Content-Length`, `Transfer-Encoding` and `Connection` are dropped | The body's real length is the only one |
| A body that is not UTF-8 goes back base64 encoded | Lambda's answer is JSON text |
| Each `Set-Cookie` goes back on its own in `cookies` | A comma in `Expires` would split joined cookies wrongly |
| A request id that could change the runtime URL gets nothing posted | The id is part of the path we post to |
| A bad event is posted to the invocation's `error` path, and the loop goes on | One bad event never stops the function |

**On Google Cloud a server can take events without an adapter.** A Cloud Run service is a program that answers HTTP on `PORT`, and events (Pub/Sub, Eventarc) arrive as `POST` requests. Deploy the server with [`deploy`](../deploy/README.md) and no minimum of instances. On 2026-12-25 [`deploy/live/gcp-functions.sh`](../deploy/live/gcp-functions.sh) did this on Google Cloud: a Pub/Sub message was pushed to a private service with no minimum of instances, which answered 204. This is a Cloud Run service that takes events. Google's **Cloud Run functions**, where you hand over source code in one of the languages that Google builds, is another product, and Rust is not one of them.

Cloudflare Workers run wasm, not a native binary. A stack app can run there once the wasm build in [`ui-web`](../ui-web/README.md) can host it.

```sh
stack/test.sh serverless
```
