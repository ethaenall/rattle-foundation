// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Cloud Storage and the tokens, against a server in this file that answers from a script.

use crate::checksum::{crc32c, encoded};
use crate::storage::{delete, get, head, put, put_if, Info};
use crate::token::{Token, Tokens};
use crate::{Error, Google};
use client::Options;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::Duration;

const SECRET: &str = "ya29.a-secret_token/1";

/// A server that gives these answers, one to each connection, and then the requests that it got.
struct Fake {
    address: String,
    thread: JoinHandle<Vec<String>>,
}

impl Fake {
    fn new(answers: Vec<String>) -> Fake {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = format!("http://{}", listener.local_addr().unwrap());
        let thread = std::thread::spawn(move || {
            answers.into_iter().map(|answer| {
                let (mut stream, _) = listener.accept().unwrap();
                stream.set_read_timeout(Some(Duration::from_secs(20))).unwrap();
                let mut request = Vec::new();
                let mut byte = [0];
                while !request.ends_with(b"\r\n\r\n") {
                    stream.read_exact(&mut byte).unwrap();
                    request.push(byte[0]);
                }
                let head = String::from_utf8(request).unwrap();
                let length = field(&head, "content-length").map_or(0, |n| n.parse().unwrap());
                let mut body = vec![0; length];
                stream.read_exact(&mut body).unwrap();
                stream.write_all(answer.as_bytes()).unwrap();
                head + &String::from_utf8(body).unwrap()
            }).collect()
        });
        Fake { address, thread }
    }

    fn google(&self, tokens: Tokens) -> Google {
        let port = self.address.rsplit_once(':').unwrap().1.parse().unwrap();
        google(tokens).loopback(port)
    }

    fn requests(self) -> Vec<String> {
        self.thread.join().unwrap()
    }
}

fn field(head: &str, name: &str) -> Option<String> {
    let mut lines = head.split("\r\n").skip(1).take_while(|l| !l.is_empty()).filter_map(|l| l.split_once(':'));
    lines.find(|(n, _)| n.eq_ignore_ascii_case(name)).map(|(_, v)| v.trim().to_string())
}

fn answer(status: u16, fields: &str, body: &str) -> String {
    format!("HTTP/1.1 {status} X\r\n{fields}Content-Length: {}\r\nConnection: close\r\n\r\n{body}", body.len())
}

