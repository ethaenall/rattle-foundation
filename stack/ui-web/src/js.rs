//! Typed calls into the page's JavaScript, over `script`: call a function by
//! name with JSON arguments, `fetch` a URL, wait on a timer, and read each
//! answer back as an `Answer` instead of raw JSON.
//!
//! Owns: the rule for a function's name (dotted JavaScript identifiers from
//! `globalThis`, nothing else), the snippets these calls send, and decoding
//! an answer's detail. Never absorbs: running the snippet or the channel
//! rules, which stay `script`'s, or handles to live JavaScript objects.
//!
//! The properties it keeps, tested in `tests/js.rs` and in the browser by
//! `test.py`: no name or argument a caller passes can add code to a
//! snippet (names are checked, arguments are written as JSON values, which
//! JavaScript reads as data), and every detail `ui.js` sends decodes to one
//! `Answer` while anything else decodes to none.

use crate::script::{ScriptError, run};
use json::{Value, decode, encode};

/// Why a call was not queued.
#[derive(Debug, PartialEq, Eq)]
pub enum CallError {
    /// Not dotted JavaScript identifiers, such as `fetch` or
    /// `localStorage.getItem`.
    BadName(String),
    Script(ScriptError),
}

impl From<ScriptError> for CallError {
    fn from(error: ScriptError) -> CallError {
        CallError::Script(error)
    }
}

/// What came back on a channel: `channel.send(value)` while the call runs,
/// then its value or why it failed.
#[derive(Clone, Debug, PartialEq)]
pub enum Answer {
    Message(Value),
    Done(Value),
    Failed(String),
}

impl Answer {
    /// Reads the detail of the custom event a channel answered with.
    /// `None` when it is not one that `ui.js` sends.
    pub fn read(detail: &str) -> Option<Answer> {
        let Ok(Value::Object(fields)) = decode(detail) else { return None };
        let [(key, value)] = fields.as_slice() else { return None };
        match (key.as_str(), value) {
            ("message", value) => Some(Answer::Message(value.clone())),
            ("result", value) => Some(Answer::Done(value.clone())),
            ("error", Value::String(why)) => Some(Answer::Failed(why.clone())),
            _ => None,
        }
    }
}

/// Whether `name` is one or more JavaScript identifiers joined by `.`, in
/// ASCII: letters, digits, `_` and `$`, not starting with a digit.
pub fn is_function_name(name: &str) -> bool {
    !name.is_empty()
        && name.split('.').all(|part| {
            let mut chars = part.chars();
            chars.next().is_some_and(|c| c.is_ascii_alphabetic() || c == '_' || c == '$')
                && chars.all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '$')
        })
}

/// The snippet `call` sends.
pub fn call_snippet(function: &str, args: &[Value]) -> Result<String, CallError> {
    if !is_function_name(function) {
        return Err(CallError::BadName(function.to_owned()));
    }
    // Call it on its owner, so `document.getElementById` has its `this`.
    let (owner, last) = match function.rsplit_once('.') {
        Some((owner, last)) => (format!("globalThis.{owner}"), last),
        None => ("globalThis".to_owned(), function),
    };
    // Read as JSON and not as source: there a `__proto__` key would set the
    // object's prototype, where JSON makes it a key like any other.
    let args = encode(&Value::String(encode(&Value::Array(args.to_vec()))));
    Ok(format!("const owner = {owner};\nreturn await owner[{}](...JSON.parse({args}));", encode(&Value::String(last.to_owned()))))
}

/// Calls the page's `function` with `args` once this event is handled. Its
/// value (awaited, if a promise) or its error comes back on `channel` as an
/// `Answer`; a value JSON cannot carry arrives as `null`.
pub fn call(channel: &str, function: &str, args: &[Value]) -> Result<(), CallError> {
    run(channel, &call_snippet(function, args)?)?;
    Ok(())
}

/// The snippet `fetch` sends.
pub fn fetch_snippet(url: &str, method: &str, body: Option<&str>) -> String {
    let init = Value::Object(vec![
        ("method".to_owned(), Value::String(method.to_owned())),
        ("body".to_owned(), body.map_or(Value::Null, |b| Value::String(b.to_owned()))),
    ]);
    format!(
        "const response = await fetch({}, {});\nreturn {{status: response.status, body: await response.text()}};",
        encode(&Value::String(url.to_owned())),
        encode(&init)
    )
}

/// A response `fetch` gave.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Response {
    pub status: u16,
    pub body: String,
}

impl Response {
    /// Reads the value a `fetch` call answered `Done` with.
    pub fn read(value: &Value) -> Option<Response> {
        let status = value.get("status")?.as_f64()?;
        if status.fract() != 0.0 || !(0.0..=999.0).contains(&status) {
            return None;
        }
        Some(Response { status: status as u16, body: value.get("body")?.as_str()?.to_owned() })
    }
}

/// Fetches `url` with `method` and `body`, once this event is handled. The
/// answer is `Done` with a value `Response::read` reads, or `Failed`, as
/// when the network or the page's policy refuses it.
pub fn fetch(channel: &str, url: &str, method: &str, body: Option<&str>) -> Result<(), CallError> {
    run(channel, &fetch_snippet(url, method, body))?;
    Ok(())
}

/// The snippet `ticks` sends.
pub fn ticks_snippet(every_ms: u32, count: u32) -> String {
    format!(
        "for (let i = 1; i <= {count}; i++) {{\n  await new Promise(done => setTimeout(done, {every_ms}));\n  channel.send(i);\n}}\nreturn {count};"
    )
}

/// A page timer that calls back `count` times, `every_ms` apart: each
/// tick arrives on `channel` as `Message(n)`, then `Done(count)`.
pub fn ticks(channel: &str, every_ms: u32, count: u32) -> Result<(), CallError> {
    run(channel, &ticks_snippet(every_ms, count))?;
    Ok(())
}
