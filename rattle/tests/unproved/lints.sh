#!/bin/bash
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0

# Checks what the lint step warns about, what it leaves alone, and how an attribute sets a lint.
set -euo pipefail

rattle=$(realpath -s "$RATTLE")
mkdir -p "$1"
cd "$1"

# The crates below, each as NAME=ROOT.
below=()

# lint FILE
lint() {
    "$rattle" lint --crate-name app --output app.lints "$1" "${below[@]}" 2> printed
}

# marked FILE LINT: the step warns of that lint at just the places that a `// ^` below them marks, in order.
marked() {
    lint "$1" || { echo "$1 should only warn"; cat printed; exit 1; }
    shorten printed | grep -F "[$2]" | sed 's/ .*//' > found || true
    awk -v file="$1" '
        { at = 0; text = $0
          if (text ~ /^ *\/\/ [ ^]*\^/) { while ((next_at = index(substr(text, at + 1), "^")) > 0) { at += next_at; print file ":" line ":" at } }
          else line = NR }' "$1" > wanted
    diff wanted found || { echo "the places of $2 differ in $1"; cat printed; exit 1; }
}

# finds FILE LINE...: the step succeeds with just these warnings, each at its place, and writes what it prints.
finds() {
    lint "$1" || { echo "$1 should only warn"; cat printed; exit 1; }
    cmp printed app.lints
    shorten printed > found
    printf '%s\n' "${@:2}" | grep . > wanted || true
    diff wanted found || { echo "the warnings differ in $1"; cat printed; exit 1; }
}

# fails FILE LINE...: the same, for a crate that has an error.
fails() {
    ! lint "$1" || { echo "$1 should fail"; exit 1; }
    [[ ! -e app.lints ]]
    shorten printed > found
    printf '%s\n' "${@:2}" > wanted
    diff wanted found || { echo "the errors differ in $1"; cat printed; exit 1; }
}

# Puts each message on a line with its place.
shorten() {
    awk '/^(warning|error): / { message = $0 } $1 == "-->" { print $2 " " message }' "$1"
}

# In both kinds of file.
for file in used.rs used.rt; do
    cat > $file <<'END'
struct Point { x: u32, y: u32 }
const LIMIT: u32 = 3;
const _: u32 = 4;
static NAMES: [u32; 2] = [1, 2];
type Pair = (u32, u32);
trait Shape { fn area(&self, scale: u32) -> u32; }
impl Shape for Point { fn area(&self, scale: u32) -> u32 { self.x * self.y * scale } }
impl Point { fn swapped(self) -> Pair { let Point { x, y } = self; (y, x) } }
pub fn public(_ignored: u32) {}
#[no_mangle]
extern "C" fn exported() {}
macro_rules! call { ($name:ident) => { $name() } }
fn from_a_macro() -> u32 { 5 }
fn closures(all: &[u32]) -> u32 {
    let add = |a: u32, b: u32| a + b;
    let mut sum = 0;
    for &it in all { sum = add(sum, it); }
    match sum { 0 => 1, other if other > LIMIT => other, _ => NAMES[0] }
}
fn main() {
    let (a, b) = Point { x: 1, y: 2 }.swapped();
    let _ = closures(&[a, b, call!(from_a_macro)]);
    let shown = 7;
    println!("{shown}");
}
END
    finds $file

    cat > un$file <<'END'
