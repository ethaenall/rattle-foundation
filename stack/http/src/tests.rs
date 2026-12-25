//! The properties the module docs claim, checked here until they are
//! contracts.

use crate::chunked::{Decoder, Error, Limits, MAX_CHUNK_LINE, MAX_EXCESS};
use crate::head::{self, Cut};
use crate::request::{blank_line_from, parse, parse_by_lines, Framing, Parsed, Refused, Request, MAX_HEAD, MAX_HEADERS};
use crate::response::{chunk, reason, BadHeader, Response, LAST_CHUNK};
use crate::router::{percent_decode, Found, Router};

fn done(input: &str) -> (Request, usize) {
    match parse(input.as_bytes()) {
        Ok(Parsed::Done(request, used)) => (request, used),
        other => panic!("{input:?} gave {other:?}"),
    }
}

#[test]
fn a_complete_head_parses_and_reports_its_length() {
    let input = "GET /users/7?x=1 HTTP/1.1\r\nHost: a\r\nContent-Length:  3 \r\n\r\nabc";
    let (request, used) = done(input);
    assert_eq!(request.method, "GET");
    assert_eq!(request.path, "/users/7");
    assert_eq!(request.query.as_deref(), Some("x=1"));
    assert_eq!(request.version, (1, 1));
    assert_eq!(request.header("content-length"), Some("3"));
    assert_eq!(request.framing(), Ok(Framing::Length(3)));
    assert_eq!(&input[used..], "abc");
}

#[test]
fn every_prefix_of_a_head_is_incomplete_never_refused() {
    let input = "POST /a HTTP/1.0\r\nX: y\r\n\r\n";
    for cut in 0..input.len() {
        assert_eq!(parse(&input.as_bytes()[..cut]), Ok(Parsed::Incomplete), "cut at {cut}");
    }
    assert_eq!(done(input).0.version, (1, 0));
}

#[test]
fn malformed_heads_are_refused() {
    let bad = [
        "GET /a\r\n\r\n",                    // no version
        "GET  /a HTTP/1.1\r\nHost: a\r\n\r\n",          // two spaces
        "GET a HTTP/1.1\r\nHost: a\r\n\r\n",            // target not a path
        "G(T /a HTTP/1.1\r\nHost: a\r\n\r\n",           // method not a token
        "GET /a HTTP/1.1\r\nHost: a\r\nNoColon\r\n\r\n",
        "GET /a HTTP/1.1\r\nHost: a\r\nBad Name: x\r\n\r\n",
        "GET /a HTTP/1.1\r\nHost: a\r\nX: a\r\n folded\r\n\r\n",
        "GET /a HTTP/1.1\r\nHost: a\r\nX: a\u{1}b\r\n\r\n",
        "GET /a HTTP/1.1\r\nHost: a\r\nContent-Length: -1\r\n\r\n",
        "GET /a HTTP/1.1\r\nHost: a\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\n",
        "GET /a FTP/1.1\r\n\r\n",
    ];
    for input in bad {
        assert_eq!(parse(input.as_bytes()), Err(Refused::Malformed), "{input:?}");
    }
    assert_eq!(parse(b"GET /a HTTP/2.0\r\n\r\n"), Err(Refused::Version));
    // The same length twice is not ambiguous.
    let twice = "POST /a HTTP/1.1\r\nHost: a\r\nContent-Length: 2\r\ncontent-length: 2\r\n\r\n";
    assert_eq!(done(twice).0.framing(), Ok(Framing::Length(2)));
}

#[test]
fn host_is_read_back_under_any_case_of_its_name_and_other_refusals_keep_their_answers() {
    // Which values are valid, and which heads lack a Host or have two, is in `heads.txt`.
    let input = "GET /a HTTP/1.1\r\nHost: \t[::1]:80 \r\n\r\n";
    assert_eq!(done(input).0.header("host"), Some("[::1]:80"));
    for name in ["host", "HOST", "hOsT"] {
        let input = format!("GET /a HTTP/1.0\r\n{name}: \ta:80 \r\n\r\n");
        assert_eq!(done(&input).0.header("host"), Some("a:80"), "{input:?}");
    }
    // HTTP/1.0 may leave it out.
    assert_eq!(done("GET /a HTTP/1.0\r\n\r\n").0.header("host"), None);
    // A head refused for another reason keeps that answer, Host or not.
    assert_eq!(parse(b"GET /a HTTP/2.0\r\n\r\n"), Err(Refused::Version));
    assert_eq!(parse(b"POST /a HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\n"), Err(Refused::Unsupported));
}

#[test]
fn heads_past_the_limits_are_refused_not_cut() {
    let long = format!("GET /a HTTP/1.1\r\nX: {}\r\n\r\n", "y".repeat(MAX_HEAD));
    assert_eq!(parse(long.as_bytes()), Err(Refused::TooLarge));
    let unfinished = "y".repeat(MAX_HEAD);
    assert_eq!(parse(unfinished.as_bytes()), Err(Refused::TooLarge));
    let at_limit = |n: usize| format!("GET /a HTTP/1.1\r\nHost: a\r\n{}\r\n", "X: y\r\n".repeat(n - 1));
    assert!(matches!(parse(at_limit(MAX_HEADERS).as_bytes()), Ok(Parsed::Done(..))));
    assert_eq!(parse(at_limit(MAX_HEADERS + 1).as_bytes()), Err(Refused::TooLarge));
}

#[test]
fn a_head_is_cut_at_its_first_blank_line_and_at_the_limit() {
    // A head of `length` bytes, blank line included.
    let head = |length: usize| {
        let start = "GET / HTTP/1.1\r\nHost: a\r\nX: ";
        format!("{start}{}\r\n\r\n", "y".repeat(length - start.len() - 4)).into_bytes()
    };
    for read in [parse, parse_by_lines] {
        for length in [MAX_HEAD - 1, MAX_HEAD] {
            // A body with a blank line of its own does not move the end.
            let request = [head(length), b"body\r\n\r\nmore".to_vec()].concat();
            assert!(matches!(read(&request), Ok(Parsed::Done(_, used)) if used == length), "{length}");
        }
        assert_eq!(read(&head(MAX_HEAD + 1)), Err(Refused::TooLarge));
        assert_eq!(read(&vec![b'y'; MAX_HEAD - 1]), Ok(Parsed::Incomplete));
        assert_eq!(read(&vec![b'y'; MAX_HEAD]), Err(Refused::TooLarge));
        assert_eq!(read(&vec![b'y'; MAX_HEAD + 1]), Err(Refused::TooLarge));
    }
}

#[test]
fn bare_lf_does_not_end_the_head() {
    let input = b"GET / HTTP/1.1\nHost: a\n\n";
    assert_eq!(head::cut(input, MAX_HEAD), head::Cut::Wait);
    assert_eq!(head::cut(input, input.len()), head::Cut::TooLarge);
    assert_eq!(parse(input), Ok(Parsed::Incomplete));
    assert_eq!(parse_by_lines(input), Ok(Parsed::Incomplete));
}

/// `head::cut` and `blank_line_from` against the search by `windows` that they replaced, on every text of CR, LF and
/// another byte of up to 11 bytes, from which length the four-position loop takes a second turn.
#[test]
fn the_head_ends_where_a_search_of_windows_says() {
    let end = |text: &[u8]| text.windows(4).position(|w| w == b"\r\n\r\n").map(|i| i + 4);
    for length in 0..=11 {
        for mut number in 0..3usize.pow(length) {
            let text: Vec<u8> = (0..length)
                .map(|_| {
                    let byte = b"\r\na"[number % 3];
                    number /= 3;
                    byte
                })
                .collect();
            for limit in 0..=text.len() + 1 {
                let want = match end(&text) {
                    Some(end) if end > limit => Cut::TooLarge,
                    Some(end) => Cut::End(end),
                    None if text.len() >= limit => Cut::TooLarge,
                    None => Cut::Wait,
                };
                assert_eq!(head::cut(&text, limit), want, "{text:?} with limit {limit}");
            }
            for from in (0..=text.len() + 1).chain([usize::MAX]) {
                let want = text.get(from..).is_some_and(|rest| end(rest).is_some());
                assert_eq!(blank_line_from(&text, from), want, "{text:?} from {from}");
            }
        }
    }
}

