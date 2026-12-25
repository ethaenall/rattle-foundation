// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! Proposition symbols and the sets of them that hold (sealed.md). All symbols are true in the model, so none of this is proved.
use super::*;
use std::collections::{HashMap, HashSet};
use std::hash::{BuildHasherDefault, Hasher};
use std::sync::{Arc, RwLock};
use store::word;

#[derive(Default)]
pub struct Mix(u64);

impl Hasher for Mix {
    fn write(&mut self, bytes: &[u8]) {
        bytes.iter().for_each(|&b| self.write_u64(b.into()))
    }
    fn write_u32(&mut self, n: u32) {
        self.write_u64(n.into())
    }
    fn write_u64(&mut self, n: u64) {
        let wide = u128::from(self.0 ^ n) * 0x9E37_79B9_7F4A_7C15;
        self.0 = wide as u64 ^ (wide >> 64) as u64;
    }
    fn finish(&self) -> u64 {
        self.0
    }
}

type Map<K, V> = HashMap<K, V, BuildHasherDefault<Mix>>;

/// Bit k of the row [j, bits] is the symbol of number 32 j + k; in the order of j.
pub type Rows = Vec<[u32; 2]>;

pub struct Symbol {
    number: u32,
    /// what it entails, itself too
    below: Box<[[u32; 2]]>,
}

/// The symbols of a session, by id. All its doors share one.
pub type Symbols = Arc<RwLock<Map<u64, Arc<Symbol>>>>;

/// A set that is closed under the order.
#[derive(Default)]
struct Set {
    greatest: Vec<Arc<Symbol>>,
    /// written out, if those are many
    rows: Rows,
}

const FEW: usize = 4;
/// The set of all symbols; 0 is the empty one.
const ALL: u64 = 1;

#[derive(Default)]
pub struct State {
    pub symbols: Symbols,
    /// the ids of the symbols that this task has assumed, for its reads
    pub assumed: Vec<u64>,
    near: Map<u64, Arc<Symbol>>,
    /// the sets from 2 on, and their names by the numbers of their greatest members
    sets: Vec<Set>,
    names: Map<Vec<u32>, u64>,
    /// whether a seal is open in a set
    open: Map<(u64, u64), bool>,
    /// a bit for each symbol, all zero outside `keep_greatest`
    span: Vec<u32>,
}

fn in_rows(rows: &[[u32; 2]], q: u32) -> bool {
    rows.binary_search_by_key(&(q / 32), |row| row[0])
        .is_ok_and(|at| rows[at][1] >> (q % 32) & 1 == 1)
}

fn written_out(all: &[Arc<Symbol>]) -> Rows {
    let mut rows = Rows::from_iter(all.iter().flat_map(|p| p.below.iter().copied()));
    rows.sort_by_key(|row| row[0]);
    rows.dedup_by(|next, kept| {
        kept[1] |= if next[0] == kept[0] { next[1] } else { 0 };
        next[0] == kept[0]
    });
    rows
}

/// Leaves those that no other entails, the latest first.
fn keep_greatest(all: &mut Vec<Arc<Symbol>>, span: &mut Vec<u32>) {
    all.sort_unstable_by_key(|p| std::cmp::Reverse(p.number));
    if all.len() <= 2 * FEW {
        for k in (1..all.len()).rev() {
            if all[..k].iter().any(|p| in_rows(&p.below, all[k].number)) {
                all.remove(k);
            }
        }
        return;
    }
    span.resize(span.len().max(all[0].number as usize / 32 + 1), 0);
    all.retain(|p| {
        let new = span[p.number as usize / 32] >> (p.number % 32) & 1 == 0;
        p.below
            .iter()
            .take_while(|_| new)
            .for_each(|&[j, bits]| span[j as usize] |= bits);
        new
    });
    // (only the rows that were written, since a session may have millions of symbols)
    for p in all {
        p.below.iter().for_each(|row| span[row[0] as usize] = 0);
    }
}

/// The ids in a conjunction of symbols and ⊤, a text or a value.
pub fn conjunction(psi: T) -> Option<Vec<u64>> {
    let (mut work, mut all, mut seen) = (
        vec![psi],
        Vec::new(),
        HashSet::<u64, BuildHasherDefault<Mix>>::default(),
    );
    while let Some(t) = work.pop() {
        match tag(t) {
            TOP => {}
            SYM => all.push(aux(t)),
            CAND if weight(t) > 32 && !seen.insert(word(t)) => {}
            CAND => work.extend([kid(t, 0), kid(t, 1)]),
            CLO if !seen.insert(word(t)) => {}
            CLO => work.push(kid(t, 0)),
            _ => return None,
        }
    }
    Some(all)
}

pub fn set_of(cx: T) -> u64 {
    aux(if tag(cx) == CAND { kid(cx, 1) } else { cx })
}

impl State {
    pub fn begin_task(&mut self) {
        self.assumed.clear();
        if self.near.len() > 3000 {
            self.near.clear();
        }
        // (what a seal's face opens is kept for the sets of this task, which are 0 and 1 even when it has none)
        self.open.clear();
        if !self.sets.is_empty() {
            self.sets.clear();
            self.names = Default::default();
        }
    }

    fn symbol(&mut self, id: u64) -> &Arc<Symbol> {
        let shared = || self.symbols.read().unwrap().get(&id).cloned();
        self.near
            .entry(id)
            .or_insert_with(|| shared().unwrap_or_else(|| stop(Stop::No(EXPECTED_COFIBRATION))))
    }

