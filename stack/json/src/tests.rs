//! The properties the crate doc claims, checked here until they are
//! contracts: round trips over generated values, and the RFC 8259 edges.

use crate::{decode, encode, Value, MAX_DEPTH};

/// A small deterministic generator, so a failure reproduces from its seed.
struct Rng(u64);

impl Rng {
    fn below(&mut self, n: u64) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0 % n
    }
}

fn arbitrary(rng: &mut Rng, depth: u32) -> Value {
    let pieces = ["a", "é", "\"", "\\", "\n", "\u{1}", "😀", "/", " ", "\u{7f}", "\u{2028}"];
    let text = |rng: &mut Rng| (0..rng.below(5)).map(|_| pieces[rng.below(pieces.len() as u64) as usize]).collect::<String>();
    match rng.below(if depth == 0 { 4 } else { 6 }) {
        0 => Value::Null,
        1 => Value::Bool(rng.below(2) == 1),
        2 => {
            let numbers = [0.0, -0.0, 1.5, -2.0, 1e300, 5e-324, 0.1, 123456789.0, f64::MAX, -1e-7];
            Value::Number(numbers[rng.below(numbers.len() as u64) as usize] * if rng.below(2) == 0 { 1.0 } else { 0.5 })
        }
        3 => Value::String(text(rng)),
        4 => Value::Array((0..rng.below(4)).map(|_| arbitrary(rng, depth - 1)).collect()),
        _ => {
            let mut entries: Vec<(String, Value)> = Vec::new();
            for _ in 0..rng.below(4) {
                let key = text(rng);
                if !entries.iter().any(|(k, _)| *k == key) {
                    entries.push((key, arbitrary(rng, depth - 1)));
                }
            }
            Value::Object(entries)
        }
    }
}

#[test]
fn decode_reads_back_what_encode_wrote() {
    for seed in 1..=500u64 {
        let mut rng = Rng(seed.wrapping_mul(0x9e37_79b9_7f4a_7c15));
        let value = arbitrary(&mut rng, 4);
        let text = encode(&value);
        assert_eq!(decode(&text), Ok(value), "seed {seed}: {text}");
    }
}

#[test]
fn escapes_and_whitespace_are_read() {
    let value = decode(" { \"a\" : [ 1 , -0.5e+2 , true , null ] ,\n\t\"b\\u00e9\\ud83d\\ude00\\/\" : \"x\\ty\" } ").unwrap();
    assert_eq!(
        value,
        Value::Object(vec![
            ("a".into(), Value::Array(vec![Value::Number(1.0), Value::Number(-50.0), Value::Bool(true), Value::Null])),
            ("bé😀/".into(), Value::String("x\ty".into())),
        ])
    );
    assert_eq!(value.get("a").and_then(|a| if let Value::Array(v) = a { v[1].as_f64() } else { None }), Some(-50.0));
    assert_eq!(encode(&Value::String("\u{1}\"".into())), "\"\\u0001\\\"\"");
    // A number with no JSON form is written as null, as JSON.stringify does.
    assert_eq!(encode(&Value::Array(vec![Value::Number(f64::INFINITY), Value::Number(f64::NAN)])), "[null,null]");
}

#[test]
fn whole_numbers_read_and_print_as_the_general_way_does() {
    for (n, text) in [
        (0.0, "0"),
        (-0.0, "-0"),
        (0.5, "0.5"),
        (9007199254740991.0, "9007199254740991"),
        (-9007199254740991.0, "-9007199254740991"),
        (9007199254740992.0, "9007199254740992"),
        (1e21, "1000000000000000000000"),
    ] {
        assert_eq!(encode(&Value::Number(n)), text);
    }
    for digits in [1, 14, 15, 16, 17, 19, 20, 22, 23, 25] {
        for digit in ["1", "9", "9007199254740993"] {
            for sign in ["", "-"] {
                let text = format!("{sign}{}", &digit.repeat(digits)[..digits]);
                let read = decode(&text).unwrap().as_f64().unwrap();
                assert_eq!(read.to_bits(), text.parse::<f64>().unwrap().to_bits(), "{text}");
            }
        }
    }
    assert_eq!(decode("-0").unwrap().as_f64().unwrap().to_bits(), (-0.0f64).to_bits());
}

