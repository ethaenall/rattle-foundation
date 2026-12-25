// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What one thread checks with: the heap of values, the stack of environments, and the meter.

use crate::code::{Lowered, MOST_SLOTS};
use crate::globals::{ConId, Data, DefId, Globals, Record};
use crate::hash::Map;
use crate::held::{Held, Span};
use crate::limit::{Grown, filled};
use crate::limit::{Limit, Meter, limit};
use crate::raw::{Cells, LAZY, Room, commit, ensure, prefetch, release};
use crate::reads::{Read, Reads};
use crate::shape::Shapes;
use crate::term::{Level, Levels, Pen, Terms, Tm};
use crate::value::*;
use std::cell::Cell;
use std::ops::Range;

/// What is used beyond so many words is given back once small tasks have made `IDLE` words without it, and
/// beyond `IDLE` at once.
const USUAL: usize = 1 << 17;
const IDLE: usize = 1 << 25;
/// So many words of the heap at most are asked for at a time.
const AHEAD: usize = 1 << 17;
/// Lists keep room for so many entries.
pub(crate) const FEW: usize = 1 << 10;
/// So many words of the heap, and half as many of the stack and of conversion's lists, cost no steps.
const FREE: usize = 1 << 26;
/// Rows, as powers of two: of a table at first, of `near` at most, and of the others before they forget.
const FIRST: u32 = 10;
const NEAR: u32 = 14;
const FAR: u32 = 20;
const MAX_ROWS: usize = 1 << 26;
/// A row of a table is the upper part of an object's hash over its offset.
const HASH: u64 = !0 << PLACE;
/// The row beside a part has less of the hash, whether the part is kept, and the bit `listed` of each object over
/// it that is in the tables.
const BRIEF: u64 = !0 << 51;
const LASTS: u64 = 1 << 48;
/// Two bits from here on: the object is the first word of a key in `equal`; of one in `yes`.
const KEYED: u32 = 49;
/// An object of so many parts is not forgotten.
const WIDE: usize = 64;
/// A search gives up after so many rows, which only numbers that were chosen for their hashes fill.
const PATIENCE: usize = 256;

#[inline(always)]
fn listed(h: u64) -> u64 {
    1 << (u64::from(PLACE) + (h >> 28 & 255) * 12 / 256)
}

/// Objects by their parts, in the first 2^`bits` rows.
#[derive(Clone, Copy)]
struct Table<'h> {
    rows: Room<'h>,
    bits: u32,
    taken: usize,
    /// the most bits since memory was given back
    most: u32,
}

impl Table<'_> {
    fn clear(&mut self, bits: u32) {
        match 1 << bits {
            rows if rows > MAX_ROWS => limit(Limit::Rows),
            rows if rows > self.rows.all().len() => limit(Limit::Memory),
            _ if (self.bits, self.taken) == (bits, 0) => {}
            rows => {
                // (one row more: where a row is put when all are taken)
                if LAZY && !ensure(&self.rows.all()[..(rows + 1).min(self.rows.all().len())]) {
                    limit(Limit::Memory)
                }
                self.rows.all()[..rows].iter().for_each(|r| r.set(0))
            }
        }
        (self.bits, self.taken, self.most) = (bits, 0, self.most.max(bits));
    }

    #[inline(always)]
    fn put(&mut self, row: usize, h: u64, at: usize) {
        self.rows.at(row).set(h & HASH | at as u64);
        self.taken += 1;
    }

    /// Where a row of this hash may stand. If all are taken it is put past the table, where no one looks, or, if the room ends there, over the first row.
    #[inline(always)]
    fn places(&self, h: u64) -> impl Iterator<Item = usize> + use<> {
        let (first, last) = ((h >> (64 - self.bits)) as usize, (1 << self.bits) - 1);
        (first..first + PATIENCE).map(move |row| row & last)
    }

    fn add(&mut self, rows: impl Iterator<Item = u64>) {
        for it in rows {
            let free = self.places(it).find(|&row| self.rows.at(row).get() == 0);
            self.put(free.unwrap_or(1 << self.bits), it, (it & !HASH) as usize);
        }
    }

    fn all(self) -> impl Iterator<Item = u64> {
        let rows = self.rows.all()[..1 << self.bits].iter().map(Cell::get);
        rows.filter(|&r| r != 0)
    }

    fn grow(&mut self) {
        let all = Vec::from_iter(self.all());
        self.clear(self.bits + if self.bits < 16 { 2 } else { 1 });
        self.add(all.into_iter());
    }

    #[inline(always)]
    fn full(&self) -> bool {
        self.taken >> (self.bits - 1) != 0
    }
}

/// From N words, compared whole, to one. It forgets all at once, when it holds very many.
pub(crate) struct Exact<const N: usize> {
    rows: Vec<([u64; N], u64)>,
    taken: usize,
    by: [u64; N],
}

impl<const N: usize> Exact<N> {
    pub(crate) fn new() -> Self {
        Exact {
            rows: vec![([0; N], 0); 64],
            taken: 0,
            by: crate::hash::drawn(),
        }
    }

    pub(crate) fn is_empty(&self) -> bool {
        self.taken == 0
    }

    fn clear(&mut self) {
        if self.taken > 0 {
            self.rows.truncate(256);
            self.rows.shrink_to(256);
            self.rows.fill(([0; N], 0));
            self.taken = 0;
        }
    }

    /// The key's row, or the free row where it belongs. A key does not begin with zero.
    #[inline(always)]
    fn row(&self, key: [u64; N]) -> usize {
        let last = self.rows.len() - 1;
        let each = key.into_iter().zip(self.by);
        let h = each.fold(0, |h: u64, (w, by)| h.wrapping_add(w.wrapping_mul(by)));
        let mut at = (crate::hash::spread(h) >> (last as u64).leading_zeros()) as usize;
        while self.rows[at].0 != key && self.rows[at].0[0] != 0 {
            at = (at + 1) & last;
        }
        at
    }

