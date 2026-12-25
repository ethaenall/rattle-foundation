// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! The client side of the OAuth 2.0 device authorization grant (RFC 8628), as
//! GitHub and others offer it to programs with no browser of their own. The
//! program shows a short code, the person types it at the provider, and the
//! program asks until the answer is there. Pure: no network, no clock.
//!
//! Owns: the two request bodies and the reading of the two answers, with the
//! wait that `slow_down` asks for.
//! Never absorbs: the requests, the waiting itself and the storage of tokens.
//!
//! The device code is a secret: `DeviceCode` has no readable `Debug`. The user
//! code and the address are shown to a person, often in a terminal, so an
//! answer with a control character in them, or an address that is not
//! `https://`, is refused.

use crate::oauth::{
    MAX_BODY, MAX_EXPIRES, OAuthError, ReadRefused, Refused, Token, check_value, encode_form, parse_error_response,
    parse_token_response, percent_encode,
};
use json::Value;

/// The `grant_type` of a poll (RFC 8628 section 3.4).
pub const GRANT_TYPE: &str = "urn:ietf:params:oauth:grant-type:device_code";
/// The seconds between two polls when the server names none (section 3.2).
pub const DEFAULT_INTERVAL: u64 = 5;
/// The seconds that each `slow_down` adds (section 3.5).
pub const SLOW_DOWN: u64 = 5;
/// The longest user code or address taken, in bytes.
pub const MAX_SHOWN: usize = 512;

/// What the server gave for one sign-in.
pub struct DeviceCode {
    device_code: String,
    /// The code that the person types.
    pub user_code: String,
    /// The `https://` address where they type it.
    pub verification_uri: String,
    /// The seconds until both codes stop working.
    pub expires_in: u64,
    /// The seconds to wait before each poll.
    pub interval: u64,
}

impl std::fmt::Debug for DeviceCode {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "DeviceCode {{ user_code: {:?}, expires_in: {} }}", self.user_code, self.expires_in)
    }
}

/// What one poll said.
#[derive(Debug)]
pub enum Poll {
    /// The person agreed.
    Token(Token),
    /// Not yet. Wait `interval` seconds and ask again.
    Wait { interval: u64 },
    /// The person said no.
    Denied,
    /// The codes are too old: start again.
    Expired,
    /// Anything else, such as a wrong client id. Asking again won't help.
    Failed(OAuthError),
}

/// The body of the request for a device code, to be sent as
/// `application/x-www-form-urlencoded` with `Accept: application/json`
/// (GitHub answers with a form otherwise).
pub fn start_body(client_id: &str, scope: Option<&str>) -> Result<String, Refused> {
    check_value(client_id)?;
    let mut params: Vec<(&str, String)> = vec![("client_id", percent_encode(client_id))];
    if let Some(scope) = scope {
        check_value(scope)?;
        params.push(("scope", percent_encode(scope)));
    }
    Ok(encode_form(&params))
}

fn number(value: &Value, name: &str) -> Result<Option<u64>, ReadRefused> {
    match value.get(name) {
        None => Ok(None),
        Some(Value::Number(n)) if *n >= 0.0 && n.fract() == 0.0 && *n <= MAX_EXPIRES as f64 => Ok(Some(*n as u64)),
        Some(_) => Err(ReadRefused::Member),
    }
}

fn shown(value: &Value, name: &str) -> Result<String, ReadRefused> {
    match value.get(name) {
        Some(Value::String(s)) if !s.is_empty() && s.len() <= MAX_SHOWN && s.bytes().all(|b| b.is_ascii_graphic()) => {
            Ok(s.clone())
        }
        _ => Err(ReadRefused::Member),
    }
}

fn object(body: &str) -> Result<Value, ReadRefused> {
    if body.len() > MAX_BODY {
        return Err(ReadRefused::TooLong);
    }
    let value = json::decode(body).map_err(|_| ReadRefused::Json)?;
    match value {
        Value::Object(_) => Ok(value),
        _ => Err(ReadRefused::Json),
    }
}

/// The answer to `start_body`. An answer that names an error is
/// `ReadRefused::Member`: read it with `oauth::parse_error_response`.
pub fn parse_start(body: &str) -> Result<DeviceCode, ReadRefused> {
    let value = object(body)?;
    let verification_uri = shown(&value, "verification_uri")?;
    if !verification_uri.starts_with("https://") {
        return Err(ReadRefused::Member);
    }
    let device_code = match value.get("device_code") {
        Some(Value::String(s)) if !s.is_empty() => s.clone(),
        _ => return Err(ReadRefused::Member),
    };
    Ok(DeviceCode {
        device_code,
        user_code: shown(&value, "user_code")?,
        verification_uri,
        expires_in: number(&value, "expires_in")?.ok_or(ReadRefused::Member)?,
        interval: number(&value, "interval")?.unwrap_or(DEFAULT_INTERVAL).max(1),
    })
}

/// The body of one poll, to the token endpoint. A program on a person's own
/// computer has no secret, and this grant asks for none.
pub fn poll_body(code: &DeviceCode, client_id: &str) -> Result<String, Refused> {
    check_value(client_id)?;
    check_value(&code.device_code)?;
    Ok(encode_form(&[
        ("client_id", percent_encode(client_id)),
        ("device_code", percent_encode(&code.device_code)),
        ("grant_type", percent_encode(GRANT_TYPE)),
    ]))
}

/// The answer to a poll, whatever its status: GitHub sends its errors with
/// 200. `interval` is the wait used before this poll; `Poll::Wait` gives the
/// one to use next, which never gets shorter.
pub fn parse_poll(body: &str, interval: u64) -> Result<Poll, ReadRefused> {
    let value = object(body)?;
    if value.get("error").is_none() {
        return Ok(Poll::Token(parse_token_response(body)?));
    }
    let error = parse_error_response(body)?;
    Ok(match error.error.as_str() {
        "authorization_pending" => Poll::Wait { interval },
        "slow_down" => {
            let asked = number(&value, "interval")?.unwrap_or(0);
            Poll::Wait { interval: asked.max(interval.saturating_add(SLOW_DOWN)) }
        }
        "access_denied" => Poll::Denied,
        "expired_token" => Poll::Expired,
        _ => Poll::Failed(error),
    })
}

#[cfg(test)]
mod tests;