#[test]
fn string_runs_stop_at_escapes_controls_and_end_of_input() {
    let run = "aé中🙂".repeat(4096);
    let text = format!(r#""{run}\n{run}\"終""#);
    assert_eq!(decode(&text), Ok(Value::String(format!("{run}\n{run}\"終"))));

    let prefix = r#""é\t中🙂"#;
    for control in '\0'..='\u{1f}' {
        let err = decode(&format!("{prefix}{control}end\"")).unwrap_err();
        assert_eq!((err.at, err.why), (prefix.len(), "control character in string"));
    }
    let err = decode(prefix).unwrap_err();
    assert_eq!((err.at, err.why), (prefix.len(), "unclosed string"));
}

#[test]
fn what_is_not_json_is_refused() {
    let bad = [
        "", " ", "[1,]", "{\"a\":1,}", "01", "-", "1.", ".5", "1e", "+1", "[1 2]", "{a:1}",
        "\"\\ud800\"", "\"\\udc00\"", "\"\\ud800\\u0041\"", "\"\\x\"", "\"abc", "\"a\nb\"",
        "nul", "truex", "[1]x", "{\"a\":1,\"a\":2}", "1e400", "NaN", "[", "{\"a\"}",
    ];
    for text in bad {
        assert!(decode(text).is_err(), "{text:?} was accepted as {:?}", decode(text));
    }
    assert_eq!(decode("{\"k\":1,\"k\":2}").unwrap_err().why, "repeated key");
}

#[test]
fn nesting_stops_at_the_limit() {
    let nest = |n: usize| format!("{}{}", "[".repeat(n), "]".repeat(n));
    assert!(decode(&nest(MAX_DEPTH)).is_ok());
    assert_eq!(decode(&nest(MAX_DEPTH + 1)).unwrap_err().why, "nested too deep");
    // Far past the limit is refused, not a stack overflow.
    assert!(decode(&"[".repeat(1_000_000)).is_err());
    let objects = format!("{}1{}", "{\"a\":".repeat(MAX_DEPTH + 1), "}".repeat(MAX_DEPTH + 1));
    assert_eq!(decode(&objects).unwrap_err().why, "nested too deep");
}

/// An object of `n` keys `k0`, `k1`, ... with the value 1, and `extra` after them.
fn object_text(n: usize, extra: &str) -> String {
    let mut text = String::from("{");
    for i in 0..n {
        if i > 0 {
            text.push(',');
        }
        text.push_str(&format!("\"k{i}\":1"));
    }
    text.push_str(extra);
    text.push('}');
    text
}

#[test]
fn a_key_repeated_after_many_keys_is_still_refused() {
    // Before the keys go in a set, and after: the first key, a middle one and the last one come again.
    for n in [3, 15, 16, 17, 100] {
        for again in [0, n / 2, n - 1] {
            let text = object_text(n, &format!(",\"k{again}\":2"));
            let refused = decode(&text).unwrap_err();
            assert_eq!(refused.why, "repeated key", "{n} keys, k{again} again");
        }
        assert!(decode(&object_text(n, &format!(",\"other\":2"))).is_ok());
    }
}

#[test]
fn an_object_of_many_keys_is_read_in_time_that_grows_with_its_size() {
    // 30,000 keys of a thousand bytes each, the same but for the last digits. Looking through all the earlier keys
    // for each new one compares about 450 million pairs of a thousand bytes, which takes many seconds on any
    // machine; a set hashes each key once. (Short keys made the margin one of a few times, which a slow runner ate.)
    let prefix = "k".repeat(1000);
    let mut text = String::from("{");
    for i in 0..30_000 {
        if i > 0 {
            text.push(',');
        }
        text.push_str(&format!("\"{prefix}{i}\":1"));
    }
    text.push('}');
    let start = std::time::Instant::now();
    let value = decode(&text).unwrap();
    assert!(start.elapsed() < std::time::Duration::from_secs(3), "took {:?}", start.elapsed());
    assert!(matches!(&value, Value::Object(entries) if entries.len() == 30_000));
}

/// The keys come from whoever wrote the input. A `HashMap` or `HashSet` made with its default hasher starts from a
/// fixed value in a build with Rattle (rattle/library/std/README.md), so keys that collide can be chosen in advance.
#[test]
fn keys_from_the_input_are_kept_in_no_map_with_a_fixed_hash() {
    for (file, source) in [("decode.rs", include_str!("decode.rs")), ("patch.rs", include_str!("patch.rs"))] {
        for (n, line) in source.lines().enumerate() {
            let code = line.split("//").next().unwrap_or("");
            assert!(!code.contains("HashMap") && !code.contains("HashSet"), "{file}:{}: {line}", n + 1);
        }
    }
}