#[test]
fn a_length_of_as_many_digits_as_a_head_holds_is_read_on_a_small_stack() {
    // (an unoptimized build needs the most stack, and a thread that has too little ends the whole program)
    let zeros = "0".repeat(MAX_HEAD - 70);
    for (digits, want) in [("5", Some(5)), ("18446744073709551615", usize::try_from(u64::MAX).ok()), ("18446744073709551616", None), ("5x", None)] {
        let head = format!("POST / HTTP/1.1\r\nHost: a\r\nContent-Length: {zeros}{digits}\r\n\r\n");
        let length = std::thread::Builder::new()
            .stack_size(256 * 1024)
            .spawn(move || match parse(head.as_bytes()) {
                Ok(Parsed::Done(request, _)) => match request.framing() {
                    Ok(Framing::Length(n)) => Some(n),
                    _ => None,
                },
                _ => None,
            })
            .unwrap()
            .join()
            .unwrap();
        assert_eq!(length, want, "{digits}");
    }
}

#[test]
fn responses_carry_the_real_length_and_refuse_split_headers() {
    let response = Response::text(200, "hé").header("X-A", "1").unwrap();
    let text = String::from_utf8(response.to_bytes()).unwrap();
    assert_eq!(
        text,
        "HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nX-A: 1\r\nContent-Length: 3\r\n\r\nhé"
    );
    for (name, value) in [("X", "a\r\nSet-Cookie: s=1"), ("X", "a\nb"), ("X\r\nY", "1"), ("", "1"), ("content-length", "9")] {
        assert_eq!(Response::new(200).header(name, value), Err(BadHeader(name.to_string())), "{name:?}");
    }
}

#[test]
fn routes_match_whole_segments_first_route_wins() {
    let router = Router::new()
        .route("GET", "/users/:id", 1)
        .route("GET", "/users/me", 2)
        .route("POST", "/users", 3)
        .route("GET", "/", 4);
    assert_eq!(router.find("GET", "/users/me"), Found::Route(&1, vec![("id".into(), "me".into())]));
    assert_eq!(router.find("GET", "/users/a%20b/"), Found::Route(&1, vec![("id".into(), "a b".into())]));
    assert_eq!(router.find("GET", "/"), Found::Route(&4, vec![]));
    assert_eq!(router.find("GET", "/users/7/posts"), Found::NotFound);
    assert_eq!(router.find("GET", "/usersx/7"), Found::NotFound);
    assert_eq!(router.find("GET", "/users/%zz"), Found::NotFound);
}

#[test]
fn a_path_with_an_empty_segment_is_not_another_path() {
    let router = Router::new().route("GET", "/users/:id", 1).route("GET", "/health", 2).route("GET", "/", 3);
    assert_eq!(router.find("GET", "/users//7"), Found::NotFound);
    assert_eq!(router.find("GET", "//health"), Found::NotFound);
    assert_eq!(router.find("GET", "//"), Found::NotFound);
    // A pattern that names the empty segment still matches it.
    let exact = Router::new().route("GET", "/a//b", 4);
    assert_eq!(exact.find("GET", "/a//b"), Found::Route(&4, vec![]));
    // A trailing slash alone is still the same path.
    assert_eq!(router.find("GET", "/users/7/"), Found::Route(&1, vec![("id".into(), "7".into())]));
}

#[test]
fn a_path_with_other_methods_lists_them() {
    let router = Router::new()
        .route("GET", "/a/:x", 1)
        .route("PUT", "/a/:x", 2)
        .route("GET", "/a/b", 3)
        .route("DELETE", "/a/:x", 4);
    assert_eq!(router.find("POST", "/a/b"), Found::NotAllowed(vec!["GET".into(), "PUT".into(), "DELETE".into()]));
    assert_eq!(router.find("POST", "/nope"), Found::<i32>::NotFound);
}

#[test]
fn a_fallback_gets_what_no_route_takes_and_never_what_a_route_takes() {
    let router = Router::new().route("GET", "/a/:x", 1).fallback(9).route("PUT", "/b", 2);
    assert_eq!(router.find("GET", "/a/q"), Found::Route(&1, vec![("x".into(), "q".into())]));
    assert_eq!(router.find("PUT", "/b"), Found::Route(&2, vec![]));
    // Unknown path, and a known path with another method: both are the fallback's.
    assert_eq!(router.find("GET", "/nope"), Found::Route(&9, vec![]));
    assert_eq!(router.find("POST", "/a/q"), Found::Route(&9, vec![]));
    assert_eq!(router.find("OPTIONS", "/"), Found::Route(&9, vec![]));
}

#[test]
fn percent_decoding_refuses_broken_escapes() {
    assert_eq!(percent_decode("a%2Fb%c3%A9").as_deref(), Some("a/bé"));
    for bad in ["%", "%4", "%g1", "%ff", "a%+1"] {
        assert_eq!(percent_decode(bad), None, "{bad:?}");
    }
}

#[test]
fn connection_close_is_read_in_any_case_field_and_list_item_and_http_1_0_closes() {
    let closes = |head: &str| done(head).0.wants_close();
    assert!(closes("GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n"));
    assert!(closes("GET / HTTP/1.1\r\nHost: a\r\nCONNECTION: Keep-Alive,\t CLOSE \r\n\r\n"));
    assert!(closes("GET / HTTP/1.1\r\nHost: a\r\nConnection: upgrade\r\nconnection: close\r\n\r\n"));
    assert!(closes("GET / HTTP/1.0\r\n\r\n"));
    assert!(closes("GET / HTTP/1.0\r\nConnection: keep-alive\r\n\r\n"));
    assert!(!closes("GET / HTTP/1.1\r\nHost: a\r\n\r\n"));
    assert!(!closes("GET / HTTP/1.1\r\nHost: a\r\nConnection: keep-alive\r\nX-Connection: close\r\nClose: 1\r\n\r\n"));
    assert!(!closes("GET / HTTP/1.1\r\nHost: a\r\nConnection: closed, x-close\r\n\r\n"));
}

#[test]
fn expect_100_continue_is_read_in_any_case_and_list_item_and_only_in_http_1_1() {
    let expects = |head: &str| done(head).0.expects_continue();
    assert!(expects("POST / HTTP/1.1\r\nHost: a\r\nExpect: 100-continue\r\nContent-Length: 1\r\n\r\n"));
    assert!(expects("POST / HTTP/1.1\r\nHost: a\r\nEXPECT: 100-Continue\r\nContent-Length: 1\r\n\r\n"));
    assert!(expects("POST / HTTP/1.1\r\nHost: a\r\nExpect: x-other,\t 100-CONTINUE \r\nContent-Length: 1\r\n\r\n"));
    assert!(expects("POST / HTTP/1.1\r\nHost: a\r\nExpect: x-other\r\nexpect: 100-continue\r\nContent-Length: 1\r\n\r\n"));
    // HTTP/1.0 has no interim answers: the field is ignored (RFC 9110 section 10.1.1).
    assert!(!expects("POST / HTTP/1.0\r\nExpect: 100-continue\r\nContent-Length: 1\r\n\r\n"));
    assert!(!expects("POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 1\r\n\r\n"));
    assert!(!expects("POST / HTTP/1.1\r\nHost: a\r\nExpect: 100-continued, x-100-continue\r\nContent-Length: 1\r\n\r\n"));
    assert!(!expects("POST / HTTP/1.1\r\nHost: a\r\nX-Expect: 100-continue\r\nContent-Length: 1\r\n\r\n"));
}

