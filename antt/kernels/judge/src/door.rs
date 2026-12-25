// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The calls of the wire (docs/kernel/wire.md).

use crate::globals::{Body, DataId, Decl, Def, DefId, Globals, ItemId};
use crate::limit::{Limit, No, Res, stack_address, want};
use crate::load::{Buffers, CUT, K, Loader, Reader, T, Told, extension, skim};
use crate::machine::Machine;
use crate::raw::{Tied, address_space, is_short};
use crate::reads::{MARKS, Read};
use crate::term::{Node, Pen, Tm};
use crate::value::PLACE;
use crate::{bind, check, data, held, kan, text};
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::sync::atomic::Ordering::{Acquire, Relaxed};
use std::sync::{Arc, Mutex};

/// One for a session. (None: it could not begin, and every frame meets the limit of memory.)
pub struct Kernel(Option<Arc<Session>>);

/// It may outlive the borrow of its kernel.
pub struct Door {
    session: Option<Arc<Session>>,
    told: Told,
    /// it has said `false`
    shut: bool,
    /// where the hand lies that it used last, which its core may still have in its cache
    last: usize,
}

struct Session {
    /// those that no exchange is using
    #[expect(clippy::vec_box, reason = "a door knows its last hand by its place")]
    hands: Mutex<Vec<Box<Hand>>>,
    /// for the names of frames that get no hand
    spare: Mutex<Pen>,
    g: Arc<Globals>,
}

/// What an exchange works with.
struct Hand {
    m: Tied,
    /// the words of its heap, and how many there may be
    room: usize,
    most: usize,
    /// the words that it keeps for a large task
    kept: usize,
    /// steps, bytes and the floor of the stack
    limits: (u64, u64, usize),
    buf: Buffers,
    /// what the terms of the part in hand mention
    own: Box<[u32]>,
    /// the table and the id of the declaration in hand, which is none of its own reads
    declared: Option<(u8, u32)>,
}

#[derive(PartialEq)]
enum Said {
    Yes,
    Differ,
    No(No),
    Limit(Limit),
}

const ON_TRUST: u8 = 16;
/// The steps of a task that may be in vain.
const SHORT: u64 = 1 << 13;
/// The steps of the task that types what is derived from a declaration.
const DERIVED: u64 = 1 << 17;
/// The steps that reading has if the frame's limit is lower.
const READING: u64 = 1 << 25;
/// What the hands that no exchange is using may keep in all.
const KEPT: usize = 1 << 26;
/// A fault of the kernel's own: no answer, but these words in its place.
const BROKE: No = No("the kernel broke");
const FULL: No = No("the kernel has no room left");
/// Words of a heap.
const LEAST: usize = 1 << 19;
const MOST: usize = 1 << if usize::BITS == 64 { PLACE } else { 28 };
/// The most where address space is limited. (At 32 bits [`most_room`] stays below it.)
const ROOMY: usize = 1 << if usize::BITS == 64 { 32 } else { 28 };

impl Session {
    fn begin() -> Session {
        // up to a quarter of the address space, in words of four bytes
        let g = Globals::new(1 << (address_space() / 16).clamp(1 << 20, 1 << 31).ilog2());
        let rules = kan::start(&g, &mut Pen::default());
        assert!(g.rules.set(rules).is_ok());
        Session {
            hands: Mutex::default(),
            spare: Mutex::default(),
            g: Arc::new(g),
        }
    }
}

impl Kernel {
    pub fn open() -> Kernel {
        Kernel(within(Session::begin).ok().map(Arc::new))
    }

    pub fn connect(&self) -> Door {
        Door {
            session: self.0.clone(),
            told: Told::default(),
            shut: false,
            last: 0,
        }
    }
}

/// A frame is in progress while this lives.
struct InProgress<'a>(&'a std::sync::atomic::AtomicU32);

impl Drop for InProgress<'_> {
    fn drop(&mut self) {
        self.0.fetch_sub(1, std::sync::atomic::Ordering::AcqRel);
    }
}

