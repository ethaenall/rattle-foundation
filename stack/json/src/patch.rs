//! JSON Patch (RFC 6902): a list of operations that change a `Value`.
//!
//! Owns: reading a patch document into operations, and applying a patch
//! atomically — if one operation fails, nothing changes.
//! Never absorbs: naming a value, which is `pointer.rs`.
//!
//! Six operations: `add`, `remove`, `replace`, `move`, `copy`, `test`.
//! The patch is applied to a copy, so a failure leaves the original alone.
//! `apply` also bounds what it builds: a document over `MAX_SIZE` nodes or
//! `MAX_BYTES` bytes of strings and keys, or deeper than `MAX_DEPTH`, is
//! refused, the input first and then whatever an operation puts into it, so
//! a hostile patch cannot fill memory or drive a recursive walk, encode or
//! drop past the stack. The check comes before the value is copied: a value
//! that would not fit is measured where it lies and never cloned. The size
//! is kept as it changes, so an operation costs what it moves and not the
//! whole document. What all operations together may cost is bounded too, by
//! `MAX_WORK`: a short operation can move a large value again and again.

use crate::decode::MAX_DEPTH;
use crate::pointer;
use crate::Value;
use std::collections::BTreeMap;

/// The most nodes `apply` will build in one document.
///
/// Without a bound, `copy` can clone the whole document into its own child
/// on every operation until memory runs out. A node is a value of any kind;
/// the bytes of strings and keys are bounded apart, by `MAX_BYTES`, since
/// one node can hold a megabyte.
pub const MAX_SIZE: usize = 1_000_000;

/// The most bytes of strings and object keys `apply` will build in one
/// document, counted in UTF-8 bytes.
///
/// `MAX_SIZE` counts values and not what they hold, so a 1 MB string
/// copied 10,000 times is 10,000 nodes and still about 10 GB. The same
/// bound applies to a `value` member of a patch and to the input document.
pub const MAX_BYTES: usize = 16 * 1024 * 1024;

/// The most work the operations of one patch may take together.
///
/// The size of the document does not bound the time: `copy` onto a member
/// that is there leaves the document as large as it was, and thousands of
/// such operations fit in a megabyte. One unit is a value measured or
/// copied, 64 bytes of strings and keys that are copied or compared, or 16
/// entries of an object or an array that are searched or shifted. Building
/// the document's own copy and reading the patch's values is not counted:
/// both cost what was sent.
pub const MAX_WORK: usize = 16 * MAX_SIZE;

/// One operation of a JSON Patch.
#[derive(Clone, Debug, PartialEq)]
pub enum Operation {
    /// Add a value at `path`. For an array, inserts at the index (`-` appends).
    /// For an object, adds a new key or replaces an existing one.
    Add { path: String, value: Value },
    /// Remove the value at `path`. The path must exist.
    Remove { path: String },
    /// Replace the value at `path`. The path must exist.
    Replace { path: String, value: Value },
    /// Remove the value at `from` and add it at `path`.
    Move { from: String, path: String },
    /// Copy the value at `from` to `path`.
    Copy { from: String, path: String },
    /// Fail unless the value at `path` equals `value`.
    Test { path: String, value: Value },
}

/// Why a patch does not apply, and which operation failed.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct PatchError {
    /// Index of the operation in the patch, counting from zero.
    pub at: usize,
    pub why: &'static str,
}

/// Turn a decoded JSON Patch document into operations.
///
/// `value` is the decoded patch: an array of operation objects. An unknown
/// `op`, a missing or duplicated `op`/`path`/`from`/`value`, a member of the
/// wrong type and a pointer that does not parse are refused; members an
/// operation does not use are ignored (RFC 6902 sections 3 and 4, A.11).
/// A `value` member too large or too deep is refused as well: the patch may
/// be built directly rather than read, and cloning the member would recurse
/// once per nesting level.
pub fn operations(value: &Value) -> Result<Vec<Operation>, PatchError> {
    let Value::Array(items) = value else {
        return Err(PatchError { at: 0, why: "patch document is not an array" });
    };
    let mut out = Vec::with_capacity(items.len());
    for (at, item) in items.iter().enumerate() {
        let op = operation(item).map_err(|why| PatchError { at, why })?;
        out.push(op);
    }
    Ok(out)
}