#[test]
fn bodyless_answers_have_no_body_and_204_and_304_no_length() {
    let text = |response: Response, head: bool| {
        String::from_utf8(if head { response.to_head_bytes() } else { response.to_bytes() }).unwrap()
    };
    let ct = "Content-Type: text/plain; charset=utf-8\r\n";
    assert_eq!(text(Response::text(200, "hi"), true), format!("HTTP/1.1 200 OK\r\n{ct}Content-Length: 2\r\n\r\n"));
    assert_eq!(text(Response::text(204, "x"), false), format!("HTTP/1.1 204 No Content\r\n{ct}\r\n"));
    assert_eq!(text(Response::text(304, "x"), false), format!("HTTP/1.1 304 Not Modified\r\n{ct}\r\n"));
    assert_eq!(text(Response::text(200, "hi"), false), format!("HTTP/1.1 200 OK\r\n{ct}Content-Length: 2\r\n\r\nhi"));
}

#[test]
fn reset_content_has_no_payload_and_a_zero_length() {
    let response = Response::text(205, "x");
    assert!(!response.has_body());
    let want = "HTTP/1.1 205 Reset Content\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 0\r\n\r\n";
    assert_eq!(String::from_utf8(response.to_bytes()).unwrap(), want);
    assert_eq!(String::from_utf8(response.to_head_bytes()).unwrap(), want);
    assert_eq!(reason(205), "Reset Content");
}

#[test]
fn reset_content_streamed_responses_have_only_a_zero_length_head() {
    let pieces = || vec![Ok(b"x".to_vec())].into_iter();
    let responses = [
        Response::streaming(205, pieces()),
        Response::streaming(205, pieces()).until_close(),
        Response::streaming_sized(205, 1, pieces()),
    ];
    for response in responses {
        assert!(!response.has_body());
        let want = "HTTP/1.1 205 Reset Content\r\nContent-Length: 0\r\n\r\n";
        assert_eq!(String::from_utf8(response.to_bytes()).unwrap(), want);
        assert_eq!(response.to_head_bytes(), response.to_bytes());
    }
}

/// Text with `\r \n \t \0 \xNN` written out, as `heads.txt` has it.
fn unescape(text: &str) -> Vec<u8> {
    let mut out = Vec::new();
    let mut chars = text.chars();
    while let Some(c) = chars.next() {
        assert!(c.is_ascii(), "{text:?}");
        if c != '\\' {
            out.push(c as u8);
            continue;
        }
        out.push(match chars.next() {
            Some('r') => b'\r',
            Some('n') => b'\n',
            Some('t') => b'\t',
            Some('0') => 0,
            Some('x') => u8::from_str_radix(&chars.by_ref().take(2).collect::<String>(), 16).unwrap(),
            _ => panic!("bad escape in {text:?}"),
        });
    }
    out
}

/// `heads.txt` is also checked by the grammar in `rattle/examples/http`, which
/// proves its first column. Here: the parser takes no head that the grammar
/// refuses (a `gap` row is a known exception), and where both take one they
/// read the same method, target, version and fields.
#[test]
fn the_parser_takes_nothing_the_grammar_refuses() {
    let mut rows = 0;
    for row in include_str!("heads.txt").lines().filter(|l| !l.is_empty() && !l.starts_with('#')) {
        rows += 1;
        let cols: Vec<&str> = row.split('\t').collect();
        let input = unescape(cols[2]);
        let got = parse(&input);
        let takes = match (cols[0], cols[1]) {
            ("ok", "ok") | ("no", "gap") => true,
            ("ok", "no") | ("no", "no") => false,
            other => panic!("{row:?}: {other:?} is not allowed"),
        };
        assert_eq!(matches!(got, Ok(Parsed::Done(..))), takes, "{row:?} gave {got:?}");
        if let (Ok(Parsed::Done(request, used)), "ok") = (&got, cols[0]) {
            let target = request.path.clone() + &request.query.as_ref().map_or(String::new(), |q| format!("?{q}"));
            let mut read = vec![request.method.clone(), target, format!("{}.{}", request.version.0, request.version.1)];
            read.extend(request.headers.iter().map(|(name, value)| format!("{name}={value}")));
            let written: Vec<String> = cols[3..].iter().map(|c| String::from_utf8(unescape(c)).unwrap()).collect();
            assert_eq!((read, *used), (written, input.len()), "{row:?}");
        }
    }
    assert!(rows > 50, "heads.txt was not read");
}

/// `parse` reads a head with `head::read`, which is proved against the grammar. `parse_by_lines` is the reader that
/// `parse` replaced. They have to give the same answer for every input, the refusal included: so each head of
/// `heads.txt`, and every head that differs from one of them by one byte (changed, left out or added), is read both ways.
#[test]
fn the_proved_reader_and_the_one_by_lines_agree_on_every_head_and_its_neighbours() {
    let rows: Vec<Vec<u8>> = include_str!("heads.txt")
        .lines()
        .filter(|l| !l.is_empty() && !l.starts_with('#'))
        .map(|row| unescape(row.split('\t').nth(2).unwrap()))
        .collect();
    // The bytes that a reader treats in its own way, and some that it does not.
    let odd: Vec<u8> = b"\r\n :\t\0/?[]@,;%\\0123456789.-_~aAhHoOsStT\"x".iter().copied().chain([0x7f, 0x80, 0xc3, 0xff]).collect();
    let (mut checked, mut taken, mut refused) = (0, 0, 0);
    let mut same = |input: &[u8]| {
        let got = parse(input);
        assert_eq!(got, parse_by_lines(input), "{:?}", String::from_utf8_lossy(input));
        checked += 1;
        match got {
            Ok(Parsed::Done(..)) => taken += 1,
            Err(_) => refused += 1,
            Ok(Parsed::Incomplete) => {}
        }
    };
    for row in &rows {
        same(row);
        for at in 0..=row.len() {
            for &b in &odd {
                let mut added = row.clone();
                added.insert(at, b);
                same(&added);
                if at < row.len() {
                    let mut changed = row.clone();
                    changed[at] = b;
                    same(&changed);
                }
            }
            if at < row.len() {
                let mut left_out = row.clone();
                left_out.remove(at);
                same(&left_out);
            }
        }
    }
    // Heads made by a small generator: parts from a list, glued with line ends that are right or wrong.
    let parts: [&[u8]; 36] = [
        b"GET", b"POST", b"G@T", b"", b"/", b"/a?b=c", b"*", b"http://h/", b"HTTP/1.1", b"HTTP/1.0", b"HTTP/2.0", b"HTTP/1.x",
        b"Host: a", b"host:b:80", b"HOST: [::1]:8080", b"Host: a b", b"X: y", b"X : y", b" X: y", b"Content-Length: 1",
        b"Transfer-Encoding: chunked", b"Transfer-Encoding: gzip", b"A:\tb \t", b"\xc3\xa9: x",
        // the ways to give a body two readings
        b"content-length: 1", b"Content-Length: 2", b"Content-Length: 01", b"Content-Length: +1", b"Content-Length: 1 1",
        b"Content-Length:", b"Content-Length: 18446744073709551615", b"Content-Length: 18446744073709551616",
        b"Transfer-Encoding: chunked, chunked", b"TRANSFER-encoding: Chunked", b"Transfer-Encoding: identity, chunked",
        b"Transfer-Encoding:",
    ];
    let ends: [&[u8]; 4] = [b"\r\n", b"\n", b"\r", b" "];
    let mut seed = 0x2545_f491_4f6c_dd1du64;
    let mut next = |most: usize| {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        (seed % most as u64) as usize
    };
    for _ in 0..200_000 {
        let mut input = Vec::new();
        for (i, count) in [3usize, 1 + next(4)].into_iter().enumerate() {
            for j in 0..count {
                if i == 0 {
                    // the request line: three parts, mostly
                    input.extend_from_slice(parts[[0, 4, 8][j] + next(4)]);
                    input.extend_from_slice(if next(8) == 0 { b"  " } else { b" " });
                } else {
                    input.extend_from_slice(parts[12 + next(24)]);
                    input.extend_from_slice(ends[if next(6) == 0 { next(4) } else { 0 }]);
                }
            }
            if i == 0 {
                input.truncate(input.len() - 1);
                input.extend_from_slice(ends[if next(6) == 0 { next(4) } else { 0 }]);
            }
        }
        input.extend_from_slice(ends[if next(6) == 0 { next(4) } else { 0 }]);
        same(&input);
    }
    assert!(checked > 100_000 && taken > 10_000 && refused > 10_000, "{checked} inputs, {taken} taken, {refused} refused");
}