fn main() {
    // A comment that has count is no use.
    let count = 1;
    let mut later: u32;
    let (first, second) = (1, 2);
    let add = |left: u32, right: u32| left + first;
    if let Some(inner) = Some(add(1, 2)) {}
    for index in 0..3 {}
}
fn helper(size: u32, _kept: u32) { helper(1, 2) }
struct Lonely;
enum Choice { One }
const SIZE: u32 = 1;
static PLACE: u32 = 1;
type Alias = u32;
pub struct Shown;
impl Shown {
    fn hidden(&self) {}
    pub fn seen(&self, depth: u32) {}
}
pub(crate) fn inside() {}
END
    finds un$file \
        "un$file:3:9 warning: unused variable: \`count\` [unused_variables]" \
        "un$file:4:13 warning: unused variable: \`later\` [unused_variables]" \
        "un$file:5:17 warning: unused variable: \`second\` [unused_variables]" \
        "un$file:6:27 warning: unused variable: \`right\` [unused_variables]" \
        "un$file:7:17 warning: unused variable: \`inner\` [unused_variables]" \
        "un$file:8:9 warning: unused variable: \`index\` [unused_variables]" \
        "un$file:10:4 warning: function \`helper\` is never used [dead_code]" \
        "un$file:10:11 warning: unused variable: \`size\` [unused_variables]" \
        "un$file:11:8 warning: struct \`Lonely\` is never used [dead_code]" \
        "un$file:12:6 warning: enum \`Choice\` is never used [dead_code]" \
        "un$file:13:7 warning: constant \`SIZE\` is never used [dead_code]" \
        "un$file:14:8 warning: static \`PLACE\` is never used [dead_code]" \
        "un$file:15:6 warning: type alias \`Alias\` is never used [dead_code]" \
        "un$file:18:8 warning: function \`hidden\` is never used [dead_code]" \
        "un$file:19:24 warning: unused variable: \`depth\` [unused_variables]" \
        "un$file:21:15 warning: function \`inside\` is never used [dead_code]"
    grep -qx 'found 16 warnings' printed
done

# In both kinds of file.
for file in kept.rs kept.rt; do
    cat > $file <<'END'
use std::cmp::Ordering;
use std::collections::{self, BTreeMap as Map, HashSet};
use std::fmt::Write;
use inner::{by_size, Shape, Unknown};
use inner::made;
use inner::*;
use other::Anything;
pub use inner::Size;
#[cfg(any())]
use inner::gone;
use std::rc::Rc as _;
mod inner {
    pub trait Shape { fn area(&self) -> u32 { 1 } }
    impl Shape for u32 {}
    pub struct Size;
    pub impl Clone for Size as by_size { fn clone(&self) -> Size { Size } }
    pub fn made() {}
    mod below { pub fn go(it: super::super::HashSet<u32>) { drop(it) } }
}
macro_rules! make { () => { made() } }
fn main() {
    make!();
    let order: Option<Ordering> = None;
    let map: collections::BTreeSet<Map<u32, u32>> = Default::default();
    drop((order, map));
}
END
    finds $file

    cat > un$file <<'END'