/// One operation object of a patch document.
fn operation(value: &Value) -> Result<Operation, &'static str> {
    let Value::Object(entries) = value else {
        return Err("operation is not an object");
    };
    let mut op = None;
    let mut path = None;
    let mut from = None;
    let mut val = None;
    for (key, member) in entries {
        match key.as_str() {
            "op" => member_once(&mut op, member, "duplicate op")?,
            "path" => member_once(&mut path, member, "duplicate path")?,
            "from" => member_once(&mut from, member, "duplicate from")?,
            "value" => member_once(&mut val, member, "duplicate value")?,
            // A member the operation does not use is ignored (A.11).
            _ => {}
        }
    }
    let op = op.ok_or("missing op")?;
    let op = op.as_str().ok_or("op is not a string")?;
    if !matches!(op, "add" | "remove" | "replace" | "move" | "copy" | "test") {
        return Err("unknown op");
    }
    let path = path.ok_or("missing path")?;
    let path = path.as_str().ok_or("path is not a string")?;
    pointer::parse(path).map_err(|e| e.0)?;
    match op {
        "add" => Ok(Operation::Add { path: path.into(), value: valued(val)? }),
        "remove" => Ok(Operation::Remove { path: path.into() }),
        "replace" => Ok(Operation::Replace { path: path.into(), value: valued(val)? }),
        "move" | "copy" => {
            let from = from.ok_or("missing from")?;
            let from = from.as_str().ok_or("from is not a string")?;
            pointer::parse(from).map_err(|e| e.0)?;
            if op == "move" {
                Ok(Operation::Move { from: from.into(), path: path.into() })
            } else {
                Ok(Operation::Copy { from: from.into(), path: path.into() })
            }
        }
        "test" => Ok(Operation::Test { path: path.into(), value: valued(val)? }),
        _ => unreachable!("unknown op checked above"),
    }
}

/// Put `member` in `slot`, refusing a second member of the same name.
fn member_once<'a>(
    slot: &mut Option<&'a Value>,
    member: &'a Value,
    why: &'static str,
) -> Result<(), &'static str> {
    if slot.is_some() {
        return Err(why);
    }
    *slot = Some(member);
    Ok(())
}

/// The member, or why it is missing.
fn required<'a>(member: Option<&'a Value>, why: &'static str) -> Result<&'a Value, &'static str> {
    member.ok_or(why)
}

/// The `value` member of an operation that uses one: present, within the
/// bounds `apply` keeps, and cloned.
///
/// The bound is needed here and not only in `apply_one`: `operations` takes
/// directly-built values (A.13 and the duplicate-member tests), and
/// `Value::clone` recurses once per nesting level, so an unbounded member
/// would run the clone past the stack instead of returning an error.
fn valued(val: Option<&Value>) -> Result<Value, &'static str> {
    let value = required(val, "missing value")?;
    bounded_value(value)?;
    Ok(value.clone())
}

/// Apply `patch` to `document`, returning the new document.
///
/// If any operation fails, the document is unchanged, and the error names
/// the operation that failed. A document over `MAX_SIZE` nodes or deeper
/// than `MAX_DEPTH` is refused, both the input and the result after every
/// operation: a recursive walk, encode or drop of a deeper value could
/// overflow the stack. A patch whose operations take more than `MAX_WORK`
/// together is refused at the operation that passes it.
pub fn apply(document: &Value, patch: &[Operation]) -> Result<Value, PatchError> {
    let (size, bytes, depth) = measure(document);
    if size > MAX_SIZE || bytes > MAX_BYTES {
        return Err(PatchError { at: 0, why: "document is too large" });
    }
    if depth > MAX_DEPTH {
        return Err(PatchError { at: 0, why: "document is too deep" });
    }
    let mut doc = Document { root: document.clone(), size, bytes, work: 0 };
    for (at, op) in patch.iter().enumerate() {
        apply_one(&mut doc, op).map_err(|why| PatchError { at, why })?;
    }
    Ok(doc.root)
}