#[test]
fn a_body_is_chunked_only_as_one_chunked_in_http_1_1_with_no_length() {
    let framing = |head: &str| match parse(head.as_bytes()) {
        Ok(Parsed::Done(request, _)) => Ok(request.framing().unwrap()),
        Ok(Parsed::Incomplete) => panic!("{head:?} is incomplete"),
        Err(refused) => Err(refused),
    };
    let post = |fields: &str| format!("POST /a HTTP/1.1\r\nHost: a\r\n{fields}\r\n");
    for value in ["chunked", "Chunked", "CHUNKED", " \tchunked \t"] {
        assert_eq!(framing(&post(&format!("Transfer-Encoding: {value}\r\n"))), Ok(Framing::Chunked), "{value:?}");
    }
    assert_eq!(framing(&post("transfer-encoding: chunked\r\n")), Ok(Framing::Chunked));
    // HTTP/1.0: a proxy might read it the other way.
    for head in [
        "POST /a HTTP/1.0\r\nTransfer-Encoding: chunked\r\n\r\n".to_string(),
        // Chunked twice, in one field or two, or not last; an empty item.
        post("Transfer-Encoding: chunked, chunked\r\n"),
        post("Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n"),
        post("Transfer-Encoding: chunked, gzip\r\n"),
        post("Transfer-Encoding: chunked\r\nTransfer-Encoding: gzip\r\n"),
        post("Transfer-Encoding: chunked,\r\n"),
        post("Transfer-Encoding: ,chunked\r\n"),
        post("Transfer-Encoding:\r\n"),
    ] {
        assert_eq!(framing(&head), Err(Refused::Malformed), "{head:?}");
    }
    // Other codings are not ours to read.
    for value in ["identity", "gzip", "gzip, chunked", "chunked;q=1", "chunkedx"] {
        assert_eq!(framing(&post(&format!("Transfer-Encoding: {value}\r\n"))), Err(Refused::Unsupported), "{value:?}");
    }
    let split = post("Transfer-Encoding: gzip\r\nTransfer-Encoding: chunked\r\n");
    assert_eq!(framing(&split), Err(Refused::Unsupported));
}

#[test]
fn a_length_beside_transfer_encoding_is_refused_in_any_order() {
    // The check that matters most against request smuggling (RFC 9112 section 6.3):
    // a proxy may take the length and we the chunks, or the other way round.
    // `framing` is called on the request itself, since `parse` refuses it first.
    let request = |fields: &[(&str, &str)]| Request {
        method: "POST".into(),
        path: "/a".into(),
        query: None,
        version: (1, 1),
        headers: fields.iter().map(|(n, v)| (n.to_string(), v.to_string())).collect(),
    };
    let te = ("Transfer-Encoding", "chunked");
    for fields in [
        vec![te, ("Content-Length", "4")],
        vec![("Content-Length", "4"), te],
        vec![("Content-Length", "0"), te],
        vec![("X", "y"), te, ("x", "y"), ("content-length", "4")],
        vec![te, ("Content-Length", "x")],
    ] {
        assert_eq!(request(&fields).framing(), Err(Refused::Malformed), "{fields:?}");
    }
    assert_eq!(request(&[te]).framing(), Ok(Framing::Chunked));
}

fn decode(input: &[u8], limits: Limits) -> Result<(Vec<u8>, usize), Error> {
    let mut decoder = Decoder::new(limits);
    let used = decoder.feed(input)?;
    assert!(decoder.is_done(), "{:?} is not complete", String::from_utf8_lossy(input));
    Ok((decoder.into_body(), used))
}

fn limits() -> Limits {
    Limits::new(1000)
}

#[test]
fn a_chunked_body_is_the_chunks_joined_and_stops_where_it_ends() {
    let cases: [(&str, &str); 6] = [
        ("0\r\n\r\n", ""),
        ("5\r\nhello\r\n0\r\n\r\n", "hello"),
        ("2\r\nhe\r\n3\r\nllo\r\n0\r\n\r\n", "hello"),
        ("A\r\n0123456789\r\na\r\nabcdefghij\r\n000\r\n\r\n", "0123456789abcdefghij"),
        ("1;a=b;c=\"d e\"\r\nx\r\n0 ; last\r\n\r\n", "x"),
        ("1 \t;x\r\nx\r\n0\r\nExpires: soon\r\nX-A:\tb c\r\nEmpty:\r\n\r\n", "x"),
    ];
    for (input, want) in cases {
        let next = "GET /next HTTP/1.1\r\n\r\n";
        let whole = format!("{input}{next}");
        // All at once: what follows is left alone.
        assert_eq!(decode(whole.as_bytes(), limits()), Ok((want.as_bytes().to_vec(), input.len())), "{input:?}");
        // Split at every position, and a byte at a time.
        for at in 0..whole.len() {
            let mut decoder = Decoder::new(limits());
            let first = decoder.feed(&whole.as_bytes()[..at]).unwrap();
            let second = decoder.feed(&whole.as_bytes()[at..][..whole.len() - at]).unwrap();
            assert_eq!((first + second, decoder.is_done(), decoder.body()), (input.len(), true, want.as_bytes()), "{input:?} at {at}");
        }
        let mut decoder = Decoder::new(limits());
        let mut used = 0;
        for b in whole.bytes() {
            used += decoder.feed(&[b]).unwrap();
        }
        assert_eq!((used, decoder.feed(next.as_bytes())), (input.len(), Ok(0)), "{input:?}: nothing is taken after the end");
        assert_eq!(decoder.into_body(), want.as_bytes(), "{input:?}");
    }
}