use std::cmp::Ordering;
use std::collections::{self, BTreeMap as Map, HashSet};
use inner::{Choice, LIMIT, Choice::One};
use crate::inner::{made, Shown, Size as Other};
mod inner;
fn main() {}
END
    rm -f inner.rs
    cat > inner.${file#*.} <<'END'
pub enum Choice { One }
pub const LIMIT: u32 = 1;
pub struct Size;
pub trait Shown {}
pub fn made() {}
END
    finds un$file \
        "un$file:1:15 warning: unused import: \`std::cmp::Ordering\` [unused_imports]" \
        "un$file:2:24 warning: unused import: \`std::collections\` [unused_imports]" \
        "un$file:2:42 warning: unused import: \`std::collections::BTreeMap\` [unused_imports]" \
        "un$file:2:47 warning: unused import: \`std::collections::HashSet\` [unused_imports]" \
        "un$file:3:21 warning: unused import: \`inner::LIMIT\` [unused_imports]" \
        "un$file:3:36 warning: unused import: \`inner::Choice::One\` [unused_imports]" \
        "un$file:4:20 warning: unused import: \`crate::inner::made\` [unused_imports]" \
        "un$file:4:41 warning: unused import: \`crate::inner::Size\` [unused_imports]"
done

# Any of these may change the variable, or it is another's `mut`.
for file in changed.rs changed.rt; do
    cat > $file <<'END'
struct Pair { a: Vec<u32>, b: (u32, [u32; 2]) }
fn set(it: &mut u32) { *it = 1; }
fn go(mut by_name: u32, mut all: Vec<u32>, mut pair: Pair, pointer: *mut u32) -> u32 {
    by_name += 1;
    all.push(by_name);
    pair.b.1[0] = 2;
    pair.a[..].reverse();
    let (mut left, mut right) = (1, 2);
    (left, right) = (right, left);
    let mut borrowed = left;
    set(&mut borrowed);
    let mut again = Pair { a: Vec::new(), b: (1, [1, 2]) };
    set(&mut (again.b).0);
    if (again).a.pop().is_some() {}
    let mut count = 0;
    let mut add = |by: u32| count += by;
    add(1);
    let mut text = String::new();
    let _ = write!(text, "{pointer:?}");
    let mut later;
    later = right;
    let mut some = Some(1);
    if let Some(it) = &mut some { *it = 2; }
    let mut other = Some(1);
    if let Some(ref mut it) = other { *it = 2; }
    borrowed + count + later
}
fn matched(mut state: Option<Vec<u32>>) {
    assert!(state.take().is_none());
}
fn main() { go(1, Vec::new(), Pair { a: Vec::new(), b: (1, [1, 2]) }, std::ptr::null_mut()); matched(None) }
END
    finds $file

    cat > un$file <<'END'
struct Pair { a: u32, b: u32 }
fn go(mut size: u32, all: &mut [u32]) -> u32 {
    all[0] = size;
    let mut kept = vec![size];
    let mut pair = Pair { a: 1, b: 2 };
    let (mut first, second) = (kept.len(), pair.a == 1);
    for mut index in 0..first { drop(index); }
    let other = Pair { a: pair.b, b: 1 };
    match kept.iter().next() { Some(mut it) if second => *it, _ => other.a + other.b }
}
fn main() { go(1, &mut [1]); }
END
    finds un$file \
        "un$file:2:11 warning: variable \`size\` doesn't need to be \`mut\` [unused_mut]" \
        "un$file:4:13 warning: variable \`kept\` doesn't need to be \`mut\` [unused_mut]" \
        "un$file:5:13 warning: variable \`pair\` doesn't need to be \`mut\` [unused_mut]" \
        "un$file:6:14 warning: variable \`first\` doesn't need to be \`mut\` [unused_mut]" \
        "un$file:7:13 warning: variable \`index\` doesn't need to be \`mut\` [unused_mut]" \
        "un$file:9:41 warning: variable \`it\` doesn't need to be \`mut\` [unused_mut]"
done

# What a pin borrows has to be `mut`.
cat > pinned.rt <<'END'
struct Site { plot: u32 }
fn tick(it: &pin mut u32, other: &&pin mut u32) { drop((it, other)); }
fn go(mut clock: u32, mut site: Site) {
    drop(&pin mut clock);
    let plot = &pin mut site.plot;
    drop(plot);
}
fn main() { drop(tick); go(1, Site { plot: 1 }); }
END
finds pinned.rt

for file in results.rs results.rt; do
    cat > $file <<'END'
use files::{save, sync as flush};
mod files {
    pub fn save(at: u32) -> Result<(), u32> { Err(at) }
    pub fn sync() -> std::io::Result<()> { Ok(()) }
    pub async fn wait() -> Result<(), u32> { Ok(()) }
    #[must_use]
    pub fn size() -> u32 { 1 }
    pub fn plain() -> u32 { super::save(1); 1 }
}
struct Disk;
impl Disk {
    fn write(&self) -> Result<(), u32> { Ok(()) }
    fn open() -> Result<(), u32> { Ok(()) }
    fn all(&self) -> Result<(), u32> {
        self.write();
        Self::open();
        let _ = self.write();
        self.write()?;
        self.write().ok();
        self.write()
    }
}
struct Other;
impl Other { fn write(&self) {} fn all(&self) { self.write(); } }
fn hidden(save: fn(u32)) { save(1); }
fn inner() {
    fn save(_at: u32) {}
    save(1);
}
fn main() {
    save(1);
    flush();
    files::size();
    { crate::files::save(2); }
    files::plain();
    if save(1).is_ok() {}
    drop((Disk.all(), files::wait(), hidden, inner));
    Other.all();
    let _ = files::size();
}
END
    finds $file \
        "$file:8:36 warning: unused \`Result\` of \`save\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:15:14 warning: unused \`Result\` of \`write\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:16:15 warning: unused \`Result\` of \`open\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:31:5 warning: unused \`Result\` of \`save\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:32:5 warning: unused \`Result\` of \`flush\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:33:12 warning: unused result of \`size\`, which is \`#[must_use]\`: use it, or write \`let _ = ..\` [unused_must_use]" \
        "$file:34:21 warning: unused \`Result\` of \`save\`, which may be an error: handle it, or write \`let _ = ..\` [unused_must_use]"
done

# In other crates too, by the sources that the step gets, and by the type of a result. Behind each `^` is what
# rustc 1.97.1 says there. Of the other lines it only warns of the macro's.
mkdir -p crates
cat > crates/files.rs <<'END'
pub use crate::inner::open;
pub use inner::*;
mod inner {
    pub fn open() -> Result<(), u32> { Ok(()) }
    #[must_use = "it is only a number"]
    pub fn size() -> u32 { 1 }
    #[must_use = "it unlocks at once"]
    pub struct Lock;
    pub type Alias = Lock;
    pub struct Plain;
    impl Lock {
        pub fn new() -> Self { Lock }
        #[must_use] pub fn count() -> u32 { 1 }
        pub fn check() -> Plain { Plain }
    }
    #[must_use] pub enum Answer { Yes }
}
pub fn lock() -> Lock { Lock }
pub fn alias() -> Alias { Lock }
pub fn boxed() -> Box<Lock> { Box::new(Lock) }
pub fn maybe() -> Option<Lock> { None }
pub fn plain() -> Plain { Plain }
pub fn generic<Lock>(it: Lock) -> Lock { it }
pub fn answer() -> Answer { Answer::Yes }
END
cat > crates.rs <<'END'
use files::{lock as take, Lock, size};
use files as f;
#[must_use] struct Own;
fn own() -> Own { Own }
fn hidden(size: fn()) { size(); }
fn inner() { use files::plain as lock; lock(); }
fn main() {
    files::open();
    //     ^ unused `Result` that must be used
    size();
//  ^ unused return value of `files::size` that must be used; note: it is only a number
    take();
//  ^ unused `Lock` that must be used; note: it unlocks at once
    f::alias();
    // ^ unused `Lock` that must be used
    files::boxed();
    //     ^ unused boxed `Lock` that must be used
    f::answer();
    // ^ unused `Answer` that must be used
    Lock::new();
    //    ^ unused `Lock` that must be used
    Lock::count();
    //    ^ unused return value of `Lock::count` that must be used
    own();
//  ^ unused `Own` that must be used
    #[warn(unused_must_use)] size();
    //                       ^ unused return value of `files::size` that must be used
    let _ = size();
    let _it = f::lock();
    #[allow(unused_must_use)] size();
    match 1 { 1 => drop(size()), _ => panic!() }
    f::maybe(); f::plain(); f::generic(1); Lock::check();
    #[cfg(any())] { size(); }
    println!("{}", size());
    macro_rules! call { ($it:expr) => { $it } }
    call!(size());
    unknown::size();
    drop((hidden, inner));
}
END
below=(files=crates/files.rs)
marked crates.rs unused_must_use
grep -qF 'unused result of `size`, which is `#[must_use]` (it is only a number): use it, or write `let _ = ..`' printed
grep -qF 'unused `Lock` of `take`, which is `#[must_use]` (it unlocks at once): use it, or write `let _ = ..`' printed
grep -qF 'unused `Result` of `open`, which may be an error: handle it, or write `let _ = ..`' printed

# Without the source, nothing is known of the crate.
below=()
lint crates.rs
[[ $(grep -c 'unused_must_use' printed) = 1 ]]
grep -qF 'unused `Own` of `own`' printed
! "$rattle" lint --crate-name app --output app.lints crates.rs crates/files.rs 2> printed
grep -qF 'expected NAME=PATH' printed

# Behind each `^` is what leaves. rustc 1.97.1 warns at the same places, of an "unreachable statement" or an
# "unreachable expression".
cat > unreachable.rs <<'END'
use std::process::{self, exit};
fn ends() -> ! { loop {} }
fn main() {
    drop((returns, blocks, branches, matches, loops, labels, calls, nested, macros, allowed, hidden, last));
}
fn returns() -> u32 { return 1; 2 }
//                              ^ return
fn blocks() -> u32 { unsafe { return 1; } 2 }
//                                        ^ return
fn branches(it: bool) -> u32 { if it { return 1; } else { return 2; } 3 }
//                                                                    ^ if
fn matches(it: u32) -> u32 { match it { 0 => return 1, _ => panic!() } 3 }
//                                                                     ^ match
fn loops() { loop { if true { continue; } } ends(); }
//                                          ^ loop
fn labels() { 'a: loop { loop { break; } loop { continue 'a; } } ends(); }
//                                                               ^ loop
fn calls(it: u32) {
    if it == 0 { ends(); drop(1); }
    //                   ^ ends
    if it == 1 { exit(1); drop(1); }
    //                    ^ exit
    if it == 2 { process::abort(); drop(1); }
    //                             ^ abort
    std::process::exit(1);
    drop(1);
//  ^ exit
    drop(2);
}
fn nested() { let _it = || { return; drop(1); }; { return; drop(1); } drop(2); }
//                                   ^ return              ^ return
fn macros(it: u32) {
    if it == 0 { panic!("no"); drop(1); }
    //                         ^ panic!
    if it == 1 { todo!(); drop(1); }
    //                    ^ todo!
    if it == 2 { unreachable!(); drop(1); }
    //                           ^ unreachable!
    if it == 3 { unimplemented!(); let _it = 1; }
    //                             ^ unimplemented!
}
#[allow(unreachable_code)]
fn allowed() { return; drop(1); }
fn hidden() { fn ends() {} let exit = |_: u32| {}; ends(); exit(1); drop(1); }
fn last() -> u32 { return 1; }
END
marked unreachable.rs unreachable_code
grep -qF 'unreachable code: nothing runs after the `return` on line 6, so remove one of the two' printed
grep -qF 'unreachable code: nothing runs after the `panic!` on line' printed

