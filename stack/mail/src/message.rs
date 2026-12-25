//! A message builder for e-mail (RFC 5322, with MIME per RFC 2045-2047).
//! Pure code, no I/O: it writes the bytes of a message; sending them is
//! `smtp`.
//!
//! Owns: `Message`, `Attachment`, `build`. Never absorbs: the encodings
//! (`encoding`), the SMTP conversation (`smtp`).
//!
//! The properties kept, tested in `tests.rs`:
//! - A header value containing CR, LF or NUL is refused, never folded
//!   into a new header (header injection); an attachment's `filename`
//!   and `content_type` are checked the same way, and `"` and `\` in a
//!   filename are escaped for the quoted-string;
//! - Non-ASCII header values are written as encoded-words (RFC 2047);
//!   in an address value only the display name is encoded, never the
//!   addr-spec: a value whose addr-spec is not ASCII is refused
//!   (`Error::NonAsciiAddrSpec`), because an encoded-word must not
//!   appear in an addr-spec (RFC 2047 section 5). A quoted display name is
//!   encoded without its quotes and escapes, which are not part of the name;
//! - An address value is one address: a comma, or an open quote, comment or
//!   group, which would add or swallow a recipient, is refused;
//! - No line of the output exceeds 998 bytes (RFC 5322 section 2.1.1);
//!   a line that cannot fit is refused with `Error::LineTooLong`. A header
//!   with an encoded-word is folded to lines of 76 characters (RFC 2047
//!   section 2), as far as its spaces allow;
//! - Text parts are quoted-printable (line breaks in the text become
//!   CRLF line breaks), attachments are base64 wrapped at 76 characters
//!   (RFC 2045);
//! - `To` and `Cc` are each written as one header field with all the
//!   recipients, comma-separated;
//! - A text and an HTML part become `multipart/alternative`; attachments
//!   add a `multipart/mixed` around them;
//! - The boundary does not appear in any part's content; it is found
//!   with a single scan per part, so a hostile attachment cannot make
//!   the search quadratic.

use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};
use crate::encoding::{base64_wrapped, encoded_word, quoted_printable};

/// The longest line RFC 5322 section 2.1.1 allows, excluding CRLF.
pub const MAX_LINE: usize = 998;

/// The longest line of a header with an encoded-word in it, excluding CRLF
/// (RFC 2047 section 2). A space and the longest encoded-word just fit.
const MAX_ENCODED_LINE: usize = 76;

/// One attachment: a file named `filename`, of type `content_type`
/// (for example `application/pdf`), with its raw `data`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Attachment {
    pub filename: String,
    pub content_type: String,
    pub data: Vec<u8>,
}

/// A message to send. The caller gives every header value; `build`
/// checks them and writes the MIME structure.
#[derive(Clone, Debug, Default)]
pub struct Message {
    /// The `From` header: an address, optionally with a display name
    /// (`"Alice" <alice@example.com>`).
    pub from: String,
    /// The addresses of the `To` header, one each; `build` writes them
    /// as one comma-separated field.
    pub to: Vec<String>,
    /// The addresses of the `Cc` header, one each; `build` writes them
    /// as one comma-separated field.
    pub cc: Vec<String>,
    /// The `Subject` header. Non-ASCII text is written as an
    /// encoded-word.
    pub subject: String,
    /// The `Date` header, in the format RFC 5322 section 3.3 gives
    /// (for example `Mon, 01 Jan 2024 12:00:00 +0000`). Given by the
    /// caller; this crate does not read the clock.
    pub date: String,
    /// The `Message-ID` header. When `None`, `build` makes one from the
    /// `From` address.
    pub message_id: Option<String>,
    /// The plain-text part. When `None` and there is no HTML part,
    /// `build` refuses the message.
    pub text: Option<String>,
    /// The HTML part. When both `text` and `html` are set, they become
    /// a `multipart/alternative`.
    pub html: Option<String>,
    /// Files to attach, each as base64.
    pub attachments: Vec<Attachment>,
}