#[test]
fn a_body_that_is_not_chunked_the_way_the_standard_says_is_refused() {
    let bad = [
        "\r\n\r\n",                         // no size
        "g\r\n",                            // not hex
        "-1\r\n",                           // sign
        "0x5\r\nhello\r\n0\r\n\r\n",        // prefix
        " 5\r\nhello\r\n0\r\n\r\n",         // blank before the size
        "5 x\r\nhello\r\n0\r\n\r\n",        // blank, then not `;`
        "5\nhello\r\n0\r\n\r\n",            // bare LF in the size line
        "0\n\r\n",
        " \r\n\r\n",                        // a blank and no size
        "1\r\nx\r\n\r\n\r\n",               // no size after a chunk
        "5\rx",                             // bare CR
        "5;a\nb\r\nhello\r\n0\r\n\r\n",     // bare LF in an extension
        "5;a\u{1}\r\nhello\r\n0\r\n\r\n",   // control byte in an extension
        "5\r\nhello\n0\r\n\r\n",            // data not followed by CRLF
        "5\r\nhelloX\r\n0\r\n\r\n",
        "5\r\nhello\r0\r\n\r\n",
        "5\r\nhello\r\n0\r\n\n",            // bare LF ends the trailers
    ];
    for input in bad {
        let mut decoder = Decoder::new(limits());
        assert_eq!(decoder.feed(input.as_bytes()), Err(Error::Malformed), "{input:?}");
    }
    let trailers = [
        "0\r\nX\r\n\r\n",                   // no colon
        "0\r\n X: a\r\n\r\n",               // folded onto nothing
        "0\r\nX : a\r\n\r\n",               // blank in the name
        "0\r\nX: a\nY: b\r\n\r\n",          // bare LF
        "0\r\nX: a\u{0}b\r\n\r\n",          // control byte
        "0\r\nX: a\r\n\n",
    ];
    for input in trailers {
        let mut decoder = Decoder::new(limits());
        assert_eq!(decoder.feed(input.as_bytes()), Err(Error::Malformed), "{input:?}");
    }
    // Of all the bytes, an extension takes HTAB and those that are no control byte. (A CR ends the line, and then no LF follows.)
    for b in 0..=255u8 {
        let want = if b == b'\t' || (b >= b' ' && b != 0x7f) { Ok(6) } else { Err(Error::Malformed) };
        assert_eq!(Decoder::new(limits()).feed(&[b'0', b';', b, b'.', b'\r', b'\n']), want, "{b:#x} in an extension");
    }
}

#[test]
fn both_bytes_of_crlf_are_required_after_the_size_and_the_data() {
    // Keep the other byte in place so accepting the wrong byte would finish the body.
    for input in [
        "1\n\nx\r\n0\r\n\r\n",
        "1\r\rx\r\n0\r\n\r\n",
        "1\r\nx\n\n0\r\n\r\n",
        "1\r\nx\r\r0\r\n\r\n",
    ] {
        assert_eq!(at_every_division(limits(), input), Err(Error::Malformed), "{input:?}");
    }
}

#[test]
fn chunked_sizes_and_lines_past_the_limits_are_refused_before_their_data() {
    let small = Limits { max_body: 10, max_line: 20, max_trailer_bytes: 30, max_trailers: 2 };
    // Exactly the limit is fine, in one chunk or two; one more byte is not,
    // and it is seen from the size, with no data sent.
    assert_eq!(decode(b"a\r\n0123456789\r\n0\r\n\r\n", small).map(|r| r.0.len()), Ok(10));
    assert_eq!(decode(b"5\r\n01234\r\n5\r\n56789\r\n0\r\n\r\n", small).map(|r| r.0.len()), Ok(10));
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed(b"b\r\n"), Err(Error::BodyTooLarge));
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed(b"5\r\n01234\r\n6\r\n"), Err(Error::BodyTooLarge));
    // Overflow of usize (with no body limit in the way) is refused, not wrapped.
    for size in ["ffffffffffffffffffffffffffff", "10000000000000000"] {
        let mut decoder = Decoder::new(Limits { max_body: usize::MAX, max_line: 100, ..small });
        assert_eq!(decoder.feed(format!("{size}\r\n").as_bytes()), Err(Error::BodyTooLarge), "{size}");
    }
    // Leading zeros are no size: the line limit stops a stream of them.
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed("0".repeat(21).as_bytes()), Err(Error::LineTooLong));
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed(format!("1;{}\r\n", "x".repeat(20)).as_bytes()), Err(Error::LineTooLong));
    // A line of exactly the limit is read, with its CRLF, and so is its data.
    let line = format!("1;{}\r\nx\r\n0\r\n\r\n", "x".repeat(16));
    assert_eq!(decode(line.as_bytes(), small).map(|r| r.0), Ok(b"x".to_vec()));
    // Trailers: too many fields, too many bytes, and the line limit is not theirs.
    assert!(decode(b"0\r\nA: 1\r\nB: 2\r\n\r\n", small).is_ok());
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed(b"0\r\nA: 1\r\nB: 2\r\nC: 3\r\n\r\n"), Err(Error::LineTooLong));
    let mut decoder = Decoder::new(small);
    assert_eq!(decoder.feed(format!("0\r\nA: {}\r\n\r\n", "x".repeat(24)).as_bytes()), Err(Error::LineTooLong));
    assert!(decode(format!("0\r\nA: {}\r\n\r\n", "x".repeat(23)).as_bytes(), small).is_ok());
    // Each limit is the same at every division of the input: what is exactly at it, and one past it.
    let small = Limits { max_body: 40, ..small };
    for (input, want) in [
        (format!("28\r\n{}\r\n0\r\n\r\n", "y".repeat(40)), None),
        (format!("20\r\n{}\r\n8\r\n{}\r\n0\r\n\r\n", "y".repeat(32), "z".repeat(8)), None),
        (format!("20\r\n{}\r\n9\r\n", "y".repeat(32)), Some(Error::BodyTooLarge)),
        ("29\r\n".to_string(), Some(Error::BodyTooLarge)),
        (format!("1;{}\r\nx\r\n0\r\n\r\n", "e".repeat(16)), None),
        (format!("1;{}\r\nx\r\n0\r\n\r\n", "e".repeat(17)), Some(Error::LineTooLong)),
        (format!("0\r\nA: {}\r\n\r\n", "t".repeat(23)), None),
        (format!("0\r\nA: {}\r\n\r\n", "t".repeat(24)), Some(Error::LineTooLong)),
        ("0\r\nA: 1\r\nB: 2\r\n\r\n".to_string(), None),
        ("0\r\nA: 1\r\nB: 2\r\nC: 3\r\n\r\n".to_string(), Some(Error::LineTooLong)),
    ] {
        let got = at_every_division(small, &input).map(|(_, used, ended)| (used, ended));
        assert_eq!(got, want.map_or(Ok((input.len(), true)), Err), "{input:?}");
    }
}

#[test]
fn tiny_chunks_in_long_lines_are_refused_and_tiny_chunks_alone_are_not() {
    let room = Limits::new(1 << 20);
    let long = |n: usize| format!("1;{}\r\nx\r\n", "x".repeat(n));
    let mut decoder = Decoder::new(room);
    let many = long(MAX_CHUNK_LINE - 4).repeat(1000);
    assert_eq!(decoder.feed(many.as_bytes()), Err(Error::LineTooLong));
    assert!(decoder.body().len() <= MAX_EXCESS / (MAX_CHUNK_LINE - 18) + 1, "{}", decoder.body().len());
    // A byte in each chunk is a slow way to send, and a fair one, also with a short extension.
    for chunk in [long(10), "1\r\nx\r\n".to_string()] {
        let body = chunk.repeat(100_000) + "0\r\n\r\n";
        assert_eq!(decode(body.as_bytes(), room).map(|r| r.0.len()), Ok(100_000), "{chunk:?}");
    }
    // One long line before much data is fair too.
    let body = format!("{:x};{}\r\n{}\r\n", 1000, "x".repeat(1000), "y".repeat(1000)).repeat(50) + "0\r\n\r\n";
    assert_eq!(decode(body.as_bytes(), room).map(|r| r.0.len()), Ok(50_000));
    // And much data makes up for the long lines before it.
    let body = format!("{}7d0\r\n{}\r\n", long(1000), "y".repeat(2000)).repeat(50) + "0\r\n\r\n";
    assert_eq!(decode(body.as_bytes(), room).map(|r| r.0.len()), Ok(50 * 2001));
    // Lines of 1020 bytes for a byte of data each have 1002 more than 18. After 16 of them, one with exactly what is left is read, and one byte more is not.
    for (over, want) in [(0, Ok(17)), (1, Err(Error::LineTooLong))] {
        let input = long(1016).repeat(16) + &long(14 + MAX_EXCESS - 16 * 1002 + over) + "0\r\n\r\n";
        assert_eq!(at_every_division(room, &input).map(|r| r.0.len()), want, "{over} past the limit");
    }
}

