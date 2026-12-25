// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Access tokens: where they come from, and how long one is used.

use crate::{decode, Error};
use client::request::Request;
use client::Options;
use json::Value;
use std::fmt;
use std::sync::{Mutex, MutexGuard, PoisonError, TryLockError};
use std::time::{Duration, Instant};

/// A token with less time left than this is replaced. The metadata server gives out the same token until it has five
/// minutes left, so asking earlier would bring nothing new.
pub const RENEW: Duration = Duration::from_secs(4 * 60);

/// After a renewal has failed, the old token is used this long before the source is asked again.
pub const RETRY: Duration = Duration::from_secs(5);

/// The longest token that is taken.
const MAX_TOKEN: usize = 16 * 1024;

const METADATA: &str = "http://metadata.google.internal";
const PATH: &str = "/computeMetadata/v1/instance/service-accounts/default/token";

/// An access token. Whoever has it can use the account until it ends, so `Debug` does not show it.
#[derive(Clone, PartialEq, Eq)]
pub struct Token(String);

impl Token {
    /// Refuses what could not stand in a header.
    pub fn new(text: &str) -> Result<Token, Error> {
        if (1..=MAX_TOKEN).contains(&text.len()) && text.bytes().all(|b| b.is_ascii_graphic()) {
            Ok(Token(text.to_string()))
        } else {
            Err(Error::NoToken("it is empty, too long or has characters that no token has".into()))
        }
    }

    /// The value of `Authorization`, for a request to a service of the cloud. It holds the token.
    pub fn header(&self) -> String {
        format!("Bearer {}", self.0)
    }
}

impl fmt::Debug for Token {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Token(hidden)")
    }
}

type Source = Box<dyn Fn() -> Result<(Token, Duration), Error> + Send + Sync>;

/// The last token.
struct Held {
    token: Token,
    end: Instant,
    /// Set when a renewal has failed: the source is not asked before.
    not_before: Option<Instant>,
}

/// The account's current token.
pub struct Tokens {
    source: Source,
    current: Mutex<Option<Held>>,
    /// Held by the one caller that asks the source.
    asking: Mutex<()>,
}

impl Tokens {
    /// From a function that gets a new token and says how long it lasts.
    pub fn new(source: impl Fn() -> Result<(Token, Duration), Error> + Send + Sync + 'static) -> Tokens {
        Tokens { source: Box::new(source), current: Mutex::new(None), asking: Mutex::new(()) }
    }

    /// One token that the caller got, such as from `gcloud auth print-access-token`. It is not renewed.
    pub fn fixed(token: Token) -> Tokens {
        Tokens::new(move || Ok((token.clone(), Duration::from_secs(3600))))
    }

    /// Of the service account that this machine, container or function of Google Cloud runs as. Its metadata server
    /// gives them out, over a plain connection that does not leave the host.
    pub fn of_this_machine() -> Tokens {
        Tokens::from_metadata(METADATA)
    }

    /// The same from another address, such as the emulator of a metadata server.
    pub fn from_metadata(address: &str) -> Tokens {
        let url = format!("{address}{PATH}");
        Tokens::new(move || ask(&url))
    }

    /// The token to use now. If it cannot be renewed, the old one is given until it ends. One caller at a time asks
    /// the source; the others get the old token meanwhile, and wait only if there is none.
    pub fn get(&self) -> Result<Token, Error> {
        if let Some(token) = self.good() {
            return Ok(token);
        }
        let _asking = match self.asking.try_lock() {
            Ok(asking) => asking,
            Err(TryLockError::Poisoned(poisoned)) => poisoned.into_inner(),
            Err(TryLockError::WouldBlock) => {
                if let Some(held) = self.current().as_ref().filter(|held| held.end > Instant::now()) {
                    return Ok(held.token.clone());
                }
                self.asking.lock().unwrap_or_else(PoisonError::into_inner)
            }
        };
        // Whoever had the lock before may have brought one.
        if let Some(token) = self.good() {
            return Ok(token);
        }
        let asked = Instant::now();
        match (self.source)() {
            Ok((token, lasts)) => {
                // A time that the clock cannot hold is as good as none: the next call fetches again.
                *self.current() = asked.checked_add(lasts).map(|end| Held { token: token.clone(), end, not_before: None });
                Ok(token)
            }
            Err(error) => {
                let now = Instant::now();
                let mut current = self.current();
                match current.as_mut().filter(|held| held.end > now) {
                    Some(held) => {
                        held.not_before = now.checked_add(RETRY);
                        Ok(held.token.clone())
                    }
                    None => Err(error),
                }
            }
        }
    }

    /// The held token, if it needs no renewal now.
    fn good(&self) -> Option<Token> {
        let current = self.current();
        let held = current.as_ref()?;
        let now = Instant::now();
        let left = held.end.saturating_duration_since(now);
        (left >= RENEW || (!left.is_zero() && held.not_before.is_some_and(|at| now < at))).then(|| held.token.clone())
    }

    /// Never held while the source is asked. A panic leaves the old token or none.
    fn current(&self) -> MutexGuard<'_, Option<Held>> {
        self.current.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Forgets `refused`, unless another thread has replaced it already. It can end early: the account's keys were
    /// changed, or the machine slept and its clock with it.
    pub fn forget(&self, refused: &Token) {
        let mut current = self.current();
        if current.as_ref().is_some_and(|held| &held.token == refused) {
            *current = None;
        }
    }
}

impl fmt::Debug for Tokens {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("Tokens(hidden)")
    }
}

fn ask(url: &str) -> Result<(Token, Duration), Error> {
    let failed = |error: client::Error| Error::NoToken(format!("the metadata server did not answer: {error:?}"));
    let options = Options { timeout: Duration::from_secs(10), max_body: 64 * 1024, ..Options::default() };
    let request = Request::new("GET", url).and_then(|r| r.header("Metadata-Flavor", "Google")).map_err(failed)?;
    let response = client::send(&request, &options).map_err(failed)?;
    if response.status != 200 {
        return Err(Error::NoToken(format!("the metadata server answered {}", response.status)));
    }
    read(&response.body).ok_or_else(|| Error::NoToken("the answer of the metadata server cannot be read".into()))?
}

/// `{"access_token": .., "expires_in": SECONDS, "token_type": "Bearer"}`
fn read(body: &[u8]) -> Option<Result<(Token, Duration), Error>> {
    let answer = decode(body).ok()?;
    let text = |name: &str| answer.get(name).and_then(Value::as_str);
    if !text("token_type")?.eq_ignore_ascii_case("bearer") {
        return None;
    }
    let lasts = Duration::try_from_secs_f64(answer.get("expires_in")?.as_f64()?).ok()?;
    Some(Token::new(text("access_token")?).map(|token| (token, lasts)))
}