    /// 0 if there is none.
    #[inline(always)]
    pub(crate) fn get(&self, key: [u64; N]) -> u64 {
        self.rows[self.row(key)].1
    }

    pub(crate) fn put(&mut self, key: [u64; N], value: u64) {
        if 2 * self.taken >= MAX_ROWS / 16 {
            self.clear();
        }
        let at = self.row(key);
        self.taken += usize::from(self.rows[at].0[0] == 0);
        self.rows[at] = (key, value);
        if 2 * self.taken > self.rows.len() {
            let wider = filled(4 * self.rows.len(), ([0; N], 0));
            for row in std::mem::replace(&mut self.rows, wider)
                .into_iter()
                .filter(|row| row.0[0] != 0)
            {
                let at = self.row(row.0);
                self.rows[at] = row;
            }
        }
    }
}

/// The room above a frame of lowered code, which is not charged.
const FRAME: u64 = 2 * MOST_SLOTS as u64;

/// The most words of a stack, whose places run.rs keeps in 30 bits. Code has a quarter of that.
const STACK: usize = 1 << 30;

/// Where memory is committed as it is used (`LAZY`), so many words of the stack are committed past the place that each of its two
/// parts has come to. A frame lies within twice `MOST_SLOTS` words of its record, and run.rs makes room for it (`frame_room`) before
/// it writes; the rest of what is written before the part's place is raised is a word at a time.
const STACK_AHEAD: usize = 8 * MOST_SLOTS as usize;

/// The places of a stack of so many words that are committed at first: the checker's part below `len / 16`, and evaluation's above.
fn stack_first(len: usize) -> [Range<usize>; 2] {
    let context = len / 16;
    [
        0..STACK_AHEAD.min(context),
        context..(context + STACK_AHEAD).min(len),
    ]
}

/// The limit that is met at the end of an array of so many words, where the largest room has `most`.
fn end_of(words: usize, most: u64) -> Limit {
    if (words as u64) < most {
        Limit::Memory
    } else {
        Limit::Full
    }
}

pub struct Memory {
    heap: Cells,
    stack: Cells,
    code: Cells,
    rows: [Cells; 3],
}

impl Memory {
    /// For a heap of so many words, a power of two from 2¹⁹ to 2³⁶. It reserves 14 bytes a word and 6 MiB at most.
    pub fn new(words: usize) -> Option<Memory> {
        assert!((1 << 19..=1 << PLACE).contains(&(words as u64)));
        // (where memory is charged when it is committed, the heap, the stack, the tables and the code begin with what they use at
        // first, and the machine commits the rest as it comes to it: `ensure`)
        let rows = || Cells::new(MAX_ROWS.min(words / 8));
        let memory = Memory {
            heap: Cells::new(words)?,
            stack: Cells::new((words / 4).clamp(1 << 18, STACK))?,
            code: Cells::new((words / 16).clamp(1 << 17, STACK / 4))?,
            rows: [rows()?, rows()?, rows()?],
        };
        let first = |cells: &Cells, words: usize| ensure(&cells.room().all()[..words]);
        // (the heap's first `AHEAD` words and the one after them, which `Machine::new` counts as committed, and the word at its end, which
        // it sets)
        let ready = !LAZY
            || first(&memory.heap, AHEAD + 1)
                && ensure(&memory.heap.room().all()[words - 2..])
                && memory.rows.iter().all(|rows| first(rows, (1 << FIRST) + 1))
                && stack_first(memory.stack.room().all().len())
                    .iter()
                    .all(|at| ensure(&memory.stack.room().all()[at.clone()]));
        ready.then_some(memory)
    }
}

type Noted<'h, T> = Cell<Option<([u32; 2], &'h T)>>;

pub struct Machine<'h> {
    pub g: &'h Globals,
    pub terms: &'h Terms,
    pub pen: Pen,
    pub meter: Meter,
    heap: Room<'h>,
    top: usize,
    stack: Room<'h>,
    /// the checker's context lies below this place of the stack, and evaluation's frames above
    context: usize,
    /// where heap and stack end for this task, and what it is to go past
    ends: [(usize, Limit); 2],
    /// up to where the heap may grow with no look, and up to where its pages have been asked for
    ready: usize,
    /// up to where heap, stack and conversion's lists are free or paid for
    paid: [usize; 3],
    committed: usize,
    /// up to where the pages of the stack's two parts (the checker's, then evaluation's) are committed
    stacked: [usize; 2],
    /// the highest place of the stack so far
    high: usize,
    /// the first free place of evaluation's part of the stack
    pub sp: usize,
    /// the first free place of the checker's part
    pub cp: usize,
    /// what was made since the heap stood at `born`, and before; and what was found among the latter
    near: Table<'h>,
    born: usize,
    far: Table<'h>,
    hot: Table<'h>,
    /// how many were found in `far` since it was last full
    met: usize,
    /// the rows that `far` does not forget
    kept: Grown<u64>,
    /// how many rows of `far` are there for that alone
    held: usize,
    /// what is to be kept unless a call around it ends soon, and its cost
    pub(crate) outermost: Option<(Val, u64)>,
    /// the words made since a task needed much of what is committed
    idle: usize,
    pub reads: Reads,
    /// the definitions to unfold before all others
    pub first: Vec<DefId>,
    /// the number of the task
    pub(crate) epoch: u32,
    /// `Globals::epoch` before the part in hand was read, plus one
    pub(crate) session: u32,
    /// the free variables of `FUZZY` texts (close.rs)
    pub(crate) wide: Map<Tm, Run<'h>>,
    /// the words that these take
    pub(crate) marks: u64,
    pub(crate) pending: Grown<Val>,
    pub(crate) shapes: Shapes,
    /// the declarations that have been read, by id and task
    pub(crate) records: Box<[Noted<'h, Record>; 256]>,
    pub(crate) datas: Box<[Noted<'h, Data>; 256]>,
    pub(crate) lowered: Lowered,
    pub(crate) r: crate::run::Regs,
    pub(crate) text: Room<'h>,
    /// its first free place
    code: usize,
    pub(crate) charged: usize,
    /// the values of closed texts and of constants
    pub(crate) closed_values: Exact<2>,
    /// the literals that some constructors were found to equal, and the other way round
    pub(crate) literals: Exact<1>,
    /// of cases, what their values tell of the argument that is forced (shape.rs)
    pub(crate) loops: Exact<2>,
    /// how two texts that begin alike are ordered: 1, 2 or 3; of two such numerals, 2 if they are equal
    pub(crate) ordered: Exact<2>,
    /// of numbers, plus one, whether they are those of characters (2) or not; of texts, that all in them are
    pub(crate) scalars: Exact<1>,
    /// the unions of sets of symbols
    pub(crate) joined: Exact<1>,
    /// by a wide set and another: 2 if that holds all of it, else 1
    pub(crate) included: Exact<1>,
    /// how many hypotheses are being carried out, one inside the other
    pub(crate) unrolling: u32,
    /// the work that has gone into that, and how many trials of it have failed
    pub(crate) unrolled: (u64, u32),
    /// when a call was last kept, what it had cost, and how many were kept at that time
    pub(crate) last_kept: (u64, u64, u64),
    /// the checker's context, beside its part of the stack
    pub(crate) entries: Grown<crate::check::Entry>,
    /// sets of symbols with several greatest members, written out
    pub(crate) spans: Map<Held, Span>,
    pub(crate) conv: crate::conv::State<'h>,
    /// the first constructor of the numerals' sort
    pub(crate) zero: ConId,
}

#[derive(Clone, Copy)]
pub(crate) struct Stack<'h>(Room<'h>);