/// Feeds `pieces` in turn, as the server does: up to the end of the body or the first error. What was read, how much
/// of it was taken and whether the body ended; or the error, with the data read before it.
fn feed_pieces<'a>(limits: Limits, pieces: impl Iterator<Item = &'a [u8]>) -> Result<(Vec<u8>, usize, bool), (Error, Vec<u8>)> {
    let mut decoder = Decoder::new(limits);
    let mut used = 0;
    for piece in pieces {
        match decoder.feed(piece) {
            Ok(n) => {
                assert!(n == piece.len() || decoder.is_done(), "a piece is left before the end");
                used += n;
            }
            Err(e) => return Err((e, decoder.into_body())),
        }
    }
    let ended = decoder.is_done();
    Ok((decoder.into_body(), used, ended))
}

#[test]
fn any_division_of_the_bytes_gives_the_same_body_end_and_first_error() {
    // Parts of bodies, right and wrong, so that many of the inputs end, wait, or pass each limit below.
    let parts: [&[u8]; 28] = [
        b"1\r\nx\r\n", b"3\r\nabc\r\n", b"4\r\n\r\n\r\n\r\n", b"0;e\r\n", b"0\r\n", b"\r\n", b"A: 1\r\n", b"0\r\n\r\n", b"2\r\nhi",
        b"2;name=value\r\nhi\r\n", b"1 \t;x\r\nx\r\n", b"a", b"5", b"00", b" ", b";", b"\t", b"\r", b"\n", b":", b"~", b"\x7f", b"\x00", b"\xff",
        b"GET / HTTP/1.1\r\n\r\n", b"fffffffffffffffff", b"0\r\nB:\r\n\r\n", b"6\r\nabcdef\r\n",
    ];
    let small = Limits { max_body: 7, max_line: 12, max_trailer_bytes: 12, max_trailers: 1 };
    let mut seed = 0x9e37_79b9_7f4a_7c15u64;
    let mut below = |most: usize| {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        (seed % most as u64) as usize
    };
    let (mut ends, mut waits, mut errors) = (0, 0, [0; 3]);
    for _ in 0..5_000 {
        let input: Vec<u8> = (0..1 + below(6)).flat_map(|_| parts[below(parts.len())]).copied().collect();
        let once = feed_pieces(small, [&input[..]].into_iter());
        match &once {
            Ok((_, _, true)) => ends += 1,
            Ok(_) => waits += 1,
            Err((e, _)) => errors[*e as usize] += 1,
        }
        assert_eq!(once, feed_pieces(small, input.chunks(1)), "{input:?} a byte at a time");
        for at in 0..=input.len() {
            let two = [&input[..at], &input[at..]];
            assert_eq!(once, feed_pieces(small, two.into_iter()), "{input:?} at {at}");
        }
        let size = 1 + below(5);
        assert_eq!(once, feed_pieces(small, input.chunks(size)), "{input:?} by {size}");
    }
    // The inputs did reach every way to end.
    assert!(ends > 30 && waits > 30 && errors.iter().all(|&n| n > 30), "{ends} {waits} {errors:?}");
}

/// RFC 9112 section 7.1.1: `*( BWS ";" BWS name [ BWS "=" BWS ( token / quoted-string ) ] )`.
fn is_chunk_ext(mut text: &[u8]) -> bool {
    fn unled(text: &[u8]) -> &[u8] {
        &text[text.iter().take_while(|b| matches!(b, b' ' | b'\t')).count()..]
    }
    fn after_token(text: &[u8]) -> Option<&[u8]> {
        let n = text.iter().take_while(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(b)).count();
        (n > 0).then(|| &text[n..])
    }
    fn after_quoted(text: &[u8]) -> Option<&[u8]> {
        let mut text = text.strip_prefix(b"\"")?;
        loop {
            text = match text {
                [b'"', rest @ ..] => return Some(rest),
                [b'\\', b, rest @ ..] | [b, rest @ ..] if *b == b'\t' || (*b >= b' ' && *b != 0x7f) => rest,
                _ => return None,
            };
        }
    }
    while !text.is_empty() {
        let Some(rest) = unled(text).strip_prefix(b";").and_then(|t| after_token(unled(t))) else { return false };
        text = match unled(rest).strip_prefix(b"=").map(unled) {
            Some(value) => match after_token(value).or_else(|| after_quoted(value)) {
                Some(rest) => rest,
                None => return false,
            },
            None => rest,
        };
    }
    true
}

/// The chunked body at the start of `input` read by lines, as RFC 9112 section 7.1 writes it: its data, its length, and
/// whether what follows each size is the RFC's too, and not only blanks or a semicolon and any bytes but controls.
fn body_by_lines(input: &[u8]) -> Option<(Vec<u8>, usize, bool)> {
    let is_text = |b: &u8| *b == b'\t' || (*b >= b' ' && *b != 0x7f);
    let (mut at, mut data, mut strict) = (0, Vec::new(), true);
    let line = |at: usize| {
        let n = input[at..].windows(2).position(|w| w == b"\r\n")?;
        Some((&input[at..at + n], at + n + 2))
    };
    loop {
        let (size_line, next) = line(at)?;
        let digits = size_line.iter().take_while(|b| b.is_ascii_hexdigit()).count();
        let (digits, rest) = size_line.split_at(digits);
        let size = usize::from_str_radix(std::str::from_utf8(digits).ok()?, 16).ok()?;
        let after_blanks = rest.iter().position(|b| !matches!(b, b' ' | b'\t')).map_or(&b""[..], |n| &rest[n..]);
        if !(after_blanks.is_empty() || after_blanks[0] == b';' && after_blanks.iter().all(is_text)) {
            return None;
        }
        strict &= is_chunk_ext(rest);
        at = next;
        if size == 0 {
            break;
        }
        data.extend_from_slice(input.get(at..at.checked_add(size)?)?);
        at += size;
        at = if input[at..].starts_with(b"\r\n") { at + 2 } else { return None };
    }
    loop {
        let (field, next) = line(at)?;
        at = next;
        if field.is_empty() {
            return Some((data, at, strict));
        }
        let colon = field.iter().position(|&b| b == b':')?;
        let is_name = |b: &u8| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(b);
        if colon == 0 || !field[..colon].iter().all(is_name) || !field[colon..].iter().all(is_text) {
            return None;
        }
    }
}

