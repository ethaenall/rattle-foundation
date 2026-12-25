//! Reading a request head: the request line and the headers, up to the
//! blank line.
//!
//! Owns: `parse`, `Request` and the limits on a head.
//! Never absorbs: reading the socket or the body, which is `server`.
//! The properties it keeps, tested in `tests.rs`: a head is accepted only
//! when it is complete and well formed; a head longer than `MAX_HEAD` or
//! with more than `MAX_HEADERS` headers is refused, never cut; a request
//! whose body length is ambiguous (two different `Content-Length`s, a
//! `Content-Length` beside a `Transfer-Encoding`, `Transfer-Encoding` in
//! HTTP/1.0, `chunked` twice or not last) is refused, and a coding other
//! than `chunked` is not supported, so a proxy in front of us and we can
//! never disagree about where the body ends (RFC 9112 section 6.3); an
//! HTTP/1.1 request with no `Host` field, any request with two, and any
//! request whose `Host` value is not a host with an optional port, are
//! refused (RFC 9112 section 3.2). A target in absolute form
//! (`GET http://a/b`) is refused as well, as is `*`: only a path is read, so
//! no `Host` is ever overridden by a target.

use crate::head;

/// What `server` asks before each `parse` of a buffer under `MAX_HEAD`, the first too: whether a blank line lies in
/// the bytes from `from` on. Proved in `head.rt`.
pub use crate::head::blank_line_from;

/// The longest head we read, blank line included.
pub const MAX_HEAD: usize = 16 * 1024;
/// The most headers one request may carry.
pub const MAX_HEADERS: usize = 100;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Request {
    pub method: String,
    /// The path, without the query: always starts with `/`.
    pub path: String,
    /// What came after `?`, if anything.
    pub query: Option<String>,
    /// `(1, 0)` or `(1, 1)`.
    pub version: (u8, u8),
    /// Names as sent; look them up with `header`, which ignores case.
    pub headers: Vec<(String, String)>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refused {
    /// Not a request this crate can read; answer 400.
    Malformed,
    /// The head is longer than `MAX_HEAD` or has too many headers; answer 431.
    TooLarge,
    /// An HTTP version other than 1.0 or 1.1; answer 505.
    Version,
    /// A transfer coding other than `chunked`; answer 501 (RFC 9112 section 6.1).
    Unsupported,
}

/// Where a request's body ends.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Framing {
    /// This many bytes follow the head (0 with no `Content-Length`).
    Length(usize),
    /// The body is chunked: read it with `chunked::Decoder`.
    Chunked,
}

#[derive(Debug, PartialEq, Eq)]
pub enum Parsed {
    /// The head, and how many bytes of the input it took.
    Done(Request, usize),
    /// No blank line yet: read more and call again.
    Incomplete,
}

/// Reads the head at the start of `input`.
///
/// The head is read by `head::read`, which is proved against the grammar of `rattle/examples/http`: what it takes, the
/// grammar reads the same way, and where its body ends (`Framing`) is the one reading that RFC 9112 section 6.3 allows. `parse_by_lines` is the older reader of the same head, line by line. It tells why a head is
/// refused (so every refusal is the one it always was) and is the oracle of the tests; it never makes a request.
pub fn parse(input: &[u8]) -> Result<Parsed, Refused> {
    let end = match head::cut(input, MAX_HEAD) {
        head::Cut::End(end) => end,
        head::Cut::TooLarge => return Err(Refused::TooLarge),
        head::Cut::Wait => return Ok(Parsed::Incomplete),
    };
    let head = std::str::from_utf8(&input[..end - 4]).map_err(|_| Refused::Malformed)?;
    let Some(read) = head::read(&input[..end], MAX_HEADERS) else {
        return match parse_by_lines(input) {
            Err(refused) => Err(refused),
            Ok(_) => Err(Refused::Malformed),
        };
    };
    let target = &head[read.target_start..read.target_end];
    let (path, query) = match target.split_once('?') {
        Some((path, query)) => (path.to_string(), Some(query.to_string())),
        None => (target.to_string(), None),
    };
    let headers = read
        .fields
        .iter()
        .map(|line| (head[line.start..line.name_end].to_string(), head[line.value_start..line.value_end].to_string()))
        .collect();
    let version = (read.major, read.minor);
    let request = Request { method: head[..read.method_end].to_string(), path, query, version, headers };
    // `head::read` has proved that the head has one reading of where its body ends. `Request::framing`, which a server
    // calls later, is proved to give that reading too (`framing/proofs/Agreement.antt`). That the fields were copied right
    // above is not proved, so a head is taken only when the two agree.
    let proved = if read.chunked {
        Framing::Chunked
    } else {
        Framing::Length(usize::try_from(read.length).map_err(|_| Refused::Malformed)?)
    };
    if request.framing()? != proved {
        return Err(Refused::Malformed);
    }
    Ok(Parsed::Done(request, read.used))
}