impl Stack<'_> {
    #[inline(always)]
    pub(crate) fn get(self, env: Env, ix: u32) -> Val {
        Val(self.0.at(env.top.wrapping_sub(1 + ix as usize)).get())
    }
}

#[inline(always)]
fn mix(h: u64, w: u64) -> u64 {
    (h.rotate_left(23) ^ w).wrapping_mul(0x9E37_79B9_7F4A_7C15)
}

#[inline(always)]
fn limbs_mixed(limbs: &[Cell<u64>]) -> u64 {
    let (fours, rest) = limbs.as_chunks::<4>();
    let lanes = (fours.iter()).fold([0; 4], |h, w| [0, 1, 2, 3].map(|k| mix(h[k], w[k].get())));
    (lanes.into_iter().chain(rest.iter().map(Cell::get))).fold(0, mix)
}

impl<'h> Machine<'h> {
    pub fn new(g: &'h Globals, memory: &'h Memory) -> Machine<'h> {
        let [near, far, hot] = memory.rows.each_ref().map(|rows| Table {
            rows: rows.room(),
            bits: FIRST,
            taken: 0,
            most: FIRST,
        });
        let (heap, stack) = (memory.heap.room(), memory.stack.room());
        let (words, context) = (heap.all().len(), stack.all().len() / 16);
        heap.at(words - 2).set(HASH & !BRIEF | (words as u64 - 2));
        Machine {
            g,
            terms: &g.terms,
            pen: Pen::default(),
            meter: Meter::default(),
            heap,
            top: 0,
            stack,
            context,
            ends: [(0, Limit::Memory); 2],
            ready: 0,
            paid: [usize::MAX; 3],
            committed: AHEAD,
            stacked: stack_first(stack.all().len()).map(|at| at.end),
            high: context,
            sp: context,
            cp: 0,
            near,
            born: 0,
            far,
            hot,
            met: 0,
            kept: Grown::default(),
            held: 0,
            outermost: None,
            idle: 0,
            reads: Reads::default(),
            first: Vec::new(),
            epoch: 1,
            session: 1,
            wide: Map::default(),
            marks: 0,
            pending: Grown::default(),
            shapes: Shapes::new(),
            records: Box::new([const { Cell::new(None) }; 256]),
            datas: Box::new([const { Cell::new(None) }; 256]),
            lowered: Lowered::new(),
            r: Default::default(),
            text: memory.code.room(),
            code: 0,
            charged: 0,
            closed_values: Exact::new(),
            joined: Exact::new(),
            scalars: Exact::new(),
            ordered: Exact::new(),
            included: Exact::new(),
            loops: Exact::new(),
            literals: Exact::new(),
            unrolling: 0,
            unrolled: (0, 0),
            last_kept: (0, 0, 0),
            entries: Grown::default(),
            spans: Map::default(),
            conv: crate::conv::State::default(),
            zero: ConId(u32::MAX - 1),
        }
    }

    /// The limits of the tasks to come: steps of the wire, bytes of values, and the floor of the thread's stack.
    pub fn begin(&mut self, steps: u64, bytes: u64, floor: usize) {
        self.meter.begin(steps, floor);
        let end = |from: usize, [room, stack]: [usize; 2], words: u64| match room - 64 {
            most if (most - from) as u64 > words => (from + words as usize, Limit::Bytes),
            most => (most, end_of(room, [1 << PLACE, STACK as u64][stack])),
        };
        self.charged = 0;
        self.ends = [
            end(0, [self.heap.all().len(), 0], bytes / 8),
            end(
                self.context,
                [self.stack.all().len(), 1],
                bytes / 32 + FRAME,
            ),
        ];
        self.reset();
    }

    /// Steps of the wire, and the most bytes of values that were held.
    pub fn cost(&self) -> (u64, u64) {
        (
            self.meter.steps(),
            8 * ((self.top + self.charged) as u64
                + ((self.high - self.context) as u64).saturating_sub(FRAME)),
        )
    }

    /// The words of heap and tables that it holds beyond what a small task needs.
    pub fn kept(&self) -> usize {
        let rows = |table: &Table| (1usize << table.most).saturating_sub(4 << NEAR);
        self.committed.saturating_sub(USUAL) + rows(&self.far) + rows(&self.hot)
    }

    /// Forgets the last task, and gives those back.
    pub fn rest(&mut self) {
        self.reset();
        self.idle = IDLE + 1;
        self.reset();
    }

    /// Forgets the last task.
    pub fn reset(&mut self) {
        let needed = 4 * self.top > self.committed;
        self.idle = if needed {
            0
        } else {
            self.idle.saturating_add(self.top)
        };
        let (words, bits) = if self.idle > IDLE {
            (USUAL, NEAR + 2)
        } else {
            (IDLE, FAR)
        };
        release(&self.heap.all()[words.min(self.committed)..self.committed]);
        (self.ready, self.committed) = (0, words.min(self.committed));
        for table in [&mut self.far, &mut self.hot] {
            release(&table.rows.all()[1 << bits.min(table.most)..1 << table.most]);
            table.most = bits.min(table.most);
        }
        if self.entries.capacity() > FEW {
            let end = self.entries.capacity().min(self.context);
            // (what was never committed was never written)
            release(&self.stack.all()[FEW..if LAZY { end.min(self.stacked[0]) } else { end }]);
            self.entries = Grown::default();
        }
        release(&self.stack.all()[(self.context + USUAL / 8).min(self.high)..self.high]);
        release(&self.text.all()[(USUAL / 8).min(self.code)..self.code]);
        self.lowered.reset();
        self.ends[0].0 += std::mem::take(&mut self.charged);
        self.code = 0;
        self.put_code(&crate::code::FIXED);
        for table in [&mut self.near, &mut self.far, &mut self.hot] {
            table.clear(FIRST);
        }
        self.kept.clear();
        self.kept.shrink_to(1 << bits);
        (self.born, self.met, self.held, self.outermost) = (0, 0, 0, None);
        (self.top, self.sp, self.cp) = (0, self.context, 0);
        (self.high, self.unrolling, self.unrolled) = (self.context, 0, (0, 0));
        self.meter.reset();
        self.paid = [FREE, self.context + FREE / 2, FREE / 2];
        self.closed_values.clear();
        self.loops.clear();
        self.scalars.clear();
        self.ordered.clear();
        for table in [&mut self.joined, &mut self.included, &mut self.literals] {
            table.clear();
        }
        self.wide.clear();
        self.marks = 0;
        self.wide.shrink_to(FEW);
        self.spans.clear();
        self.spans.shrink_to(FEW);
        self.reads.reset();
        self.pending.clear();
        self.pending.shrink_to(FEW);
        self.last_kept = (0, 0, 0);
        self.conv.reset();
        self.pen.begin_task(self.terms);
        if self.epoch == u32::MAX {
            (self.shapes, self.epoch) = (Shapes::new(), 0);
            self.records.iter().for_each(|it| it.set(None));
            self.datas.iter().for_each(|it| it.set(None));
        }
        self.epoch += 1;
        self.zero = self.bound_zero();
    }

    #[inline(always)]
    pub fn tick(&mut self) {
        self.meter.tick(1);
    }

    pub fn opened(&mut self, d: DefId) {
        self.reads.note(Read::Body, d.0);
    }

    // The heap.

    #[inline(always)]
    fn word(&self, at: usize) -> &'h Cell<u64> {
        self.heap.at(at)
    }

    #[inline(always)]
    fn heap_room(&mut self, end: usize) {
        if end > self.ready {
            self.more_room(end);
        }
    }

    #[cold]
    fn more_room(&mut self, end: usize) {
        if end > self.ends[0].0 {
            limit(self.ends[0].1)
        }
        if end > self.committed {
            let to = (end + (end / 2).clamp(AHEAD / 16, AHEAD)).min(self.ends[0].0);
            // (from the place that is committed, so that none between it and `end` is left out, and one word more: `make` writes the
            // word at `end` itself)
            if LAZY
                && !ensure(&self.heap.all()[self.committed..(to + 1).min(self.heap.all().len())])
            {
                limit(Limit::Memory)
            }
            commit(&self.heap.all()[end..to]);
            self.committed = to;
        }
        self.pay_rent(0, end);
        self.ready = self.committed.min(self.ends[0].0).min(self.paid[0]);
    }

    /// Conversion's lists take so many bytes. Past their mark they count as values.
    #[inline(always)]
    pub(crate) fn hold(&mut self, bytes: usize) {
        if bytes / 8 > self.paid[2] {
            let before = self.paid[2];
            self.pay_rent(2, bytes / 8);
            self.charge(self.paid[2] - before);
        }
    }

    /// Up to this place of the heap (0), of the stack (1) or of those lists (2).
    fn pay_rent(&mut self, of: usize, to: usize) {
        if to > self.paid[of] {
            let more = (to - self.paid[of]).next_multiple_of(1 << 16);
            self.paid[of] += more;
            self.meter.rent(more);
        }
    }

    #[inline(always)]
    pub fn header(&self, v: Val) -> Header {
        assert!(v.0 & 1 == 0 && v.0 & 31 >= Tag::Lit as u64, "an object");
        Header(self.word(v.payload().wrapping_sub(1)).get())
    }

    #[inline(always)]
    pub fn kind(&self, v: Val) -> Kind {
        self.header(v).kind()
    }

    /// The parts of a value whose kind the rules take for granted.
    #[inline(always)]
    pub fn as_kind(&self, v: Val, kinds: &[Kind]) -> Run<'h> {
        assert!(self.kind_of(v).is_some_and(|kind| kinds.contains(&kind)));
        self.parts(v)
    }

    /// The kind, if the value is an object.
    pub fn kind_of(&self, v: Val) -> Option<Kind> {
        (v.tag() >= Tag::Lit).then(|| self.kind(v))
    }

    #[inline(always)]
    pub fn aux(&self, v: Val) -> u32 {
        self.header(v).aux()
    }

    #[inline(always)]
    pub fn part(&self, v: Val, k: usize) -> Val {
        Val(self.word(v.payload().wrapping_add(k)).get())
    }

    #[inline(always)]
    pub fn parts(&self, v: Val) -> Run<'h> {
        let at = v.payload();
        Run(&self.heap.all()[at..at + self.header(v).len()])
    }

    /// What a waiting value came to, which may wait in its turn; of a Π its domain; of a stuck value its type. `NONE` until it is set.
    #[inline(always)]
    pub fn cell(&self, v: Val) -> Val {
        Val(self.word(v.payload().wrapping_sub(3)).get())
    }

    #[inline(always)]
    pub fn set_cell(&self, v: Val, to: Val) {
        assert!(v.tag() >= Tag::Pi);
        kept(v.flags(), to);
        #[cfg(antt_lower_at_once)]
        self.audit(v, Held::NONE, to);
        self.word(v.payload().wrapping_sub(3)).set(to.0);
    }

    /// Of a call or of an elimination that waits: what one step made of it.
    #[inline(always)]
    pub(crate) fn stepped(&self, v: Val) -> &'h Cell<u64> {
        assert!(matches!(v.tag(), Tag::Call | Tag::Flex));
        self.word(v.payload().wrapping_sub(4))
    }

    /// The object of these parts: one word for equal parts, as far as the table remembers.
    #[inline(always)]
    pub fn mk(&mut self, kind: Kind, aux: u32, parts: impl IntoIterator<Item = Val>) -> Val {
        self.make(kind, kind.tag(), aux, 0, parts)
    }

    /// An elimination of part 0, which is neutral (or, of `Elim`, anything).
    #[inline(always)]
    pub fn mk_frame(
        &mut self,
        kind: Kind,
        aux: u32,
        on: Val,
        rest: impl IntoIterator<Item = Val>,
    ) -> Val {
        let tag = if on.stuck() { Tag::Ne } else { Tag::Flex };
        self.make(kind, tag, aux, 0, [on].into_iter().chain(rest))
    }

    /// The variable of this de Bruijn level and type.
    pub fn var(&mut self, level: usize, ty: Val) -> Val {
        self.make(Kind::Var, Tag::Var, level as u32, level_bit(level), [ty])
    }

    /// `flags`: its own, beside those of its parts.
    #[inline(always)]
    pub(crate) fn make(
        &mut self,
        kind: Kind,
        tag: Tag,
        aux: u32,
        mut flags: u64,
        parts: impl IntoIterator<Item = Val>,
    ) -> Val {
        let cells = usize::from(tag >= Tag::Pi) + usize::from(matches!(tag, Tag::Call | Tag::Flex));
        let at = self.top + 2 + cells;
        let (mut end, mut h, mut youngest, mut unmade) = (at, 0, 0, false);
        for p in parts {
            self.heap_room(end);
            unmade |= p.as_unmade().is_some();
            self.word(end).set(p.0);
            (end, h, flags) = (end + 1, mix(h, p.0), flags | p.flags());
            youngest = youngest.max(p.offset());
        }
        if tag == Tag::Lit {
            (flags, youngest, unmade) = (0, 0, false);
        }
        assert!(!unmade);
        let header = Header::new(kind, (end - at).min(Header::MAX_PARTS - 1), aux);
        self.commit(
            header,
            Val::object(at, tag, flags),
            mix(h, header.0),
            youngest,
        )
    }

    /// The same of n parts, fewer than 2¹⁵. `like`: its tag and its own flags.
    #[inline(always)]
    pub(crate) fn make_of(
        &mut self,
        header: u64,
        like: u64,
        n: u16,
        part: impl Fn(&Self, u16) -> Val,
    ) -> Val {
        let cells =
            usize::from(like & 31 >= Tag::Pi as u64) + usize::from(like & 27 == Tag::Call as u64);
        let at = self.top.wrapping_add(2 + cells);
        self.heap_room(at.wrapping_add(n.into()));
        let (new, mut h, mut flags, mut youngest) = (self.heap.from(at), 0, like, 0);
        let mut tags = 0;
        for k in 0..n {
            let p = part(self, k);
            tags |= 1u32.wrapping_shl(p.0 as u32);
            new[usize::from(k)].set(p.0);
            (h, flags, youngest) = (mix(h, p.0), flags | p.flags(), youngest.max(p.offset()));
        }
        assert!(tags >> (Val::unmade(Val::NONE, 0).0 & 31) & 1 == 0);
        let header = header | u64::from(n) << 8;
        self.commit(
            Header(header),
            Val(flags).moved_to(at),
            mix(h, header),
            youngest,
        )
    }

    /// The same of one part that is a numeral and then `n` more, fewer than 2¹⁵. None: one of these has not been made.
    #[inline(always)]
    pub(crate) fn make_after(
        &mut self,
        header: Header,
        like: u64,
        front: Val,
        (n, rest): (u16, impl Iterator<Item = Val>),
    ) -> Option<Val> {
        let cells =
            usize::from(like & 31 >= Tag::Pi as u64) + usize::from(like & 27 == Tag::Call as u64);
        let at = self.top.wrapping_add(2 + cells);
        self.heap_room(at.wrapping_add(usize::from(n) + 1));
        let (new, mut h, mut flags, mut youngest) = (self.heap.from(at), mix(0, front.0), like, 0);
        let mut tags = 0;
        new[0].set(front.0);
        for (k, p) in (1..=n).zip(rest) {
            tags |= 1u32.wrapping_shl(p.0 as u32);
            new[usize::from(k)].set(p.0);
            (h, flags, youngest) = (mix(h, p.0), flags | p.flags(), youngest.max(p.offset()));
        }
        let made = tags >> (Val::unmade(Val::NONE, 0).0 & 31) & 1 == 0;
        made.then(|| self.commit(header, Val(flags).moved_to(at), mix(h, header.0), youngest))
    }

    /// The lowest two bits are those of `KEYED`. What is no object has both, so it is always looked up.
    #[inline(always)]
    pub(crate) fn marks_of(&self, v: Val) -> u64 {
        self.first_over(v.offset()).get() >> KEYED
    }

    #[inline(always)]
    pub(crate) fn mark(&self, v: Val, marks: u64) {
        let row = self.first_over(v.offset());
        row.set(row.get() | marks << KEYED);
    }

    /// The numeral of these limbs, which are asked for in order; the last ones may be zero.
    #[inline(always)]
    pub(crate) fn wide(&mut self, len: usize, mut limb: impl FnMut(usize) -> u64) -> Val {
        self.meter.tick(len as u64 / 8);
        if len >= Header::MAX_PARTS {
            self.meter.too_wide()
        }
        let at = self.top + 2;
        self.heap_room(at + len);
        let out = &self.heap.all()[at..at + len];
        out.iter().enumerate().for_each(|(k, w)| w.set(limb(k)));
        let out = &out[..out.iter().rposition(|w| w.get() != 0).map_or(0, |k| k + 1)];
        match out {
            [] => return Val::nat(0),
            [n] if n.get() <= Val::MAX_NAT => return Val::nat(n.get()),
            _ => {}
        }
        let (header, new) = (
            Header::new(Kind::Big, out.len(), 0),
            Val::object(at, Tag::Lit, 0),
        );
        self.commit(header, new, mix(limbs_mixed(out), header.0), 0)
    }

    /// The object whose parts have just been written, unless its like is known. The first object that is made
    /// over a youngest part is noted beside that part, and the others in the tables.
    #[inline(never)]
    fn commit(&mut self, header: Header, new: Val, h: u64, youngest: usize) -> Val {
        let at = new.payload();
        let end = at + header.len();
        if header.len() >= Header::MAX_PARTS - 1 {
            self.meter.too_wide()
        }
        self.heap_room(end);
        self.meter.tick(header.len() as u64 / 8);
        let parts = Run(&self.heap.all()[at..end]);
        let first = self.first_over(youngest);
        if first.get() & !HASH == 0 {
            first.set(first.get() | h & BRIEF | at as u64);
        } else if let Some(known) = self.is(first.get(), BRIEF, h, header, parts) {
            return new.moved_to(known);
        } else if !cfg!(antt_plain_way) {
            let row = match self.in_tables(first.get(), youngest, h, header, parts) {
                Ok(known) => return new.moved_to(known),
                Err(row) => row,
            };
            first.set(first.get() | listed(h));
            self.near.put(row, h, at);
            if header.len() >= WIDE {
                self.kept.push(h & HASH | at as u64);
            }
            if self.near.full() {
                self.pass_on_rows(end);
            }
        }
        (self.top..at - 1).for_each(|cell| self.word(cell).set(0));
        self.word(at - 1).set(header.0);
        self.top = end;
        new
    }

    /// The row beside an object. Of no object (0): a row that is taken and names nothing.
    #[inline(always)]
    fn first_over(&self, youngest: usize) -> &'h Cell<u64> {
        self.word(youngest.wrapping_sub(2))
    }

    /// The offset that a row names, if the object there is this one.
    #[inline(always)]
    fn is(&self, row: u64, told: u64, h: u64, header: Header, parts: Run) -> Option<usize> {
        let at = (row & !HASH) as usize;
        let same = (row ^ h) & told == 0
            && self.word(at - 1).get() == header.0
            && parts.same(Run(&self.heap.all()[at..at + parts.len()]));
        (same && !cfg!(antt_plain_way)).then_some(at)
    }

    /// The object's offset, or the row where it belongs.
    #[inline(always)]
    fn find(&self, table: &Table, h: u64, header: Header, parts: Run) -> Result<usize, usize> {
        for row in table.places(h) {
            let it = table.rows.at(row).get();
            if it == 0 {
                return Err(row);
            }
            if let Some(at) = self.is(it, HASH, h, header, parts) {
                return Ok(at);
            }
        }
        Err(1 << table.bits)
    }

    /// The same of all tables; the row is in `near`. `first`: the row beside the youngest part.
    #[inline(always)]
    fn in_tables(
        &mut self,
        first: u64,
        youngest: usize,
        h: u64,
        header: Header,
        parts: Run,
    ) -> Result<usize, usize> {
        if youngest >= self.born || first & listed(h) == 0 {
            return self.find(&self.near, h, header, parts);
        }
        (self.find(&self.hot, h, header, parts)).or_else(|row| self.not_hot(row, h, header, parts))
    }

    #[inline(never)]
    fn not_hot(&mut self, row: usize, h: u64, header: Header, parts: Run) -> Result<usize, usize> {
        self.find(&self.near, h, header, parts).or_else(|near| {
            let known = self.find(&self.far, h, header, parts).or(Err(near))?;
            self.met += 1;
            self.hot.put(row, h, known);
            match self.hot.full() {
                true if self.hot.bits < FAR => self.hot.grow(),
                true => self.hot.clear(FAR),
                false => {}
            }
            Ok(known)
        })
    }

    /// The rows of the newest objects go to `far` together, in the order in which they will stand there.
    #[cold]
    fn pass_on_rows(&mut self, top: usize) {
        if self.near.bits < NEAR {
            return self.near.grow();
        }
        if let Some((v, cost)) = self.outermost.take() {
            self.keep(v, cost);
        }
        self.room_in_far();
        let (near, far, mut taken) = (self.near.rows, self.far, 0);
        for row in self.near.all() {
            near.at(taken).set(row);
            taken += 1;
        }
        self.far.add((0..taken).map(|k| {
            let ahead = near.at(k + 16).get() >> (64 - far.bits);
            prefetch(far.rows.at(ahead as usize));
            near.at(k).get()
        }));
        self.near.clear(NEAR);
        self.born = top;
    }

    /// What is kept takes no room from the others, and three quarters of the rows are taken at most.
    fn room_in_far(&mut self) {
        let others = self.far.taken.saturating_sub(self.held);
        if self.far.bits < NEAR + 2 {
            self.far.clear(NEAR + 2);
        } else if others >> (self.far.bits - 1) != 0 {
            let of_use = std::mem::take(&mut self.met) > others / 256;
            if of_use && self.far.bits < FAR {
                self.far.grow();
            } else {
                self.held = self.kept.len();
                let bits = (4 * self.held + (2 << NEAR)).next_power_of_two().ilog2();
                self.far.clear(bits.max(self.far.bits));
                self.far.add(self.kept.iter().copied());
            }
        } else if 4 * self.held + (2 << NEAR) > 1 << self.far.bits {
            self.far.grow();
        }
    }

    /// An object with a cell that cost so much to fill is found again until the task ends; and so that it can be
    /// made again, what it is made of, as far as the cost goes.
    pub fn keep(&mut self, v: Val, cost: u64) {
        if let Some((v, cost)) = self.outermost.take() {
            self.keep_one(v, cost);
        }
        self.keep_one(v, cost);
    }

    pub(crate) fn rows_kept(&self) -> usize {
        self.kept.len()
    }

    fn keep_one(&mut self, v: Val, cost: u64) {
        let mut work = vec![v];
        for _ in 0..=cost / 1024 {
            let Some(v) = work.pop() else { break };
            let own = self.first_over(v.payload());
            if own.replace(own.get() | LASTS) & LASTS != 0 || cfg!(antt_plain_way) {
                continue;
            }
            self.lasts(v);
            if v.tag() != Tag::Lit {
                work.extend(self.parts(v).iter().filter(|p| p.offset() != 0));
            }
        }
    }

    /// The object, without its parts, is found again until the task ends, unless the tables have another equal to it.
    pub(crate) fn keep_row(&mut self, v: Val) {
        let (h, header, parts) = (self.hash(v), self.header(v), self.parts(v));
        let other = |it| (self.find(it, h, header, parts)).is_ok_and(|at| at != v.payload());
        if ![&self.near, &self.hot, &self.far].into_iter().any(other) {
            self.lasts(v);
        }
    }

    fn hash(&self, v: Val) -> u64 {
        let (header, parts) = (self.header(v), self.parts(v));
        let h = match header.kind() {
            Kind::Big => limbs_mixed(parts.0),
            _ => parts.iter().fold(0, |h, p| mix(h, p.0)),
        };
        mix(h, header.0)
    }

    fn lasts(&mut self, v: Val) {
        let (h, header, parts) = (self.hash(v), self.header(v), self.parts(v));
        self.kept.push(h & HASH | v.payload() as u64);
        if v.payload() < self.born {
            self.room_in_far();
            if let Err(row) = self.find(&self.far, h, header, parts) {
                self.far.put(row, h, v.payload());
                self.held += 1;
            }
        }
    }

    /// What the object of these parts came to, if it is known.
    #[inline]
    pub(crate) fn result_of(&mut self, kind: Kind, aux: u32, parts: Run) -> Val {
        let youngest = parts.iter().fold(0, |y, p| y.max(p.offset()));
        let first = self.first_over(youngest).get();
        if first & !HASH == 0 {
            return Val::NONE;
        }
        let header = Header::new(kind, parts.len(), aux);
        let h = mix(parts.iter().fold(0, |h, p| mix(h, p.0)), header.0);
        let known = self.is(first, BRIEF, h, header, parts).or_else(|| {
            (first & listed(h) != 0)
                .then(|| self.in_tables(first, youngest, h, header, parts).ok())?
        });
        known.map_or(Val::NONE, |at| Val(self.word(at - 3).get()))
    }

    /// Values side by side that are no object.
    #[inline(always)]
    pub(crate) fn raw<const N: usize>(&mut self, values: [Val; N]) -> Run<'h> {
        let at = self.top;
        self.heap_room(at + N);
        values
            .iter()
            .enumerate()
            .for_each(|(k, v)| self.word(at + k).set(v.0));
        self.top += N;
        Run(&self.heap.all()[at..at + N])
    }

    /// So many words that are no object.
    pub(crate) fn zeros(&mut self, n: usize) -> Run<'h> {
        self.heap_room(self.top + n);
        let all = &self.heap.all()[self.top..self.top + n];
        all.iter().for_each(|word| word.set(0));
        self.top += n;
        Run(all)
    }

    #[cfg(all(test, target_pointer_width = "64", not(antt_plain_way)))]
    pub(crate) fn zeros_unwritten(&mut self, n: usize) {
        self.top += n;
    }

    // The stack.

    #[inline(always)]
    pub(crate) fn slot(&self, at: usize) -> &'h Cell<u64> {
        self.stack.at(at)
    }

    #[inline(always)]
    pub(crate) fn stack(&self) -> Stack<'h> {
        Stack(self.stack)
    }

    #[inline(always)]
    pub fn get(&self, env: Env, ix: u32) -> Val {
        self.stack().get(env, ix)
    }

    #[inline(always)]
    pub fn push(&mut self, v: Val) {
        self.slot(self.sp).set(v.0);
        self.raise_sp(self.sp.wrapping_add(1));
    }

    #[inline(always)]
    pub(crate) fn raise_sp(&mut self, to: usize) {
        self.sp = to;
        if to > self.high {
            if to > self.ends[1].0 {
                limit(self.ends[1].1)
            }
            if LAZY && to + STACK_AHEAD > self.stacked[1] {
                self.more_stack(1, to);
            }
            // (after the commit: a refusal unwinds, and `reset` gives back no more than the stack has committed)
            self.high = to;
            self.pay_rent(1, to);
        }
    }

    /// Commits more of the stack's part `part` (the checker's, or evaluation's), up to a little past `to`: as much more as is
    /// committed already, so that the calls are few.
    #[cold]
    fn more_stack(&mut self, part: usize, to: usize) {
        let (from, end) = [(0, self.context), (self.context, self.stack.all().len())][part];
        let have = self.stacked[part];
        let want = (to + STACK_AHEAD).max(have + (have - from)).min(end);
        if LAZY && !ensure(&self.stack.all()[have..want]) {
            limit(Limit::Memory)
        }
        self.stacked[part] = want;
    }

    #[inline(always)]
    pub(crate) fn memory(&self) -> Room<'h> {
        self.stack
    }

    /// Room for a frame of lowered code from this place on.
    #[inline(always)]
    pub(crate) fn frame_room(&mut self, from: usize) {
        if from + 2 * MOST_SLOTS as usize > self.high {
            let sp = self.sp;
            self.raise_sp(from + 2 * MOST_SLOTS as usize);
            self.sp = sp;
        }
    }

    /// Counts words that are held outside the heap as if they lay in it.
    pub(crate) fn charge(&mut self, words: usize) {
        if self.top + words > self.ends[0].0 {
            limit(self.ends[0].1)
        }
        self.ends[0].0 -= words;
        self.ready = self.ready.min(self.ends[0].0);
        self.charged += words;
    }

    pub(crate) fn put_code(&mut self, words: &[u64]) -> usize {
        let at = self.code;
        if at + words.len() > self.text.all().len() {
            limit(end_of(self.text.all().len(), STACK as u64 / 4))
        }
        if LAZY && !ensure(&self.text.all()[at..at + words.len()]) {
            limit(Limit::Memory)
        }
        self.code += words.len();
        (words.iter().zip(at..)).for_each(|(&w, at)| self.text.at(at).set(w));
        at
    }

    /// What was pushed since `sp` was `from`.
    #[inline(always)]
    pub fn pushed(&self, from: usize) -> Run<'h> {
        Run(&self.stack.all()[from..self.sp])
    }

    pub(crate) fn between(&self, from: usize, to: usize) -> Run<'h> {
        Run(&self.stack.all()[from..to])
    }

    /// An environment of these values, the outermost first. Whoever asks puts `sp` back.
    #[inline(always)]
    pub fn frame(&mut self, lv: Lenv, values: impl IntoIterator<Item = Val>) -> Env {
        let from = self.sp;
        values.into_iter().for_each(|v| self.push(v));
        self.meter.words(self.sp - from);
        Env { top: self.sp, lv }
    }

    /// One more variable, on an environment that is on top of the stack.
    #[inline(always)]
    pub fn bind(&mut self, env: Env, v: Val) -> Env {
        assert!(env.top == self.sp);
        self.push(v);
        Env {
            top: self.sp,
            ..env
        }
    }

    /// The same in the checker's part. Whoever asks puts `cp` back.
    pub fn cx_bind(&mut self, env: Env, v: Val) -> Env {
        assert!(env.top == self.cp);
        if self.cp + 1 >= self.context {
            limit(end_of(self.stack.all().len(), STACK as u64))
        }
        if LAZY && self.cp + 1 + STACK_AHEAD > self.stacked[0] {
            self.more_stack(0, self.cp + 1);
        }
        self.slot(self.cp).set(v.0);
        self.cp += 1;
        Env {
            top: self.cp,
            ..env
        }
    }

    // Levels.

    pub fn inst_levels(&mut self, ls: Levels, args: Levels) -> Levels {
        let made = self.terms.build(&mut self.pen).inst_levels(ls, args);
        self.count_levels(self.terms.levels(made), args);
        made
    }

    pub fn inst_level(&mut self, l: Level, args: Levels) -> Level {
        let made = self.terms.build(&mut self.pen).inst_level(l, args);
        self.count_levels(&[made], args);
        made
    }

    pub fn level_max(&mut self, a: Level, b: Level) -> Level {
        let made = self.terms.build(&mut self.pen).level_max(a, b);
        self.count_levels(&[made], Levels::NONE);
        made
    }

    /// By their size, whether they were made now or found.
    #[inline(always)]
    pub fn count_levels(&mut self, made: &[Level], args: Levels) {
        let words: usize = made.iter().map(|&l| self.terms.level_words(l).len()).sum();
        if words >= 64 {
            let each = 1 + self.terms.levels(args).len() / 16;
            self.meter.tick(words as u64 / 64 * each as u64);
        }
    }
}

