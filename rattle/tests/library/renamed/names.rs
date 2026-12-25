// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// Names of Rust's library that older code uses, and what it expects of them. Some crates still import them.

#![allow(deprecated)]

use std::alloc::{Layout, LayoutErr};
use std::ascii::AsciiExt;
use std::borrow::Cow;
use std::char;
use std::ffi::c_str::CStr;
use std::ffi::os_str::OsString;
use std::prelude::rust_2021::*;
use std::rc::Rc;
use std::string::ParseError;
use std::sync::atomic::{ATOMIC_BOOL_INIT, ATOMIC_USIZE_INIT, AtomicBool, AtomicUsize, Ordering, spin_loop_hint};
use std::sync::{Arc, ONCE_INIT, Once};
use std::{mem, thread};

static STARTED: AtomicBool = ATOMIC_BOOL_INIT;
static CALLS: AtomicUsize = ATOMIC_USIZE_INIT;
static START: Once = ONCE_INIT;

fn start() {
    START.call_once(|| {
        CALLS.fetch_add(1, Ordering::SeqCst);
        STARTED.store(true, Ordering::SeqCst);
    });
}

fn parsed(text: &str) -> Result<String, ParseError> {
    text.parse()
}

fn layout(size: usize) -> Result<Layout, LayoutErr> {
    Layout::from_size_align(size, 8)
}

fn shout<T: AsciiExt>(it: &T) -> T::Owned {
    it.to_ascii_uppercase()
}

fn main() {
    start();
    start();
    spin_loop_hint();
    println!("{} {}", STARTED.load(Ordering::SeqCst), CALLS.load(Ordering::SeqCst));
    println!("{:?} {:?}", parsed("text"), layout(24).map(|it| it.size()));
    println!("{} {}", mem::min_align_of::<u64>(), mem::min_align_of_val(&1u16));

    println!("{:?} {:?}", char::UNICODE_VERSION, std::char::UNICODE_VERSION == char::UNICODE_VERSION);
    println!("{} {}", char::MAX_LEN_UTF8, char::MAX_LEN_UTF16);
    let mut room = [0; char::MAX_LEN_UTF8];
    println!("{:?} {:?}", '\u{10ffff}'.encode_utf8(&mut room).len(), char::try_from(200u8));
    let widened: Result<char, _> = b'x'.try_into();
    println!("{widened:?}");

    println!("{} {}", shout(&b'a'), shout(&'z'));
    println!("{:?}", CStr::from_bytes_with_nul(b"c\0").map(|it| it.to_bytes().len()));
    println!("{:?}", OsString::from("os"));

    let words: [Cow<'_, [u8]>; 3] = [Cow::Borrowed(b"one"), Cow::Owned(vec![b'2']), Cow::Borrowed(b"")];
    println!("{:?} {:?}", words.join(&b' '), words.concat());
    println!("{:?}", words.join(&b", "[..]));
    let boxed: Vec<Box<[u16]>> = vec![Box::new([1, 2]), Box::new([]), Box::new([3])];
    println!("{:?} {:?}", boxed.join(&0), boxed.concat());
    let (counted, shared): ([Rc<[String]>; 1], [Arc<[u8]>; 0]) = ([Rc::from([String::from("a")])], []);
    println!("{:?} {:?} {:?}", counted.join(&String::new()), counted.concat(), shared.join(&7));

    let builder = thread::Builder::new();
    println!("{builder:?}");
    let builder = builder.name("worker".to_string()).stack_size(1 << 20);
    println!("{builder:?}");
    let named = builder.spawn(|| thread::current().name().map(str::len)).unwrap();
    println!("{:?}", named.join().unwrap());
    thread::sleep_ms(1);
    thread::park_timeout_ms(1);
}
