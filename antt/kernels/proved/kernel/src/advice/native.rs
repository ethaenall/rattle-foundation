// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What an operation may cost, and where the helpers of a bound definition are found.
use super::*;
use crate::{globals, laws};
use std::collections::{HashMap, HashSet, VecDeque};

#[derive(Default)]
pub struct State {
    /// the aux of the sorts of the three extensions
    sorts: [u64; 3],
    used: u128,
    /// of each operation, a definition whose reads this task has noted, by its id and 1 (0: none)
    noted: [u64; 15],
    seen: HashSet<u64>,
    ways: VecDeque<(usize, usize)>,
    now: (usize, usize),
    /// of each definition that was met, its type as laws.rs writes it
    types: HashMap<u64, u64>,
    /// the root's body, if that is another definition
    alias: Option<u64>,
}

impl State {
    pub fn begin_task(&mut self) {
        self.noted = [0; 15]
    }

    /// Whether this task has not yet noted the reads of the definition `def` for the operation, which it does now.
    fn first_note(&mut self, op: u8, def: u64) -> bool {
        std::mem::replace(&mut self.noted[op as usize], def + 1) != def + 1
    }
}

/// The names of the definitions for which an extension's operations are meant, by number.
pub fn operations(extension: &str) -> Vec<&'static str> {
    macro_rules! names { ($($n:literal)*) => { vec![$(concat!("Prim.Native.", $n)),*] } }
    match extension {
        "nat" => {
            names!("Nat.◌+◌" "Nat.◌*◌" "Nat.◌-◌" "Nat.◌/◌" "Nat.◌%◌" "Nat.compare" "Nat.◌^◌" "Nat.min" "Nat.max"
            "Nat.bit_and" "Nat.bit_or" "Nat.bit_xor" "Nat.shift_left" "Nat.shift_right" "Nat.log2")
        }
        "char" => names!("Char.len_utf8"),
        "string" => {
            names!("String.◌++◌" "String.len" "String.count" "String.compare" "String.char_at" "String.slice" "String.find")
        }
        _ => vec![],
    }
}

pub fn operation(g: &G, ext: u64, k: u64) -> u8 {
    match (ext, k) {
        _ if is_none(globals::find(g, NAT, ext)) => stop(Stop::No(INTERNAL)),
        (EXT_NAT, 0..=14) => OP_ADD + k as u8,
        (EXT_CHAR, 0) => OP_WIDTH,
        (EXT_STRING, 0..=6) => OP_APPEND + k as u8,
        _ => stop(Stop::No(INTERNAL)),
    }
}

#[inline(always)]
pub fn arity(bound: u64) -> usize {
    match (bound % 32) as u8 {
        0 => 0,
        OP_LOG2 | OP_WIDTH | OP_LEN | OP_COUNT => 1,
        OP_SLICE => 3,
        _ => 2,
    }
}

#[inline(always)]
pub fn is_short(op: u8, x: u64, y: u64) -> bool {
    match op {
        OP_ADD => x.checked_add(y).is_some(),
        OP_MUL => x.checked_mul(y).is_some(),
        OP_POW => x == 2 && y < 64,
        OP_SHL => y < 64 && y <= x.leading_zeros().into(),
        OP_SHR => y < 64,
        OP_LOG2 => false,
        _ => true,
    }
}

#[inline(always)]
pub fn answered(a: &mut Advice, c: T, answer: T) {
    if !is_none(answer) {
        door::read(a, APP, aux(c));
        door::read(a, NAT, EXT_NAT);
    }
}

/// A literal of this extension was met.
#[inline(always)]
pub fn met(a: &mut Advice, ext: u64) {
    door::read(a, NAT, ext)
}

/// The place and value of a numeral's highest digit that is not 0.
fn highest(v: T) -> (usize, u64) {
    if tag(v) == NAT {
        return (0, aux(v));
    }
    (0..len(kid(v, 0)))
        .map(|k| (k, aux(kid(kid(v, 0), k))))
        .rfind(|it| it.1 != 0)
        .unwrap_or((0, 0))
}