#[cfg(all(test, windows, not(miri)))]
mod tests {
    use super::*;
    use std::panic::{AssertUnwindSafe, catch_unwind};

    #[test]
    fn a_task_that_finds_no_room_for_its_stack_resets_within_what_is_committed() {
        // (the limit on commits lasts as long as the process, so a process of its own takes the test)
        const CHILD: &str = "ANTT_JUDGE_NO_ROOM_CHILD";
        if std::env::var_os(CHILD).is_none() {
            let name = "machine::tests::a_task_that_finds_no_room_for_its_stack_resets_within_what_is_committed";
            let ran = std::process::Command::new(std::env::current_exe().expect("this test"))
                .args(["--exact", name, "--nocapture"])
                .env(CHILD, "1")
                .output()
                .expect("a process");
            assert!(
                ran.status.success(),
                "{}{}",
                String::from_utf8_lossy(&ran.stdout),
                String::from_utf8_lossy(&ran.stderr)
            );
            return;
        }
        let (g, memory) = (Globals::new(1 << 16), Memory::new(1 << 28).expect("room"));
        let mut m = Machine::new(&g, &memory);
        m.begin(u64::MAX, u64::MAX, 0);
        crate::raw::commit_at_most(200 << 20);
        let to = m.context + (1 << 25);
        let said = catch_unwind(AssertUnwindSafe(|| m.raise_sp(to)));
        assert!(said.is_err(), "the commit of 256 MiB was refused");
        assert!(m.high <= m.stacked[1]);
        m.reset();
    }
}
