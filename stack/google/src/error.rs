// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! What can go wrong. No variant holds a token, a request or the body of an answer.

use std::fmt;

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    /// Refused before anything was sent.
    BadInput(&'static str),
    /// The exchange did not happen or was cut: the network, TLS or the answer's framing.
    Client(client::Error),
    /// The service said no. `code` is the name of its error, such as `PERMISSION_DENIED`.
    Service { status: u16, code: String },
    /// A `2xx` answer that is not what the API says it sends. Whether a write was done is not known.
    Answer(&'static str),
    /// No token could be had. Says why.
    NoToken(String),
    /// The object is larger than `Options::max_body`.
    TooLarge,
    /// The object is not of the generation that the write asked for.
    Changed,
    /// The data that arrived is not the data that is stored, or the answer to a write does not say that the service
    /// stored what was sent.
    Damaged,
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Error::BadInput(what) => write!(f, "bad input: {what}"),
            Error::Client(error) => write!(f, "the request failed: {error:?}"),
            Error::Service { status, code } => write!(f, "Google answered {status} {code}"),
            Error::Answer(what) => write!(f, "unexpected answer: {what}"),
            Error::NoToken(why) => write!(f, "no access token: {why}"),
            Error::TooLarge => f.write_str("the object is too large"),
            Error::Changed => f.write_str("the object was changed in the meantime"),
            Error::Damaged => f.write_str("the object arrived cut or changed"),
        }
    }
}

impl std::error::Error for Error {}