fn refusal(status: u16, reason: &str) -> String {
    answer(status, "", &format!(r#"{{"error":{{"errors":[{{"domain":"global","reason":"{reason}","message":"No."}}],"code":{status},"message":"No."}}}}"#))
}

fn google(tokens: Tokens) -> Google {
    Google::with_tokens("demo-project", Arc::new(tokens), Options { max_body: 1000, ..Options::default() }).unwrap()
}

const B: &str = "my-bucket";

fn refused(status: u16, code: &str) -> Error {
    Error::Service { status, code: code.into() }
}

const HELLO: &str = r#"{"kind":"storage#object","name":"a","size":"5","generation":"1712345678901234567","contentType":"text/plain","crc32c":"mnG7TA=="}"#;

fn hello() -> Info {
    Info { size: 5, generation: 1_712_345_678_901_234_567, content_type: "text/plain".into() }
}

/// `SECRET`, for an hour.
fn tokens() -> Tokens {
    Tokens::new(|| Ok((Token::new(SECRET)?, Duration::from_secs(3600))))
}

/// `token-1`, `token-2` and so on, and how many were given out.
fn counted(lasts: u64) -> (Tokens, Arc<AtomicU64>) {
    let count = Arc::new(AtomicU64::new(0));
    let of_source = count.clone();
    let source = move || Ok((Token::new(&format!("token-{}", of_source.fetch_add(1, Ordering::SeqCst) + 1))?, Duration::from_secs(lasts)));
    (Tokens::new(source), count)
}

#[test]
fn an_object_is_put_read_looked_at_and_deleted() {
    let hash = format!("X-Goog-Hash: crc32c={},md5=XUFAKrxLKna5cZ2REBfFkg==\r\n", encoded(crc32c(b"hello")));
    let fake = Fake::new(vec![
        answer(200, "", HELLO),
        answer(200, &format!("Content-Type: text/plain\r\nX-Goog-Generation: 7\r\n{hash}"), "hello"),
        answer(200, "", HELLO),
        "HTTP/1.1 204 No Content\r\nConnection: close\r\n\r\n".to_string(),
    ]);
    let google = fake.google(tokens());
    assert_eq!(put(&google, B, "a", b"hello", "text/plain"), Ok(hello()));
    let object = get(&google, B, "a").unwrap().unwrap();
    assert_eq!((object.data.as_slice(), &*object.content_type, &*object.content_encoding, object.generation), (&b"hello"[..], "text/plain", "", Some(7)));
    assert_eq!(head(&google, B, "a"), Ok(Some(hello())));
    assert_eq!(delete(&google, B, "a"), Ok(()));

    let requests = fake.requests();
    let lines: Vec<&str> = requests.iter().map(|r| r.lines().next().unwrap()).collect();
    assert_eq!(lines, [
        "POST /upload/storage/v1/b/my-bucket/o?uploadType=multipart HTTP/1.1",
        "GET /storage/v1/b/my-bucket/o/a?alt=media HTTP/1.1",
        "GET /storage/v1/b/my-bucket/o/a HTTP/1.1",
        "DELETE /storage/v1/b/my-bucket/o/a HTTP/1.1",
    ]);
    for request in &requests {
        assert_eq!(field(request, "authorization").unwrap(), format!("Bearer {SECRET}"));
    }
    let content_type = field(&requests[0], "content-type").unwrap();
    let boundary = content_type.strip_prefix("multipart/related; boundary=").unwrap();
    let body = format!(
        "--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n\
         {{\"name\":\"a\",\"crc32c\":\"mnG7TA==\",\"contentType\":\"text/plain\"}}\r\n\
         --{boundary}\r\nContent-Type: text/plain\r\n\r\nhello\r\n--{boundary}--\r\n"
    );
    assert!(requests[0].ends_with(&format!("\r\n\r\n{body}")), "{}", requests[0]);
    assert_eq!(field(&requests[1], "accept-encoding").unwrap(), "gzip");
}

#[test]
fn the_checksum_is_the_known_one() {
    // The check value of CRC-32C in the catalogue of CRCs, and two of RFC 3720, B.4.
    assert_eq!(crc32c(b"123456789"), 0xe306_9283);
    assert_eq!(crc32c(&[0; 32]), 0x8a91_36aa);
    assert_eq!(crc32c(&[0xff; 32]), 0x62a8_ab43);
    assert_eq!(encoded(0xe306_9283), "4waSgw==");
    assert_eq!(encoded(0), "AAAAAA==");
    assert_eq!(encoded(!0), "/////w==");
}

#[test]
fn an_object_that_arrives_changed_is_an_error() {
    let right = encoded(crc32c(b"hello"));
    let one = format!("x-goog-hash: crc32c={right}\r\n");
    let two = format!("x-goog-hash: md5=XUFAKrxLKna5cZ2REBfFkg==\r\nx-goog-hash: crc32c={right}\r\n");
    let fake = Fake::new(vec![answer(200, &one, "hellO"), answer(200, &two, "hell"), answer(200, &two, "hello"), answer(200, "", "hello")]);
    let google = fake.google(tokens());
    assert_eq!(get(&google, B, "a"), Err(Error::Damaged));
    assert_eq!(get(&google, B, "a"), Err(Error::Damaged));
    assert_eq!(get(&google, B, "a").unwrap().unwrap().data, b"hello");
    // An answer without a checksum has nothing to compare.
    assert_eq!(get(&google, B, "a").unwrap().unwrap().data, b"hello");
}

#[test]
fn an_object_that_is_stored_shorter_than_sent_is_an_error() {
    // With the checksum of what was sent, so that the size alone tells.
    let shorter = HELLO.replace("mnG7TA==", &encoded(crc32c(b"hello!")));
    let fake = Fake::new(vec![answer(200, "", &shorter)]);
    assert_eq!(put(&fake.google(tokens()), B, "a", b"hello!", ""), Err(Error::Damaged));
}

#[test]
fn an_object_that_is_stored_with_another_checksum_is_an_error() {
    let fake = Fake::new(vec![answer(200, "", HELLO), answer(200, "", HELLO)]);
    let google = fake.google(tokens());
    // As long as what is stored, and not the same.
    assert_eq!(put(&google, B, "a", b"jello", ""), Err(Error::Damaged));
    assert_eq!(put_if(&google, B, "a", b"jello", "", 0), Err(Error::Damaged));
}

#[test]
fn an_upload_whose_answer_has_no_checksum_is_an_error() {
    let without = HELLO.replace(r#","crc32c":"mnG7TA==""#, "");
    let number = HELLO.replace(r#""mnG7TA==""#, "5");
    let fake = Fake::new(vec![answer(200, "", &without), answer(200, "", &number), answer(200, "", &without)]);
    let google = fake.google(tokens());
    assert_eq!(put(&google, B, "a", b"hello", ""), Err(Error::Damaged));
    assert_eq!(put(&google, B, "a", b"hello", ""), Err(Error::Damaged));
    // Looking at an object sends no data, so there is nothing to compare.
    assert_eq!(head(&google, B, "a"), Ok(Some(hello())));
}

#[test]
fn a_content_type_cannot_add_to_an_upload() {
    let google = google(tokens()).loopback(1);
    let refused = put(&google, B, "a", b"", "text/plain\r\n\r\nmore");
    assert_eq!(refused, Err(Error::BadInput("a content type has no control characters")));
}

#[test]
fn a_write_can_ask_for_a_generation() {
    let fake = Fake::new(vec![answer(200, "", HELLO), refusal(412, "conditionNotMet")]);
    let google = fake.google(tokens());
    assert_eq!(put_if(&google, B, "a", b"hello", "text/plain", 0), Ok(hello()));
    assert_eq!(put_if(&google, B, "a", b"hello", "text/plain", hello().generation), Err(Error::Changed));
    let requests = fake.requests();
    assert!(requests[0].starts_with("POST /upload/storage/v1/b/my-bucket/o?uploadType=multipart&ifGenerationMatch=0 "));
    assert!(requests[1].contains("?uploadType=multipart&ifGenerationMatch=1712345678901234567 "));
}

#[test]
fn a_name_stays_one_name() {
    let names = ["a/../../b/other/o/x", "a?alt=json&x", "50% ü#", "..."];
    let fake = Fake::new(names.iter().flat_map(|_| [answer(200, "", HELLO), answer(200, "", HELLO)]).collect());
    let google = fake.google(tokens());
    for name in names {
        head(&google, B, name).unwrap().unwrap();
        put(&google, B, name, b"hello", "").unwrap();
    }
    let requests = fake.requests();
    for (i, name) in ["a%2F..%2F..%2Fb%2Fother%2Fo%2Fx", "a%3Falt%3Djson%26x", "50%25%20%C3%BC%23", "..."].iter().enumerate() {
        assert!(requests[2 * i].starts_with(&format!("GET /storage/v1/b/my-bucket/o/{name} HTTP/1.1\r\n")), "{}", requests[2 * i]);
        assert!(requests[2 * i + 1].starts_with("POST /upload/storage/v1/b/my-bucket/o?uploadType=multipart "));
        // In the metadata the name is a JSON string, which nothing in it can end.
        let sent = json::encode(&json::Value::String(names[i].to_string()));
        assert!(requests[2 * i + 1].contains(&format!("{{\"name\":{sent},")), "{}", requests[2 * i + 1]);
    }
    // These never reach the service. The fake one would not answer.
    for bad in ["", ".", "..", "a\rb", "a\nb", &"x".repeat(1025)] {
        assert!(matches!(head(&google, B, bad), Err(Error::BadInput(_))), "{bad:?}");
        assert!(matches!(put(&google, B, bad, b"", ""), Err(Error::BadInput(_))), "{bad:?}");
        assert!(matches!(delete(&google, B, bad), Err(Error::BadInput(_))), "{bad:?}");
    }
}

#[test]
fn a_name_that_is_not_a_bucket_is_refused() {
    // Without a loopback or roots, anything that is sent answers `Error::Client`.
    let google = google(tokens());
    for bad in ["", "ab", "a/b", "My-Bucket", "..", "bucket-", ".bucket", "a?b", &"x".repeat(223)] {
        assert!(matches!(head(&google, bad, "a"), Err(Error::BadInput(_))), "{bad}");
        assert!(matches!(put(&google, bad, "a", b"", ""), Err(Error::BadInput(_))), "{bad}");
    }
    assert!(matches!(head(&google, "a_bucket.example.org", "a"), Err(Error::Client(_))));
}

#[test]
fn a_token_is_used_until_it_is_about_to_end() {
    let (tokens, count) = counted(3600);
    for _ in 0..3 {
        assert_eq!(tokens.get(), Token::new("token-1"));
    }
    assert_eq!(count.load(Ordering::SeqCst), 1);
    // Four minutes before its end it is replaced. The tests' own time is far below the ten seconds around that.
    let (tokens, _) = counted(250);
    assert_eq!((tokens.get(), tokens.get()), (Token::new("token-1"), Token::new("token-1")));
    let (tokens, _) = counted(239);
    assert_eq!((tokens.get(), tokens.get()), (Token::new("token-1"), Token::new("token-2")));
}

#[test]
fn many_threads_fetch_one_token() {
    let count = Arc::new(AtomicU64::new(0));
    let of_source = count.clone();
    // Slow, so that every thread asks while the first one still fetches.
    let tokens = Tokens::new(move || {
        of_source.fetch_add(1, Ordering::SeqCst);
        std::thread::sleep(Duration::from_millis(200));
        Ok((Token::new(SECRET)?, Duration::from_secs(3600)))
    });
    let together = std::sync::Barrier::new(8);
    std::thread::scope(|scope| {
        for _ in 0..8 {
            scope.spawn(|| {
                together.wait();
                tokens.get().unwrap()
            });
        }
    });
    assert_eq!(count.load(Ordering::SeqCst), 1);
}

#[test]
fn a_slow_source_does_not_hold_up_a_token_that_still_works() {
    let (entered, asking) = std::sync::mpsc::channel();
    let (answer, answers) = std::sync::mpsc::channel::<()>();
    let answers = Mutex::new(answers);
    let count = AtomicU64::new(0);
    let tokens = Arc::new(Tokens::new(move || {
        let n = count.fetch_add(1, Ordering::SeqCst) + 1;
        if n == 2 {
            entered.send(()).unwrap();
            let _ = answers.lock().unwrap().recv();
        }
        // The first one is due for renewal at once, and still works.
        Ok((Token::new(&format!("token-{n}"))?, Duration::from_secs(if n == 1 { 60 } else { 3600 })))
    }));
    assert_eq!(tokens.get(), Token::new("token-1"));
    let of_renewer = tokens.clone();
    let renewer = std::thread::spawn(move || of_renewer.get());
    asking.recv_timeout(Duration::from_secs(10)).unwrap();
    let (got, other) = std::sync::mpsc::channel();
    let of_other = tokens.clone();
    std::thread::spawn(move || got.send(of_other.get()));
    assert_eq!(other.recv_timeout(Duration::from_secs(10)), Ok(Token::new("token-1")));
    answer.send(()).unwrap();
    assert_eq!(renewer.join().unwrap(), Token::new("token-2"));
}

/// A source that gives `token-1`, which lasts `lasts` seconds, and fails from then on until `back` is asked.
fn failing(lasts: u64) -> (Tokens, Arc<AtomicU64>) {
    let count = Arc::new(AtomicU64::new(0));
    let of_source = count.clone();
    let source = move || match of_source.fetch_add(1, Ordering::SeqCst) {
        0 => Ok((Token::new("token-1")?, Duration::from_secs(lasts))),
        1 => Err(Error::NoToken("down".into())),
        n => Ok((Token::new(&format!("token-{n}"))?, Duration::from_secs(3600))),
    };
    (Tokens::new(source), count)
}

#[test]
fn a_renewal_that_fails_leaves_the_old_token_until_it_ends() {
    let (tokens, count) = failing(180);
    assert_eq!(tokens.get(), Token::new("token-1"));
    assert_eq!(tokens.get(), Token::new("token-1"));
    assert_eq!(count.load(Ordering::SeqCst), 2);
    // Not asked again at once, but after a pause.
    assert_eq!(tokens.get(), Token::new("token-1"));
    assert_eq!(count.load(Ordering::SeqCst), 2);
    std::thread::sleep(crate::token::RETRY + Duration::from_millis(100));
    assert_eq!(tokens.get(), Token::new("token-2"));
    // A token that has ended is not given out.
    let (tokens, _) = failing(0);
    assert_eq!(tokens.get(), Token::new("token-1"));
    assert_eq!(tokens.get(), Err(Error::NoToken("down".into())));
}

#[test]
fn a_refused_token_is_replaced_once() {
    let fake = Fake::new(vec![refusal(401, "authError"), answer(200, "", HELLO), answer(200, "", HELLO), refusal(401, "authError"), refusal(401, "authError")]);
    let (tokens, count) = counted(3600);
    let google = fake.google(tokens);
    // The whole request goes out again, with its data.
    assert_eq!(put(&google, B, "a", b"hello", "text/plain"), Ok(hello()));
    assert_eq!(head(&google, B, "a"), Ok(Some(hello())));
    assert_eq!(head(&google, B, "a"), Err(refused(401, "authError")));
    assert_eq!(count.load(Ordering::SeqCst), 3);
    let requests = fake.requests();
    let used: Vec<String> = requests.iter().map(|r| field(r, "authorization").unwrap()).collect();
    assert_eq!(used, ["Bearer token-1", "Bearer token-2", "Bearer token-2", "Bearer token-2", "Bearer token-3"]);
    assert!(requests[1].contains("\r\n\r\nhello\r\n--"));
}

#[test]
fn a_late_refusal_does_not_forget_the_new_token() {
    let (tokens, _) = counted(3600);
    let old = tokens.get().unwrap();
    tokens.forget(&old);
    let new = tokens.get().unwrap();
    tokens.forget(&old);
    assert_eq!(tokens.get(), Ok(new));
}

#[test]
fn a_refusal_says_what_it_was() {
    let long = "x".repeat(65);
    let cases = [
        (refusal(403, "forbidden"), refused(403, "forbidden")),
        (refusal(429, "rateLimitExceeded"), refused(429, "rateLimitExceeded")),
        (answer(502, "", "<html>"), refused(502, "")),
        (refusal(500, "a b"), refused(500, "")),
        (refusal(500, &long), refused(500, "")),
        (answer(302, "Location: http://example.org/\r\n", ""), refused(302, "")),
        (answer(200, "", "{}"), Error::Answer("not an object")),
        (answer(200, "", &HELLO.replace("\"5\"", "\"-5\"")), Error::Answer("not an object")),
    ];
    let (answers, errors): (Vec<_>, Vec<_>) = cases.into_iter().unzip();
    let fake = Fake::new(answers);
    let google = fake.google(tokens());
    for error in errors {
        assert_eq!(head(&google, B, "a"), Err(error));
    }
}

#[test]
fn what_is_not_there_is_none() {
    let fake = Fake::new(vec![refusal(404, "notFound"), refusal(404, "notFound"), refusal(404, "notFound")]);
    let google = fake.google(tokens());
    assert_eq!(get(&google, B, "a"), Ok(None));
    assert_eq!(head(&google, B, "a"), Ok(None));
    assert_eq!(delete(&google, B, "a"), Err(refused(404, "notFound")));
}

#[test]
fn a_fixed_token_that_is_refused_goes_out_once() {
    let fake = Fake::new(vec![refusal(401, "authError")]);
    let google = fake.google(Tokens::fixed(Token::new(SECRET).unwrap()));
    assert_eq!(head(&google, B, "a"), Err(refused(401, "authError")));
    assert_eq!(fake.requests().len(), 1);
}

#[test]
fn an_object_has_a_largest_size_both_ways() {
    let fake = Fake::new(vec![answer(200, "", &"x".repeat(1001))]);
    let google = fake.google(tokens());
    // The first never leaves.
    assert_eq!(put(&google, B, "a", &[b'x'; 1001], ""), Err(Error::TooLarge));
    assert_eq!(get(&google, B, "a"), Err(Error::TooLarge));
}

#[test]
fn the_metadata_server_gives_the_token() {
    let good = format!(r#"{{"access_token":"{SECRET}","expires_in":3599,"token_type":"Bearer"}}"#);
    let fake = Fake::new(vec![answer(200, "", &good)]);
    let tokens = Tokens::from_metadata(&fake.address);
    assert_eq!((tokens.get(), tokens.get()), (Token::new(SECRET), Token::new(SECRET)));
    let requests = fake.requests();
    assert!(requests[0].starts_with("GET /computeMetadata/v1/instance/service-accounts/default/token HTTP/1.1\r\n"));
    assert_eq!(field(&requests[0], "metadata-flavor").unwrap(), "Google");

    let bad = [
        answer(404, "", &good), answer(200, "", ""), answer(200, "", "{}"), answer(200, "", &good.replace("Bearer", "MAC")), answer(200, "", &good.replace("3599", "-1")),
        answer(200, "", &good.replace("3599", "\"3599\"")), answer(200, "", &good.replace("ya29", "ya 29")), answer(200, "", &good.replace(SECRET, "")),
    ];
    for bad in bad {
        let shown = bad.clone();
        let error = Tokens::from_metadata(&Fake::new(vec![bad]).address).get().unwrap_err();
        assert!(matches!(error, Error::NoToken(_)), "{shown}: {error:?}");
        assert!(!format!("{error:?} {error}").contains("secret"), "{error:?}");
    }
}

#[test]
fn without_a_token_nothing_is_sent() {
    let sent = Arc::new(Mutex::new(0));
    let asked = sent.clone();
    let tokens = Tokens::new(move || {
        *asked.lock().unwrap() += 1;
        Err(Error::NoToken("no".into()))
    });
    // Port 1 of this machine: a request would be another error.
    let google = google(tokens).loopback(1);
    assert_eq!(head(&google, B, "a"), Err(Error::NoToken("no".into())));
    assert_eq!(*sent.lock().unwrap(), 1);
}

#[test]
fn a_token_is_never_printed() {
    let token = Token::new(SECRET).unwrap();
    let tokens = tokens();
    tokens.get().unwrap();
    assert!(!format!("{token:?} {tokens:?}").contains("secret"));
    // Nor when the service sends it back in its refusal.
    let fake = Fake::new(vec![refusal(400, SECRET), answer(200, "", SECRET)]);
    let google = fake.google(tokens);
    for _ in 0..2 {
        let error = head(&google, B, "a").unwrap_err();
        assert!(!format!("{error:?} {error}").contains("secret"), "{error:?}");
    }
    let error = Token::new("a secret\r\n").unwrap_err();
    assert!(!format!("{error:?} {error}").contains("secret"));
}

#[test]
fn no_part_of_the_code_can_panic_by_construction() {
    // A program built with Rattle aborts on a panic, so no answer of a server may have a way to one.
    for (file, source) in [
        ("bigquery.rs", include_str!("bigquery.rs")),
        ("checksum.rs", include_str!("checksum.rs")),
        ("error.rs", include_str!("error.rs")),
        ("firestore.rs", include_str!("firestore.rs")),
        ("lib.rs", include_str!("lib.rs")),
        ("storage.rs", include_str!("storage.rs")),
        ("token.rs", include_str!("token.rs")),
    ] {
        let found = no_panic::sites(source);
        assert!(found.is_empty(), "{file} can panic here: {found:?}");
    }
}