impl Door {
    /// Runs on the caller's thread, and does not go below the address `floor` of its stack (0: no limit).
    /// `false`: the bytes are no frame, or the kernel broke; the door is not used again. It never unwinds.
    pub fn exchange(&mut self, frame: &[u8], floor: usize, answer: &mut Vec<u8>) -> bool {
        let Some(session) = self.session.as_deref() else {
            answer.extend([3, Limit::Memory as u8, 0, 0, 0, 0, 0, 0, 0]);
            return true;
        };
        // (a binding asks that no other frame is in progress: `wire.md`; `bind` asserts it in every build)
        session
            .g
            .busy
            .fetch_add(1, std::sync::atomic::Ordering::AcqRel);
        let _busy = InProgress(&session.g.busy);
        let (told, last, from) = (&mut self.told, &mut self.last, answer.len());
        let whole = || {
            let deep = stack_address() < floor.saturating_add(1 << 19);
            // (address: it picks among idle hands, which are alike)
            let place = |hand: &Hand| std::ptr::from_ref(hand).addr();
            let idle = || {
                let mut hands = session.hands.lock().expect("hands");
                let own = hands.iter().position(|hand| place(hand) == *last);
                own.map(|at| hands.swap_remove(at)).or_else(|| hands.pop())
            };
            let hand = || idle().or_else(|| Hand::new(&session.g).map(Box::new));
            let Some(mut hand) = (!deep).then(hand).flatten() else {
                let r = &mut Reader(frame);
                let met = (r.uint()?, r.uint()?, told.len()).2;
                skim(
                    &session.g,
                    &mut session.spare.lock().unwrap_or_else(|it| it.into_inner()),
                    told,
                    met,
                    r,
                )?;
                let met = if deep { Limit::Stack } else { Limit::Memory };
                answer.extend([3, met as u8, 0, 0, 0, 0, 0, 0, 0]);
                return Ok(());
            };
            let framed = hand.answer(&session.g, told, frame, floor, answer);
            *last = place(&hand);
            hand.kept = hand.m.with(|m| m.kept());
            let idle = || -> usize {
                session
                    .hands
                    .lock()
                    .expect("hands")
                    .iter()
                    .map(|it| it.kept)
                    .sum()
            };
            if hand.kept > 0 && hand.kept + idle() > KEPT {
                hand.m.with(|m| m.rest());
                hand.kept = 0;
            }
            session.hands.lock().expect("hands").push(hand);
            framed
        };
        let said = if self.shut {
            Ok(Err(CUT))
        } else {
            catch_unwind(AssertUnwindSafe(whole))
        };
        // (a limit here was met while the door was told the frame's names, so that it cannot go on)
        let ended = |payload: Box<dyn std::any::Any + Send>| {
            Err(if payload.is::<Limit>() { FULL } else { BROKE })
        };
        if let Err(no) = said.unwrap_or_else(ended) {
            answer.truncate(from);
            answer.extend(no.0.as_bytes());
            self.shut = true;
        }
        !self.shut
    }
}

/// What `work` gives, or the limit that it met. None: it broke.
fn within<T>(work: impl FnOnce() -> T) -> Result<T, Option<Limit>> {
    catch_unwind(AssertUnwindSafe(work)).map_err(|payload| payload.downcast_ref().copied())
}

fn put(out: &mut Vec<u8>, mut n: u64) {
    while n >= 128 {
        out.push(n as u8 | 128);
        n >>= 7;
    }
    out.push(n as u8);
}

/// The words of the largest heap: under a limit, with all that belongs to it, about an eighth of the address space.
fn most_room() -> usize {
    match is_short() {
        true => 1 << (address_space() / 16 / 13 * 3).clamp(LEAST, ROOMY).ilog2(),
        false => MOST,
    }
}

/// Where address space is free, all that a frame allows; else, or with no limit, a part, which grows on need.
fn first_room(most: usize, bytes: u64) -> usize {
    match most {
        ROOMY.. if bytes == u64::MAX => ROOMY,
        ROOMY.. => ((bytes / 8).min(most as u64 - 128) as usize + 128)
            .next_power_of_two()
            .max(LEAST),
        most => (most / 64).clamp(LEAST, 1 << 23),
    }
}