/// Why a message could not be built.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// A value contains CR, LF or NUL: it is refused, never folded into
    /// a new header. An attachment's `content_type` also refuses `"` and
    /// `\`, which would break the header's syntax (it is written as an
    /// unquoted token).
    HeaderInjection(&'static str),
    /// A header value is empty where one is required.
    Empty(&'static str),
    /// No text and no HTML part: there is nothing to say.
    NoBody,
    /// A line of the output would exceed 998 bytes, and could not be
    /// folded.
    LineTooLong,
    /// The addr-spec of an address is not ASCII: an encoded-word must
    /// not appear in an addr-spec (RFC 2047 section 5) and this crate
    /// does not send SMTPUTF8, so the address cannot be written.
    NonAsciiAddrSpec(&'static str),
    /// The value isn't one address: outside quotes and comments it has a
    /// comma, a semicolon or a colon, or one of these or a bracket is left
    /// open. A group of nobody, `undisclosed-recipients:;`, is taken.
    /// With other recipients around it a reader would see one more, or one
    /// less, than the message is sent to. A name with a comma needs quotes:
    /// `"Doe, Jane" <jane@example.com>`.
    NotOneAddress(&'static str),
    /// `Date` or `Message-ID` is not ASCII: both have a fixed syntax
    /// (RFC 5322 sections 3.3 and 3.6.4) where an encoded-word cannot go.
    NonAscii(&'static str),
}

impl Message {
    /// Writes the message as RFC 5322 bytes, with CRLF line endings.
    pub fn build(&self) -> Result<Vec<u8>, Error> {
        // The attachment fields are written into MIME headers inside
        // quoted strings or as an unquoted token; check them before
        // anything is written.
        for attachment in &self.attachments {
            check_attachment_field("attachment filename", &attachment.filename, false)?;
            check_attachment_field("attachment content type", &attachment.content_type, true)?;
        }

        let mut out = String::new();
        check_header_value("From", &self.from)?;
        push_line(&mut out, "From", &encode_address("From", &self.from)?)?;
        // One `To` field with all the recipients, comma-separated
        // (RFC 5322 section 3.6 allows the field once).
        if !self.to.is_empty() {
            let mut recipients = Vec::with_capacity(self.to.len());
            for to in &self.to {
                check_header_value("To", to)?;
                recipients.push(encode_address("To", to)?);
            }
            push_line(&mut out, "To", &recipients.join(", "))?;
        }
        if !self.cc.is_empty() {
            let mut recipients = Vec::with_capacity(self.cc.len());
            for cc in &self.cc {
                check_header_value("Cc", cc)?;
                recipients.push(encode_address("Cc", cc)?);
            }
            push_line(&mut out, "Cc", &recipients.join(", "))?;
        }
        check_header_value("Subject", &self.subject)?;
        push_line(&mut out, "Subject", &encoded_word(&self.subject))?;
        check_header_value("Date", &self.date)?;
        if !self.date.is_ascii() {
            return Err(Error::NonAscii("Date"));
        }
        push_line(&mut out, "Date", &self.date)?;
        let message_id = self.message_id.clone().unwrap_or_else(|| default_message_id(&self.from));
        check_header_value("Message-ID", &message_id)?;
        if !message_id.is_ascii() {
            return Err(Error::NonAscii("Message-ID"));
        }
        push_line(&mut out, "Message-ID", &message_id)?;
        push_line(&mut out, "MIME-Version", "1.0")?;

        // The body: text and/or HTML, plus attachments.
        let body = self.body()?;
        out.push_str(&body);
        Ok(out.into_bytes())
    }

    /// The body of the message, with its `Content-Type` header.
    fn body(&self) -> Result<String, Error> {
        if self.text.is_none() && self.html.is_none() {
            return Err(Error::NoBody);
        }

        // The text and HTML parts, each as (content-type, quoted-printable body).
        let mut text_parts: Vec<(&str, String)> = Vec::new();
        if let Some(text) = &self.text {
            text_parts.push(("text/plain; charset=utf-8", quoted_printable(text.as_bytes())));
        }
        if let Some(html) = &self.html {
            text_parts.push(("text/html; charset=utf-8", quoted_printable(html.as_bytes())));
        }

        // When there are both, they go in a multipart/alternative.
        let alternative: Option<(String, String)> = if text_parts.len() == 2 {
            let boundary = unique_boundary("=_mail_alt_boundary_=", &text_parts.iter().map(|(_, b)| b.as_bytes()).collect::<Vec<_>>());
            let mut body = String::new();
            let line = format!("Content-Type: multipart/alternative; boundary=\"{boundary}\"\r\n");
            check_line(&line)?;
            body.push_str(&line);
            body.push_str("\r\n");
            for (content_type, content) in &text_parts {
                body.push_str(&format!("--{boundary}\r\n"));
                body.push_str(&format!("Content-Type: {content_type}\r\n"));
                body.push_str("Content-Transfer-Encoding: quoted-printable\r\n\r\n");
                body.push_str(content);
                body.push_str("\r\n");
            }
            body.push_str(&format!("--{boundary}--\r\n"));
            Some(("multipart/alternative".to_string(), body))
        } else {
            None
        };

        // Attachments go in a multipart/mixed around everything else.
        if !self.attachments.is_empty() {
            let all_content: Vec<&[u8]> = self.attachments.iter().map(|a| a.data.as_slice()).collect();
            let boundary = unique_boundary("=_mail_mixed_boundary_=", &all_content);
            let mut body = String::new();
            let line = format!("Content-Type: multipart/mixed; boundary=\"{boundary}\"\r\n");
            check_line(&line)?;
            body.push_str(&line);
            body.push_str("\r\n");
            // The first part: the alternative, or the single text part.
            body.push_str(&format!("--{boundary}\r\n"));
            if let Some((_, alt)) = alternative {
                body.push_str(&alt);
            } else if let Some((content_type, content)) = text_parts.into_iter().next() {
                body.push_str(&format!("Content-Type: {content_type}\r\n"));
                body.push_str("Content-Transfer-Encoding: quoted-printable\r\n\r\n");
                body.push_str(&content);
            }
            // The CRLF immediately before the next boundary delimiter
            // belongs to the delimiter (RFC 2046 section 5.1.1), so the
            // part content ends exactly at `content` or at the end of
            // the alternative body.
            body.push_str("\r\n");
            // Then each attachment as base64, wrapped at 76 characters.
            for attachment in &self.attachments {
                let filename = escape_quoted(&attachment.filename);
                body.push_str(&format!("--{boundary}\r\n"));
                let line = format!("Content-Type: {}; name=\"{filename}\"\r\n", attachment.content_type);
                check_line(&line)?;
                body.push_str(&line);
                body.push_str("Content-Transfer-Encoding: base64\r\n");
                let line = format!("Content-Disposition: attachment; filename=\"{filename}\"\r\n");
                check_line(&line)?;
                body.push_str(&line);
                body.push_str("\r\n");
                body.push_str(&base64_wrapped(&attachment.data));
                body.push_str("\r\n");
            }
            body.push_str(&format!("--{boundary}--\r\n"));
            Ok(body)
        } else if let Some((_, alt)) = alternative {
            Ok(alt)
        } else if let Some((content_type, content)) = text_parts.into_iter().next() {
            Ok(format!("Content-Type: {content_type}\r\nContent-Transfer-Encoding: quoted-printable\r\n\r\n{content}"))
        } else {
            Err(Error::NoBody)
        }
    }
}

/// Refuses CR, LF and NUL in a header value: they could inject a new
/// header.
fn check_header_value(name: &'static str, value: &str) -> Result<(), Error> {
    if value.is_empty() {
        return Err(Error::Empty(name));
    }
    for c in value.chars() {
        if matches!(c, '\r' | '\n' | '\0') {
            return Err(Error::HeaderInjection(name));
        }
    }
    Ok(())
}

/// Refuses CR, LF and NUL in an attachment field: they are written into
/// MIME headers and could inject a new header. The content type is also
/// refused `"` and `\`, because it is written as an unquoted token; a
/// filename may contain them (they are escaped when written).
fn check_attachment_field(name: &'static str, value: &str, unquoted: bool) -> Result<(), Error> {
    for c in value.chars() {
        if matches!(c, '\r' | '\n' | '\0') || (unquoted && matches!(c, '"' | '\\')) {
            return Err(Error::HeaderInjection(name));
        }
    }
    Ok(())
}

/// Escapes `"` and `\` for a MIME quoted-string, so a filename cannot
/// break out of its quotes.
fn escape_quoted(value: &str) -> String {
    let mut out = String::with_capacity(value.len());
    for c in value.chars() {
        if c == '"' || c == '\\' {
            out.push('\\');
        }
        out.push(c);
    }
    out
}

/// Refuses a line longer than 998 bytes, CRLF included (RFC 5322
/// section 2.1.1).
fn check_line(line: &str) -> Result<(), Error> {
    if line.len() > MAX_LINE + 2 {
        return Err(Error::LineTooLong);
    }
    Ok(())
}

/// Writes one header line, `name: value` with CRLF. The value must
/// already have been checked for injection and encoded.
fn push_line(out: &mut String, name: &'static str, value: &str) -> Result<(), Error> {
    let line = format!("{name}: {value}\r\n");
    let limit = if value.contains("=?UTF-8?") { MAX_ENCODED_LINE } else { MAX_LINE };
    if line.len() <= limit + 2 {
        out.push_str(&line);
        return Ok(());
    }
    // A header over the limit is folded (RFC 5322 section 2.2.3): a CRLF in front of a space that is already
    // there, so that unfolding gives the same value. Only a stretch with no space in it can still be too long.
    let folded = fold(&format!("{name}: {value}"));
    if folded.split("\r\n").any(|physical| physical.len() > MAX_LINE) {
        return Err(Error::LineTooLong);
    }
    out.push_str(&folded);
    out.push_str("\r\n");
    Ok(())
}

/// `text` with a fold in front of some of its spaces, so that no line is much over 76 bytes.
fn fold(text: &str) -> String {
    let mut out = String::with_capacity(text.len() + text.len() / 40 * 2);
    let mut width = 0;
    for (i, token) in text.split(' ').enumerate() {
        if i > 0 {
            if width + 1 + token.len() > 76 && !token.is_empty() {
                out.push_str("\r\n");
                width = 0;
            }
            out.push(' ');
            width += 1;
        }
        out.push_str(token);
        width += token.len();
    }
    out
}

/// Encodes one address header value. In `Name <addr>`, only the display
/// name is encoded: an encoded-word must not appear in an addr-spec
/// (RFC 2047 section 5). A value whose addr-spec is not ASCII — a bare
/// address, a malformed angle address, or a non-ASCII address inside
/// the brackets — is refused, never encoded as a whole. Pure ASCII is
/// kept as-is.
fn encode_address(header: &'static str, value: &str) -> Result<String, Error> {
    let written = if value.is_ascii() { value.to_string() } else { encode_phrase(header, value)? };
    if is_one_address(&written) { Ok(written) } else { Err(Error::NotOneAddress(header)) }
}

fn encode_phrase(header: &'static str, value: &str) -> Result<String, Error> {
    match angle_addr_start(value) {
        // `Name <addr>`: encode the display name, keep the addr-spec.
        Some(i) if value[i..].ends_with('>') && value[i..].is_ascii() => {
            let phrase = value[..i].trim();
            if phrase.is_empty() {
                Ok(value[i..].to_string())
            } else if phrase.is_ascii() {
                // Only a space that `trim` took off was outside ASCII. The name is
                // written as it is, and there its quotes are syntax.
                Ok(format!("{phrase} {}", &value[i..]))
            } else {
                Ok(format!("{} {}", encoded_word(&unquoted(phrase)), &value[i..]))
            }
        }
        // Anything else has a non-ASCII addr-spec, which cannot be
        // written as an encoded-word (RFC 2047 section 5).
        _ => Err(Error::NonAsciiAddrSpec(header)),
    }
}

/// The text that the display name `phrase` stands for: a quoted-string
/// without its quotes and escapes (RFC 5322 section 3.2.4), the rest as it is.
/// A reader shows an encoded-word as it decodes, so quotes put inside one
/// would be shown as part of the name. A comment keeps its text, where a quote
/// is an ordinary character.
fn unquoted(phrase: &str) -> String {
    let (mut quoted, mut comments) = (false, 0usize);
    let mut out = String::with_capacity(phrase.len());
    let mut chars = phrase.chars();
    while let Some(c) = chars.next() {
        match c {
            '\\' if quoted => out.extend(chars.next()),
            '\\' if comments > 0 => {
                out.push(c);
                out.extend(chars.next());
            }
            '"' if comments == 0 => quoted = !quoted,
            _ => {
                match c {
                    '(' if !quoted => comments += 1,
                    ')' if !quoted => comments = comments.saturating_sub(1),
                    _ => {}
                }
                out.push(c);
            }
        }
    }
    out
}

/// Whether `value`, as it is written, stays one entry of a list of addresses
/// (RFC 5322 section 3.4).
fn is_one_address(value: &str) -> bool {
    let (mut quoted, mut literal, mut angle, mut comments) = (false, false, false, 0usize);
    let mut chars = value.strip_suffix(":;").unwrap_or(value).chars();
    while let Some(c) = chars.next() {
        match c {
            '\\' if quoted || comments > 0 => {
                if chars.next().is_none() {
                    return false;
                }
            }
            '"' if comments == 0 => quoted = !quoted,
            _ if quoted => {}
            '(' => comments += 1,
            ')' if comments > 0 => comments -= 1,
            _ if comments > 0 => {}
            // The domain of `a@[IPv6:::1]`.
            '[' => literal = true,
            ']' => literal = false,
            ':' if literal => {}
            '<' => angle = true,
            '>' => angle = false,
            ',' | ';' | ':' => return false,
            _ => {}
        }
    }
    !quoted && !literal && !angle && comments == 0
}

/// The index of the `<` that starts the angle address of `value`: the
/// last one outside double quotes, or `None` when there is none.
fn angle_addr_start(value: &str) -> Option<usize> {
    let mut in_quote = false;
    let mut escaped = false;
    let mut start = None;
    for (i, c) in value.char_indices() {
        if escaped {
            escaped = false;
            continue;
        }
        match c {
            '\\' if in_quote => escaped = true,
            '"' => in_quote = !in_quote,
            '<' if !in_quote => start = Some(i),
            _ => {}
        }
    }
    start
}

/// A default Message-ID, `<time.process.count@domain>` with the domain of
/// the From address: different for every message built (RFC 5322 section
/// 3.6.4 asks for a unique one).
fn default_message_id(from: &str) -> String {
    static COUNT: AtomicU64 = AtomicU64::new(0);
    // Extract the addr-spec from `From`: everything inside <...>, or the
    // whole value if there are no angle brackets. The closing `>` is
    // searched after the `<`, so a reversed pair cannot panic the slice.
    let addr = match from.find('<') {
        Some(start) => match from[start + 1..].find('>') {
            Some(end) => &from[start + 1..start + 1 + end],
            None => &from[start + 1..],
        },
        None => from,
    };
    let domain = addr.rsplit_once('@').map_or("localhost", |(_, domain)| domain);
    let time = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.as_nanos());
    let count = COUNT.fetch_add(1, Ordering::Relaxed);
    format!("<{time:x}.{:x}.{count:x}@{domain}>", std::process::id())
}

/// A MIME boundary that does not appear in any of `contents`: the
/// `prefix`, plus one more underscore than the longest run of underscores
/// that directly follows `prefix` in any content (no underscore when
/// `prefix` appears nowhere). Each content is scanned once, so a hostile
/// attachment cannot make the search quadratic.
fn unique_boundary(prefix: &str, contents: &[&[u8]]) -> String {
    let needle = prefix.as_bytes();
    let mut found = false;
    let mut underscores = 0;
    for content in contents {
        let mut i = 0;
        while i + needle.len() <= content.len() {
            if content[i..].starts_with(needle) {
                found = true;
                let mut j = i + needle.len();
                while j < content.len() && content[j] == b'_' {
                    j += 1;
                }
                underscores = underscores.max(j - i - needle.len());
            }
            i += 1;
        }
    }
    let mut boundary = prefix.to_string();
    if found {
        for _ in 0..=underscores {
            boundary.push('_');
        }
    }
    boundary
}
