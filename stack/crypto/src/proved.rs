// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Ties the plain Rust that rustc builds to the Rattle source that the theorems are about.
//!
//! Each proved `.rt` file (`aead/src/NAME.rt`) has contracts, which rustc cannot read. The `.rs` file
//! of the same name holds the same text without them between its marks `BEGIN aead/src/NAME.rt` and
//! `END aead/src/NAME.rt`, and a test in that file calls [`same_text`]. Change the two together.

/// `rt` without what rustc can't read: its header (comments that start `//!`, and blank lines), the
/// dialect and target lines, `ghost` imports, `#[total]` and `#[never_panics]`, loop labels, and each
/// `requires`, `ensures`, `total_if` or `panics_only_if` clause, to the line where its braces close. It also leaves out each
/// `impl Model for` or `impl<C: BlockCipher> Model for` block with its doc comment, and each `ghost NAME: TYPE;`
/// line (the `ghost key` of a trait, or a ghost field of a struct that ends in a comma). When a clause of a trait function closes with `};`, the `;` of the
/// function is put back on the line before, since the clause was what ended it. A `{` that is alone on its
/// line goes back to the line before.
fn without_clauses(rt: &str) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let mut depth = 0i64;
    let mut after_attribute = false;
    for line in rt.lines() {
        let text = line.trim_start();
        let braces = line.matches('{').count() as i64 - line.matches('}').count() as i64;
        if depth > 0 {
            depth += braces;
            if depth == 0 && text.ends_with("};") {
                out.last_mut().unwrap().push(';');
            }
            continue;
        }
        if ["requires ", "ensures ", "total_if ", "panics_only_if "].iter().any(|w| text.starts_with(w)) {
            depth = braces;
            if depth == 0 && text.ends_with("};") {
                out.last_mut().unwrap().push(';');
            }
            continue;
        }
        if text.starts_with("ghost ") && (text.ends_with("};") || text.ends_with("},")) && !text.starts_with("ghost {") {
            after_attribute = true;
            continue;
        }
        if text.starts_with("impl<C: BlockCipher> Model for ") || text.starts_with("impl Model for ") {
            while out.last().is_some_and(|l| l.trim_start().starts_with("///")) {
                out.pop();
            }
            depth = braces;
            after_attribute = true;
            continue;
        }
        if text.starts_with("#![dialect(") || text.starts_with("#![targets(") || text.starts_with("ghost {") {
            // The blank line that follows one of these goes with it.
            after_attribute = true;
            continue;
        }
        if text == "#[total]" || text == "#[never_panics]" || text.starts_with("#[keyed_by(") {
            continue;
        }
        if after_attribute && line.is_empty() {
            after_attribute = false;
            continue;
        }
        after_attribute = false;
        if line.trim() == "{" && !out.is_empty() {
            out.last_mut().unwrap().push_str(" {");
            continue;
        }
        out.push(without_label(line));
    }
    // The header: inner attributes, comments but not doc comments, `ghost` imports, `use` lines and blank lines.
    let is_header = |l: &String| {
        l.starts_with("#![") || (l.starts_with("//") && !l.starts_with("///")) || l.starts_with("ghost {")
            || l.starts_with("use ") || l.trim().is_empty()
    };
    let header = out.iter().take_while(|l| is_header(l)).count();
    out.drain(..header);
    while out.last().is_some_and(|l| l.is_empty()) {
        out.pop();
    }
    out
}

/// `line` without a loop label: `'name: for` is `for`.
fn without_label(line: &str) -> String {
    let mut out = String::new();
    let mut rest = line;
    while let Some(at) = rest.find('\'') {
        let after = &rest[at + 1..];
        let name = after.chars().take_while(|c| c.is_ascii_lowercase() || *c == '_').count();
        let tail = &after[name..];
        let is_label = name > 0 && tail.starts_with(": ") && ["for", "while", "loop"].iter().any(|k| {
            tail[2..].starts_with(k) && !tail[2 + k.len()..].starts_with(|c: char| c.is_alphanumeric() || c == '_')
        });
        if is_label {
            out.push_str(&rest[..at]);
            rest = &tail[2..];
        } else {
            out.push_str(&rest[..at + 1]);
            rest = after;
        }
    }
    out.push_str(rest);
    out
}

/// Checks that the lines of `here` (the text of a `.rs` file) between the marks `BEGIN NAME` and `END NAME`
/// are those of `rt` (the text of `NAME`) without its clauses, and panics with the first line that differs.
pub fn same_text(here: &str, rt: &str, name: &str) {
    let begin = here.lines().position(|l| l.starts_with(&format!("// BEGIN {name}"))).expect("the mark BEGIN");
    let end = here.lines().position(|l| l == format!("// END {name}")).expect("the mark END");
    // The Rust text may be narrower than the Rattle text: `pub(crate)` is read as `pub`, because another crate of the proofs
    // has to see what the umbrella crate keeps to itself.
    let mut between: Vec<String> =
        here.lines().skip(begin + 1).take(end - begin - 1).map(|l| l.replace("pub(crate) ", "pub ")).collect();
    while between.last().is_some_and(|l| l.is_empty()) {
        between.pop();
    }
    let proved = without_clauses(rt);
    for (i, (a, b)) in between.iter().zip(&proved).enumerate() {
        assert_eq!(a, b, "line {} after the mark BEGIN differs from {name}", i + 1);
    }
    assert_eq!(between.len(), proved.len(), "the text between the marks and {name} have different lengths");
}