fn is_type(ty: Tm) -> impl Fn(&mut Machine) -> Res<bool> {
    move |m| check::definition(m, ty, None).map(|()| true)
}

/// What stands past the hypotheses with which the type begins.
fn past_faces(g: &Globals, mut ty: Tm) -> Tm {
    while let Node::Pi(phi, rest) = g.terms.node(ty)
        && let Node::PrfSort(_) = g.terms.node(phi)
        && !cfg!(antt_plain_way)
    {
        ty = rest;
    }
    ty
}

impl Hand {
    fn new(g: &Arc<Globals>) -> Option<Hand> {
        let room = LEAST;
        let (limits, buf, own, declared) = Default::default();
        Some(Hand {
            m: Tied::new(g.clone(), room)?,
            room,
            most: most_room(),
            kept: 0,
            limits,
            buf,
            own,
            declared,
        })
    }

    /// An error: there is no answer.
    fn answer(
        &mut self,
        g: &Globals,
        told: &mut Told,
        frame: &[u8],
        floor: usize,
        out: &mut Vec<u8>,
    ) -> Res {
        let r = &mut Reader(frame);
        self.limits = (r.uint()?, r.uint()?, floor);
        let mut said = Said::Yes;
        (self.own, self.declared) = Default::default();
        self.m.with(|m| m.reads.reset());
        let (mut cost, parts) = ((0, 0), r.0.len());
        while !r.0.is_empty() && matches!(said, Said::Yes) {
            let (from, met) = (r.0, told.len());
            // a part that is checked or judged is its frame's only one (what it would add is refused before it stands)
            let alone = matches!(from[0], 1..=5 | 9);
            want(!alone || from.len() == parts, CUT.0)?;
            self.m.meter().begin(self.limits.0.max(READING), floor);
            self.m.with(|m| m.session = g.epoch.load(Acquire) + 1);
            said = match within(|| self.part(g, told, r, &mut cost)) {
                Ok(said) => said.unwrap_or_else(Said::No),
                Err(limit) => limit.map_or(Said::No(BROKE), Said::Limit),
            };
            self.buf.pen.drop_draft(&g.terms);
            self.m.with(|m| m.pen.begin_task(m.terms));
            want(
                !alone || r.0.is_empty() || matches!(said, Said::Limit(_) | Said::No(BROKE)),
                CUT.0,
            )?;
            // after any answer the door has been told all that the frame tells
            if !r.0.is_empty() && !matches!(said, Said::Yes | Said::No(CUT | BROKE)) {
                skim(g, &mut self.buf.pen, told, met, &mut Reader(from))?;
            }
        }
        match said {
            Said::Yes => out.push(0),
            Said::Differ => out.push(1),
            Said::No(no @ (CUT | BROKE)) => return Err(no),
            Said::No(No(kind)) => {
                out.extend([2, kind.len() as u8]);
                out.extend(kind.as_bytes());
            }
            Said::Limit(kind) => {
                let (kind, most) = match kind {
                    Limit::Steps => (kind, self.limits.0),
                    Limit::Bytes => (kind, self.limits.1),
                    Limit::Full => (Limit::Rows, 0),
                    _ => (kind, 0),
                };
                out.extend([3, kind as u8]);
                ([cost.1, most, cost.0].into_iter()).for_each(|n| put(out, n));
            }
        }
        [0, cost.0, cost.1, cost.1]
            .into_iter()
            .for_each(|n| put(out, n));
        self.m.with(|m| {
            m.reads.all(g, &self.own, |what, id| {
                if self.declared != Some((what >> 2, id)) {
                    out.push(what);
                    put(out, id.into());
                }
            });
            if cost.1 > 1 << 22 {
                m.reset();
            }
        });
        self.buf.shrink();
        // where address space is short, what has grown gives it back
        let usual = first_room(self.most, 0);
        if self.most < ROOMY
            && self.room > usual
            && let Some(m) = self.m.another(usual)
        {
            (self.m, self.room) = (m, usual);
        }
        Ok(())
    }

