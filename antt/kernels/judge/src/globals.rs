// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The table of items, which all doors share. An item's id here is its place in the table; `outer` is the wire's.

use crate::hash::Map;
use crate::raw::Apart;
use crate::term::{Level, SYM, Terms, Tm, ids};
use std::sync::atomic::Ordering::{Acquire, Relaxed, Release};
use std::sync::atomic::{AtomicU8, AtomicU32, AtomicUsize};
use std::sync::{Mutex, OnceLock};

ids!(
    ItemId,
    DefId,
    DataId,
    RecId,
    SymId,
    /// Below 2²⁴.
    ConId
);

const MAX_CONS: usize = 1 << 24;
pub(crate) const MAX_ROWS: usize = 1 << 26;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Body {
    Defined(Tm),
    Axiom,
    /// the declared type is to be `Sub A φ u`
    Sealed,
    /// it may come later: [`Globals::given`]
    Late,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Given {
    Not,
    /// an axiom from now on
    Never,
    Body(Tm),
}

pub struct Def {
    pub levels: u32,
    pub ty: Tm,
    pub body: Body,
    /// the higher unfolds first; the high half, then the low
    pub rank: [u64; 2],
    /// of a late body
    pub gift: Option<Box<Gift>>,
    /// 0, or one more than the number of the native operation that is bound to it (native.rs)
    pub native: AtomicU8,
    /// of a sealed constant: [`Def::face`]
    pub face: AtomicU32,
    /// what shape.rs has found of the body; 0 until then
    pub shape: std::sync::atomic::AtomicU64,
}

#[derive(Default)]
pub struct Gift {
    /// 0, 1 for never, or the term
    pub body: AtomicU32,
    /// `Globals::epoch` as it stood when that was given
    pub at: AtomicU32,
    /// the items that the term mentions
    pub mentions: OnceLock<Mentions>,
    /// it is of kind 5, and its type was checked
    pub checked: bool,
    /// of a type `A` or `[φ] → … → A`: A was found to be a type where nothing is assumed, under these limits, at this cost and
    /// with these reads
    pub stated: Option<([u64; 2], (u64, u64), crate::reads::Noted)>,
}

pub struct Symbol {
    pub bound: Tm,
    pub rank: [u64; 2],
    pub derived: OnceLock<Box<crate::held::SymbolInfo>>,
}

pub type Tele = Box<[Tm]>;

pub struct Record {
    pub levels: u32,
    pub universe: Level,
    pub params: Tele,
    pub labels: crate::term::Labels,
    /// under the parameters and the earlier fields
    pub fields: Tele,
    pub derived: OnceLock<crate::data::RecordInfo>,
}

pub enum Field {
    /// its type, under the parameters and the earlier external fields
    Ext(Tm),
    /// under those, and the earlier domains
    Rec {
        doms: Tele,
        sort: u32,
        indices: Tele,
    },
}

pub struct Con {
    pub fields: Box<[Field]>,
    pub sort: u32,
    /// under the parameters and the external fields
    pub indices: Tele,
    pub dims: u32,
    /// [face, term], under the parameters, all fields and the dimensions
    pub boundary: Box<[[Tm; 2]]>,
}

pub struct Sort {
    pub indices: Tele,
}

pub struct Data {
    pub levels: u32,
    pub universe: Level,
    pub params: Tele,
    pub sorts: Box<[Sort]>,
    pub cons: Box<[Con]>,
    /// constructor k is `ConId(first_con.0 + k)`
    pub first_con: ConId,
    pub derived: OnceLock<crate::data::DataInfo>,
}

impl Data {
    pub fn info(&self) -> &crate::data::DataInfo {
        self.derived.get().expect("an installed declaration")
    }
}

pub enum Decl {
    Def(Def),
    Symbol(Symbol),
    Record(Box<Record>),
    Data(Box<Data>),
}

/// How many the type has, then those, then the others, each in order; nothing at all if there are none. Of a
/// definition they leave out the definitions, which can be read off its terms, unless the count has the mark `WHOLE`.
pub struct Mentions(Box<[u32]>);

impl Mentions {
    const WHOLE: u32 = 1 << 31;

    pub fn new(own: &[u32], all: &[u32], whole: bool) -> Mentions {
        let more = all.iter().filter(|it| own.binary_search(it).is_err());
        let count = (whole || own.len() + all.len() > 0).then_some(own.len() as u32);
        let count = count.map(|n| n | (u32::from(whole) * Self::WHOLE));
        Mentions(count.iter().chain(own).chain(more).copied().collect())
    }

    fn parts(&self) -> (&[u32], &[u32]) {
        (self.0.split_first()).map_or((&[], &[]), |(&n, rest)| {
            rest.split_at((n % Self::WHOLE) as usize)
        })
    }

    pub fn whole(&self) -> bool {
        self.0.first().is_some_and(|&n| n >= Self::WHOLE)
    }

    pub fn own(&self) -> &[u32] {
        self.parts().0
    }

    pub fn more(&self) -> &[u32] {
        self.parts().1
    }
}

const _: () = assert!(size_of::<OnceLock<Item>>() <= 88);

pub struct Item {
    /// its id on the wire
    pub outer: AtomicU32,
    /// the items that its type (of a declaration: any of its terms) and its body mention
    pub mentions: Mentions,
    /// of all its terms
    pub flags: u8,
    pub decl: Decl,
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Extension {
    Nat,
    Char,
    String,
}

#[derive(Clone, Copy)]
pub struct ConRef {
    pub data: DataId,
    /// its place in the declaration
    pub at: u32,
    pub fields: u32,
}

/// A table that grows by parts, so that no row moves: each twice the one before, up to 2¹⁴ rows.
struct Rows<T> {
    parts: Box<[Part<OnceLock<T>>]>,
    next: Apart<AtomicU32>,
}

impl<T> Rows<T> {
    fn new(most: usize) -> Self {
        Rows {
            parts: (0..(most >> 14) + 6).map(|_| OnceLock::new()).collect(),
            next: Apart::default(),
        }
    }

    #[inline]
    fn place(id: u32) -> (usize, usize) {
        let id = id as usize + 256;
        let bits = id.ilog2().min(14);
        (bits as usize + (id >> bits) - 9, id % (1 << bits))
    }

    /// The first of so many new ids, all below `most`.
    fn ids(&self, count: usize, most: usize) -> u32 {
        let more = |next: u32| (next as usize + count <= most).then(|| next + count as u32);
        self.next
            .0
            .try_update(Relaxed, Relaxed, more)
            .unwrap_or_else(|_| crate::limit::limit(crate::limit::Limit::Ids))
    }

    fn put(&self, id: u32, it: T) {
        let (part, at) = Self::place(id);
        let rows = self.parts[part].get_or_init(|| {
            (0..256usize << part.min(6))
                .map(|_| OnceLock::new())
                .collect()
        });
        assert!(rows[at].set(it).is_ok(), "one row an id");
    }

    #[inline]
    fn get(&self, id: u32) -> &T {
        let (part, at) = Self::place(id);
        self.parts[part]
            .get()
            .and_then(|rows| rows[at].get())
            .expect("a row")
    }
}

/// Rows that are made once one of them is written.
type Part<T> = OnceLock<Box<[T]>>;

pub struct Globals {
    pub terms: Terms,
    items: Rows<Item>,
    cons: Rows<ConRef>,
    /// the items that stand, each as its id plus one, by table and id on the wire, in a tree of three levels
    standing: Box<[Part<Part<AtomicU32>>]>,
    pub next_symbol: Apart<AtomicU32>,
    /// the sort of each extension, once it is bound
    pub bound: [OnceLock<DataId>; 3],
    /// moves at each gift and binding
    pub epoch: AtomicU32,
    /// the words of all machines' heaps
    pub rooms: AtomicUsize,
    /// moves at each binding
    pub bindings: AtomicU32,
    /// held while a gift is looked at for a circle and given; the levels that gifts have lowered (reads.rs)
    pub gifts: Mutex<Map<u32, u32>>,
    /// the frames in progress, all doors; a binding asks that it is the only one (bind.rs)
    pub busy: AtomicU32,
    /// bit k: the operation number k has its definition
    pub operations: AtomicU32,
    pub rules: OnceLock<crate::kan::Rules>,
}

impl Globals {
    /// With room for so many words of terms.
    pub fn new(words: usize) -> Globals {
        Globals {
            terms: Terms::new(words),
            items: Rows::new(MAX_ROWS),
            cons: Rows::new(MAX_CONS),
            standing: (0..3 << 9).map(|_| OnceLock::new()).collect(),
            next_symbol: Apart::default(),
            bound: Default::default(),
            epoch: AtomicU32::new(0),
            rooms: AtomicUsize::new(0),
            bindings: AtomicU32::new(1),
            gifts: Mutex::default(),
            busy: AtomicU32::new(0),
            operations: AtomicU32::new(0),
            rules: OnceLock::new(),
        }
    }

    pub fn new_id(&self) -> ItemId {
        ItemId(self.items.ids(1, MAX_ROWS))
    }

    pub fn put(&self, id: ItemId, item: Item) {
        self.items.put(id.0, item);
    }

    #[inline]
    pub fn item(&self, id: u32) -> &Item {
        self.items.get(id)
    }

    #[inline]
    pub fn standing(&self, table: u8, outer: u32) -> Option<ItemId> {
        let top = self
            .standing
            .get(usize::from(table) << 9 | (outer >> 22) as usize);
        let part = top.filter(|_| outer < 1 << 31)?.get()?[(outer >> 11) as usize % 2048].get()?;
        part[outer as usize % 2048]
            .load(Acquire)
            .checked_sub(1)
            .map(ItemId)
    }

    /// From now on the item stands, unless another has its id on the wire.
    pub fn stand(&self, id: ItemId) -> bool {
        fn open<T: Default>(part: &Part<T>, at: u32) -> &T {
            &part.get_or_init(|| (0..2048).map(|_| T::default()).collect())[at as usize % 2048]
        }
        let (table, outer) = self.outer(id);
        let top = &self.standing[usize::from(table) << 9 | (outer >> 22) as usize];
        let row = open(open(top, outer >> 11), outer);
        row.compare_exchange(0, id.0 + 1, Release, Relaxed).is_ok()
    }

    /// The flag that a reference to this item takes.
    pub fn sym(&self, id: u32) -> u8 {
        self.item(id).flags & SYM
    }

    #[inline]
    pub fn def(&self, d: DefId) -> &Def {
        let Decl::Def(it) = &self.item(d.0).decl else {
            unreachable!()
        };
        it
    }

    #[inline]
    pub fn symbol(&self, p: SymId) -> &Symbol {
        let Decl::Symbol(it) = &self.item(p.0).decl else {
            unreachable!()
        };
        it
    }

    #[inline]
    pub fn record(&self, r: RecId) -> &Record {
        let Decl::Record(it) = &self.item(r.0).decl else {
            unreachable!()
        };
        it
    }

    #[inline]
    pub fn data(&self, d: DataId) -> &Data {
        let Decl::Data(it) = &self.item(d.0).decl else {
            unreachable!()
        };
        it
    }

    #[inline]
    pub fn con(&self, c: ConId) -> ConRef {
        *self.cons.get(c.0)
    }

    /// Ids for the constructors of `data`, which have these numbers of fields (and dimensions or none); the first is returned.
    pub fn new_cons(&self, data: DataId, fields: &[(u32, bool)]) -> ConId {
        let first = self.cons.ids(fields.len(), MAX_CONS);
        for (at, &(fields, _)) in (0..).zip(fields) {
            self.cons.put(first + at, ConRef { data, at, fields });
        }
        ConId(first)
    }

    pub fn gift(&self, d: DefId) -> &Gift {
        self.def(d).gift.as_ref().expect("a late body")
    }

    pub fn given(&self, d: DefId) -> Given {
        match (self.def(d).gift.as_ref()).map_or(0, |it| it.body.load(Acquire)) {
            0 => Given::Not,
            1 => Given::Never,
            t => Given::Body(Tm(t)),
        }
    }

    /// Its rank, and the id that it has on the wire.
    pub fn rank(&self, d: DefId) -> ([u64; 2], u32) {
        let item = self.item(d.0);
        let Decl::Def(it) = &item.decl else {
            unreachable!()
        };
        (it.rank, item.outer.load(Relaxed))
    }

    /// The table and the id that the item has on the wire.
    pub fn outer(&self, id: ItemId) -> (u8, u32) {
        let item = self.item(id.0);
        let table = match item.decl {
            Decl::Def(_) | Decl::Symbol(_) => 0,
            Decl::Data(_) => 1,
            Decl::Record(_) => 2,
        };
        (table, item.outer.load(Relaxed))
    }

    pub fn sort_of(&self, x: Extension) -> Option<DataId> {
        self.bound[x as usize].get().copied()
    }
}