/// The document being patched, with its number of nodes, the bytes of its
/// strings and keys, and the work done on it so far (`MAX_WORK`).
struct Document {
    root: Value,
    size: usize,
    bytes: usize,
    work: usize,
}

impl Document {
    /// Counts `work` and refuses when it is more than all operations may take.
    fn charge(&mut self, work: usize) -> Result<(), &'static str> {
        self.work = self.work.saturating_add(work);
        if self.work > MAX_WORK {
            return Err("the patch takes too much work");
        }
        Ok(())
    }

    /// The way to the value that `tokens` name: its position in each array or
    /// object from the root on. Each object is searched once, and what the
    /// search reads is counted; from then on the operation goes by position.
    fn way(&mut self, tokens: &[String]) -> Result<Vec<usize>, &'static str> {
        let mut way = Vec::with_capacity(tokens.len());
        let mut current = &self.root;
        let mut read = 0;
        for token in tokens {
            let at = match current {
                Value::Object(entries) => {
                    let (at, cost) = search(entries, token);
                    read += cost;
                    at
                }
                Value::Array(_) if token == "-" => return Err("'-' does not name an array element"),
                Value::Array(_) => Some(pointer::index(token).map_err(|e| e.0)?),
                _ => None,
            };
            let next = at.and_then(|at| child(current, at).map(|next| (at, next)));
            let (at, next) = next.ok_or("no value at this token")?;
            way.push(at);
            current = next;
        }
        self.charge(read / 64 + 1)?;
        Ok(way)
    }

    /// Where `add` puts a value for `path`.
    fn spot(&mut self, path: &str) -> Result<Spot, &'static str> {
        let mut tokens = pointer::parse(path).map_err(|e| e.0)?;
        let depth = tokens.len();
        let Some(last) = tokens.pop() else {
            return Ok(Spot { way: Vec::new(), depth, place: Place::There });
        };
        let mut way = self.way(&tokens)?;
        let (place, cost) = match follow(&self.root, &way) {
            Value::Object(entries) => match search(entries, &last) {
                (Some(at), cost) => {
                    way.push(at);
                    (Place::There, cost / 64)
                }
                (None, cost) => (Place::Key(last), cost / 64),
            },
            Value::Array(items) => {
                let at = if last == "-" { items.len() } else { pointer::index(&last).map_err(|e| e.0)? };
                if at > items.len() {
                    return Err("array index out of bounds");
                }
                (Place::Element(at), (items.len() - at) / 16)
            }
            _ => return Err("cannot add a child to a scalar"),
        };
        self.charge(cost)?;
        Ok(Spot { way, depth, place })
    }

    /// Makes room at `spot` for a value with the measure `added`: refuses it if
    /// the document would be too large or too deep, and else counts it in. Takes
    /// the measure and not the value, so the caller can ask before it copies.
    fn make_room(&mut self, spot: &Spot, added: (usize, usize, usize)) -> Result<(), &'static str> {
        let (nodes, bytes, depth) = added;
        let (old, key_bytes) = match &spot.place {
            Place::There => (measure(follow(&self.root, &spot.way)), 0),
            Place::Key(key) => ((0, 0, 0), key.len()),
            Place::Element(_) => ((0, 0, 0), 0),
        };
        self.charge(weight(old))?;
        let size = self.size - old.0 + nodes;
        let total = self.bytes - old.1 + bytes + key_bytes;
        if size > MAX_SIZE || total > MAX_BYTES {
            return Err("document is too large");
        }
        if spot.depth + depth > MAX_DEPTH {
            return Err("document is too deep");
        }
        (self.size, self.bytes) = (size, total);
        Ok(())
    }

    /// Puts `value` at `spot`, which has room for it.
    fn store(&mut self, spot: Spot, value: Value) {
        let there = follow_mut(&mut self.root, &spot.way);
        match (spot.place, there) {
            (Place::There, there) => *there = value,
            (Place::Key(key), Value::Object(entries)) => entries.push((key, value)),
            (Place::Element(at), Value::Array(items)) => items.insert(at, value),
            _ => unreachable!("`spot` saw what is there"),
        }
    }

    /// Takes the value at `path` out, and gives it with its measure.
    fn take(&mut self, path: &str) -> Result<(Value, (usize, usize, usize)), &'static str> {
        let mut tokens = pointer::parse(path).map_err(|e| e.0)?;
        let Some(last) = tokens.pop() else {
            return Err("cannot remove the whole document");
        };
        let way = self.way(&tokens)?;
        let (key, value, cost) = match follow_mut(&mut self.root, &way) {
            Value::Object(entries) => {
                let (at, cost) = search(entries, &last);
                let at = at.ok_or("no such key to remove")?;
                let shifted = entries.len() - at;
                let (key, value) = entries.remove(at);
                (key, value, cost / 64 + shifted / 16)
            }
            Value::Array(items) => {
                if last == "-" {
                    return Err("'-' does not name an array element");
                }
                let at = pointer::index(&last).map_err(|e| e.0)?;
                if at >= items.len() {
                    return Err("array index out of bounds");
                }
                let shifted = items.len() - at;
                (String::new(), items.remove(at), shifted / 16)
            }
            _ => return Err("cannot remove a child of a scalar"),
        };
        let measured = measure(&value);
        self.size -= measured.0;
        self.bytes -= measured.1 + key.len();
        self.charge(cost + weight(measured))?;
        Ok((value, measured))
    }
}