    /// The task's answer, in the first way that gives one and the first room that is large enough.
    fn task(
        &mut self,
        first: &[DefId],
        cost: &mut (u64, u64),
        work: impl Fn(&mut Machine) -> Res<bool>,
    ) -> Res<Said> {
        let (mut wider, session) = (
            first_room(self.most, self.limits.1),
            self.m.with(|m| m.session),
        );
        loop {
            for words in [wider, wider.min(ROOMY)] {
                if words > self.room
                    && let Some(m) = self.m.another(words)
                {
                    (self.m, self.room) = (m, words);
                }
            }
            let last = self.room >= self.most || self.room < wider;
            let said = self.m.with(|m| {
                m.begin(self.limits.0, self.limits.1, self.limits.2);
                m.session = session;
                m.first.clear();
                m.first.extend(first);
                m.first.sort_unstable();
                let said;
                (said, *cost) = m.in_some_way(last, |m| match within(|| work(m)) {
                    Ok(_) if m.meter.overdrawn() => Err(Limit::Steps),
                    Ok(said) => Ok(said),
                    Err(Some(limit)) => Err(limit),
                    Err(None) => Ok(Err(BROKE)),
                });
                said
            });
            let last = std::mem::replace(&mut wider, (16 * self.room).min(self.most));
            match said {
                Ok(said) => return Ok(if said? { Said::Yes } else { Said::Differ }),
                Err(Limit::Memory) if wider > self.room && wider != last => {}
                Err(limit) => return Ok(Said::Limit(limit)),
            }
        }
    }

    fn loader<'a, 'b>(&'a mut self, g: &'a Globals, told: &'a mut Told) -> Loader<'a, 'b> {
        Loader::new(g, &mut self.buf, told, self.m.meter(), self.limits.1)
    }

    /// With the part's nodes read, to be built as a draft.
    fn draft<'a, 'b>(
        &'a mut self,
        g: &'a Globals,
        told: &'a mut Told,
        r: &mut Reader<'b>,
    ) -> Res<Loader<'a, 'b>> {
        self.buf.pen.begin_draft();
        let mut l = self.loader(g, told);
        l.nodes(r, None)?;
        Ok(l)
    }