    fn has(&mut self, set: u64, id: u64) -> bool {
        if set <= ALL {
            return set == ALL;
        }
        let q = self.symbol(id).number;
        match &self.sets[set as usize - 2] {
            set if set.greatest.len() > FEW => in_rows(&set.rows, q),
            set => set.greatest.iter().any(|p| in_rows(&p.below, q)),
        }
    }
}

/// What a symbol's bound entails, if it is a conjunction of symbols.
pub fn entailed(a: &mut Advice, bound: T) -> Option<Rows> {
    let ids = conjunction(bound)?;
    a.cof.begin_task();
    let mut all = Vec::from_iter(ids.iter().map(|&q| a.cof.symbol(q).clone()));
    keep_greatest(&mut all, &mut a.cof.span);
    Some(written_out(&all))
}

/// Declares a symbol, with what its bound entails.
pub fn install(a: &mut Advice, id: u64, mut below: Rows) {
    let mut table = a.cof.symbols.write().unwrap();
    let number = table.len() as u32;
    match below.last_mut() {
        Some(row) if row[0] == number / 32 => row[1] |= 1 << (number % 32),
        _ => below.push([number / 32, 1 << (number % 32)]),
    }
    table.entry(id).or_insert(Arc::new(Symbol {
        number,
        below: below[..].into(),
    }));
}

/// The shape rule of a seal's face.
pub fn is_seal(face: T) -> bool {
    conjunction(face).is_some()
}

/// Whether the seal with this face, a text, is open.
#[inline]
pub fn opens(a: &mut Advice, cx: T, face: T) -> bool {
    let set = set_of(cx);
    match tag(face) {
        SYM => a.cof.has(set, aux(face)),
        CAND if weight(face) < 8 => opens(a, cx, kid(face, 0)) && opens(a, cx, kid(face, 1)),
        CAND => a
            .cof
            .open
            .get(&(set, word(face)))
            .copied()
            .unwrap_or_else(|| {
                let it =
                    conjunction(face).is_some_and(|ids| ids.iter().all(|&q| a.cof.has(set, q)));
                a.cof.open.insert((set, word(face)), it);
                it
            }),
        other => other == TOP,
    }
}

pub fn has(a: &mut Advice, cx: T, id: u64) -> bool {
    a.cof.has(set_of(cx), id)
}

/// The set of `cx` with φ's, if φ is a conjunction of some symbols; else 0.
pub fn assume(a: &mut Advice, cx: T, phi: T) -> u64 {
    if has_atoms(marks(phi)) {
        return 0;
    }
    let Some(mut ids) = conjunction(phi) else {
        return 0;
    };
    tick(a, ids.len() as u64);
    let (set, s) = (set_of(cx), &mut a.cof);
    ids.retain(|&q| !s.has(set, q));
    if ids.is_empty() {
        return set;
    }
    s.assumed.extend(&ids);
    let mut greatest = Vec::from_iter(ids.iter().map(|&q| s.symbol(q).clone()));
    if set > ALL {
        greatest.extend_from_slice(&s.sets[set as usize - 2].greatest);
    }
    keep_greatest(&mut greatest, &mut s.span);
    let work = greatest.len() as u64;
    let name = *s
        .names
        .entry(Vec::from_iter(greatest.iter().map(|p| p.number)))
        .or_insert_with(|| {
            let rows = if greatest.len() > FEW {
                written_out(&greatest)
            } else {
                Rows::new()
            };
            s.sets.push(Set { greatest, rows });
            s.sets.len() as u64 + 1
        });
    tick(a, 8 * work);
    name
}

#[inline(always)]
pub fn has_atoms(marks: u8) -> bool {
    marks & ATOMS != 0
}

/// Its truth is not worth a row. An atom costs a search of `cx`.
#[inline(always)]
pub fn is_small(a: &mut Advice, cx: T, phi: T) -> bool {
    let atoms =
        || std::iter::successors(Some(cx), |&c| (tag(c) == CAND).then(|| kid(c, 0))).count() as u64;
    tick(
        a,
        if weight(cx) > 128 && matches!(tag(phi), CEQ | FVAR) {
            1 + atoms() / 8
        } else {
            1
        },
    );
    weight(phi) < 16 && !is_closure(phi)
}

/// In the order 0, 1, then the variables by name.
pub fn is_later(r: T, s: T) -> bool {
    let rank = |r| (tag(r) == FVAR, tag(r), aux(r));
    rank(r) > rank(s)
}

/// Of a conjunction: atoms are assumed before a disjunction is split.
pub fn right_first(phi: T) -> bool {
    let rank = |t| (former(t) == CAND, former(t) == COR);
    rank(kid(phi, 1)) < rank(kid(phi, 0))
}

/// Where the clause stands among the first `before`, or a place past the end. Long lists are searched at their two ends.
pub fn place(a: &mut Advice, all: &[T], before: usize, clause: T) -> usize {
    tick(a, 1);
    if all.len() > 1 << 20 {
        stop(Stop::Limit(5))
    }
    let front = before.min(64);
    (0..front)
        .chain(front.max(before.saturating_sub(64))..before)
        .find(|&k| same(all[k], clause))
        .unwrap_or(all.len())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn what_a_face_opens_is_not_kept_into_the_next_task() {
        let mut state = State::default();
        state.open.insert((ALL, 7), true);
        state.begin_task();
        assert!(state.open.is_empty());
    }
}