/// Where a value goes.
struct Spot {
    /// To the value itself for `There`, else to what will hold it.
    way: Vec<usize>,
    /// How many arrays and objects will be around the value.
    depth: usize,
    place: Place,
}

enum Place {
    /// In the place of the value there.
    There,
    /// As a new member with this key.
    Key(String),
    /// Before the element of this index, or at the end.
    Element(usize),
}

/// The position of `key`, and what finding it reads, in bytes: 4 for each entry
/// looked at, and the whole of each key that has the length of this one, since
/// only those are compared.
fn search(entries: &[(String, Value)], key: &str) -> (Option<usize>, usize) {
    let mut read = 0;
    let at = entries.iter().position(|(k, _)| {
        read += if k.len() == key.len() { 4 + k.len() } else { 4 };
        k == key
    });
    (at, read)
}

/// The value at a position of an array or an object.
fn child(value: &Value, at: usize) -> Option<&Value> {
    match value {
        Value::Object(entries) => entries.get(at).map(|(_, value)| value),
        Value::Array(items) => items.get(at),
        _ => None,
    }
}

/// The value at the end of a way that `Document::way` gave for this document.
fn follow<'a>(root: &'a Value, way: &[usize]) -> &'a Value {
    way.iter().fold(root, |value, &at| child(value, at).expect("the way was found in this document"))
}

fn follow_mut<'a>(root: &'a mut Value, way: &[usize]) -> &'a mut Value {
    way.iter().fold(root, |value, &at| match value {
        Value::Object(entries) => &mut entries[at].1,
        Value::Array(items) => &mut items[at],
        _ => unreachable!("the way was found in this document"),
    })
}

/// The units of `MAX_WORK` that a value with this `measure` counts.
fn weight((nodes, bytes, _): (usize, usize, usize)) -> usize {
    nodes.saturating_add(bytes / 64)
}

/// The total nodes, the bytes of strings and keys, and the deepest
/// container nesting of `value`.
///
/// Walked with an explicit stack, so a value of any depth is measured
/// without using the call stack. The depth counts the arrays and objects
/// on the deepest path, the root container included, so it matches
/// `decode` exactly: `MAX_DEPTH` nested arrays or objects is the most
/// `decode` reads, an empty innermost included.
fn measure(value: &Value) -> (usize, usize, usize) {
    let mut size = 0;
    let mut bytes = 0usize;
    let mut depth = 0;
    // `d` is how many containers enclose `current`; the root is enclosed
    // by none. A container at `d` is the (d + 1)-th nested one and raises
    // the depth to d + 1; its children are enclosed by one more
    // container. A scalar encloses nothing, and the containers enclosing
    // it already count one level more, so scalars never raise the depth.
    let mut stack = vec![(value, 0usize)];
    while let Some((current, d)) = stack.pop() {
        size += 1;
        match current {
            Value::String(text) => bytes = bytes.saturating_add(text.len()),
            Value::Array(items) => {
                depth = depth.max(d + 1);
                for item in items {
                    stack.push((item, d + 1));
                }
            }
            Value::Object(entries) => {
                depth = depth.max(d + 1);
                for (key, item) in entries {
                    bytes = bytes.saturating_add(key.len());
                    stack.push((item, d + 1));
                }
            }
            _ => {}
        }
    }
    (size, bytes, depth)
}