    fn part(
        &mut self,
        g: &Globals,
        told: &mut Told,
        r: &mut Reader,
        cost: &mut (u64, u64),
    ) -> Res<Said> {
        let tag = r.u8()?;
        let def = |r: &mut Reader| match g.standing(0, r.u32()?) {
            Some(id) if matches!(g.item(id.0).decl, Decl::Def(_)) => Ok(DefId(id.0)),
            _ => Err(CUT),
        };
        match tag {
            0 => {
                let (outer, name) = (r.u32()?, r.text()?);
                let id = text::BUILT_IN
                    .iter()
                    .position(|it| it[0] == name)
                    .ok_or(CUT)? as u32;
                let free = outer < 1 << 31 && g.standing(0, outer).is_none();
                want(
                    free && g
                        .item(id)
                        .outer
                        .compare_exchange(u32::MAX, outer, Relaxed, Relaxed)
                        .is_ok(),
                    CUT.0,
                )?;
                want(g.stand(ItemId(id)), CUT.0).map(|()| Said::Yes)
            }
            1..=3 | 17..=19 => self.admit(g, told, r, tag, cost),
            4 | 20 => {
                let d = def(r)?;
                want(g.waits(d), CUT.0)?;
                let mut l = self.draft(g, told, r)?;
                let root = l.root_number(r)?;
                let body = l.closed([(root, T)], g.def(d).levels);
                let (named, kept) = (l.mentions(&[root]), l.kept(&[root], false));
                let mut own = [g.item(d.0).mentions.own(), &named[..]].concat();
                g.defs_in([g.def(d).ty], &mut own);
                self.own = own.into();
                let [mut body] = body?;
                if tag == 4 {
                    want(r.0.is_empty(), CUT.0)?;
                    g.may_give(d, &named)?;
                }
                // (as if type and body had come together, so that it counts and reads the same)
                let whole = |m: &mut Machine| check::definition(m, g.def(d).ty, Some(body));
                let said = match tag {
                    4 => self.task(&[], cost, |m| whole(m).map(|()| true))?,
                    _ => Said::Yes,
                };
                if matches!(said, Said::Yes) {
                    g.terms.build(&mut self.buf.pen).keep_draft([&mut body]);
                    g.give(d, Some((body, &named, kept)))?;
                }
                Ok(said)
            }
            9 => {
                let d = def(r)?;
                want(g.def(d).gift.as_ref().is_some_and(|it| it.checked), CUT.0)?;
                let mut l = self.draft(g, told, r)?;
                let root = l.root_number(r)?;
                let body = l.closed([(root, T)], g.def(d).levels);
                self.own = l.mentions(&[]);
                self.declared = Some(g.outer(ItemId(d.0)));
                let [body] = body?;
                let earlier = self.own.iter().all(|&it| it & !MARKS < d.0);
                want(earlier, "UnknownDefinition")?;
                self.task(&[], cost, |m| {
                    m.reads.note(Read::Text, d.0);
                    check::element(m, g.def(d).ty, body).map(|()| true)
                })
            }
            5 => {
                let mut l = self.draft(g, told, r)?;
                let first = r.list(|r| g.standing(0, r.u32()?).map(|id| DefId(id.0)).ok_or(CUT))?;
                let (levels, kind) = (r.texts()?, r.u8()?);
                want(kind < 4, CUT.0)?;
                let (a, b) = (l.root_number(r)?, l.root_number(r)?);
                let c = if kind == 2 { l.root_number(r)? } else { a };
                let [at_a, at_b] = [[K, T], [K, K], [T, T], [K, T]][usize::from(kind)];
                let terms = l.closed([(c, K), (a, at_a), (b, at_b)], levels);
                self.own = l.mentions(&[]);
                let [ty, a, b] = terms?;
                if kind == 3 {
                    want(first.is_empty(), CUT.0)?;
                    return match self.stated([past_faces(g, a), a], false, cost).0? {
                        Said::Yes => {
                            let reads = self.m.with(|m| m.reads.noted());
                            self.after(*cost, &reads, cost, |m| check::element(m, a, b))
                        }
                        other => Ok(other),
                    };
                }
                self.task(&first, cost, |m| match kind {
                    0 => check::definition(m, a, Some(b)).map(|()| true),
                    _ => check::equal(m, a, b, (kind == 2).then_some(ty)),
                })
            }
            6 => {
                let (x, data) = (
                    extension(r.bytes()?).ok_or(CUT)?,
                    g.standing(1, r.u32()?).ok_or(CUT)?,
                );
                self.task(&[], cost, |m| {
                    bind::bind_sort(m, x, DataId(data.0)).map(|()| true)
                })
            }
            7 => {
                let (x, k, d) = (extension(r.bytes()?).ok_or(CUT)?, r.uint()?, def(r)?);
                bind::bind_op(g, x, k, d).map(|()| Said::Yes)
            }
            8 => {
                let d = def(r)?;
                want(g.waits(d), CUT.0)?;
                g.give(d, None).map(|()| Said::Yes)
            }
            _ => Err(CUT),
        }
    }

