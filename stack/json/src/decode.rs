//! Reading JSON text into a `Value`.
//!
//! Owns: the grammar of RFC 8259 and the nesting limit.
//! Never absorbs: writing, which is `encode.rs`.

use crate::Value;
use std::collections::BTreeSet;

/// How many keys an object has before its keys are kept in a set.
const KEYS_BEFORE_SET: usize = 16;

/// The deepest nesting of arrays and objects `decode` reads.
pub const MAX_DEPTH: usize = 128;

/// Why the text is not JSON, and the byte offset where that was found.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Refused {
    pub at: usize,
    pub why: &'static str,
}

pub fn decode(text: &str) -> Result<Value, Refused> {
    let mut reader = Reader { text, bytes: text.as_bytes(), at: 0 };
    let value = reader.value(0)?;
    reader.space();
    if reader.at != reader.bytes.len() {
        return reader.refuse("text after the value");
    }
    Ok(value)
}

struct Reader<'a> {
    text: &'a str,
    bytes: &'a [u8],
    at: usize,
}

impl Reader<'_> {
    fn refuse<T>(&self, why: &'static str) -> Result<T, Refused> {
        Err(Refused { at: self.at, why })
    }

    fn peek(&self) -> Option<u8> {
        self.bytes.get(self.at).copied()
    }

    fn space(&mut self) {
        while matches!(self.peek(), Some(b' ' | b'\t' | b'\n' | b'\r')) {
            self.at += 1;
        }
    }

    fn eat(&mut self, word: &[u8]) -> bool {
        if self.bytes[self.at..].starts_with(word) {
            self.at += word.len();
            true
        } else {
            false
        }
    }

    fn value(&mut self, depth: usize) -> Result<Value, Refused> {
        self.space();
        match self.peek() {
            Some(b'n') if self.eat(b"null") => Ok(Value::Null),
            Some(b't') if self.eat(b"true") => Ok(Value::Bool(true)),
            Some(b'f') if self.eat(b"false") => Ok(Value::Bool(false)),
            Some(b'"') => Ok(Value::String(self.string()?)),
            Some(b'-' | b'0'..=b'9') => self.number(),
            Some(b'[') | Some(b'{') if depth == MAX_DEPTH => self.refuse("nested too deep"),
            Some(b'[') => self.array(depth + 1),
            Some(b'{') => self.object(depth + 1),
            None => self.refuse("no value"),
            _ => self.refuse("not a value"),
        }
    }

    fn array(&mut self, depth: usize) -> Result<Value, Refused> {
        self.at += 1;
        let mut items = Vec::new();
        self.space();
        if self.eat(b"]") {
            return Ok(Value::Array(items));
        }
        loop {
            items.push(self.value(depth)?);
            self.space();
            if self.eat(b"]") {
                return Ok(Value::Array(items));
            }
            if !self.eat(b",") {
                return self.refuse("expected , or ]");
            }
        }
    }

    fn object(&mut self, depth: usize) -> Result<Value, Refused> {
        self.at += 1;
        let mut entries: Vec<(String, Value)> = Vec::new();
        // Past a few keys, a set tells a repeated key at once: looking through
        // all the keys before it makes the time grow with the square of their
        // number, and a megabyte of short keys then takes many seconds.
        // The set is ordered and not hashed: with a hash that starts from a fixed
        // value, as a build with Rattle has, the keys could be chosen to collide.
        let mut seen: Option<BTreeSet<String>> = None;
        self.space();
        if self.eat(b"}") {
            return Ok(Value::Object(entries));
        }
        loop {
            self.space();
            if self.peek() != Some(b'"') {
                return self.refuse("expected a key");
            }
            let key_at = self.at;
            let key = self.string()?;
            let repeated = match &mut seen {
                Some(set) => !set.insert(key.clone()),
                None => entries.iter().any(|(k, _)| *k == key),
            };
            if repeated {
                return Err(Refused { at: key_at, why: "repeated key" });
            }
            self.space();
            if !self.eat(b":") {
                return self.refuse("expected :");
            }
            let value = self.value(depth)?;
            entries.push((key, value));
            if seen.is_none() && entries.len() >= KEYS_BEFORE_SET {
                seen = Some(entries.iter().map(|(k, _)| k.clone()).collect());
            }
            self.space();
            if self.eat(b"}") {
                return Ok(Value::Object(entries));
            }
            if !self.eat(b",") {
                return self.refuse("expected , or }");
            }
        }
    }

    fn number(&mut self) -> Result<Value, Refused> {
        let start = self.at;
        self.eat(b"-");
        let digits = |r: &mut Self| {
            let from = r.at;
            while matches!(r.peek(), Some(b'0'..=b'9')) {
                r.at += 1;
            }
            r.at - from
        };
        let int_start = self.at;
        match digits(self) {
            0 => return self.refuse("expected a digit"),
            n if n > 1 && self.bytes[int_start] == b'0' => {
                return Err(Refused { at: int_start, why: "leading zero" })
            }
            _ => {}
        }
        if self.eat(b".") && digits(self) == 0 {
            return self.refuse("expected a digit after .");
        }
        if matches!(self.peek(), Some(b'e' | b'E')) {
            self.at += 1;
            if matches!(self.peek(), Some(b'+' | b'-')) {
                self.at += 1;
            }
            if digits(self) == 0 {
                return self.refuse("expected a digit in the exponent");
            }
        }
        // Most numbers are short integers. Up to 15 digits fit an f64 exactly,
        // and -0 keeps its sign.
        let digits = &self.bytes[int_start..self.at];
        if digits.len() <= 15 && digits.iter().all(u8::is_ascii_digit) {
            let n = digits.iter().fold(0u64, |n, &d| n * 10 + u64::from(d - b'0')) as f64;
            return Ok(Value::Number(if int_start > start { -n } else { n }));
        }
        // The grammar above is a subset of what Rust's float parser takes.
        let n: f64 = self.text[start..self.at].parse().expect("checked above");
        if !n.is_finite() {
            return Err(Refused { at: start, why: "number too large" });
        }
        Ok(Value::Number(n))
    }

    fn string(&mut self) -> Result<String, Refused> {
        self.at += 1;
        let mut out = String::new();
        loop {
            let Some(b) = self.peek() else { return self.refuse("unclosed string") };
            match b {
                b'"' => {
                    self.at += 1;
                    return Ok(out);
                }
                b'\\' => {
                    self.at += 1;
                    out.push(self.escape()?);
                }
                0..=0x1f => return self.refuse("control character in string"),
                _ => {
                    // Copy a run at once. Only ASCII bytes can stop it, so
                    // both ends are UTF-8 boundaries in the original &str.
                    let start = self.at;
                    self.at += 1;
                    while let Some(next) = self.peek() {
                        if matches!(next, b'"' | b'\\' | 0..=0x1f) {
                            break;
                        }
                        self.at += 1;
                    }
                    out.push_str(&self.text[start..self.at]);
                }
            }
        }
    }

    fn escape(&mut self) -> Result<char, Refused> {
        let Some(b) = self.peek() else { return self.refuse("unclosed escape") };
        self.at += 1;
        Ok(match b {
            b'"' => '"',
            b'\\' => '\\',
            b'/' => '/',
            b'b' => '\u{8}',
            b'f' => '\u{c}',
            b'n' => '\n',
            b'r' => '\r',
            b't' => '\t',
            b'u' => {
                let high = self.hex4()?;
                if (0xdc00..0xe000).contains(&high) {
                    return self.refuse("lone low surrogate");
                }
                if !(0xd800..0xdc00).contains(&high) {
                    return Ok(char::from_u32(high).expect("not a surrogate"));
                }
                if !self.eat(b"\\u") {
                    return self.refuse("lone high surrogate");
                }
                let low = self.hex4()?;
                if !(0xdc00..0xe000).contains(&low) {
                    return self.refuse("lone high surrogate");
                }
                char::from_u32(0x10000 + ((high - 0xd800) << 10) + (low - 0xdc00)).expect("pair")
            }
            _ => return self.refuse("unknown escape"),
        })
    }

    fn hex4(&mut self) -> Result<u32, Refused> {
        let Some(hex) = self.bytes.get(self.at..self.at + 4) else {
            return self.refuse("short \\u escape");
        };
        if !hex.iter().all(u8::is_ascii_hexdigit) {
            return self.refuse("bad \\u escape");
        }
        self.at += 4;
        Ok(u32::from_str_radix(std::str::from_utf8(hex).expect("hex"), 16).expect("hex"))
    }
}