fn bits(v: T) -> u64 {
    let (below, last) = highest(v);
    48 * below as u64 + 64 - u64::from(last.leading_zeros())
}

fn is_power_of_two(v: T) -> bool {
    let (below, last) = highest(v);
    last.is_power_of_two() && (0..below).all(|k| aux(kid(kid(v, 0), k)) == 0)
}

/// The work of an operation; none if its answer or its count is too wide.
fn cost(op: u8, x: T, y: T) -> Option<u64> {
    let (m, n) = (bits(x) / 64 + 1, bits(y) / 64 + 1);
    let count = (tag(y) == NAT).then(|| aux(y));
    let words = |bits: Option<u64>| bits.filter(|&all| all <= 1 << 30).map(|all| all / 64 + 1);
    Some(match op {
        OP_MUL | OP_DIV | OP_MOD if !is_power_of_two(y) => m + n + m * n / 16,
        OP_POW if bits(x) == 2 && is_power_of_two(x) => words(count)?,
        OP_POW if bits(x) > 1 => words(bits(x).checked_mul(count?)).map(|w| w + w * w / 48)?,
        OP_SHL if bits(x) > 0 => words(bits(x).checked_add(count?))?,
        // (wide::arith panics at a count past 32 bits)
        OP_SHR if count.is_some_and(|by| (1 << 32..bits(x)).contains(&by)) => return None,
        _ => m + n,
    })
}

#[inline(never)]
fn is_cheap(a: &mut Advice, op: u8, x: T, y: T) -> bool {
    cost(op, x, y)
        .filter(|&work| work < 32)
        .inspect(|work| a.spent += 2 + work)
        .is_some()
}

#[inline(always)]
pub fn at_sight(a: &mut Advice, c: T, bound: u64, x: T, y: T) -> bool {
    let op = (bound % 32) as u8;
    let cheap =
        tag(x) == NAT && tag(y) == NAT && is_short(op, aux(x), aux(y)) || is_cheap(a, op, x, y);
    if cheap && a.native.first_note(op, aux(c)) {
        answered(a, c, c);
    }
    cheap
}

/// Charges for the operation. False: a trial is cut short by it.
pub fn affords(a: &mut Advice, bound: u64, x: T, y: T) -> bool {
    match cost((bound % 32) as u8, x, y) {
        Some(work) if work < 64 || a.spent.saturating_add(work) <= a.until => {
            tick(a, work);
            true
        }
        None if a.until == u64::MAX => stop(Stop::Limit(2)),
        _ => {
            a.spent = a.spent.max(a.until + 1);
            false
        }
    }
}

pub fn begin_binding(a: &mut Advice, g: &G, ext: u64, own: u64, op: u8, root: T) {
    let row = |x| globals::find(g, NAT, x);
    let mut sorts = [0, 1, 2].map(|x| {
        if is_none(row(x)) {
            u64::MAX
        } else {
            aux(row(x)) * PAIR
        }
    });
    if if op == 0 {
        sorts.contains(&own) || !is_none(row(ext))
    } else {
        crate::native::binding(g, root) != 0
    } {
        refuse(INTERNAL)
    }
    sorts[ext as usize] = own;
    let text = [laws::of_sort(ext), laws::of_operation(op)].concat();
    let used = text
        .iter()
        .filter(|c| !b" ()=NOCTU".contains(c))
        .fold(0, |all, c| all | 1 << c);
    a.native = State {
        sorts,
        used,
        ..State::default()
    };
}

pub fn is_used(a: &Advice, ch: u8) -> bool {
    a.native.used >> ch & 1 == 1
}

fn code_of(s: &State, ty: T, depth: u32) -> u64 {
    match tag(ty) {
        DATA => s
            .sorts
            .iter()
            .position(|&x| x == aux(ty))
            .map_or(2, |x| [1, 3, 4][x]),
        UNIV => 5,
        PI if depth < 8 => {
            let dom = match code_of(s, kid(ty, 0), depth + 1) {
                11 => 6,
                111 => 7,
                other => other.min(9),
            };
            dom + 10 * code_of(s, kid(ty, 1), depth + 1)
        }
        _ => 9,
    }
}