/// The head read line by line: what `parse` was before `head::read`. See `parse`.
pub(crate) fn parse_by_lines(input: &[u8]) -> Result<Parsed, Refused> {
    let end = match head::cut(input, MAX_HEAD) {
        head::Cut::End(end) => end,
        head::Cut::TooLarge => return Err(Refused::TooLarge),
        head::Cut::Wait => return Ok(Parsed::Incomplete),
    };
    let head = std::str::from_utf8(&input[..end - 4]).map_err(|_| Refused::Malformed)?;
    let mut lines = head.split("\r\n");
    let (method, target, version) = request_line(lines.next().unwrap_or(""))?;
    let mut headers = Vec::new();
    for line in lines {
        if headers.len() == MAX_HEADERS {
            return Err(Refused::TooLarge);
        }
        headers.push(header_line(line)?);
    }
    let (path, query) = match target.split_once('?') {
        Some((path, query)) => (path.to_string(), Some(query.to_string())),
        None => (target.to_string(), None),
    };
    let request = Request { method: method.to_string(), path, query, version, headers };
    request.framing()?;
    request.check_host()?;
    Ok(Parsed::Done(request, end))
}

impl Request {
    /// Whether the connection ends after this request: it is HTTP/1.0 (we
    /// never keep those) or some `Connection` field lists `close`, in any
    /// case, among others (RFC 9110 section 7.6.1).
    pub fn wants_close(&self) -> bool {
        self.version == (1, 0)
            || self.headers.iter().any(|(name, value)| {
                name.eq_ignore_ascii_case("connection")
                    && value.split(',').any(|item| item.trim_matches(|c| c == ' ' || c == '\t').eq_ignore_ascii_case("close"))
            })
    }

    /// Whether the client waits for `100 Continue` before it sends the body:
    /// an HTTP/1.1 request whose `Expect` fields list `100-continue`, in any
    /// case (RFC 9110 section 10.1.1). HTTP/1.0 has no interim answers, so
    /// there the field is ignored, as that section requires.
    pub fn expects_continue(&self) -> bool {
        self.version == (1, 1)
            && self.headers.iter().any(|(name, value)| {
                name.eq_ignore_ascii_case("expect")
                    && value.split(',').any(|item| item.trim_matches(|c| c == ' ' || c == '\t').eq_ignore_ascii_case("100-continue"))
            })
    }

    /// RFC 9112 section 3.2: a server must answer 400 to an HTTP/1.1 request
    /// with no `Host` field, to any request with more than one, and to any
    /// request whose `Host` value is invalid. HTTP/1.0 may leave it out.
    ///
    /// The value is `uri-host [ ":" port ]` (RFC 9110 section 7.2), and may
    /// be empty. Stricter than RFC 3986 section 3.2.2 on purpose, as the
    /// grammar in `rattle/examples/http` is (`Host.antt`): a name is letters,
    /// digits and `- . _ ~`, with no percent escapes and no sub-delimiters,
    /// which fits every DNS name and IPv4 address and leaves out the bytes
    /// (`@ , ; \ %`, blanks) that host confusion attacks rely on. An
    /// IP-literal is `[`, hex digits, `:` and `.`, then `]`; its groups are
    /// not checked, and IPvFuture is refused.
    fn check_host(&self) -> Result<(), Refused> {
        let mut hosts = self.headers.iter().filter(|(n, _)| n.eq_ignore_ascii_case("host"));
        match (hosts.next(), hosts.next()) {
            (None, _) if self.version == (1, 1) => Err(Refused::Malformed),
            (None, _) => Ok(()),
            (Some((_, value)), None) if is_host_value(value.as_bytes()) => Ok(()),
            _ => Err(Refused::Malformed),
        }
    }
}

// ---- proved: framing/src/framing.rt has this text, with contracts, up to the mark at its end
fn codings_of(headers: &[(String, String)]) -> Vec<&[u8]> {
    let mut codings = Vec::new();
    for (name, value) in headers {
        if name.eq_ignore_ascii_case("transfer-encoding") {
            split_into(value.as_bytes(), &mut codings);
        }
    }
    codings
}