/// Refuse a patch value too large or too deep to clone or compare: the
/// result could never come back within the bounds `apply` keeps. Gives its
/// measure.
fn bounded_value(value: &Value) -> Result<(usize, usize, usize), &'static str> {
    let (size, bytes, depth) = measure(value);
    if size > MAX_SIZE || bytes > MAX_BYTES {
        return Err("value is too large");
    }
    if depth > MAX_DEPTH {
        return Err("value is too deep");
    }
    Ok((size, bytes, depth))
}

fn apply_one(doc: &mut Document, op: &Operation) -> Result<(), &'static str> {
    match op {
        Operation::Add { path, value } => {
            let added = bounded_value(value)?;
            let spot = doc.spot(path)?;
            doc.make_room(&spot, added)?;
            doc.store(spot, value.clone());
        }
        Operation::Remove { path } => {
            doc.take(path)?;
        }
        Operation::Replace { path, value } => {
            let added = bounded_value(value)?;
            let tokens = pointer::parse(path).map_err(|e| e.0)?;
            // The target must exist, so `-` and a missing key fail here.
            let spot = Spot { way: doc.way(&tokens)?, depth: tokens.len(), place: Place::There };
            doc.make_room(&spot, added)?;
            doc.store(spot, value.clone());
        }
        Operation::Move { from, path } => {
            if is_child(from, path) {
                return Err("cannot move into a child of the from location");
            }
            let (value, added) = doc.take(from)?;
            let spot = doc.spot(path)?;
            doc.make_room(&spot, added)?;
            doc.store(spot, value);
        }
        Operation::Copy { from, path } => {
            let from = doc.way(&pointer::parse(from).map_err(|e| e.0)?)?;
            let added = measure(follow(&doc.root, &from));
            doc.charge(weight(added))?;
            // The size is judged first, also of a copy that has no place to go to.
            let too_large = doc.size + added.0 > MAX_SIZE || doc.bytes + added.1 > MAX_BYTES;
            let spot = doc.spot(path).map_err(|why| if too_large { "document is too large" } else { why })?;
            // A copy that does not fit is refused before it is made.
            doc.make_room(&spot, added)?;
            let value = follow(&doc.root, &from).clone();
            doc.store(spot, value);
        }
        Operation::Test { path, value } => {
            bounded_value(value)?;
            // (The value there is read only as far as the patch's own goes.)
            let way = doc.way(&pointer::parse(path).map_err(|e| e.0)?)?;
            if !json_eq(follow(&doc.root, &way), value) {
                return Err("test operation failed");
            }
        }
    }
    Ok(())
}

/// True when `child` is `parent` plus at least one more token.
fn is_child(parent: &str, child: &str) -> bool {
    child.len() > parent.len()
        && child.starts_with(parent)
        && child.as_bytes()[parent.len()] == b'/'
}

/// RFC 6902 equality: objects compare without regard to key order.
fn json_eq(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Null, Value::Null) => true,
        (Value::Bool(x), Value::Bool(y)) => x == y,
        (Value::Number(x), Value::Number(y)) => x == y,
        (Value::String(x), Value::String(y)) => x == y,
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y.iter()).all(|(a, b)| json_eq(a, b))
        }
        (Value::Object(x), Value::Object(y)) => {
            // Looked up by key in a map: searching the other list for each key
            // would take the square of a large object's size.
            let others: BTreeMap<&str, &Value> = y.iter().map(|(k, v)| (k.as_str(), v)).collect();
            x.len() == y.len()
                && x.iter().all(|(k, v)| others.get(k.as_str()).is_some_and(|v2| json_eq(v, v2)))
        }
        _ => false,
    }
}

#[cfg(test)]
mod tests;
