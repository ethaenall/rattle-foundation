//! Errors for cloud secret manager clients.
//!
//! Owns: `Error`, which describes input validation, transport, HTTP status,
//! JSON and base64 failures without ever including secret values.

use std::fmt;

/// What went wrong when fetching or validating a secret.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// A secret name, version, project, endpoint or token is empty, contains
    /// control characters, quotes or path traversal segments. Refused before
    /// anything is sent.
    BadInput(&'static str),
    /// The signing date given by the caller does not exist.
    BadDate(&'static str),
    /// A name, endpoint or secret payload exceeds its size limit.
    TooLarge(&'static str),
    /// The cloud service returned a non-2xx HTTP status code.
    Http(u16),
    /// The HTTP client could not complete the exchange.
    Client(&'static str),
    /// The JSON response was malformed or missing the expected secret field.
    Json(&'static str),
    /// The base64 payload could not be decoded.
    Base64(&'static str),
    /// The secret does not have the checksum that came with it.
    Checksum,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::BadInput(w) => write!(f, "bad input: {w}"),
            Error::BadDate(w) => write!(f, "bad date: {w}"),
            Error::TooLarge(w) => write!(f, "too large: {w}"),
            Error::Http(status) => write!(f, "server returned HTTP {status}"),
            Error::Client(w) => write!(f, "client error: {w}"),
            Error::Json(w) => write!(f, "json error: {w}"),
            Error::Base64(w) => write!(f, "base64 error: {w}"),
            Error::Checksum => f.write_str("the secret does not match its checksum"),
        }
    }
}

impl std::error::Error for Error {}