    fn admit(
        &mut self,
        g: &Globals,
        told: &mut Told,
        r: &mut Reader,
        tag: u8,
        cost: &mut (u64, u64),
    ) -> Res<Said> {
        let (outer, table, trusted) = (r.u32()?, tag % ON_TRUST - 1, tag > ON_TRUST);
        want(outer < 1 << 31 && g.standing(table, outer).is_none(), CUT.0)?;
        if table == 0 {
            return self.define(g, told, r, outer, trusted, cost);
        }
        self.declared = Some((table, outer));
        // (no draft: what is derived from a declaration is made of its terms, by any door)
        let (id, mut l) = (g.new_id(), self.loader(g, told));
        let item = match table {
            1 => l.data(r, outer, id),
            _ => l.record(r, outer),
        };
        let faces = l.faces;
        if !trusted || item.is_err() {
            self.own = l.mentions(&[]);
        }
        // (what it names stood before the frame was sent, and so has a lower id)
        let item = item?;
        want(trusted || r.0.is_empty(), CUT.0)?;
        let earlier = |&it: &u32| it & !MARKS < id.0;
        want(item.mentions.own().iter().all(earlier), CUT.0)?;
        g.put(id, item);
        data::install(g, &mut self.buf.pen, self.m.meter(), id)?;
        faces?;
        let said = match trusted {
            true => Said::Yes,
            false => self.task(&[], cost, |m| check::item(m, id).map(|()| true))?,
        };
        if table == 1 && !trusted && matches!(said, Said::Yes) {
            // (a task apart: it adds to no cost and no reads, and its limits say nothing)
            let reads = self.m.with(|m| std::mem::take(&mut m.reads));
            let derived = |m: &mut Machine| m.derived(DataId(id.0)).map(|()| true);
            let steps = self.limits.0;
            self.limits.0 = steps.min(DERIVED);
            let derived = self.task(&[], &mut (0, 0), derived);
            self.limits.0 = steps;
            self.m.with(|m| m.reads = reads);
            want(derived.is_ok(), "Internal")?;
        }
        want(!matches!(said, Said::Yes) || g.stand(id), CUT.0).map(|()| said)
    }

    /// Whether `ty` is a type, and whether a first task found that of `rest`, which is `ty` or what stands past its
    /// hypotheses. That task is short if they differ, or if it is to go `as_if` they did; its cost is told only at a yes.
    fn stated(
        &mut self,
        [rest, ty]: [Tm; 2],
        as_if: bool,
        cost: &mut (u64, u64),
    ) -> (Res<Said>, bool) {
        let (steps, short) = (self.limits.0, rest != ty || as_if);
        self.limits.0 = if short { steps.min(SHORT) } else { steps };
        let said = self.task(&[], cost, is_type(rest));
        self.limits.0 = steps;
        match said {
            Ok(Said::Limit(Limit::Steps | Limit::Bytes | Limit::Stack)) | Err(_)
                if short && said != Err(BROKE) =>
            {
                let reads = self.m.with(|m| m.reads.noted());
                let whole = |m: &mut Machine| check::definition(m, ty, None);
                (self.after((0, 0), &reads, cost, whole), false)
            }
            Ok(Said::Yes) => (said, true),
            _ => (said, false),
        }
    }

    /// Runs a second task for one part. Each is held to the limits, so the cost is that of the dearer, or of the one that met a limit.
    fn after(
        &mut self,
        first: (u64, u64),
        reads: &[u32],
        cost: &mut (u64, u64),
        work: impl Fn(&mut Machine) -> Res,
    ) -> Res<Said> {
        let said = self.task(&[], cost, |m| work(m).map(|()| true));
        self.m.with(|m| m.reads.again(reads));
        if !matches!(said, Ok(Said::Limit(_))) {
            *cost = (cost.0.max(first.0), cost.1.max(first.1));
        }
        said
    }

