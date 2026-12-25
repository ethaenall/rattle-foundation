// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What evaluation reads off a declaration or a text again and again, kept in small tables of the thread.

use crate::globals::{Body, ConId, DataId, DefId, Given};
use crate::held::Held;
use crate::limit::{Limit, limit};
use crate::machine::Machine;
use crate::reads::Read;
use crate::term::{Node, Terms, Tm};
use crate::value::{Kind, Lenv, SYM, Tag, Val};
use std::cmp::Ordering;
use std::sync::atomic::Ordering::{Acquire, Relaxed};

const ROWS: usize = 1 << 12;
/// A body of up to so many nodes is lowered in place of its call.
pub const SMALL: u32 = 120;
/// How many nodes are read to find what a text forces.
const FUEL: u32 = 256;
/// Of cases: their text does not tell, but their values may.
pub const APPLIES: u32 = 1 << 31;

#[derive(Clone, Copy, Default)]
pub struct DefRow {
    id: u32,
    /// the text that it unfolds to where `face` holds; 0 of an axiom
    body: Tm,
    face: Held,
    /// the last set that was found to include the face
    open: Held,
    /// of an operation, the first constructor of the type in which it answers
    answer: u32,
    /// the task for which the row was made
    task: u32,
    /// how many arguments the body binds before it computes
    pub takes: u8,
    pub op: u8,
    flags: u8,
}

/// The body is another reference, perhaps at `*`.
const ALIAS: u8 = 1;
/// It is lowered in place of its call.
const IN_PLACE: u8 = 2;
const SEALED: u8 = 4;
const READS_SYMBOLS: u8 = 8;
/// Its body was declared to come later.
const LATE: u8 = 32;
/// This task has opened it.
const OPENED: u8 = 64;
const ANSWERED: u8 = 128;

impl DefRow {
    /// How many arguments a call needs before it computes.
    pub fn needs(self) -> usize {
        match self.op {
            0 => self.takes.into(),
            op => crate::native::arity(op),
        }
    }

    pub fn small(self) -> bool {
        self.flags & IN_PLACE != 0
    }

    pub fn alias(self) -> bool {
        self.flags & ALIAS != 0 && self.op == 0 && !cfg!(antt_plain_way)
    }

    pub fn late(self) -> bool {
        self.flags & LATE != 0
    }

    pub fn sealed(self) -> bool {
        self.flags & SEALED != 0
    }

    /// The flag of a call.
    pub fn sym(self) -> u64 {
        if self.flags & READS_SYMBOLS != 0 {
            SYM
        } else {
            0
        }
    }

    pub fn answer(self, order: Ordering) -> Val {
        Val::con0(self.answer + (order as i8 + 1) as u32)
    }
}

#[derive(Clone, Copy, Default)]
pub struct ConRow {
    id: u32,
    task: u32,
    pub data: DataId,
    pub at: u32,
    pub sort: u32,
    /// its method's place among the eliminator's arguments, and how many fields and hypotheses that takes
    pub method: u32,
    pub takes: u32,
    /// bit k: field k is recursive. None: some such field has domains or indices, is of another sort, or lies past 32.
    pub plain: Option<u32>,
}

/// What a text is read under: the symbols that hold, and the variables that force first the argument that `strict` names.
#[derive(Clone, Copy)]
struct Under {
    held: Held,
    hypotheses: u32,
    strict: u32,
    /// the text is about to run, so that a body which it enters first may be opened now
    sure: bool,
    /// the closure in whose text this stands, if its values are to be looked at, and how many variables are bound since
    within: (Val, u32),
}

pub struct Shapes {
    defs: Box<[DefRow; ROWS]>,
    cons: Box<[ConRow; ROWS]>,
    fuel: u32,
    /// the method that recurs gives its hypothesis what a function of the cases makes
    applies: bool,
    /// a body that might have told more
    pub unread: Option<DefId>,
}

/// Made in place, not on the stack.
fn rows<T: Clone>(row: T) -> Box<[T; ROWS]> {
    vec![row; ROWS].try_into().ok().expect("so many")
}

impl Shapes {
    pub fn new() -> Shapes {
        let id = u32::MAX;
        Shapes {
            defs: rows(DefRow {
                id,
                ..Default::default()
            }),
            cons: rows(ConRow {
                id,
                ..Default::default()
            }),
            fuel: 0,
            applies: false,
            unread: None,
        }
    }
}