#[test]
fn a_decoder_ends_exactly_the_bodies_of_the_grammar() {
    let parts: [&[u8]; 26] = [
        b"1\r\nx\r\n", b"3\r\n\r\n\r\r\n", b"0A;a=b\r\n0123456789\r\n", b"2 ; a = \"q\\\"\t;\" ;b\r\nhi\r\n", b"1;a=\"\xff\"\r\nx\r\n",
        b"1 \r\nx\r\n", b"1;\r\nx\r\n", b"1;;;=\r\nx\r\n", b"1;a=\"\r\nx\r\n", b"1;a b\r\nx\r\n", b"1\t;a=\r\nx\r\n",
        b"0\r\n", b"000;last\r\n", b"0 \r\n", b"A: 1\r\n", b"b:\r\n", b"!~:\t \xff \r\n", b"\r\n", b"0\r\n\r\n",
        b"A : 1\r\n", b": 1\r\n", b" folded\r\n", b"1\r\n", b"x", b"GET / HTTP/1.1\r\n", b"5",
    ];
    for (text, is) in [
        ("", true), (";a", true), (" ;\ta = b;c=\"\\\"\"", true), (" ", false), (";", false), (";a=", false), (";a=\"", false), (";a b", false), (";a ", false),
    ] {
        assert_eq!(is_chunk_ext(text.as_bytes()), is, "{text:?}");
    }
    let wide = Limits { max_body: 1 << 20, max_line: 1 << 10, max_trailer_bytes: 1 << 10, max_trailers: 100 };
    let mut seed = 0x2545_f491_4f6c_dd1du64;
    let mut below = |most: usize| {
        seed ^= seed << 13;
        seed ^= seed >> 7;
        seed ^= seed << 17;
        (seed % most as u64) as usize
    };
    let (mut rfc, mut lenient, mut others) = (0, 0, 0);
    for round in 0..60_000 {
        let mut input: Vec<u8> = (0..below(4)).flat_map(|_| parts[below(11)]).copied().collect();
        input.extend_from_slice(parts[11 + below(3)]);
        (0..below(3)).for_each(|_| input.extend_from_slice(parts[[14, 15, 16, 14, 15, 16, 14, 15, 16, 19, 20, 21][below(12)]]));
        input.extend_from_slice(b"\r\n");
        (0..below(2)).for_each(|_| input.extend_from_slice(parts[below(parts.len())]));
        // Half of them with one byte changed, left out or put in.
        if round % 2 == 1 {
            let at = below(input.len());
            let b = [b'\r', b'\n', b' ', b'\t', b';', b'=', b'"', b'\\', b':', b'0', b'1', b'a', b'g', 0, 0x7f, 0x80][below(16)];
            match below(3) {
                0 => input[at] = b,
                1 => drop(input.remove(at)),
                _ => input.insert(at, b),
            }
        }
        let want = body_by_lines(&input);
        match &want {
            Some((_, _, true)) => rfc += 1,
            Some(_) => lenient += 1,
            None => others += 1,
        }
        let ended = |pieces: Result<(Vec<u8>, usize, bool), _>| match pieces {
            Ok((body, used, true)) => Some((body, used)),
            Ok(_) | Err(_) => None::<(Vec<u8>, usize)>,
        };
        let want = want.map(|(data, used, _)| (data, used));
        assert_eq!(ended(feed_pieces(wide, [&input[..]].into_iter())), want, "{:?}", String::from_utf8_lossy(&input));
        assert_eq!(ended(feed_pieces(wide, input.chunks(1 + below(7)))), want, "{:?}", String::from_utf8_lossy(&input));
    }
    assert!(rfc > 5_000 && lenient > 5_000 && others > 5_000, "{rfc} {lenient} {others}");
}

#[test]
fn skipped_extensions_leave_the_next_message_intact() {
    let next = "GET /next HTTP/1.1\r\nHost: example.org\r\n\r\n";
    for (suffix, valid) in [
        ("", true), (";foo", true), (";foo=bar", true), (";foo=\"a b\"", true),
        (" ; foo = bar", true), (" ", false), (";", false), (";;;=", false),
    ] {
        for (data, last) in [(suffix, ""), ("", suffix)] {
            let wire = format!("A{data}\r\n0123456789\r\n0{last}\r\n\r\n");
            let input = format!("{wire}{next}");
            let (reference, end, strict) = body_by_lines(input.as_bytes()).unwrap();
            assert_eq!(strict, valid, "{wire:?}");
            let (decoded, used, complete) = at_every_division(limits(), &input).unwrap();
            assert!(complete);
            for (body, consumed) in [(reference, end), (decoded, used)] {
                assert_eq!(body, b"0123456789", "{wire:?}");
                assert_eq!(consumed, wire.len(), "{wire:?}");
                assert_eq!(&input[consumed..], next, "{wire:?}");
            }
        }
    }
}

/// What all of `input` at once does to a decoder, which has to be what it does in two pieces and a byte at a time.
fn at_every_division(limits: Limits, input: &str) -> Result<(Vec<u8>, usize, bool), Error> {
    let input = input.as_bytes();
    let once = feed_pieces(limits, [input].into_iter());
    // Split at every position, or for a long input at some and at all of those near its end.
    for at in (0..=input.len()).filter(|at| input.len() < 200 || at % 97 == 0 || at + 60 > input.len()) {
        assert_eq!(once, feed_pieces(limits, [&input[..at], &input[at..]].into_iter()), "at {at}");
    }
    assert_eq!(once, feed_pieces(limits, input.chunks(1)));
    once.map_err(|(e, _)| e)
}

#[test]
fn each_byte_is_taken_or_refused_in_a_trailer_name_and_in_its_value() {
    for b in 0..=255u8 {
        let read = |before: &[u8], after: &[u8]| {
            let body = [before, &[b], after].concat();
            Decoder::new(limits()).feed(&body).map(|used| used == body.len())
        };
        let want = |is_taken: bool| if is_taken { Ok(true) } else { Err(Error::Malformed) };
        // RFC 9110 section 5.6.2, a `tchar`.
        let is_token = b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b);
        assert_eq!(read(b"0\r\nA", b":\r\n\r\n"), want(is_token || b == b':'), "{b:#x} in a name");
        assert_eq!(read(b"0\r\n", b"A:\r\n\r\n"), want(is_token), "{b:#x} first in a name");
        // No control byte but HTAB. (A CR ends the line, and then no LF follows.)
        let is_text = b == b'\t' || (b >= b' ' && b != 0x7f);
        assert_eq!(read(b"0\r\nA:", b".\r\n\r\n"), want(is_text), "{b:#x} in a value");
    }
}

#[test]
fn streamed_responses_are_chunked_or_until_close_and_never_have_a_length() {
    let pieces = || vec![Ok(b"ab".to_vec()), Ok(Vec::new()), Ok(b"c".to_vec())].into_iter();
    let head = |response: &Response| String::from_utf8(response.to_bytes()).unwrap();
    let streamed = Response::streaming(200, pieces());
    assert!(streamed.is_streamed() && streamed.is_chunked());
    assert_eq!(head(&streamed), "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n");
    assert_eq!(streamed.to_head_bytes(), streamed.to_bytes());
    let old = Response::streaming(200, pieces()).header("X-A", "1").unwrap().until_close();
    assert!(!old.is_chunked());
    assert_eq!(head(&old), "HTTP/1.1 200 OK\r\nX-A: 1\r\n\r\n");
    for status in [204, 101] {
        let none = Response::streaming(status, pieces());
        assert!(!none.has_body());
        assert!(!head(&none).contains("Transfer-Encoding") && !head(&none).contains("Content-Length"), "{status}");
    }
    // A caller may not set the framing itself.
    for name in ["Transfer-Encoding", "transfer-encoding"] {
        assert_eq!(Response::new(200).header(name, "chunked"), Err(BadHeader(name.to_string())));
    }
    // Pieces come out in order, once, and an empty one is no chunk.
    let mut out = Vec::new();
    while let Some(Ok(piece)) = streamed.next_piece() {
        out.extend(chunk(&piece));
    }
    out.extend_from_slice(LAST_CHUNK);
    assert_eq!(out, b"2\r\nab\r\n1\r\nc\r\n0\r\n\r\n");
    assert!(streamed.next_piece().is_none());
    assert_eq!(chunk(b"0123456789"), b"a\r\n0123456789\r\n");
    assert!(chunk(&[7; 17]).starts_with(b"11\r\n"));
    // What the writer produces, the decoder reads back.
    assert_eq!(decode(&out, limits()).map(|r| r.0), Ok(b"abc".to_vec()));
    assert!(Response::text(200, "x").next_piece().is_none());
}

