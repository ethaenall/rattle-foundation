# http

HTTP/1.1 for the Rattle back end, with no I/O: read a request head from bytes, write a response to bytes, and route a method and path to a handler. The [`server`](../server/README.md) crate owns the socket and calls this one. Tracking: [#35](https://github.com/rattle-foundation/rattle/issues/35).

| Module | What it does |
|---|---|
| `request` | `parse(bytes)` returns the request and how many bytes it used, or tells you to read more. A malformed, oversized or ambiguous head is refused |
| `response` | `Response::text(200, "hi").header(..)?.to_bytes()`. A header that could split the response is refused, and `Content-Length` is always the real one |
| `chunked` | `Decoder::new(Limits::new(max_body))`, then `feed(bytes)` until `is_done`: a chunked body (RFC 9112 section 7.1) decoded, however the bytes are split. `feed` returns how many bytes it took, so what follows the body is left alone. Trailers are read and dropped |
| `router` | `Router::new().route("GET", "/users/:id", h)`. `find` returns the handler and its parameters, `NotAllowed` with the methods that path allows, or `NotFound`. `fallback(h)` takes what no route takes, so a layer around the whole router sees a 404 and a 405 (`middleware`) |
| `negotiate` | `parse(value)` reads `Accept`, `Accept-Encoding` and `Accept-Language` with q values (RFC 9110 sections 12.4 and 12.5). `choose_media`, `choose_encoding` and `choose_language` pick the best of the server's offers: a specific range beats a wildcard, q=0 refuses, `identity` is acceptable unless refused, and language ranges match by prefix (RFC 4647 basic filtering) |
| `sfv` | Structured Field Values (RFC 9651): `parse_item`, `parse_list` and `parse_dictionary` read a field value, and `serialize_item`, `serialize_list` and `serialize_dictionary` write one |

`sfv` works on text with no I/O and follows the algorithms of the RFC: what they refuse is `Error::Malformed`, and a value the syntax cannot hold, such as a string with a line break, is `Error::Unwritable` instead of being written. A field value is at most 64 KiB, with at most 1024 members in a list, dictionary or inner list and 256 parameters on one of them, the sizes the RFC asks a parser to take. A field sent on several lines is joined with `, ` by the caller.

## Example

```rust
let parsed = http::request::parse(b"GET / HTTP/1.1\r\nHost: example\r\n\r\n").unwrap();
let http::request::Parsed::Done(request, _) = parsed else {
    panic!("incomplete request");
};
assert_eq!(request.path, "/");
let bytes = http::response::Response::text(200, "hi").to_bytes();
assert!(bytes.starts_with(b"HTTP/1.1 200 OK\r\n"));
```

`Request::framing` says where a body ends: `Framing::Length(n)` or `Framing::Chunked`. `Transfer-Encoding` counts only as a single `chunked` in HTTP/1.1 with no `Content-Length`.

`Response::streaming(status, pieces)` is a body in pieces (an iterator of `io::Result<Vec<u8>>`), never held whole: its head has `Transfer-Encoding: chunked` and no length, or neither after `until_close` (HTTP/1.0). `chunk` and `LAST_CHUNK` write the chunks. A caller may not set `Content-Length` or `Transfer-Encoding` itself.

`Response::streaming_sized(status, length, pieces)` is the same for a body of known length, such as a file: the head has `Content-Length: length` (also for `HEAD` and HTTP/1.0), no chunks, and `server` cuts the connection if the pieces do not add up to `length`. A `205` response is the exception: no payload or pieces are sent, and its HTTP/1 head has `Content-Length: 0` instead of chunked framing or a promised length. `reason` knows 205, 206, 412 and 416.

`Response::with_headers(headers)` replaces every header, refusing what `header` refuses, and keeps the rest: status, body or pieces, framing (chunks, a promised length, `until_close`) and a `101`'s takeover. It is for a layer that must remove a header, such as CORS dropping a handler's `Access-Control-*`.

`Request::wants_close` says whether a request ends its connection (`Connection: close`, or HTTP/1.0). `Request::expects_continue` says whether an HTTP/1.1 client waits for `100 Continue` before it sends the body (`Expect: 100-continue`, in any case and list item; ignored in HTTP/1.0, RFC 9110 section 10.1.1). 1xx, 204, 205 and 304 answers and `to_head_bytes` (for `HEAD`) carry no body; 204 and 304 have no `Content-Length`, while 205 has `Content-Length: 0`. `Response::switching(then)` marks a `101` whose connection is taken over by `then` once the head is written (the server does it); any other status keeps no takeover, and `take_over` gives it once. `then` gets a `Box<dyn Wire>` and the bytes read past the request. `Wire` is `Read + Write + Send` with `set_read_timeout` and `set_write_timeout`: a `TcpStream` is one, and so is the TLS stream of `https`, so a protocol that takes a connection over (WebSocket) works the same on both.

`parse` also refuses what RFC 9112 section 3.2 says a server must answer with 400: an HTTP/1.1 request with no `Host` field, any request with two, and any request whose `Host` value is not a host with an optional port. The value may be empty. A name is letters, digits and `- . _ ~`; an IP-literal is hex digits, `:` and `.` in brackets. That is stricter than RFC 3986 (no percent escapes, no sub-delimiters, no IPvFuture) and the grammar keeps to the same rule. A target in absolute form (`GET http://a/b`) or `*` is still refused whole, so `Host` is never overridden by a target.

## Content negotiation

`negotiate` parses the three negotiation fields and chooses among what a server offers. A q value is `0` to `1` with at most three decimals; q=0 refuses an offer. A specific range beats a wildcard (`text/html` over `text/*` over `*/*`), and among equally specific ranges the highest q wins. A parameter value may be a quoted-string, so `text/html;foo="a,b"` is one element whose `foo` is `a,b`, and the wildcard appears only as `*/*` or `type/*`, so `*/json`, a bare `*` or `text/` is no media range and is ignored for `Accept`. For `Accept-Encoding`, `identity` is acceptable unless `identity;q=0` or `*;q=0` (without a more specific identity entry) refuses it; when neither `identity` nor `*` is listed it ranks below every listed coding, so `br, gzip;q=0.8` gets gzip from a server that offers only gzip and identity. For `Accept-Language`, ranges match by prefix (RFC 4647 basic filtering): `en` matches `en` and `en-US`, but not `english`. Malformed elements are ignored, never a panic, and at most 100 elements are read per field. An absent or fully malformed field means no preference was expressed, so the first offer is chosen.

```rust
let accept = http::negotiate::parse("text/html, application/json;q=0.9");
let best = http::negotiate::choose_media(&accept, &["text/html", "application/json"]);
assert_eq!(best, Some("text/html"));
```

Limits: a head up to 16 KiB and 100 headers. A chunked body: size lines up to 1 KiB each, and 16 KiB in all beyond 16 bytes a chunk and two for each byte of data; trailers up to 8 KiB and 32 fields. A `Content-Length` beside `Transfer-Encoding`, `Transfer-Encoding` in HTTP/1.0, `chunked` twice or not last, and two different `Content-Length`s are refused (400); another coding is refused (501), so a proxy in front of us can never disagree with us about where a body ends.

The request head is read by [`src/head.rt`](src/head.rt), a Rattle crate that Bazel proves against the grammar of a request in [`rattle/examples/http`](../../rattle/examples/http/README.md). `parse` calls it, and rustc builds [`src/head.rs`](src/head.rs), the same text without its contracts (the test `head::proved::text_is_that_of_head_rt` fails if the two differ by anything but the contracts, so change both together). The theorem is `read`'s contract: when `read(text, limit)` returns `Some(r)`, the grammar's `request` reads `text` as the head that `r` stands for (`head_of`: method, target, version, and each field's name and trimmed value) and leaves `drop r.used text`. So the parser takes nothing the grammar refuses, and what it takes the grammar reads the one way (`one_request` in the grammar's `Requests.antt`). It may refuse more: it reads only HTTP/1.0 and 1.1, wants a target that starts with `/`, and stops at `limit` fields. These three are in the contract too (`version`, `target` and `within`). What the contract doesn't say is that nothing else is refused: it speaks only of `Some`, so a reader that refused every request would keep it. That side is held by tests. To prove it:

```sh
cd stack/http && bazel build //:head
```

Where the body ends is proved too, in [`specs/Framing.antt`](specs/Framing.antt) (RFC 9112 sections 6.1 to 6.3). `read` also gives `chunked` and `length`, and its second contract says that `Framed major minor fields chunked length` holds: the body is `length` bytes long, because there is no `Transfer-Encoding` field and every `Content-Length` field is a number (digits alone, at least one, no sign, no blank) with the same value (`read` gives it as a `u64`, so it is at most 2^64 - 1), or because there is no field of either kind and the length is 0; or the body is chunked, because the request is HTTP/1.1, exactly one `Transfer-Encoding` field exists, its value is `chunked` in any case, and there is no `Content-Length`. `framed_unique` proves that no head has two such readings, so a proxy that reads the head as the grammar does cannot disagree with us. A `Content-Length` beside a `Transfer-Encoding`, two lengths that differ, a list (`5, 5`), a sign, a blank inside, `chunked` twice or not alone, another coding, and `chunked` in HTTP/1.0 give no reading, so `read` returns `None` for them. A decimal length greater than 2^64 − 1 can have a reading in `Framed`, but `read` cannot return it as a `u64`. `specs/Examples.antt` fixes what `Framed` means on heads that are written out, so a definition that a slip had made weaker fails the build. `specs/Clean.antt` shows, from the grammar alone, what no head that `read` takes can hold: a blank before the colon, a line that starts with a blank (an obs-fold), a bare CR or LF in a method, target, name or value.

Where the head ends is proved too, against [`specs/Boundary.antt`](specs/Boundary.antt), which says byte by byte that CR LF CR LF ends at a position:

- Bare LF does not end a line here. With only LF line endings, `cut` waits for CR LF CR LF until the byte limit. A server timeout can end the wait earlier.
- One function searches, `find_end(text, from)`: it gives the first end of a blank line that begins at `from` or later.
- `cut(text, limit)`, which `parse` and `parse_by_lines` call with `MAX_HEAD`, answers `Wait` exactly when no blank line is there and `text` is shorter than `limit`; `TooLarge` exactly when no blank line is there and `text` has `limit` bytes or more, or the first one ends past `limit`; and `End(k)` exactly when the first one ends at `k`, `k` at most `limit`.
- `blank_line_from(text, from)`, which `parse_more` in `server` asks before each `parse` of a buffer under `MAX_HEAD`, the first too, is true exactly when a blank line begins at `from` or later.
- [`proofs/Boundary.antt`](proofs/Boundary.antt) says what stays true when more bytes arrive: a head keeps its end, one that is too long stays too long, and with no blank line so far a later one ends past the bytes that were there. So if no blank line ends in the `seen` bytes already looked at, then `text` is shorter than `limit` with no blank line from `seen - 3` on exactly when `cut` would wait (`search_waits`).
- `read`'s contract also says that a blank line ends at its `used`, so when `parse` gives it the bytes up to `End(k)`, the head it takes is all `k` of them (`used_is_end` in the same file).

What this does not cover:

- `Wait` does not promise that any bytes to come make a request. The UTF-8 check, the grammar, the fields, where the body ends, the split of the target into path and query and the kind of a refusal are all decided after `cut`. Of these, the UTF-8 check, the split and the kind of a refusal are not proved (`parse_by_lines`, the older line-by-line reader, still says why a head was refused; it never makes a request, but it chooses 400, 501 or 505).
- The plain Rust around the proved functions: that the callers pass `MAX_HEAD`, what they make of a `Cut`, and the slices `input[..end - 4]` and `input[..end]`. In `server`, `parse_more`'s subtraction, its comparison with `MAX_HEAD` and `seen = len` are held by tests and controls. That `seen` stays right from one read to the next is an argument from the lemmas above, not a proof.
- On a cleartext connection's first bytes, `server` first waits while they are a proper prefix of the HTTP/2 preface (`h2::sniff`), even past a blank line.
- `parse` also asks `Request::framing`, the older rule that a server calls later, for the same answer as `read`, and refuses the head if the two differ. The boundary proof does not cover copying fields into the request or comparing the two results. The test `the_proved_reader_and_the_one_by_lines_agree_on_every_head_and_its_neighbours` runs both on 200,000 generated heads, many of them with the framing shapes above. A `Content-Length` list that the RFC allows (`5, 5`) is refused, not read. `Framing.antt` is a statement of RFC 9112 written by us and read against it by people, not by a machine.
- The theorems are about the source text; that rustc builds `head.rs` to match is not proved.

`find_end`, `cut`, `blank_line_from` and the private `blank_first` are `#[total]`: Bazel proves that they end and never panic or overflow. The other functions of `head.rt` carry `#[never_panics]`, which proves that none of them panics or overflows, whatever bytes it is given. It does not prove that the stack holds: `field_lines`, `no_host`, `host_rule`, `content_length` and `coding_state` call themselves once for each field, at most `limit` times, `ci_eq` calls itself once for each byte of a fixed name, and it does not prove that they end (they carry no `#[total]`).

The decoder of a chunked body is proved too: [`chunked/src/chunked.rt`](chunked/src/chunked.rt) is the text of [`src/chunked.rs`](src/chunked.rs) with contracts (the test `chunked::proved::text_is_that_of_chunked_rt` fails if they differ in anything else between the two marks in `chunked.rs`, so change both together). [`chunked/specs/Lib.antt`](chunked/specs/Lib.antt) says what one byte does to a decoder, limits included, and `run` takes a list of bytes one at a time. The contract of `feed` is that it does what `run` does, although it copies data in blocks: the same decoder after the same number of bytes, or the same error. After a call that returns `Ok`, the decoder meets what the next call requires (its clause `again`). So calls one after another, up to the first error, do what `run_pieces` does; that step is read off the contract, and the theorems are about `run_pieces` and `run`, from the decoder that `new` gives ([`Runs.antt`](chunked/proofs/Runs.antt), [`Split.antt`](chunked/proofs/Split.antt)):

- `run-split`: the pieces do what the same bytes do at once. That is the same body, state and number of bytes taken, or the same first error.
- `body-ends`: when the body ends, the bytes taken end with CR LF CR LF, the body has not ended after any fewer of them, and what follows them changes nothing. A `feed` after the end takes no byte (`run-done`).
- Up to and including the call that returns the first error, the body has at most `max_body` bytes (the clause `body` of `feed`). A call that returns `Ok` before the body ends has taken all of its input (`run-takes`).

`feed` is `#[total]`: on a decoder that has refused nothing, it returns, and does not panic or overflow. To prove it:

```sh
cd stack/http && bazel build //:chunked
```

What a decoder reads to its end is a chunked body of RFC 9112 section 7.1, except for what may follow a chunk size. [`chunked/specs/Grammar.antt`](chunked/specs/Grammar.antt) writes the RFC's grammar down; its trailers are the field lines of the request head's grammar. For a new decoder and bytes (numbers below 256) in any pieces, as above ([`Conforms.antt`](chunked/proofs/Conforms.antt)):

- `reads-rfc`: every chunked body of the RFC that is within the limits is read to its last byte, whatever follows it, and the data is the content of its chunks.
- `reads-skipped`: the same for the bodies with anything of `IsSkipped`, below, after a size.
- `ends-in-body`: if the body ends, the bytes taken are a chunked body within the limits, and the data is the content of its chunks. The body is the RFC's in everything but what follows a chunk size.
- `one-body` ([`Unique.antt`](chunked/proofs/Unique.antt)): no input starts with two different bodies, and a body has one reading. So the decoder never comes to the end of a body beyond the limits (`ends-only-within`).

After a chunk size the decoder skips blanks, and after a semicolon any bytes but control characters other than HTAB (`IsSkipped`). Every extension that the RFC allows is among that (`extensions-are-skipped`), and so are size lines that it does not allow, such as `5 \r\n` and `5;;;=\r\n` ([RFC 9112 section 7.1.1](https://www.rfc-editor.org/rfc/rfc9112#section-7.1.1) requires a name after the semicolon, and permits blanks after the size only before a semicolon). A stricter proxy may refuse these lines.

Ignoring unrecognized extensions is required. Accepting malformed ones is a compatibility choice limited to this decoder, within the line and body limits above. The writer emits lowercase hexadecimal sizes and CRLF, ending with `0\r\n\r\n`, and never copies skipped extensions. Revisit this choice if two readers accept the same message but disagree about where it ends. The proof covers this decoder's endpoint and cannot establish agreement with another implementation.

A trailer folded over two lines is refused, also in a response, where [RFC 9112 section 5.2](https://www.rfc-editor.org/rfc/rfc9112#section-5.2) has a user agent replace the fold with spaces.

The limits are `Fits` in the grammar's file: the data within `max_body`, each size line and the trailers within theirs, and a running excess of the size lines, but for the last chunk's, within 16 KiB. Each line adds its length to it and takes off twice its chunk's size and 16 bytes, down to 0.

`feed-ends-in-body` says `ends-in-body` of the first `feed` of a new decoder, from its contract. For several, the step from the calls to `run_pieces` is made by reading, not by a proof.

What that does not cover: that `Grammar.antt` says what the RFC does (people compare the two), when and with which error bytes that are no body are refused (the theorems say only that they never end one; the decoder's contract says which error each byte gives), a `feed` after one that returned an error (both `server` and `client` stop at the first error), limits so large that a counter could pass a `usize` (`Countable`: `max_line` within 16 KiB of the largest `usize`, or the largest one for either limit of the trailers), and what the server does with an error or a connection that ends early, which its tests check. The test `a_decoder_ends_exactly_the_bodies_of_the_grammar` compares the decoder with a reader by lines on 60,000 generated inputs, half of them with a byte changed.

The parser is also held to the grammar by one list, [`heads.txt`](src/heads.txt): for each head, whether the grammar reads it and whether the parser does. The tests check the parser's column, AnTT proves the grammar's (`Cases.antt`, written by `heads.py --write`), and a test compares `parse` with `parse_by_lines` on every head in it, one-byte changes of each, and 200,000 generated ones. After adding a head, run both sides:

```sh
stack/test.sh http
python3 stack/http/heads.py --write    # then: antt check examples/http/grammar/src, from rattle/
```

`stack/rattle.sh` runs the same tests with the Rattle compiler, from the root [`test_root.rs`](test_root.rs). Rattle's `include_str!` reads nothing outside the folder of the crate's root, and the texts in `chunked/` and `framing/` are outside `src/`. So a new module goes in both `src/lib.rs` and `test_root.rs`; the test `the_two_roots_have_the_same_modules` fails if they differ.

## Request framing

`Request::framing` has a proof of its own, in [`framing/`](framing/src/framing.rt): `cd stack/http && bazel build //framing`. Its text in `request.rs` is the proved one (the tests in `request::proved` compare the text between two marks, and the types with what they derive). For every request, also one made by hand, its contract gives the class of the answer, in the order of the checks:

| Fields | Answer |
|---|---|
| No `Transfer-Encoding` | The length on which every `Content-Length` agrees, or 0 with none. `Malformed` if one is empty or not digits alone, does not fit in a `usize`, or differs from another |
| `Transfer-Encoding` in HTTP/1.0, or beside a `Content-Length` of any value, in any order | `Malformed`, whatever the codings are |
| An empty item among the codings of all its fields, or a `chunked` that is not the last | `Malformed`, also beside a coding that we do not know |
| One coding, `chunked` in any case | `Chunked` |
| Any other codings | `Unsupported` |

For example, `Request::framing` still answers `Unsupported` (501) for `Transfer-Encoding: gzip` alone. [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112#section-6.3) calls for 400 and closing the connection when a request's final coding is not chunked. This change deliberately preserves the existing behavior. For an otherwise valid HTTP/1.1 request with gzip alone, `parse` falls back to `parse_by_lines`, which calls `framing` and returns `Unsupported`.

No request is in two of these classes ([`Classes.antt`](framing/proofs/Classes.antt)), so the contract leaves one answer to each. [`Agreement.antt`](framing/proofs/Agreement.antt) ties the contract to `Framed`: a reading whose length fits in a `usize` is the answer of `Request::framing`, for any request. The other way round, `Length(n)` is a reading for any request, and `Chunked` is one if the version is 1.0 or 1.1 and the fields are field lines of the grammar. `parse` makes only such requests, but that is plain Rust, which copies what `read` found, and not part of the proof. [`Outside.antt`](framing/proofs/Outside.antt) has requests for which the two differ: `Framed` has no upper bound on a length, and a request made by hand can be chunked with ` chunked` (a blank in front) or in a version such as 2.0. Which status a server sends for a refusal (400 or 501) is code of [`server`](../server/README.md), not proved. `header` is proved to give the value of the first field with that name, or `None` if there is none.

## Fuzzing

```sh
sh fuzz/run.sh request 1200   # or chunked; from this folder
```

Two libFuzzer targets, built with rustc and linked with the libFuzzer of clang (no crate). Each checks more than
the absence of a panic: what is read, written and read again is the same, and a chunked body cut into any pieces
reads as it does in one.

| Target | Run |
|---|---|
| `request` | 20 minutes, 41 million inputs, nothing found (Colab, 2 vCPUs of an Intel Xeon at 2.20 GHz) |
| `chunked` | **no complete run yet**: a run cut short on the same kind of machine had read 11 million inputs without a crash |

rustc 1.100.1 crashes with the coverage flags of `run.sh`; `RUSTUP_TOOLCHAIN=1.90.0` works.
