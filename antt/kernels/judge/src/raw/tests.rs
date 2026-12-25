// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! Small enough for Miri (miri.sh), which judges each access; those named `threads` run under many schedules.

use super::*;
use crate::term::Tm;
use crate::value::{Kind, Val};
use std::sync::atomic::Ordering::{AcqRel, Acquire};
use std::thread::{scope, spawn};

/// A low part and three chunks.
const WORDS: usize = 4 * CHUNK;

#[test]
fn words_read_as_written_and_any_place_is_mapped() {
    let words = Words::new(WORDS);
    let mut chunk = words.chunk(false, 5).expect("room");
    let at = words.pushed(&mut chunk, &[1, 2, 3], &[4, 5]) as usize;
    assert_eq!(words.get(at, 5), [1, 2, 3, 4, 5]);
    assert_eq!(words.word(at + 4 + 7 * WORDS), 5);
    assert_eq!(as_words(words_as::<Tm>(words.get(at, 2))), [1, 2]);
    let longest = words.get(usize::MAX, usize::MAX);
    assert_eq!((longest.len(), longest.last()), (WORDS - 1, Some(&0)));
    prefetch(&longest[0]);
    let near = words.near(at + 3 * WORDS);
    assert_eq!((near.word(1), near.run(3, 2)), (2, &[4, 5][..]));
    let last = words.near(usize::MAX);
    let longest = last.run(usize::MAX, usize::MAX);
    assert_eq!((last.word(usize::MAX), longest.last()), (0, Some(&0)));
}

#[test]
fn chunks_lie_apart_and_end() {
    let words = Words::new(WORDS);
    let low = std::iter::repeat_with(|| words.chunk(true, 1).expect("room"));
    let low = Vec::from_iter(low.take(32).map(|it| it.next..it.end));
    assert!(low.is_sorted_by(|a, b| a.end <= b.start));
    assert!(low[30].end <= CHUNK && low[31].start == CHUNK);
    assert!(words.chunk(false, 2 * CHUNK).is_some() && words.chunk(false, 1).is_none());
    assert!(words.top() > WORDS && words.low_taken() == 32 << 10);
}

#[test]
fn a_draft_is_mended_taken_back_and_written_again() {
    let words = Words::new(WORDS);
    let [mut before, mut draft, mut after] = [(); 3].map(|()| words.chunk(false, 1).expect("room"));
    before.next = before.end - 1;
    let edges = [&mut before, &mut after].map(|it| words.pushed(it, &[9], &[]) as usize);
    let kept = words.pushed(&mut draft, &[7], &[]) as usize;
    let held = words.get(kept, 1);
    draft.mark();
    let at = words.pushed(&mut draft, &[1], &[2; 3000]) as usize;
    words.mended(&mut draft, at + 3000, 3);
    assert_eq!(words.get(at + 2999, 2), [2, 3]);
    draft.take_back();
    words.recycled(&mut draft);
    assert_eq!(words.pushed(&mut draft, &[4], &[5; 2000]) as usize, at);
    assert_eq!((words.word(at), words.word(at + 2000), held[0]), (4, 5, 7));
    assert_eq!(edges.map(|at| words.word(at)), [9, 9]);
}

#[test]
#[should_panic]
fn what_lies_before_the_mark_is_not_mended() {
    let words = Words::new(WORDS);
    let mut chunk = words.chunk(false, 1).expect("room");
    let at = words.pushed(&mut chunk, &[1], &[]);
    chunk.mark();
    words.mended(&mut chunk, at as usize, 2);
}

/// As term.rs does: a node is found by a row of the table, or by the link of a node that was found.
#[test]
fn threads_find_what_others_wrote() {
    let (words, table) = (Words::new(WORDS), zeroed::<AtomicU64>(4).expect("room"));
    scope(|s| {
        for k in 1..4 {
            let (words, table) = (&words, &table);
            s.spawn(move || {
                let mut chunk = words.chunk(false, 1).expect("room");
                for row in table.iter() {
                    let own = words.pushed(&mut chunk, &[k, k, 0], &[k]);
                    let node = row.compare_exchange(0, own.into(), AcqRel, Acquire).err();
                    let node = node.unwrap_or(own.into()) as usize;
                    let (head, ops) = (words.get(node, 2), words.get(node + 3, 1));
                    let over = words.pushed(&mut chunk, &[k, k, 0], &[]);
                    let link = words.link(node + 2);
                    let first = link.compare_exchange(0, over, AcqRel, Acquire).err();
                    let first = first.unwrap_or(over) as usize;
                    assert!(head == [ops[0]; 2] && words.word(first) == words.word(first + 1));
                }
            });
        }
    });
}