    /// Whether the definition is well typed. The statement of a seal is typed once, with the definition that holds its body.
    /// `holds`: it is such a definition. `opening`: what the face and the term of a seal mention.
    fn typed(
        &mut self,
        g: &Globals,
        def: &mut Def,
        (holds, opening): (bool, Option<Box<[u32]>>),
        cost: &mut (u64, u64),
    ) -> Res<Said> {
        let (ty, (steps, bytes, _)) = (def.ty, self.limits);
        match (def.body, g.terms.node(ty)) {
            (Body::Defined(t), _) => self.task(&[], cost, |m| {
                check::definition(m, ty, Some(t)).map(|()| true)
            }),
            _ if cfg!(antt_plain_way) => self.task(&[], cost, is_type(ty)),
            (Body::Late, _) if holds => {
                let (said, alone) = self.stated([past_faces(g, ty), ty], false, cost);
                let own = &self.own;
                let found = || {
                    (
                        [steps, bytes],
                        *cost,
                        self.m.with(|m| m.reads.noted_with(own)),
                    )
                };
                def.gift.as_mut().expect("a late body").stated = alone.then(found);
                said
            }
            (Body::Sealed, Node::Sub(a, _, u))
                if let Some((d, _)) = g.terms.def(data::spine(&g.terms, u).0) =>
            {
                let held = g.def(d);
                let past = past_faces(g, held.ty) == a;
                let found = (held.gift.as_ref()).and_then(|it| it.stated.as_ref());
                let found = found.filter(|it| it.0 == [steps, bytes] && past);
                if let Some(opening) = opening.filter(|_| past || held.ty == a) {
                    // (for the base, what the holder's type mentions, so that it reads the same written out or by name)
                    let mut own = opening.into_vec();
                    if found.is_none() {
                        own.extend(g.item(d.0).mentions.own());
                        g.defs_in([held.ty], &mut own);
                    }
                    self.own = own.into();
                }
                let (first, reads) = match found {
                    Some((_, first, reads)) => (*first, reads.clone()),
                    None => match self.stated([a; 2], held.ty != a, cost).0? {
                        Said::Yes => (*cost, self.m.with(|m| m.reads.noted())),
                        other => return Ok(other),
                    },
                };
                self.after(first, &reads, cost, |m| check::subtype(m, ty))
            }
            _ => self.task(&[], cost, is_type(ty)),
        }
    }

    fn define(
        &mut self,
        g: &Globals,
        told: &mut Told,
        r: &mut Reader,
        outer: u32,
        trusted: bool,
        cost: &mut (u64, u64),
    ) -> Res<Said> {
        if !trusted {
            self.buf.pen.begin_draft();
        }
        let mut l = self.loader(g, told);
        let item = l.def(r, outer);
        let opening = l.opening.filter(|_| !trusted).map(|it| l.mentions(&it));
        let holds = l.holds;
        if !trusted || item.is_err() {
            self.own = l.mentions(&[]);
        }
        let mut item = item?;
        want(trusted || r.0.is_empty(), CUT.0)?;
        let roots = match &mut item.decl {
            Decl::Def(def) => {
                if def.body == Body::Sealed {
                    held::install_seal(g, &mut self.buf.pen, self.m.meter(), def)?;
                }
                if !trusted {
                    match self.typed(g, def, (holds, opening), cost)? {
                        Said::Yes => {}
                        other => return Ok(other),
                    }
                    def.gift.iter_mut().for_each(|it| it.checked = holds);
                }
                let body = match &mut def.body {
                    Body::Defined(t) => Some(t),
                    _ => None,
                };
                [Some(&mut def.ty), body]
            }
            Decl::Symbol(symbol) => {
                held::install_symbol(g, self.m.meter(), symbol)?;
                [Some(&mut symbol.bound), None]
            }
            _ => unreachable!(),
        };
        g.terms
            .build(&mut self.buf.pen)
            .keep_draft(roots.into_iter().flatten());
        let id = g.new_id();
        g.put(id, item);
        want(g.stand(id), CUT.0).map(|()| Said::Yes)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_built_in_definitions_are_typed() {
        let kernel = Kernel::open();
        let g = &kernel.0.as_ref().expect("a session").g;
        let mut hand = Hand::new(g).expect("room");
        hand.limits = (1 << 20, 1 << 30, 0);
        for d in 0..text::BUILT_IN.len() as u32 {
            let def = g.def(DefId(d));
            let Body::Defined(body) = def.body else {
                panic!("a body")
            };
            let said = hand.task(&[], &mut (0, 0), |m| {
                check::definition(m, def.ty, Some(body)).map(|()| true)
            });
            assert!(matches!(said, Ok(Said::Yes)), "{d}");
        }
    }

    /// The kernel's arithmetic relies on overflow checks, which the host sets (docs/overview.md).
    #[test]
    fn an_overflow_panics() {
        let successor = |n: u8| n + 1;
        assert!(std::panic::catch_unwind(|| successor(std::hint::black_box(255))).is_err());
    }
}