# None of these always leaves, or nothing that runs comes after it.
cat > reachable.rs <<'END'
macro_rules! panic { ($it:expr) => { drop($it) } }
macro_rules! out { () => { break } }
fn main() -> () {
    drop((items, breaks, labeled, waits, own_macro, macro_breaks, conditions, may, closures, empty));
}
fn items() { return; fn inner() {} use std::fs; const IT: u32 = 1; }
fn breaks() -> u32 { let it = loop { break 1; }; it }
fn labeled() -> u32 { let it = 'a: { if true { break 'a 1; } return 2; }; it }
fn waits() { while true {} for _ in 0..3 { return; } while let Some(_) = Some(1) { return; } drop(1); }
fn own_macro() { panic!(1); drop(1); }
fn macro_breaks() { loop { out!(); } drop(1); }
fn conditions() { return; #[cfg(any())] drop(1); }
fn may(it: u32) { if it == 1 { return; } match it { 0 => {} _ => return } let Some(_) = Some(1) else { return; }; drop(1); }
fn closures() { let it = || { return; }; it(); async { return; }; drop(1); }
fn empty() { return;; }
END
marked reachable.rs unreachable_code

# In a `.rt` file a proof may come after it.
cat > proof.rt <<'END'
pub fn one() -> u32
    ensures { result ≡ 1 }
{
    return 1;
    prove! { tt };
}
pub fn two() -> u32 {
    return 2;
    3
//  ^ return
}
END
marked proof.rt unreachable_code

# In the crate and in one below. rustc 1.97.1 warns at the same places, of a "use of deprecated function `old`", with
# the note behind a colon.
cat > crates/past.rs <<'END'
#[deprecated(since = "1.2.0", note = "use `new`")]
pub fn old() {}
pub fn new() {}
#[deprecated]
pub struct Past;
#[deprecated = "it moved"]
pub mod gone { pub fn inside() {} }
pub enum Kind { #[deprecated(note = "use `B`")] A, B }
#[deprecated(since = "99.0.0", note = "one day")]
pub fn later() {}
END
cat > deprecated.rs <<'END'
use past::{old, new, Kind};
//         ^ function
use past::Past as It;
//        ^ struct
#[deprecated(note = "use `fresh`")]
const LIMIT: u32 = 1;
#[deprecated] trait Shape { fn go(&self) {} }
impl Shape for Own {}
//   ^ trait
struct Own { limit: u32 }
impl Own {
    #[deprecated(note = "use `b`")]
    fn a(&self) { self.a(); }
    fn b(&self) { self.a(); Self::a(self); Own::a(self); }
    //                 ^          ^             ^
}
#[deprecated] macro_rules! call { () => { 1 } }
#[deprecated]
mod sunk {
    pub fn x() { self::x(); super::sunk::x(); past::old() }
    //                                              ^ function
}
fn takes(it: It) -> Vec<It> { vec![it] }
//           ^          ^
fn main() {
    old(); past::old(); new();
//  ^            ^
    past::gone::inside();
    //          ^ function
    past::later();
    //    ^ function
    match Kind::B { Kind::A => {} Kind::B => {} }
    //                    ^ variant
    let limit = LIMIT + call!();
    //          ^       ^
    sunk::x();
    //    ^ function
    let later = old;
    //          ^ function
    println!("{:?}", old());
    //               ^ function
    #[allow(deprecated)] old();
    #[cfg(any())] old();
    #[cfg(any())] { old(); }
    let own = Own { limit }; own.b(); later();
    drop((takes, hidden, parameter, inner, generic::<u32>, quiet, "old()", own.limit));
}
#[allow(deprecated)] fn quiet() { old() }
fn hidden() { let old = || {}; old(); let own = Own { limit: 1 }; own.b(); }
fn parameter(old: fn()) { old(); }
fn inner() { fn old() {} old(); }
fn generic<It>(it: It) -> It { it }
END
below=(past=crates/past.rs)
marked deprecated.rs deprecated
grep -qF 'warning: function `old` is deprecated: use `new` [deprecated]' printed
grep -qF 'warning: struct `Past` is deprecated [deprecated]' printed
grep -qF 'warning: function `inside` is deprecated: it moved [deprecated]' printed
grep -qF 'warning: variant `A` is deprecated: use `B` [deprecated]' printed
below=()

# The same word in an attribute or in a clause is no use.
cat > words.rt <<'END'
#[deprecated] pub fn old() {}
#[uses(old)] pub struct Own;
pub fn one() -> u32
    ensures { result ≡ old }
{
    prove! { old };
    1
}
END
finds words.rt

# `unused` doesn't stand for it, and a `deny` fails the step.
cat > strict.rs <<'END'
#![allow(unused)]
#[deprecated] fn old() {}
#[deny(deprecated)] fn main() { old(); }
fn other() { old(); }
END
fails strict.rs \
    'strict.rs:3:33 error: function `old` is deprecated [deprecated]' \
    'strict.rs:4:14 warning: function `old` is deprecated [deprecated]'

# rustc 1.97.1 warns at the same places: "this lint expectation is unfulfilled".
cat > expected.rs <<'END'
#[expect(unused_imports)] use std::rc::Rc;
#[expect(unused_imports)] use std::rc::Weak;
//       ^
#[expect(unused_variables)] fn unused(it: u32) {}
#[expect(unused_variables)] fn used(it: u32) { println!("{it}"); }
//       ^
#[expect(unused_variables)] fn read(it: u32) -> u32 { let all = it + 1; all }
//       ^
#[expect(unused_mut, unused_variables)] fn both() { let it = 1; }
//       ^
#[expect(unused_mut)] fn changed(it: &mut u32) { *it = 1; }
//       ^
#[expect(unused_must_use)] fn handled() { let _ = may_fail(); helper(); }
//       ^
#[expect(unused_must_use)] fn unhandled() { may_fail(); }
#[expect(unreachable_code)] fn runs() { helper(); helper(); }
//       ^
#[expect(unreachable_code)] fn never_runs() { return; helper(); }
#[expect(deprecated)] fn new_one() { helper(); }
//       ^
#[expect(deprecated)] fn old_one() { old(); }
#[expect(dead_code)] fn helper() {}
//       ^
#[expect(dead_code)] fn dead() {}
#[expect(unused_variables)] mod inner { #[allow(unused_variables)] pub fn it(it: u32) {} }
//       ^
#[expect(unused_variables)] #[expect(unused_variables)] fn twice(it: u32) {}
//       ^
#[expect(unused_mut)] #[allow(unused_mut)] fn outdone() { let mut it = 1; drop(it); }
//       ^
#[deprecated] fn old() {}
fn may_fail() -> Result<(), u32> { Ok(()) }
fn main() {
    let weak: Weak<u32> = Weak::new();
    #[expect(unused_variables)] let one = 1;
    #[expect(unused_variables)] let two = 1;
    //       ^
    unused(two); used(1); read(1); both(); handled(); unhandled(); runs(); never_runs();
    new_one(); old_one(); inner::it(1); twice(1); drop(weak);
    changed(&mut 1); outdone();
}
END
marked expected.rs unfulfilled_lint_expectations
grep -qF 'nothing here gives the warning `unused_mut`, so take it out of the `#[expect(..)]`' printed

# rustc finds something there that these lints don't, or it isn't sure, or nobody asked.
cat > silent.rs <<'END'
#![allow(unused_mut)]
#![expect(unused)]
macro_rules! make { () => { let mut it = 1; drop(it); } }
#[expect(unused_variables)] fn shadowed(it: u32) { let it = 1; drop(it); }
#[expect(unused_variables)] fn assigned() { let it; it = 1; }
#[expect(unused_variables)] fn in_a_string(it: u32) { println!("it"); }
#[expect(unused_variables)] fn field(x: u32) { let it = Point { x: 1 }; drop(it.x); }
#[expect(unused_must_use)] fn method() { "a".len(); }
#[expect(unused_must_use)] fn operator() { 1 + 1; }
#[expect(deprecated)] fn elsewhere() { "a".trim_left(); }
#[expect(unused_mut)] fn may_change() { let mut it = vec![1]; it.first(); }
#[expect(dead_code)] struct Point { x: u32 }
#[expect(dead_code)] fn circle() { back() }
#[expect(dead_code)] fn back() { circle() }
#[expect(unused_mut)] fn of_a_macro() { make!(); }
#[expect(clippy::all)] fn of_another_tool() {}
#[expect(non_snake_case)] fn of_another_lint() {}
#[cfg(any())] #[expect(unused_mut)] fn gone() {}
#[cfg(any())] mod left_out { fn it() { #![expect(unused_mut)] } }
#[cfg_attr(all(), expect(unused_mut))] fn conditional() {}
#[allow(unfulfilled_lint_expectations)] #[expect(unused_mut)] fn allowed() {}
fn main() {}
END
marked silent.rs unfulfilled_lint_expectations

# What sets a lint in code that a condition leaves out is no setting of the file.
printf '#[cfg(any())]\nfn gone() { #![allow(unused_variables)] }\nfn main() { let it = 1; }\n' > left_out.rs
finds left_out.rs 'left_out.rs:3:17 warning: unused variable: `it` [unused_variables]'

printf '#![deny(unfulfilled_lint_expectations)]\n#[expect(unused_mut)]\nfn main() {}\n' > expects.rs
fails expects.rs \
    'expects.rs:2:10 error: nothing here gives the warning `unused_mut`, so take it out of the `#[expect(..)]` [unfulfilled_lint_expectations]'

# The names of the lints, and the one for all of them.
cat > each.rs <<'END'
#[allow(unused_imports)]
use std::rc::Rc;
use std::rc::Weak;
fn may_fail() -> Result<(), u32> { Ok(()) }
#[allow(unused_mut, unused_must_use)]
fn allowed() { let mut a = 1; drop(a); may_fail(); }
#[allow(unused)]
fn all() { let mut a = 1; drop(a); may_fail(); }
#[deny(unused_must_use)]
fn main() { let mut a = 1; drop(a); may_fail(); allowed(); all() }
END
fails each.rs \
    'each.rs:3:14 warning: unused import: `std::rc::Weak` [unused_imports]' \
    'each.rs:10:21 warning: variable `a` doesn'"'"'t need to be `mut` [unused_mut]' \
    'each.rs:10:37 error: unused `Result` of `may_fail`, which may be an error: handle it, or write `let _ = ..` [unused_must_use]'

# A contract uses a name too.
cat > contract.rt <<'END'
pub fn same(number: u32, other: u32) -> u32
    ensures { result ≡ number }
{
    7
}
END
finds contract.rt 'contract.rt:1:26 warning: unused variable: `other` [unused_variables]'

cat > allowed.rs <<'END'
#![allow(dead_code)]
#[allow(unused_variables)]
fn whole(a: u32) { let b = 1; }
#[expect(unused)]
fn expected(a: u32) {}
#[cfg_attr(any(), allow(unused_variables))]
fn sometimes(a: u32) {}
#[allow(clippy::unused, reason = "unused")]
fn of_another_tool(a: u32) {}
#[doc = "allow(unused)"]
fn documented(a: u32) {}
fn parts(#[allow(unused)] a: u32, b: u32) {
    #[allow(unused_variables)]
    let c = 1;
    let d = 1;
}
#[allow(unused)]
mod inner {
    fn deep(a: u32) {}
    #[warn(unused_variables)]
    fn closer(a: u32) {}
}
fn from_inside(a: u32) { #![allow(unused_variables)] }
END
finds allowed.rs \
    'allowed.rs:9:20 warning: unused variable: `a` [unused_variables]' \
    'allowed.rs:11:15 warning: unused variable: `a` [unused_variables]' \
    'allowed.rs:12:35 warning: unused variable: `b` [unused_variables]' \
    'allowed.rs:15:9 warning: unused variable: `d` [unused_variables]' \
    'allowed.rs:21:15 warning: unused variable: `a` [unused_variables]'

# A denied lint fails the step, and a warning beside it still shows.
cat > denied.rs <<'END'
#[deny(unused_variables)]
pub fn strict(a: u32) {}
pub fn loose(a: u32) {}
#[forbid(unused_variables)]
pub mod forbidden {
    #[allow(unused_variables)]
    pub fn no_way_out(a: u32) {}
}
END
fails denied.rs \
    'denied.rs:2:15 error: unused variable: `a` [unused_variables]' \
    'denied.rs:3:14 warning: unused variable: `a` [unused_variables]' \
    'denied.rs:7:23 error: unused variable: `a` [unused_variables]'
grep -qx 'found 2 errors' printed

# It turns what would warn into an error, and nothing that is allowed.
printf '#![deny(warnings)]\n#[allow(unused)]\nfn a() {}\nfn b() {}\n' > warnings.rs
fails warnings.rs 'warnings.rs:4:4 error: function `b` is never used [dead_code]'

# A file's settings hold for the files below it, and a use in any file counts.
mkdir -p outer
printf '#![allow(unused_variables)]\nmod outer;\nfn used_below() {}\nfn main() {}\n' > files.rs
printf 'pub mod below;\nfn dead(a: u32) {}\n' > outer/mod.rs
printf '#!/usr/bin/env rattle\n#[warn(unused_variables)]\npub fn go(a: u32) { super::super::used_below() }\n' > outer/below.rs
finds files.rs \
    './outer/mod.rs:2:4 warning: function `dead` is never used [dead_code]' \
    './outer/below.rs:3:11 warning: unused variable: `a` [unused_variables]'

# Code that a condition leaves out is not warned about, and what it names counts as used.
printf '#[cfg(any())]\nfn gone(a: u32) { kept() }\nfn kept() {}\n' > conditions.rs
finds conditions.rs

# Each place is right in a long file, with lines that end in `\r\n` and two warnings on one line.
{
    printf 'fn main() {}\r\n\r\n'
    for index in {1..300}; do printf '// é\r\nfn f%s(a: u32, b: u32) {}\r\n' "$index"; done
} > long.rs
lint long.rs
shorten printed > found
for index in {1..300}; do
    line=$((2 * index + 2))
    printf 'long.rs:%s:%s warning: %s\n' \
        "$line" 4 "function \`f$index\` is never used [dead_code]" \
        "$line" $((5 + ${#index} + 1)) 'unused variable: `a` [unused_variables]' \
        "$line" $((5 + ${#index} + 9)) 'unused variable: `b` [unused_variables]'
done > wanted
diff wanted found

for text in 'fn main( {}' 'fn main() { let = 1; }'; do
    echo "$text" > broken.rs
    ! lint broken.rs
    grep -qF "this doesn't parse" printed
done

# Modules that import each other with `*` have more ways to look for a name than a run could try. A lookup gives up
# at some point, and the step ends at once and warns of nothing that rests on a name it could not find.
{
    for module in {0..11}; do
        printf 'mod m%s {\n' "$module"
        for other in {0..11}; do [[ $other != "$module" ]] && printf '    use super::m%s::*;\n' "$other"; done
        for name in {0..3}; do printf '    pub fn f%s() { unknown_%s(); }\n' "$name" "$name"; done
        printf '}\n'
    done
    printf 'fn main() {}\n'
} > circles.rs
timeout 60 "$rattle" lint --crate-name app --output app.lints circles.rs 2> printed || { echo "circles.rs should be done in a minute"; exit 1; }
if grep -qF "unused_must_use" printed; then echo "circles.rs: a call of a name that was not found must not warn"; exit 1; fi