fn split_into<'a>(value: &'a [u8], codings: &mut Vec<&'a [u8]>) {
    let mut rest = value;
    let mut i = 0;
    while i < rest.len() {
        if rest[i] == b',' {
            codings.push(trim_item(&rest[..i]));
            rest = &rest[i + 1..];
            i = 0;
        } else {
            i += 1;
        }
    }
    codings.push(trim_item(rest));
}

fn trim_item(mut item: &[u8]) -> &[u8] {
    while let [b' ' | b'\t', rest @ ..] = item {
        item = rest;
    }
    while let [rest @ .., b' ' | b'\t'] = item {
        item = rest;
    }
    item
}

fn all_digits(text: &[u8]) -> bool {
    for &b in text {
        if !b.is_ascii_digit() {
            return false;
        }
    }
    true
}

fn is_chunked(coding: &[u8]) -> bool {
    coding.eq_ignore_ascii_case(b"chunked")
}

fn has_empty(codings: &[&[u8]]) -> bool {
    for c in codings {
        if c.is_empty() {
            return true;
        }
    }
    false
}

fn first_chunked(codings: &[&[u8]]) -> Option<usize> {
    let mut i = 0;
    while i < codings.len() {
        if is_chunked(codings[i]) {
            return Some(i);
        }
        i += 1;
    }
    None
}

impl Request {
    /// The first header named `name`, ignoring case.
    pub fn header(&self, name: &str) -> Option<&str> {
        for (n, v) in &self.headers {
            if n.eq_ignore_ascii_case(name) {
                return Some(v.as_str());
            }
        }
        None
    }

    /// How the body ends (RFC 9112 section 6.3). `Transfer-Encoding` is
    /// taken only as one `chunked` in one field line, outside HTTP/1.0, with no
    /// `Content-Length`; each way to smuggle a second reading is refused.
    pub fn framing(&self) -> Result<Framing, Refused> {
        let codings = codings_of(&self.headers);
        if codings.is_empty() {
            return match self.content_length() {
                Ok(n) => Ok(Framing::Length(n)),
                Err(refused) => Err(refused),
            };
        }
        // Not allowed in HTTP/1.0, and a length beside it is a request that a
        // proxy may read the other way (section 6.1).
        if self.version == (1, 0) || self.header("content-length").is_some() {
            return Err(Refused::Malformed);
        }
        // An empty item, or `chunked` not last (so also `chunked` twice; section 6.3).
        if has_empty(&codings)
            || first_chunked(&codings).is_some_and(|i| i + 1 != codings.len())
        {
            return Err(Refused::Malformed);
        }
        match codings.as_slice() {
            [only] if is_chunked(only) => Ok(Framing::Chunked),
            _ => Err(Refused::Unsupported),
        }
    }

    /// How many body bytes `Content-Length` promises: 0 with none.
    fn content_length(&self) -> Result<usize, Refused> {
        let mut length = None;
        for (name, value) in &self.headers {
            if !name.eq_ignore_ascii_case("content-length") {
                continue;
            }
            if value.is_empty() || !all_digits(value.as_bytes()) {
                return Err(Refused::Malformed);
            }
            let n: usize = value.parse().map_err(|_| Refused::Malformed)?;
            if length.is_some_and(|l| l != n) {
                return Err(Refused::Malformed);
            }
            length = Some(n);
        }
        Ok(length.unwrap_or(0))
    }
}
// ---- end of the proved text

/// RFC 9110 `token` characters, used by methods and header names.
pub(crate) fn is_token(s: &str) -> bool {
    !s.is_empty()
        && s.bytes().all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b))
}

/// Whether `value` is a host with an optional port, `Host = uri-host [ ":" port ]` (RFC 9110 section 7.2), or empty.
/// The reader of HTTP/1.1 holds `Host` to it, and a server has to hold `:authority` of HTTP/2 and HTTP/3 to the same.
pub fn is_host_value(value: &[u8]) -> bool {
    let is_name = |b: &u8| b.is_ascii_alphanumeric() || b"-._~".contains(b);
    let is_address = |b: &u8| b.is_ascii_hexdigit() || *b == b':' || *b == b'.';
    // `[:digits]` or nothing; the port may be empty (`port = *DIGIT`).
    let is_port_part = |rest: &[u8]| rest.is_empty() || (rest[0] == b':' && rest[1..].iter().all(u8::is_ascii_digit));
    match value.first() {
        None => true,
        Some(b'[') => {
            let inner = value[1..].iter().take_while(|b| is_address(b)).count();
            inner > 0 && value.get(inner + 1) == Some(&b']') && is_port_part(&value[inner + 2..])
        }
        Some(_) => is_port_part(&value[value.iter().take_while(|b| is_name(b)).count()..]),
    }
}

