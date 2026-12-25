// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Constants whose values aren't written out. Another value of such a type may hold what a pattern can't compare,
//! and some of these types lead back to themselves.

use super::Written;
use std::borrow::Cow;
use std::ptr;
use std::rc::Rc;

#[derive(PartialEq)]
enum Expr {
    Number(i64),
    Negate(Box<Expr>),
    Sum(Vec<Expr>),
    Mark(Written),
    Call(Option<fn(u8) -> u8>),
}

const fn number(it: i64) -> Expr {
    Expr::Number(it)
}

const ZERO: Expr = number(0);
const ONE: Expr = if usize::BITS > 8 { number(1) } else { Expr::Sum(vec![]) };

trait Neutral {
    const NEUTRAL: Self;
}

impl Neutral for Expr {
    const NEUTRAL: Expr = Expr::Call(None);
}

fn of_expr(it: Expr) -> &'static str {
    match it {
        ZERO => "zero",
        ONE => "one",
        Expr::NEUTRAL => "neutral",
        _ => "other",
    }
}

const fn nothing<T>() -> Option<T> {
    None
}

const NO_CALL: Option<fn(u8) -> u8> = nothing();
const NO_MARK: Option<Written> = nothing();

#[derive(PartialEq, Clone, Copy)]
struct Tree(&'static [Tree], u8);

const fn leaf(size: u8) -> Tree {
    Tree(&[], size)
}

const LEAF: Tree = leaf(1);

#[derive(PartialEq)]
enum List {
    Nil,
    Cons(u8, &'static List),
}

const END: List = if usize::BITS > 8 { List::Nil } else { List::Cons(1, &List::Nil) };

/// It holds a larger type, which holds a larger one, and so on.
#[derive(PartialEq)]
enum Nested<T: 'static> {
    Nil,
    Cons(T, &'static Nested<(T, T)>),
}

const fn nil<T>() -> Nested<T> {
    Nested::Nil
}

const BOTTOM: Nested<u8> = nil();

#[derive(PartialEq)]
struct Node {
    name: &'static str,
    next: Option<&'static Node>,
}

static LAST: Node = Node { name: "last", next: None };
const FIRST: Node = Node { name: "first", next: Some(&LAST) };

/// The library wrote the `==` of what its other values hold.
#[derive(PartialEq)]
enum Held {
    Text(String),
    Part(Cow<'static, str>),
    Bytes(Vec<u8>),
    Shared(Rc<str>),
    Boxed(Box<u8>),
    Length(usize),
    Nothing,
}

const fn nothing_held() -> Held {
    Held::Nothing
}

const NOTHING: Held = nothing_held();

impl Neutral for Held {
    const NEUTRAL: Held = Held::Length(0);
}

fn of_held(it: Held) -> &'static str {
    match it {
        NOTHING => "nothing",
        Held::NEUTRAL => "neutral",
        _ => "other",
    }
}

struct Handler {
    call: fn(u8) -> u8,
    next: *mut Handler,
}

#[derive(PartialEq, Clone, Copy)]
struct Slot {
    at: *mut Handler,
    size: usize,
}

const NOBODY: *const Handler = ptr::null();
const FREE: Slot = Slot { at: ptr::null_mut(), size: 0 };

pub fn run() {
    for it in [
        Expr::Number(0),
        Expr::Number(1),
        Expr::Number(2),
        Expr::Negate(Box::new(Expr::Number(0))),
        Expr::Sum(vec![]),
        Expr::Mark(Written(1)),
        Expr::Call(None),
        Expr::Call(Some(super::step)),
    ] {
        println!("{}", of_expr(it));
    }
    println!("{} {}", matches!(None, NO_CALL), matches!(Some(super::step as fn(u8) -> u8), NO_CALL));
    println!("{} {}", matches!(None, NO_MARK), matches!(Some(Written(2)), NO_MARK));

    println!("{} {}", matches!(leaf(1), LEAF), matches!(Tree(&[LEAF], 1), LEAF));
    println!("{} {}", matches!(List::Nil, END), matches!(List::Cons(1, &List::Nil), END));
    println!("{} {}", matches!(Nested::Nil, BOTTOM), matches!(Nested::Cons(1, &Nested::Nil), BOTTOM));
    println!("{}", matches!(Node { name: "first", next: None }, FIRST));
    println!("{}", matches!(Node { name: "first", next: Some(&LAST) }, FIRST));

    for it in [
        Held::Text(String::new()),
        Held::Part(Cow::Borrowed("")),
        Held::Bytes(vec![]),
        Held::Shared(Rc::from("")),
        Held::Boxed(Box::new(0)),
        Held::Length(0),
        Held::Length(1),
        Held::Nothing,
    ] {
        println!("{}", of_held(it));
    }

    let mut last = Handler { call: super::step, next: ptr::null_mut() };
    let first = Handler { call: super::step, next: &raw mut last };
    println!("{} {}", matches!(last.next.cast_const(), NOBODY), matches!(first.next.cast_const(), NOBODY));
    let empty = Slot { at: ptr::null_mut(), size: 0 };
    println!("{} {}", matches!(empty, FREE), matches!(Slot { at: first.next, size: 0 }, FREE));
    println!("{}", (first.call)(1));
}