/// A text whose value is a closure over it: to evaluate it twice loses no work.
pub fn is_closure(terms: &Terms, t: Tm) -> bool {
    match terms.node(t) {
        Node::Lam(..) => true,
        Node::App(e, args) => {
            matches!(terms.node(e), Node::Elim(.., n, _) if n as usize == args.len())
        }
        _ => false,
    }
}

/// What a body binds before it computes, λs by number and `let`s of closures by text, and what is under them.
fn spine(terms: &Terms, mut t: Tm) -> (Vec<Result<u32, Tm>>, Tm) {
    let (mut binders, mut takes) = (Vec::new(), 0);
    loop {
        match terms.node(t) {
            Node::Lam(_, body) if takes < u8::MAX.into() => {
                binders.push(Ok(takes));
                (t, takes) = (body, takes + 1);
            }
            Node::Let(_, x, body) if is_closure(terms, x) && !cfg!(antt_plain_way) => {
                binders.push(Err(x));
                t = body;
            }
            _ => return (binders, t),
        }
    }
}

/// Of `c` or `c *`: the reference, and whether the proof is there.
pub fn referent(terms: &Terms, t: Tm) -> Option<(Tm, bool)> {
    let (f, star) = match terms.app(t) {
        Some((f, &[a])) if matches!(terms.node(a), Node::Star) => (f, true),
        _ => (t, false),
    };
    terms.def(f).map(|_| (f, star))
}