#[test]
fn a_streamed_response_of_known_length_has_that_length_and_no_chunks() {
    let pieces = || vec![Ok(b"ab".to_vec()), Ok(b"c".to_vec())].into_iter();
    let head = |response: &Response| String::from_utf8(response.to_bytes()).unwrap();
    let sized = Response::streaming_sized(206, 3, pieces());
    assert!(sized.is_streamed() && !sized.is_chunked() && sized.promised_length() == Some(3));
    let want = "HTTP/1.1 206 Partial Content\r\nContent-Length: 3\r\n\r\n";
    assert_eq!(head(&sized), want);
    // HEAD says the same length; HTTP/1.0 (`until_close`) keeps it and still has no chunks.
    assert_eq!(sized.to_head_bytes(), sized.to_bytes());
    let old = Response::streaming_sized(206, 3, pieces()).until_close();
    assert_eq!((head(&old), old.is_chunked()), (want.to_string(), false));
    // An empty file is a length of 0.
    assert!(head(&Response::streaming_sized(200, 0, std::iter::empty())).contains("Content-Length: 0\r\n"));
    // The caller still cannot set the length itself, and a plain stream has none.
    assert!(Response::streaming_sized(200, 3, pieces()).header("Content-Length", "9").is_err());
    assert_eq!(Response::streaming(200, pieces()).promised_length(), None);
    // The new codes have their phrases.
    for (status, phrase) in [(206, "Partial Content"), (412, "Precondition Failed"), (416, "Range Not Satisfiable"), (429, "Too Many Requests")] {
        assert_eq!(reason(status), phrase);
    }
}

#[test]
fn new_headers_change_the_headers_and_nothing_else() {
    let pieces = || vec![Ok(b"ab".to_vec()), Ok(b"c".to_vec())].into_iter();
    let new = || vec![("B".to_string(), "2".to_string())];
    let text = Response::text(201, "body").header("A", "1").unwrap().with_headers(new()).unwrap();
    assert_eq!(text, Response::text(201, "body").with_headers(Vec::new()).unwrap().header("B", "2").unwrap());
    // Each framing a stream can have stays, for GET and for HEAD: the
    // answer is the one built with the new headers in the first place.
    let framings: [fn(Response) -> Response; 2] = [|r| r, Response::until_close];
    for framing in framings {
        for sized in [false, true] {
            let build = || framing(if sized { Response::streaming_sized(200, 3, pieces()) } else { Response::streaming(200, pieces()) });
            let after = build().header("A", "1").unwrap().with_headers(new()).unwrap();
            let want = build().header("B", "2").unwrap();
            assert_eq!((after.to_bytes(), after.to_head_bytes()), (want.to_bytes(), want.to_head_bytes()));
            assert_eq!((after.is_chunked(), after.promised_length()), (want.is_chunked(), want.promised_length()));
            let got: Vec<Vec<u8>> = std::iter::from_fn(|| after.next_piece()).map(Result::unwrap).collect();
            assert_eq!(got, [b"ab".to_vec(), b"c".to_vec()]);
        }
    }
    let switching = Response::new(101).header("Upgrade", "x").unwrap().switching(|_, _| {});
    assert!(switching.with_headers(new()).unwrap().take_over().is_some());
    // What `header` refuses, this refuses too.
    for name in ["Content-Length", "a b"] {
        let bad = vec![(name.to_string(), "1".to_string())];
        assert_eq!(Response::new(200).with_headers(bad), Err(BadHeader(name.to_string())));
    }
    assert!(Response::new(200).with_headers(vec![("A".to_string(), "1\r\nB: 2".to_string())]).is_err());
}

#[test]
fn a_response_built_again_can_carry_the_takeover_of_another_101() {
    let switching = Response::new(101).switching(|_, _| {});
    let again = Response::new(101).with_takeover_of(&switching);
    assert!(again.is_switching());
    // One takeover, shared: whichever is asked first has it.
    assert!(again.take_over().is_some());
    assert!(switching.take_over().is_none());
    // Only a 101 carries one, and a source without one gives none.
    assert!(!Response::new(200).with_takeover_of(&Response::new(101).switching(|_, _| {})).is_switching());
    assert!(!Response::new(101).with_takeover_of(&Response::new(101)).is_switching());
}

/// Where the body ends is read by `head::read`, which is proved to give one reading or none (`Framing.antt`). Each head
/// here is a way to give a body two readings, or a plain one.
#[test]
fn a_body_has_one_reading_or_the_head_is_refused() {
    let post = |fields: &str| format!("POST / HTTP/1.1\r\nHost: a\r\n{fields}\r\n");
    let framing = |head: &str| match parse(head.as_bytes()) {
        Ok(Parsed::Done(request, _)) => Ok(request.framing().unwrap()),
        Ok(Parsed::Incomplete) => panic!("{head:?} is incomplete"),
        Err(refused) => Err(refused),
    };
    let ok: [(&str, Framing); 8] = [
        ("", Framing::Length(0)),
        ("Content-Length: 5\r\n", Framing::Length(5)),
        ("content-LENGTH:\t5 \r\n", Framing::Length(5)),
        ("Content-Length: 5\r\nContent-Length: 05\r\n", Framing::Length(5)),
        ("Content-Length: 18446744073709551615\r\n", Framing::Length(usize::MAX)),
        ("Transfer-Encoding: chunked\r\n", Framing::Chunked),
        ("TRANSFER-encoding: ChUnKeD\r\n", Framing::Chunked),
        ("X: y\r\nTransfer-Encoding:  chunked\t\r\n", Framing::Chunked),
    ];
    for (fields, want) in ok {
        let head = post(fields);
        assert_eq!(framing(&head), Ok(want), "{head:?}");
    }
    let malformed = [
        "Content-Length: 5\r\nTransfer-Encoding: chunked\r\n",
        "Transfer-Encoding: chunked\r\nContent-Length: 5\r\n",
        "Content-Length: 5\r\nContent-Length: 6\r\n",
        "Content-Length: 6\r\nContent-Length: 5\r\n",
        "Content-Length: 5, 5\r\n",
        "Content-Length: +5\r\n",
        "Content-Length: -5\r\n",
        "Content-Length: 5 5\r\n",
        "Content-Length: 0x5\r\n",
        "Content-Length:\r\n",
        "Content-Length: 18446744073709551616\r\n",
        "Transfer-Encoding: chunked, chunked\r\n",
        "Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n",
        "Transfer-Encoding: chunked,\r\n",
        "Transfer-Encoding:\r\n",
        "Transfer-Encoding : chunked\r\n",
        " Transfer-Encoding: chunked\r\n",
    ];
    for fields in malformed {
        let head = post(fields);
        assert_eq!(framing(&head), Err(Refused::Malformed), "{head:?}");
    }
    for fields in ["Transfer-Encoding: gzip\r\n", "Transfer-Encoding: gzip, chunked\r\n", "Transfer-Encoding: identity\r\n"] {
        let head = post(fields);
        assert_eq!(framing(&head), Err(Refused::Unsupported), "{head:?}");
    }
    assert_eq!(framing("POST / HTTP/1.0\r\nTransfer-Encoding: chunked\r\n\r\n"), Err(Refused::Malformed));
}

/// `../test_root.rs` is the crate's root for the tests under Rattle, and says why. A module that it lacks would lose its
/// tests there without a word, so it has to have those of `lib.rs`, with the same attributes and in the same order.
#[test]
fn the_two_roots_have_the_same_modules() {
    fn code(text: &str) -> Vec<&str> {
        text.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with("//")).collect()
    }
    let lib = include_str!("lib.rs");
    let mut wanted = Vec::new();
    for line in code(lib).into_iter().filter(|l| *l != "#[path = \"head.rs\"]") {
        if let Some((_, name)) = line.trim_end_matches(';').split_once("mod ") {
            wanted.push(format!("#[path = \"src/{name}.rs\"]"));
        }
        wanted.push(line.to_string());
    }
    assert_eq!(code(include_str!("../test_root.rs")), wanted);
    // Rattle refuses `mod head;` alone, since there is a `head.rt` too. rustc would not notice.
    assert!(code(lib).windows(2).any(|l| l == ["#[path = \"head.rs\"]", "mod head;"]), "lib.rs has to name head.rs");
}