fn request_line(line: &str) -> Result<(&str, &str, (u8, u8)), Refused> {
    let mut parts = line.split(' ');
    let (Some(method), Some(target), Some(version), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err(Refused::Malformed);
    };
    // The target is visible ASCII (RFC 3986), as the grammar has it: no byte from 0x7f up.
    if !is_token(method) || !target.starts_with('/') || target.bytes().any(|b| b <= b' ' || b >= 0x7f) {
        return Err(Refused::Malformed);
    }
    let version = match version {
        "HTTP/1.1" => (1, 1),
        "HTTP/1.0" => (1, 0),
        v if v.starts_with("HTTP/") => return Err(Refused::Version),
        _ => return Err(Refused::Malformed),
    };
    Ok((method, target, version))
}

fn header_line(line: &str) -> Result<(String, String), Refused> {
    // A name with no colon, or a line folded onto the last one (it starts
    // with a space), is refused: RFC 9112 section 5.2.
    let (name, value) = line.split_once(':').ok_or(Refused::Malformed)?;
    if !is_token(name) {
        return Err(Refused::Malformed);
    }
    let value = value.trim_matches(|c| c == ' ' || c == '\t');
    if value.bytes().any(|b| (b < b' ' && b != b'\t') || b == 0x7f) {
        return Err(Refused::Malformed);
    }
    Ok((name.to_string(), value.to_string()))
}

/// The tests that tie the text above, between its two marks, and the types that it uses to the proved ones:
/// `framing/src/framing.rt` without its contracts. Not in `mod tests`, for the reason that `head::proved` gives.
#[cfg(test)]
mod proved {
    use crate::head::proved::without_clauses;

    #[test]
    fn text_is_that_of_framing_rt() {
        // Compare the marked live lines with the proved text after removing clauses. This catches accidental drift.
        let here = include_str!("request.rs");
        let begin = here.lines().position(|l| l.starts_with("// ---- proved: ")).expect("the first mark");
        let end = here.lines().position(|l| l == "// ---- end of the proved text").expect("the mark at the end");
        let live: Vec<&str> = here.lines().skip(begin + 1).take(end - begin - 1).collect();
        let rt = include_str!("../framing/src/framing.rt");
        let first = rt.find("#[total]\nfn codings_of(").expect("the first function");
        // Before it stand only the three types, which the other test compares, and an import for the contracts.
        let (mut types, mut in_type, mut others) = (0, false, Vec::new());
        for line in rt[..first].lines().filter(|l| !l.is_empty() && !l.starts_with("//!")) {
            if line.starts_with("#[derive(") {
                types += 1;
                in_type = true;
            }
            if !in_type {
                others.push(line);
            }
            in_type &= line != "}";
        }
        assert_eq!((types, others), (3, vec!["ghost { from std.List use map };"]), "code that is not compared");
        let proved = without_clauses(&rt[first..]);
        for (i, (a, b)) in live.iter().zip(&proved).enumerate() {
            assert_eq!(a, b, "line {} after the first mark differs from framing/src/framing.rt", i + 1);
        }
        assert_eq!(live.len(), proved.len(), "request.rs and framing/src/framing.rt have different lengths");
    }

    #[test]
    fn types_are_those_of_framing_rt() {
        // A type, from the line before its name, which has what it derives, to the brace that ends it, without comments.
        let item = |text: &str, name: &str| -> Vec<String> {
            let at = text.lines().position(|l| l == format!("{name} {{")).unwrap_or_else(|| panic!("no {name:?}"));
            let lines = text.lines().skip(at - 1).take_while(|l| *l != "}");
            lines.filter(|l| !l.trim_start().starts_with("//")).map(String::from).collect()
        };
        for name in ["pub struct Request", "pub enum Refused", "pub enum Framing"] {
            let live = item(include_str!("request.rs"), name);
            assert!(live[0].starts_with("#[derive(") && live.len() > 2, "{name} derives and has parts");
            assert_eq!(live, item(include_str!("../framing/src/framing.rt"), name));
        }
    }
}