impl Machine<'_> {
    #[inline(always)]
    pub(crate) fn def_row(&mut self, d: DefId) -> DefRow {
        let row = &self.shapes.defs[d.0 as usize % ROWS];
        if (row.id, row.task) != (d.0, self.epoch) {
            self.new_def_row(d);
        }
        self.shapes.defs[d.0 as usize % ROWS]
    }

    /// Whether a reference unfolds where these symbols hold.
    #[inline(always)]
    pub(crate) fn unfolds(&mut self, row: DefRow, held: Held) -> bool {
        let open = row.face == Held::NONE || row.open == held || self.opens(row, held);
        open && row.body != Tm(0)
    }

    fn opens(&mut self, row: DefRow, held: Held) -> bool {
        let open = held != Held::NONE && self.includes(held, row.face);
        if open {
            self.row_mut(row).open = held;
        }
        open
    }

    fn row_mut(&mut self, row: DefRow) -> &mut DefRow {
        self.def_row(DefId(row.id));
        &mut self.shapes.defs[row.id as usize % ROWS]
    }

    /// Its body has not come, and may.
    pub(crate) fn waits(&mut self, row: DefRow) -> bool {
        row.late() && self.given(DefId(row.id)) == Given::Not
    }

    /// It has no body and gets none. To ask is to read that.
    pub(crate) fn found_wanting(&mut self, row: DefRow) -> bool {
        let wanting = row.body == Tm(0) && !self.waits(row);
        if wanting {
            self.opened(DefId(row.id));
        }
        wanting
    }

    /// The text that it unfolds to, which leaves this file by no other way: the read is noted, also of a body that
    /// has not come.
    #[inline(always)]
    pub(crate) fn open_body(&mut self, row: DefRow, held: Held) -> Tm {
        if row.flags & OPENED == 0 {
            self.opened(DefId(row.id));
            self.row_mut(row).flags |= OPENED;
        }
        if row.body == Tm(0) {
            limit(Limit::Body)
        }
        assert!(self.unfolds(row, held));
        row.body
    }

    /// Notes that the operation has answered.
    #[inline(always)]
    pub(crate) fn answered(&mut self, d: DefId) {
        let row = self.def_row(d);
        if row.flags & ANSWERED == 0 {
            self.reads.note(Read::Native, row.id);
            self.row_mut(row).flags |= ANSWERED;
        }
    }

    /// What this task takes a late body for: what it was when the task began.
    pub fn given(&self, d: DefId) -> Given {
        let now = self.g.given(d);
        match self.g.gift(d).at.load(Relaxed) < self.session - 1 {
            true => now,
            false => Given::Not,
        }
    }

    /// Bit k, if the body forces its argument k first.
    pub(crate) fn strict(&mut self, row: DefRow, held: Held) -> u32 {
        self.shapes.fuel = FUEL;
        self.find_strict(row.body, held, true)
    }

    #[cold]
    fn new_def_row(&mut self, d: DefId) {
        let def = self.g.def(d);
        let sealed = def.body == Body::Sealed;
        (self.reads).note(if sealed { Read::Interface } else { Read::Kind }, d.0);
        let (body, face) = match def.body {
            Body::Defined(t) => (t, Held::NONE),
            Body::Axiom => (Tm(0), Held::NONE),
            Body::Late => match self.given(d) {
                Given::Body(t) => (t, Held::NONE),
                _ => (Tm(0), Held::NONE),
            },
            Body::Sealed => {
                let Node::Sub(_, _, u) = self.terms.node(def.ty) else {
                    unreachable!()
                };
                (u, def.face())
            }
        };
        let (known, bindings) = (def.shape.load(Relaxed), self.g.bindings.load(Acquire));
        let mut shape = if body == Tm(0) { 0 } else { known as u32 };
        if known >> 32 != bindings.into() && body != Tm(0) {
            self.meter.probe();
            let takes = spine(self.terms, body).0.iter().flatten().count() as u8;
            let flags = (u8::from(referent(self.terms, body).is_some()) * ALIAS)
                | (u8::from(self.fits(body, &mut { SMALL })) * IN_PLACE);
            shape = u32::from_le_bytes([takes, flags, 0, 0]);
            def.shape
                .store(u64::from(bindings) << 32 | u64::from(shape), Relaxed);
        }
        let ([takes, flags, ..], op) = (shape.to_le_bytes(), def.native.load(Acquire));
        let flags = flags
            | (u8::from(sealed) * SEALED)
            | (u8::from(def.body == Body::Late) * LATE)
            | (u8::from(self.g.sym(d.0) != 0) * READS_SYMBOLS);
        let answer = if op == 0 { 0 } else { self.first_answer(d).0 };
        self.shapes.defs[d.0 as usize % ROWS] = DefRow {
            id: d.0,
            body,
            face,
            open: face,
            answer,
            task: self.epoch,
            takes,
            op,
            flags,
        };
    }

    #[cold]
    fn find_strict(&mut self, body: Tm, held: Held, sure: bool) -> u32 {
        let (binders, t) = spine(self.terms, body);
        self.meter.words(binders.len());
        let binder = |x: u32| {
            binders
                .len()
                .checked_sub(1 + x as usize)
                .map(|k| binders[k])
        };
        let under = Under {
            held,
            hypotheses: 0,
            strict: 0,
            sure,
            within: (Val::NONE, 0),
        };
        let mut forced = 0;
        if let Node::App(f, args) = self.terms.node(t)
            && let Node::Var(x) = self.terms.node(f)
            && let Some(Err(cases)) = binder(x)
            && let Node::App(e, _) = self.terms.node(cases)
            && let Node::Elim(.., n) = self.terms.node(e)
            && let Some(&on) = args.get(n as usize)
        {
            forced = self.find_forced(on, under);
        } else if self.terms.var(t).is_none() {
            forced = self.find_forced(t, under);
        }
        let arg = binder(forced.trailing_zeros()).filter(|_| forced != 0);
        arg.and_then(|k| 1u32.checked_shl(k.ok()?)).unwrap_or(0)
    }

    /// Bit x, if x is known to be the variable whose head form a function's body needs first, before anything can be
    /// stuck. An argument that is only handed back is left to the caller's loop.
    pub(crate) fn forced_by_body(&mut self, t: Tm, held: Held) -> u32 {
        let under = Under {
            held,
            hypotheses: 0,
            strict: 0,
            sure: true,
            within: (Val::NONE, 0),
        };
        self.shapes.fuel = FUEL * u32::from(self.terms.var(t).is_none());
        self.find_forced(t, under)
    }

    /// Bit k, if the eliminator at the cases `t`, where no scrutinee is stuck, forces first the k-th of so many further
    /// arguments. `within`: the cases, if their values are to be looked at.
    pub(crate) fn forced_by_cases(
        &mut self,
        t: Tm,
        held: Held,
        further: usize,
        within: Val,
    ) -> u32 {
        (self.shapes.fuel, self.shapes.applies, self.shapes.unread) = (FUEL, false, None);
        let mut bits = (0..8 * u32::from(self.every_method_ends(t, further))).map(|k| 1 << k);
        let found = bits.find(|&strict| self.in_every_case(t, held, strict, within));
        found.unwrap_or(if self.shapes.applies { APPLIES } else { 0 })
    }

    /// The same by the values of these cases.
    pub(crate) fn forced_by_held(&mut self, cases: Val, further: usize) -> u32 {
        let key = [cases.0, further as u64];
        if self.loops.get(key) == 0 {
            self.meter.tick(FUEL.into());
            let (t, held) = (Tm(self.aux(cases)), Lenv::of(self.part(cases, 0)).held());
            let found = self.forced_by_cases(t, held, further, cases);
            self.loops.put(key, (found | APPLIES).into());
        }
        self.loops.get(key) as u32 & !APPLIES
    }

    /// Bit k, if this function, which is about to run at so many arguments, forces argument k first.
    fn forced_by_value(&mut self, f: Val, args: usize) -> u32 {
        let fuel = self.shapes.fuel;
        let call = f.tag() == Tag::Call && self.kind(f) == Kind::Call;
        let f = if call { f } else { self.force(f) };
        self.shapes.fuel = fuel;
        let (header, held) = (self.header(f), Lenv::of(self.part(f, 0)).held());
        match header.kind() {
            Kind::Clo => match self.terms.lams(Tm(header.aux())) {
                (lams, inner) if lams as usize == args && args <= 32 => {
                    let under = Under {
                        held,
                        hypotheses: 0,
                        strict: 1,
                        sure: true,
                        within: (f, lams),
                    };
                    self.find_forced(inner, under).reverse_bits() >> (32 - args)
                }
                _ => 0,
            },
            Kind::Call | Kind::Rigid if header.len() <= 32 => {
                let before = header.len() - 1;
                self.forced_by_call(DefId(header.aux()), held, before + args, true) >> before
            }
            Kind::Cases => match self.terms.cases(Tm(header.aux())) {
                Some((_, indices, _)) if indices < args.min(32) => 1 << indices,
                _ => 0,
            },
            _ => 0,
        }
    }

    /// Does every method force this further argument first, if its hypotheses do?
    fn in_every_case(&mut self, cases: Tm, held: Held, strict: u32, within: Val) -> bool {
        let (e, shared) = self.terms.app(cases).expect("cases");
        let Node::Elim(d, ..) = self.terms.node(e) else {
            unreachable!()
        };
        let data = self.data_decl(d);
        let mut rows = Vec::from_iter(
            (0..data.cons.len() as u32).map(|k| self.con_row(ConId(data.first_con.0 + k))),
        );
        // the one method that recurs comes last: what it gives its hypothesis runs, if the others force it
        rows.sort_by_key(|row| row.plain != Some(0));
        let one = rows.iter().filter(|row| row.plain != Some(0)).count() == 1;
        rows.into_iter().all(|row| {
            let (lams, inner) = self.terms.lams(shared[row.method as usize]);
            let Some(more) = lams.checked_sub(row.takes).filter(|_| lams < 32) else {
                return false;
            };
            let (recursive, mut hypotheses, mut left) = (row.plain.unwrap_or(0), 0, lams);
            for field in 0..32 - recursive.leading_zeros() {
                left -= 1 + (recursive >> field & 1);
                hypotheses |= (recursive >> field & 1) << left;
            }
            let forced = self.find_forced(
                inner,
                Under {
                    held,
                    hypotheses,
                    strict,
                    sure: one && row.plain != Some(0),
                    within: (within, lams),
                },
            );
            more > strict.trailing_zeros() && forced == 1 << (more - 1 - strict.trailing_zeros())
        })
    }

    #[cold]
    fn find_forced(&mut self, t: Tm, under: Under) -> u32 {
        self.meter.probe();
        let Under {
            held,
            hypotheses,
            strict,
            sure,
            within: (cases, bound),
        } = under;
        if self.shapes.fuel == 0 || self.terms.closed(t) {
            return 0;
        }
        self.shapes.fuel -= 1;
        let go = |m: &mut Self, t| m.find_forced(t, under);
        let at = |m: &mut Self, args: &[Tm], which: u32| {
            let arg = args
                .get(which.trailing_zeros() as usize)
                .filter(|_| which != 0);
            arg.map_or(0, |&a| go(m, a))
        };
        match self.terms.node(t) {
            Node::Var(x) => 1u32.checked_shl(x).unwrap_or(0),
            Node::The(_, x) | Node::Proj(x, _) => go(self, x),
            Node::Let(_, x, body) => match self.find_forced(
                body,
                Under {
                    hypotheses: hypotheses << 1,
                    within: (cases, bound + 1),
                    ..under
                },
            ) {
                1 => go(self, x),
                inner => inner >> 1,
            },
            Node::App(f, args) => match self.terms.node(f) {
                Node::Def(d, _) => {
                    let which = self.forced_by_call(d, held, args.len(), sure);
                    let past = self.def_row(d).op != 0 && self.terms.nat(args[0]).is_some();
                    at(self, args, which << u32::from(past))
                }
                Node::Var(x) if x < 32 && hypotheses >> x & 1 == 1 => at(self, args, strict),
                // a function that the closure holds
                Node::Var(x) if sure && strict != 0 && x >= bound => {
                    self.shapes.applies = true;
                    if cases == Val::NONE {
                        return 0;
                    }
                    let place = self.place(Tm(self.aux(cases)), x - bound);
                    let which =
                        self.forced_by_value(self.part(cases, 1 + place as usize), args.len());
                    at(self, args, which)
                }
                Node::App(..) => match self.terms.cases(f) {
                    Some((_, n, _)) if n < 32 => at(self, args, 1 << n),
                    _ => 0,
                },
                Node::Elim(..) => 0,
                _ => go(self, f),
            },
            _ => 0,
        }
    }

    /// Bit k, if a call with so many arguments forces argument k first. Unless it is `sure` to run, its body is looked
    /// at only if the task has read it.
    fn forced_by_call(&mut self, d: DefId, held: Held, args: usize, sure: bool) -> u32 {
        self.meter.probe();
        let row = self.def_row(d);
        if row.op != 0 {
            return u32::from(args == crate::native::arity(row.op));
        }
        if self.shapes.fuel == 0 {
            return 0;
        }
        self.shapes.fuel -= 1;
        if !sure && !self.reads.has(Read::Body, d.0) {
            let may = !row.sealed() || self.unfolds(row, held);
            self.shapes.unread = self.shapes.unread.or(may.then_some(d));
            return 0;
        }
        let entered = !self.found_wanting(row) && (self.unfolds(row, held) || self.waits(row));
        match entered.then(|| self.open_body(row, held)) {
            Some(body) if row.alias() => {
                let (reference, star) = referent(self.terms, body).expect("an alias");
                let Node::Def(d, _) = self.terms.node(reference) else {
                    unreachable!()
                };
                self.forced_by_call(d, held, args + usize::from(star), sure) >> u32::from(star)
            }
            Some(body) if args >= row.takes.into() => self.find_strict(body, held, sure),
            _ => 0,
        }
    }

    /// Some constructor is there, and no method's λs take more than the fields and `further` arguments.
    fn every_method_ends(&mut self, cases: Tm, further: usize) -> bool {
        let Node::App(e, shared) = self.terms.node(cases) else {
            unreachable!()
        };
        let Node::Elim(d, ..) = self.terms.node(e) else {
            unreachable!()
        };
        let data = self.data_decl(d);
        (1..=4).contains(&data.cons.len())
            && (0..data.cons.len() as u32).all(|k| {
                let row = self.con_row(ConId(data.first_con.0 + k));
                self.terms.lams(shared[row.method as usize]).0 as usize
                    <= row.takes as usize + further
            })
    }

    #[inline(always)]
    pub(crate) fn con_row(&mut self, c: ConId) -> ConRow {
        let row = &self.shapes.cons[c.0 as usize % ROWS];
        if (row.id, row.task) != (c.0, self.epoch) {
            self.new_con_row(c);
        }
        self.shapes.cons[c.0 as usize % ROWS]
    }

    #[cold]
    fn new_con_row(&mut self, c: ConId) {
        let con = self.g.con(c);
        let data = self.data_decl(con.data);
        let (recs, sort) = (
            &data.info().cons[con.at as usize].recs,
            data.cons[con.at as usize].sort,
        );
        let bit = |all: u32, (k, rec): (usize, &Option<crate::data::RecInfo>)| match rec {
            Some(r) if r.doms == 0 && r.indices.is_empty() && r.sort == sort && sort < 1 << 10 => {
                Some(all | 1u32.checked_shl(k as u32)?)
            }
            Some(_) => None,
            None => Some(all),
        };
        let row = ConRow {
            id: c.0,
            task: self.epoch,
            data: con.data,
            at: con.at,
            sort,
            method: (data.params.len() + data.sorts.len()) as u32 + con.at,
            takes: (recs.len() + recs.iter().flatten().count()) as u32,
            plain: recs.iter().enumerate().try_fold(0, bit),
        };
        self.shapes.cons[c.0 as usize % ROWS] = row;
    }
}
