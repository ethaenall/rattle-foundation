// Copyright 2026 The Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! The items that `extend` adds may leave their type open, as `Into::into`, `Default::default()` and `collect()` do. It
//! follows from what the collection holds, as with Rust's `Extend`. The output is that of rustc 1.97.1.

use std::collections::{BTreeMap, BTreeSet, BinaryHeap, HashMap, HashSet, LinkedList, VecDeque};

fn queue() {
    let mut names: VecDeque<String> = VecDeque::new();
    names.extend("a,b".split(',').map(Into::into));
    names.extend(["c"].map(|name| name.into()));
    let mut rows: VecDeque<Vec<u8>> = VecDeque::new();
    rows.extend((0..2).map(|_| Default::default()));
    rows.extend((1..3u8).map(|n| (0..n).collect()));
    println!("{names:?} {rows:?}");
}

fn list() {
    let mut names: LinkedList<String> = LinkedList::new();
    names.extend("a,b".split(',').map(Into::into));
    names.extend(["c"].map(|name| name.into()));
    let mut rows: LinkedList<Vec<u8>> = LinkedList::new();
    rows.extend((0..2).map(|_| Default::default()));
    rows.extend((1..3u8).map(|n| (0..n).collect()));
    println!("{names:?} {rows:?}");
}

fn heap() {
    let mut names: BinaryHeap<String> = BinaryHeap::new();
    names.extend("a,b".split(',').map(Into::into));
    names.extend(["c"].map(|name| name.into()));
    let mut rows: BinaryHeap<Vec<u8>> = BinaryHeap::new();
    rows.extend((0..2).map(|_| Default::default()));
    rows.extend((1..3u8).map(|n| (0..n).collect()));
    println!("{:?} {:?}", names.into_sorted_vec(), rows.into_sorted_vec());
}

fn ordered() {
    let mut names: BTreeSet<String> = BTreeSet::new();
    names.extend("a,b".split(',').map(Into::into));
    names.extend(["c"].map(|name| name.into()));
    let mut rows: BTreeSet<Vec<u8>> = BTreeSet::new();
    rows.extend((0..2).map(|_| Default::default()));
    rows.extend((1..3u8).map(|n| (0..n).collect()));

    let mut ages: BTreeMap<String, u32> = BTreeMap::new();
    ages.extend((0..2).map(|_| Default::default()));
    ages.extend([("a", 1u8)].map(|(name, age)| (name.into(), age.into())));
    println!("{names:?} {rows:?} {ages:?}");
}

/// Each holds one item, since the order of more is any.
fn hashed() {
    let mut names: HashSet<String> = HashSet::new();
    names.extend("a,a".split(',').map(Into::into));
    names.extend(["a"].map(|name| name.into()));
    let mut rows: HashSet<Vec<u8>> = HashSet::new();
    rows.extend((0..2).map(|_| Default::default()));
    rows.extend((0..1u8).map(|n| (0..n).collect()));

    let mut ages: HashMap<String, u32> = HashMap::new();
    ages.extend((0..2).map(|_| Default::default()));
    let mut heights: HashMap<String, u32> = HashMap::new();
    heights.extend([("a", 1u8)].map(|(name, height)| (name.into(), height.into())));
    println!("{names:?} {rows:?} {ages:?} {heights:?}");
}

/// Here the items choose what the collection holds, or they are references to `Copy` ones.
fn closed() {
    let mut queue = VecDeque::new();
    queue.extend([1u8, 2]);
    let more = queue.clone();
    queue.extend(&more);
    queue.extend(&[3]);
    let mut list = LinkedList::new();
    list.extend("a,b".split(','));
    let mut heap = BinaryHeap::new();
    heap.extend([1u8]);
    heap.extend(&[4]);
    let mut map = BTreeMap::new();
    map.extend([(1u8, 'a')]);
    map.extend([(&2, &'b')]);
    let mut set = BTreeSet::new();
    set.extend([3u8]);
    let others = BTreeSet::from([5, 4]);
    set.extend(&others);
    set.extend(&[1, 3]);
    println!("{queue:?} {list:?} {:?} {map:?} {set:?}", heap.pop());
}

fn main() {
    queue();
    list();
    heap();
    ordered();
    hashed();
    closed();
}