#[test]
fn threads_give_back_beside_readers() {
    let words = Words::new(WORDS);
    let [mut read, mut draft] = [(); 2].map(|()| words.chunk(false, 1).expect("room"));
    read.next = read.end - 2;
    let at = words.pushed(&mut read, &[1, 2], &[]) as usize;
    scope(|s| {
        s.spawn(|| assert_eq!(words.get(at, 2), [1, 2]));
        s.spawn(|| {
            words.pushed(&mut draft, &[3], &[]);
            draft.take_back();
            words.recycled(&mut draft);
        });
    });
}

#[test]
fn a_window_reaches_past_the_last_cell() {
    let cells = Cells::new(1 << 10).expect("room");
    let room = cells.room();
    let (last, all) = (room.from(1023), room.all());
    assert!(ensure(all) && ensure(&last[..]));
    last[0].set(5);
    last[0xffff].set(6);
    room.at(usize::MAX - 1).set(7);
    assert_eq!(
        [all[1023].get(), all[1022].get(), last[0xffff].get()],
        [5, 7, 6]
    );
    assert_eq!((room.place(last), all.len()), (1023, 1024));
}

#[test]
#[should_panic]
fn a_window_begins_in_its_room() {
    Cells::new(1 << 10).expect("room").room().from(1 << 10);
}

#[test]
fn what_is_released_is_zero_and_no_more() {
    let cells = Cells::new(4 * page()).expect("room");
    let all = cells.room().all();
    assert!(ensure(all));
    let marks = || {
        (0..all.len())
            .step_by(61)
            .chain([99, 100, all.len() - 8, all.len() - 7])
    };
    for part in [100..all.len() - 7, 100..105, 0..0, 0..all.len()] {
        marks().for_each(|k| all[k].set(1));
        commit(&all[part.clone()]);
        assert!(marks().all(|k| all[k].get() == 1));
        release(&all[part.clone()]);
        assert!(marks().all(|k| all[k].get() == u64::from(!part.contains(&k))));
    }
    spawn(move || cells.room().at(0).set(1))
        .join()
        .expect("it ends");
}

#[test]
fn a_machine_outlives_all_other_holders_of_its_tables() {
    let g = Arc::new(Globals::new(WORDS));
    let mut first = Tied::new(g, 1 << 19).expect("room");
    let made = |m: &mut Machine| {
        m.begin(1 << 20, 1 << 20, 0);
        let it = m.mk(Kind::Rec, 0, [Val::nat(1), Val::nat(2)]);
        m.parts(it).get(1).0
    };
    assert_eq!(first.with(made), Val::nat(2).0);
    let mut second = first.another(1 << 19).expect("room");
    drop(first);
    second.meter().begin(1, 0);
    let ended = spawn(move || {
        let it = second.with(made);
        drop(second);
        it
    });
    assert_eq!(ended.join().expect("it ends"), Val::nat(2).0);
}

/// (Miri maps nothing at a given address, and other systems need not.)
#[test]
#[cfg(all(target_os = "linux", not(miri)))]
fn words_grow_in_place_under_readers() {
    let (words, last) = (Words::begin(32 * FEW, true), AtomicU32::new(0));
    assert!(words.mask() < FEW && map(words.base.addr(), page()).is_none());
    scope(|s| {
        for _ in 0..4 {
            s.spawn(|| {
                while let Some(mut chunk) = words.chunk(false, 1) {
                    let place = chunk.next as u32;
                    let seen = last.swap(words.pushed(&mut chunk, &[place], &[]), AcqRel);
                    assert_eq!(words.word(seen as usize), seen);
                }
            });
        }
    });
    assert_eq!(words.mask() + 1, 32 * FEW);
}

/// Where memory is charged when it is committed, cells commit the pages that `ensure` names, and keep what they
/// hold when more is named; their address space goes back whole, committed in part or not.
#[cfg(all(windows, not(miri)))]
#[test]
fn cells_commit_what_is_named_and_go_back_whole() {
    let page = page();
    let cells = Cells::new(1 << 19).expect("room");
    let all = cells.room().all();
    assert_eq!(committed_in(all), 0);
    assert!(ensure(&all[..10]));
    assert_eq!(committed_in(all), page);
    all[5].set(7);
    assert!(ensure(&all[..3 * page / 8 + 1]));
    assert_eq!((committed_in(all), all[5].get()), (4 * page, 7));
    assert!(ensure(&all[all.len() - 2..]));
    assert_eq!(committed_in(all), 5 * page);
    assert!(ensure(&all[..0]));
    assert_eq!(committed_in(all), 5 * page);
    let at = all.as_ptr();
    drop(cells);
    assert!(freed(at));
}

/// What `mmap` and `munmap` are on WebAssembly (`allocator_map`), run on the host so that Miri sees it.
#[test]
fn a_mapping_from_the_allocator_is_zeroed_aligned_and_reused_clean() {
    super::allocator_map::exercise();
}