/// Looks at the text that was found last. False if no way is left.
pub fn explores(a: &mut Advice, g: &G, near: &Vec<T>) -> bool {
    let (s, at) = (&mut a.native, near.len() - 1);
    let (t, from) = (near[at], near[s.now.0]);
    if at > 0 && tag(from) == DEF && s.now.1 == 0 {
        s.types.insert(aux(from), code_of(s, t, 0));
    }
    if s.now == (0, 1) && tag(t) == DEF {
        s.alias = Some(aux(t));
    }
    let ways = match tag(t) {
        _ if !s.seen.insert(store::word(t)) || at > 1 << 14 => 0..0,
        DEF => {
            0..if crate::native::binding(g, t) == 0 {
                2
            } else {
                1
            }
        }
        DATA if aux(t) == s.sorts[1] => 0..1,
        DATA if aux(t) == s.sorts[2] => 1..2,
        CLO | WCLO => 0..1,
        APP | CASES | PI | LAM | LAMP | LET | THE | CON | CON1 | TUPLE => 0..len(t),
        _ => 0..0,
    };
    s.ways.extend(ways.map(|k| (at, k)));
    s.ways.pop_front().map(|way| s.now = way).is_some()
}

pub fn source(a: &Advice) -> usize {
    a.native.now.0
}

pub fn way(a: &Advice) -> usize {
    a.native.now.1
}

/// The place of the text that a letter is likely to mean.
pub fn pick(a: &Advice, g: &G, near: &Vec<T>, ch: u8) -> usize {
    let s = &a.native;
    let first = |test: &dyn Fn(T) -> bool| near.iter().position(|&t| test(t));
    let sort = |k| first(&|t| tag(t) == DATA && code_of(s, t, 0) == k);
    let typed = |t, code| tag(t) == DEF && s.types.get(&aux(t)) == Some(&code);
    let bound = |t| crate::native::binding(g, t);
    let found = match ch {
        b'O' if let Some(at) = first(&|t| bound(t) % 32 == 6) => {
            first(&|t| tag(t) == DATA && aux(t) == bound(near[at]) / 32 * PAIR)
        }
        b'N' | b'O' | b'C' | b'T' => sort(laws::sort(ch)).or(sort(1)),
        b'u' => first(&|t| matches!(tag(t), RECORD | RECTY) && !has_params(t)),
        b'Z' | b'F' => first(&|t| tag(t) == APP && len(t) > 2 && typed(kid(t, 0), 11176))
            .and_then(|at| first(&|t| same(t, kid(near[at], if ch == b'Z' { 1 } else { 2 })))),
        _ => match laws::letter(ch) {
            (3, _, op) => first(&|t| bound(t) % 32 == op),
            (_, code, _) => first(&|t| {
                typed(t, code) && bound(t) == 0 && !same(t, near[0]) && s.alias != Some(aux(t))
            }),
        },
    };
    found.unwrap_or_else(|| stop(Stop::No(INVALID_SIGNATURE)))
}

/// Counts the steps of `chars::find`, which tries `t` at each place of `s`.
pub fn search(a: &mut Advice, s: &Vec<u64>, t: &Vec<u64>) {
    for k in 0..s.len() {
        let alike = s[k..].iter().zip(t).take_while(|(x, y)| x == y).count();
        tick(a, alike as u64 / 16);
        if alike == t.len() {
            return;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_first_definition_is_noted_once_in_a_task() {
        let mut state = State::default();
        assert!(state.first_note(0, 0));
        assert!(!state.first_note(0, 0));
        assert!(state.first_note(1, 0));
        assert!(state.first_note(0, 7));
        state.begin_task();
        assert!(state.first_note(0, 0));
    }
}
