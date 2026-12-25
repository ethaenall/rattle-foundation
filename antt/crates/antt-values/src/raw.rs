// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The one file with `unsafe`: memory that is mapped and committed as it is needed, a machine kept with what it borrows, and a
//! borrow that is lent to it for a call.

use crate::globals::Globals;
use crate::limit::{Limit, limit, stack_address};
use crate::machine::{Machine, Memory};
use std::cell::Cell;
use std::ops::Range;
use std::rc::Rc;
use std::sync::atomic::Ordering::{Relaxed, Release};
use std::sync::atomic::{AtomicU32, AtomicU64, AtomicUsize};
use std::sync::{Arc, Mutex};

/// What the system's `mmap` and `munmap` do for this code, done by the system allocator: a mapping is a zeroed, page-aligned block of it, and an unmapped one goes back to it and is
/// handed out again. (A WebAssembly module's own memory only grows, so an address space of its own, given back by the host, does not exist.) It is compiled on WebAssembly,
/// where it is used, and in the tests of any target, so that Miri can run it.
#[cfg(any(target_family = "wasm", test))]
mod allocator_map {
    use std::ffi::{c_int, c_void};

    pub const MAP_FAILED: *mut c_void = std::ptr::without_provenance_mut(usize::MAX);

    fn layout(bytes: usize) -> std::alloc::Layout {
        // 65536 is a power of two, and a size too large for it is refused by `mmap` before.
        std::alloc::Layout::from_size_align(bytes.max(1), 65536)
            .unwrap_or_else(|_| std::process::abort())
    }

    /// A new mapping from the allocator; none at a given address.
    ///
    /// # Safety
    /// As `mmap`'s: the arguments other than the first two are not looked at.
    pub unsafe fn mmap(
        at: *mut c_void,
        bytes: usize,
        _: c_int,
        _: c_int,
        _: c_int,
        _: i64,
    ) -> *mut c_void {
        if !at.is_null() || bytes > isize::MAX as usize - 65536 {
            return MAP_FAILED;
        }
        // SAFETY: the layout has a size above 0.
        let p =
            unsafe { std::alloc::GlobalAlloc::alloc_zeroed(&std::alloc::System, layout(bytes)) };
        if p.is_null() { MAP_FAILED } else { p.cast() }
    }

    /// # Safety
    /// `at` and `bytes` are those of a mapping that `mmap` returned, whole, and not unmapped yet.
    pub unsafe fn munmap(at: *mut c_void, bytes: usize) -> c_int {
        // SAFETY: the caller gives back a whole mapping of this size, made by `mmap` above.
        unsafe { std::alloc::GlobalAlloc::dealloc(&std::alloc::System, at.cast(), layout(bytes)) };
        0
    }
}

/// WebAssembly (WASI) has none of the calls of `libc` that this file makes: what the code asks of them is done here, `mmap` and `munmap` by `allocator_map`. The module is
/// told it may map `SPACE` bytes (as a process under `ulimit -v` is), so everything that sizes
/// itself to the address space (the term arena above all) sizes itself to fit a browser tab.
#[cfg(target_family = "wasm")]
mod libc {
    pub use std::ffi::{c_int, c_void};

    pub const SPACE: u64 = 512 << 20;
    pub use super::allocator_map::{MAP_FAILED, mmap, munmap};
    pub const MAP_PRIVATE: c_int = 0;
    pub const MAP_ANON: c_int = 0;
    pub const MAP_NORESERVE: c_int = 0;
    pub const PROT_READ: c_int = 0;
    pub const PROT_WRITE: c_int = 0;
    pub const MADV_FREE: c_int = 0;
    pub const RLIMIT_AS: c_int = 0;
    pub const RLIMIT_DATA: c_int = 0;
    pub const _SC_PAGESIZE: c_int = 0;

    #[expect(non_camel_case_types)]
    pub struct rlimit {
        pub rlim_cur: u64,
        #[expect(dead_code)]
        pub rlim_max: u64,
    }

    pub unsafe fn madvise(_: *mut c_void, _: usize, _: c_int) -> c_int {
        0
    }

    pub unsafe fn getrlimit(_: c_int, limit: *mut rlimit) -> c_int {
        // SAFETY: the caller's.
        unsafe { (*limit).rlim_cur = SPACE };
        0
    }

    pub unsafe fn sysconf(_: c_int) -> i64 {
        65536
    }
}

/// Windows has not these five: what they do is done here with its own. It counts memory when it is committed, touched or
/// not, so the limit on that stands for the limit on address space, and all that can grow begins small, as under one.
#[cfg(all(windows, not(miri)))]
mod libc {
    pub use ::libc::{c_int, c_void};

    pub const MAP_FAILED: *mut c_void = std::ptr::without_provenance_mut(usize::MAX);
    pub const MAP_PRIVATE: c_int = 0;
    pub const MAP_ANON: c_int = 0;
    pub const MAP_NORESERVE: c_int = 0;
    pub const PROT_READ: c_int = 0;
    pub const PROT_WRITE: c_int = 0;
    pub const MADV_FREE: c_int = 0;
    pub const RLIMIT_AS: c_int = 0;
    pub const RLIMIT_DATA: c_int = 0;
    pub const _SC_PAGESIZE: c_int = 0;

    #[expect(non_camel_case_types)]
    pub struct rlimit {
        pub rlim_cur: u64,
        #[expect(dead_code)]
        pub rlim_max: u64,
    }

    const COMMIT: u32 = 0x1000;
    const RESERVE: u32 = 0x2000;
    const RELEASE: u32 = 0x8000;
    const FREE: u32 = 0x1_0000;
    const RESET: u32 = 0x8_0000;
    const READWRITE: u32 = 4;
    const NOACCESS: u32 = 1;

    /// MEMORYSTATUSEX
    #[repr(C)]
    #[derive(Default)]
    struct Status {
        size: u32,
        load: u32,
        physical: [u64; 2],
        /// the most that may be committed, and what is left of it
        commit: [u64; 2],
        addresses: [u64; 3],
    }

    /// MEMORY_BASIC_INFORMATION, at 64 bits
    #[repr(C)]
    struct Pages {
        base: *mut c_void,
        /// where the allocation begins that they belong to
        allocation: *mut c_void,
        first_access: u32,
        partition: u16,
        len: usize,
        state: u32,
        access: u32,
        kind: u32,
    }

    /// SYSTEM_INFO
    #[repr(C)]
    struct System {
        processor: u32,
        page: u32,
        addresses: [*mut c_void; 2],
        active: usize,
        processors: u32,
        kind: u32,
        granularity: u32,
        level: [u16; 2],
    }

    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn VirtualAlloc(at: *mut c_void, len: usize, how: u32, access: u32) -> *mut c_void;
        fn VirtualFree(at: *mut c_void, len: usize, how: u32) -> i32;
        fn VirtualQuery(at: *const c_void, to: *mut Pages, size: usize) -> usize;
        fn GlobalMemoryStatusEx(to: *mut Status) -> i32;
        fn GetSystemInfo(to: *mut System);
    }

    /// At that address or nowhere, unless it is null. It is a whole number of 64 KiB.
    pub unsafe fn mmap(
        at: *mut c_void,
        len: usize,
        _: c_int,
        _: c_int,
        _: c_int,
        _: i64,
    ) -> *mut c_void {
        // SAFETY: it takes addresses that are free, or fails.
        let p = unsafe { VirtualAlloc(at, len, RESERVE | COMMIT, READWRITE) };
        if p.is_null() { MAP_FAILED } else { p }
    }

    /// Address space alone, `len` bytes at an address of the system's choosing: nothing is committed, and `commit` does that for
    /// the pages that are to be used. It is a whole number of 64 KiB.
    pub unsafe fn reserve(len: usize) -> *mut c_void {
        // SAFETY: a fresh reservation at an address of the system's choosing; it aliases nothing.
        let p = unsafe { VirtualAlloc(std::ptr::null_mut(), len, RESERVE, NOACCESS) };
        if p.is_null() { MAP_FAILED } else { p }
    }

    /// The pages from `at` to `at + len`, which lie in one reservation, are made readable and writable, and zero if they were not
    /// committed. Those that are, keep their content. 0 if all are; -1 if the system will not commit so much.
    pub unsafe fn commit(at: *mut c_void, len: usize) -> c_int {
        // SAFETY: the caller's range lies in its own reservation; the system rounds it to whole pages.
        let p = unsafe { VirtualAlloc(at, len, COMMIT, READWRITE) };
        -c_int::from(p.is_null())
    }

    /// What was mapped in several steps is given back in as many: an allocation goes whole or not at all, and one that was
    /// reserved and committed in part is a single allocation, whatever the runs of its pages.
    pub unsafe fn munmap(at: *mut c_void, len: usize) -> c_int {
        let mut gone = 0;
        while gone < len {
            // SAFETY: the caller's mapping is as long as `len`.
            let from = unsafe { at.byte_add(gone) };
            let mut size = 0;
            loop {
                let mut pages = std::mem::MaybeUninit::<Pages>::uninit();
                // SAFETY: it writes to `pages` alone, and says how much; the caller's mapping begins the allocation.
                let found = unsafe {
                    VirtualQuery(from.byte_add(size), pages.as_mut_ptr(), size_of::<Pages>())
                };
                if found == 0 {
                    break;
                }
                // SAFETY: the system has filled it.
                let pages = unsafe { pages.assume_init() };
                // (the system says nothing of the allocation of a free block)
                if pages.state == FREE || pages.allocation != from {
                    break;
                }
                size += pages.len;
            }
            // SAFETY: the allocation is the caller's, and goes whole.
            if size == 0 || unsafe { VirtualFree(from, 0, RELEASE) } == 0 {
                return -1;
            }
            gone += size;
        }
        0
    }

    /// Their content is as it was or zero from here on, as after MADV_FREE. The pages stay committed.
    pub unsafe fn madvise(at: *mut c_void, len: usize, _: c_int) -> c_int {
        // SAFETY: the caller's.
        let p = unsafe { VirtualAlloc(at, len, RESET, READWRITE) };
        -c_int::from(p.is_null())
    }

    pub unsafe fn getrlimit(_: c_int, limit: *mut rlimit) -> c_int {
        let mut status = Status {
            size: size_of::<Status>() as u32,
            ..Status::default()
        };
        // SAFETY: it writes to `status` alone, whose size it is told; `limit` is the caller's.
        unsafe {
            if GlobalMemoryStatusEx(&mut status) == 0 {
                return -1;
            }
            (*limit).rlim_cur = status.commit[0];
        }
        0
    }

    pub unsafe fn sysconf(_: c_int) -> i64 {
        let mut system = std::mem::MaybeUninit::<System>::uninit();
        // SAFETY: it fills `system`.
        unsafe {
            GetSystemInfo(system.as_mut_ptr());
            i64::from(system.assume_init().page)
        }
    }
}

/// The bytes that the process may map: of address space, or of data if that is less.
pub fn address_space() -> usize {
    let most = [libc::RLIMIT_AS, libc::RLIMIT_DATA].map(|of| {
        let mut limit = libc::rlimit {
            rlim_cur: 0,
            rlim_max: 0,
        };
        // SAFETY: it writes to `limit` alone.
        unsafe { libc::getrlimit(of, &mut limit) };
        limit.rlim_cur as usize
    });
    most[0].min(most[1])
}

/// Whether the process may map less than 64 TiB.
fn is_short() -> bool {
    (address_space() as u64) < 1 << 46
}

/// One of 2,048 addresses that lie 32 GiB apart. None at 32 bits.
fn roomy(k: usize) -> Option<usize> {
    usize::try_from((1u64 << 45) + ((k as u64 % 2048) << 35)).ok()
}

/// What Linux alone offers: a mapping at one address or none, pages that read as zero once they are given back, and
/// pages asked for ahead.
#[cfg(all(target_os = "linux", not(antt_any_unix)))]
mod os {
    pub const THERE: i32 = libc::MAP_FIXED_NOREPLACE;
    pub const ZEROED: Option<i32> = Some(libc::MADV_DONTNEED);
    pub const AHEAD: Option<i32> = Some(libc::MADV_POPULATE_WRITE);
}

#[cfg(not(all(target_os = "linux", not(antt_any_unix))))]
mod os {
    pub const THERE: i32 = 0;
    pub const ZEROED: Option<i32> = None;
    pub const AHEAD: Option<i32> = None;
}

/// Zeroed address space for `len` values of `T`, if there is so much.
fn reserve<T>(len: usize) -> Option<*mut T> {
    map(0, len.checked_mul(size_of::<T>())?).map(<*mut u8>::cast)
}

/// The same in bytes, at the address `at` and nowhere else, unless that is 0.
fn map(at: usize, bytes: usize) -> Option<*mut u8> {
    let there = if at == 0 { 0 } else { os::THERE };
    let flags = libc::MAP_PRIVATE | libc::MAP_ANON | libc::MAP_NORESERVE | there;
    let hint = std::ptr::without_provenance_mut(at);
    // SAFETY: a fresh anonymous mapping aliases nothing, and this one replaces none.
    let p = unsafe {
        libc::mmap(
            hint,
            bytes,
            libc::PROT_READ | libc::PROT_WRITE,
            flags,
            -1,
            0,
        )
    };
    if p != libc::MAP_FAILED && at != 0 && p != hint {
        // SAFETY: it was made just now, by a system that took the address for a hint.
        unsafe { libc::munmap(p, bytes) };
        return None;
    }
    (p != libc::MAP_FAILED).then_some(p.cast())
}

/// Whether memory is charged when it is committed, as at Windows, so that what grows is reserved first and committed as it grows.
const LAZY: bool = cfg!(all(windows, not(miri)));

/// Where memory is charged when it is committed (`LAZY`): address space for `total` bytes at an address of the system's choosing, of
/// which the first `first` are committed. (Not at one of the few addresses of `roomy`, which a hundred sessions use up.)
#[cfg(all(windows, not(miri)))]
fn reserved(first: usize, total: usize) -> Option<*mut u8> {
    // SAFETY: a fresh reservation aliases nothing.
    let p = unsafe { libc::reserve(total) };
    if p == libc::MAP_FAILED {
        return None;
    }
    // SAFETY: the range is the start of what was reserved just now.
    if unsafe { libc::commit(p, first) } != 0 {
        // SAFETY: it was made just now, and nothing has seen it.
        unsafe { libc::munmap(p, total) };
        return None;
    }
    Some(p.cast())
}

#[cfg(not(all(windows, not(miri))))]
fn reserved(_: usize, _: usize) -> Option<*mut u8> {
    None
}

/// The bytes from `at` on, which lie in what `reserved` made (`LAZY`) or are free (else), are committed, or mapped there.
fn grown(at: usize, bytes: usize) -> bool {
    #[cfg(all(windows, not(miri)))]
    {
        // SAFETY: the range lies in a reservation of this process, past what is committed.
        unsafe { libc::commit(std::ptr::without_provenance_mut(at), bytes) == 0 }
    }
    #[cfg(not(all(windows, not(miri))))]
    {
        map(at, bytes).is_some()
    }
}

/// What threads write, on cache lines of its own.
#[derive(Default)]
#[repr(align(128))]
pub struct Apart<T>(pub T);

/// An array of `u32` that threads extend, each through a [`Chunk`] of its own. A word is written before anyone else
/// learns its place, and not again unless no one else has, or it is a cell, which is used atomically.
pub struct Words {
    base: *mut u32,
    /// A power of two, less one. So many words are mapped, and as many again, or `LONGEST` if that is less.
    mask: AtomicUsize,
    /// to how many it may grow
    most: usize,
    /// low places lie below this
    low: usize,
    /// the first place that no chunk holds, in the low part and above
    next: Apart<[AtomicUsize; 2]>,
    /// the words that were asked for in the low part
    asked: Apart<AtomicUsize>,
    growing: Apart<Mutex<()>>,
}

// SAFETY: chunks are disjoint, a place is handed to others only after its run was written, and cells are atomic.
unsafe impl Sync for Words {}
// SAFETY: it owns its mapping.
unsafe impl Send for Words {}

/// A part of [`Words`] that one thread may write.
#[derive(Default)]
pub struct Chunk {
    first: usize,
    next: usize,
    end: usize,
}

impl Chunk {
    #[inline(always)]
    pub fn room(&self) -> usize {
        self.end - self.next
    }

    pub fn taken(&self) -> usize {
        self.next - self.first
    }

    /// All its places.
    pub fn places(&self) -> Range<usize> {
        self.first..self.end
    }
}

/// The longest run.
pub const LONGEST: usize = 1 << 23;
const CHUNK: usize = 1 << 16;
const FEW: usize = 1 << 19;

/// The bytes that are mapped for so many words.
fn mapped(len: usize) -> usize {
    4 * (len + len.min(LONGEST))
}

impl Words {
    /// At most `most` words, a power of two. Unless address space is free, they begin as a few, at an address with
    /// much room behind it, and more are mapped there on need.
    pub fn new(most: usize) -> Words {
        let fits = |k: u32| Some((most >> k, most >> k, map(0, mapped(most >> k))?));
        let short = is_short() && most > FEW;
        let (len, most, base) = (short
            .then(|| Some((FEW, most, begun(mapped(FEW), mapped(most))?)))
            .flatten())
        .or_else(|| (2 * u32::from(short)..=(most / FEW.min(most)).ilog2()).find_map(fits))
        .unwrap_or_else(|| limit(Limit::Memory));
        let low = (len / 4).min(1 << 26);
        Words {
            base: base.cast(),
            mask: AtomicUsize::new(len - 1),
            most,
            low,
            next: Apart([AtomicUsize::new(low), AtomicUsize::new(8)]),
            asked: Apart::default(),
            growing: Apart::default(),
        }
    }

    /// Whether the places below `end` are there.
    fn reach(&self, end: usize) -> bool {
        let _alone = self.growing.0.lock();
        let (len, wider) = (self.mask.load(Relaxed) + 1, end.next_power_of_two());
        if len < wider {
            let from = self.base.addr() + mapped(len);
            if wider > self.most || !grown(from, mapped(wider) - mapped(len)) {
                return false;
            }
            self.mask.store(wider - 1, Release);
        }
        true
    }

    /// Room for `need` words or more; `low`: beside the other lists, while there is room.
    pub fn chunk(&self, low: bool, need: usize) -> Option<Chunk> {
        let size = need.max(if low { 1 << 10 } else { CHUNK });
        let low = low && self.asked.0.fetch_add(size, Relaxed) + size < self.low / 2;
        // (a request that is refused moves `next` too, which must not wrap at 32 bits)
        if self.next.0[usize::from(low)].load(Relaxed) > self.most {
            return None;
        }
        let next = self.next.0[usize::from(low)].fetch_add(size, Relaxed);
        let end = next + size;
        let there = if low {
            end <= self.low
        } else {
            self.reach(end)
        };
        there.then_some(Chunk {
            first: next,
            next,
            end,
        })
    }

    /// All that was written into the chunk is taken back, and the pages past so many words are given back.
    pub fn take_back(&self, chunk: &mut Chunk, kept: usize) {
        assert!(chunk.end <= self.mask() + 1);
        let at = |place: usize| self.base.addr() + 4 * place;
        if chunk.next > chunk.first + kept {
            give_back(self.base, pages(at(chunk.first + kept), at(chunk.next)));
        }
        chunk.next = chunk.first;
    }

    /// How many words there may be.
    pub fn most(&self) -> usize {
        self.most
    }

    /// Writes two runs past the first `skip` free words, which stay free until `take`. What it gives is to be dropped before the
    /// next `lay` on this chunk, unless `take` has taken those words: term.rs alone calls it, once for the node in hand.
    #[inline(always)]
    pub fn lay(&self, c: &Chunk, skip: usize, front: &[u32], rest: &[u32]) -> &[u32] {
        let (at, len) = (c.next + skip, front.len() + rest.len());
        assert!(skip + len <= c.room() && c.end <= self.mask() + 1);
        // SAFETY: the words lie in this thread's chunk, past all that anybody reads.
        unsafe {
            (front.iter().zip(at..)).for_each(|(&word, k)| self.base.add(k).write(word));
            (rest.iter().zip(at + front.len()..)).for_each(|(&w, k)| self.base.add(k).write(w));
            std::slice::from_raw_parts(self.base.add(at), len)
        }
    }

    /// Writes `head`, takes it with the `laid` words behind it, and gives its place.
    #[inline(always)]
    pub fn take<const N: usize>(&self, c: &mut Chunk, head: [u32; N], laid: usize) -> u32 {
        let at = c.next;
        assert!(N + laid <= c.room() && c.end <= self.mask() + 1);
        c.next = at + N + laid;
        // SAFETY: the words lie in this thread's chunk, and nobody has their place yet.
        unsafe { self.base.add(at).cast::<[u32; N]>().write(head) };
        at as u32
    }

    #[inline(always)]
    fn mask(&self) -> usize {
        self.mask.load(Relaxed)
    }

    /// A word that is read and written through this alone, once it has been taken.
    #[inline(always)]
    pub fn cell(&self, at: usize) -> &AtomicU32 {
        // SAFETY: it is mapped and aligned, and no run that is handed out holds it.
        unsafe { AtomicU32::from_ptr(self.base.add(at & self.mask())) }
    }

    #[inline(always)]
    pub fn three(&self, at: usize) -> [u32; 3] {
        // SAFETY: as in `get`.
        unsafe { self.base.add(at & self.mask()).cast::<[u32; 3]>().read() }
    }

    /// The `len` words from place `at` on.
    #[inline(always)]
    pub fn get(&self, at: usize, len: usize) -> &[u32] {
        let mask = self.mask();
        // SAFETY: every such range is mapped, and is not written while a node in it is in use.
        unsafe { std::slice::from_raw_parts(self.base.add(at & mask), (len % LONGEST) & mask) }
    }

    #[inline(always)]
    pub fn word(&self, at: usize) -> u32 {
        // SAFETY: as in `get`.
        unsafe { self.base.add(at & self.mask()).read() }
    }
}

impl Drop for Words {
    fn drop(&mut self) {
        // SAFETY: the mapping is this value's own, and no borrow of it is left.
        unsafe { libc::munmap(self.base.cast(), mapped(self.mask() + 1)) };
    }
}

/// The first `first` bytes of a mapping that is to grow to `total`, if address space is not free: committed where memory is charged
/// when it is (`LAZY`), with all of `total` reserved behind them; else at an address with much room behind it (`map_few`).
fn begun(first: usize, total: usize) -> Option<*mut u8> {
    if LAZY {
        is_short().then(|| reserved(first, total))?
    } else {
        map_few(first)
    }
}

/// An address with much room behind it, at which so many bytes are mapped, if address space is not free.
fn map_few(bytes: usize) -> Option<*mut u8> {
    let first = (stack_address() >> 20) * 61;
    let few = |k: usize| map(roomy(first + k)?, bytes);
    is_short().then(|| (0..2048).find_map(few))?
}

/// Words for one thread at a time, zero at first; a power of two of them, and how many they may come to.
pub struct Cells(*mut Cell<u64>, Cell<usize>, usize);

// SAFETY: it owns its mapping, and a `Room` cannot leave the thread that borrows it.
unsafe impl Send for Cells {}

/// A borrow of them, in which a place is cut to their number.
#[derive(Clone, Copy)]
pub struct Room<'h>(&'h [Cell<u64>]);

impl Cells {
    /// All at once where address space is free; else a few, and more on need. (On Windows a step is 64 KiB or more, or it fails.)
    pub fn new(few: usize, most: usize) -> Option<Cells> {
        assert!(few.is_power_of_two() && most.is_power_of_two() && most as u64 <= 1 << 32);
        let some = begun(8 * few, 8 * most).map(|base| Cells(base.cast(), few.into(), most));
        let all = |len| reserve(len).map(|base| Cells(base, len.into(), len));
        some.or_else(|| all(most)).or_else(|| all(few))
    }

    pub fn room(&self) -> Room<'_> {
        // SAFETY: the mapping lives as long as `self`, and all zeros is a value.
        Room(unsafe { std::slice::from_raw_parts(self.0, self.1.get()) })
    }

    /// Room for so many, if it is to be had.
    pub fn wider(&self, need: usize) -> Option<Room<'_>> {
        let (len, wider) = (self.1.get(), need.next_power_of_two());
        if len < wider {
            (wider <= self.2 && grown(self.0.addr() + 8 * len, 8 * (wider - len))).then_some(())?;
            self.1.set(wider);
        }
        Some(self.room())
    }
}

impl<'h> Room<'h> {
    #[inline(always)]
    pub fn at(self, place: usize) -> &'h Cell<u64> {
        // SAFETY: the length is a power of two, so the place is cut to less than it.
        unsafe { self.0.get_unchecked(place & self.0.len().wrapping_sub(1)) }
    }

    #[inline(always)]
    pub fn all(self) -> &'h [Cell<u64>] {
        self.0
    }
}

/// The whole pages between two addresses.
fn pages(from: usize, to: usize) -> Range<usize> {
    // SAFETY: it reads a number.
    let page = unsafe { libc::sysconf(libc::_SC_PAGESIZE) } as usize;
    from.next_multiple_of(page).min(to)..(to / page * page).max(from.next_multiple_of(page).min(to))
}

/// Whether these pages of the memory to which `among` points were given back. On Linux they then read as zero; elsewhere only if they
/// were zero before.
fn give_back<T>(among: *const T, pages: Range<usize>) -> bool {
    let (from, how) = (
        among.with_addr(pages.start).cast_mut().cast(),
        os::ZEROED.unwrap_or(libc::MADV_FREE),
    );
    // SAFETY: each caller names memory that it alone holds and may set to zero.
    pages.is_empty() || unsafe { libc::madvise(from, pages.len(), how) } == 0
}

/// Asks for the pages at once, which are about to be written. (An older system refuses, and nothing is lost.)
pub fn commit(words: &[Cell<u64>]) {
    let all = words.as_ptr_range();
    let whole = pages(all.start.addr(), all.end.addr());
    let from = all.start.with_addr(whole.start).cast_mut().cast();
    if let Some(how) = os::AHEAD {
        // SAFETY: it changes no content.
        unsafe { libc::madvise(from, whole.len(), how) };
    }
}

/// Sets the words to zero, and gives their whole pages back.
pub fn release(words: &[Cell<u64>]) {
    if words.is_empty() {
        return;
    }
    let all = words.as_ptr_range();
    let whole = pages(all.start.addr(), all.end.addr());
    let [from, to] = [whole.start, whole.end].map(|at| (at - all.start.addr()) / 8);
    if os::ZEROED.is_none() {
        words[from..to].iter().for_each(|w| w.set(0));
    }
    let gone = if give_back(all.start, whole) {
        to
    } else {
        from
    };
    words[..from]
        .iter()
        .chain(&words[gone..])
        .for_each(|w| w.set(0));
}

impl Drop for Cells {
    fn drop(&mut self) {
        // SAFETY: the mapping is this value's own, and no borrow of it is left.
        unsafe { libc::munmap(self.0.cast(), self.1.get() * 8) };
    }
}

/// A zeroed table whose pages are committed as they are touched.
pub struct Table<T>(*mut T, usize);

// SAFETY: it holds atomics.
unsafe impl<T: Atomic> Sync for Table<T> {}
// SAFETY: it owns its mapping.
unsafe impl<T: Atomic> Send for Table<T> {}

/// # Safety
/// All zeros is a value of the type, which threads may share.
pub unsafe trait Atomic {}
// SAFETY: it is so.
unsafe impl Atomic for AtomicU64 {}

pub fn zeroed<T: Atomic>(len: usize) -> Option<Table<T>> {
    reserve(len).map(|base| Table(base, len))
}

impl<T: Atomic> std::ops::Deref for Table<T> {
    type Target = [T];
    #[inline(always)]
    fn deref(&self) -> &[T] {
        // SAFETY: the mapping lives as long as `self`, and all zeros is such a value.
        unsafe { std::slice::from_raw_parts(self.0, self.1) }
    }
}

impl<T> Drop for Table<T> {
    fn drop(&mut self) {
        // SAFETY: the mapping is this value's own, and no borrow of it is left.
        unsafe { libc::munmap(self.0.cast(), self.1 * size_of::<T>()) };
    }
}

/// Words read as a type that is one word.
///
/// # Safety
/// The type is `repr(transparent)` over `u32`.
pub unsafe trait Word: Copy {}
// SAFETY: `ids!` makes it so.
unsafe impl Word for crate::term::Tm {}
// SAFETY: the same.
unsafe impl Word for crate::term::Name {}
// SAFETY: the same.
unsafe impl Word for crate::term::Level {}

#[inline(always)]
pub fn words_as<T: Word>(w: &[u32]) -> &[T] {
    // SAFETY: the layouts are the same.
    unsafe { std::slice::from_raw_parts(w.as_ptr().cast(), w.len()) }
}

#[inline(always)]
pub fn as_words<T: Word>(w: &[T]) -> &[u32] {
    // SAFETY: the layouts are the same.
    unsafe { std::slice::from_raw_parts(w.as_ptr().cast(), w.len()) }
}

/// A machine, kept together with what it borrows, which is dropped after it.
pub struct Tied(
    Box<Machine<'static>>,
    // (the machine keeps a borrow of it, which the move of a `Box` would end)
    #[expect(dead_code)] Rc<Memory>,
    #[expect(dead_code)] Arc<Globals>,
);

// SAFETY: the machine and the memory, which it alone borrows, move together; the tables are `Sync`. No clone of an `Rc` that
// they hold outlives a call of `with` outside them: those that are handed out stay in this crate, on the stack.
unsafe impl Send for Tied {}

impl Tied {
    /// None: the address space is not to be had.
    pub fn new(g: Arc<Globals>, less: u32) -> Option<Tied> {
        let memory = Rc::new(Memory::new(less)?);
        // SAFETY: neither moves, both outlive the machine, and no borrow of them leaves `with`.
        let machine = unsafe { Machine::new(&*Arc::as_ptr(&g), &*Rc::as_ptr(&memory)) };
        Some(Tied(Box::new(machine), memory, g))
    }

    pub fn with<R>(&mut self, f: impl for<'a> FnOnce(&mut Machine<'a>) -> R) -> R {
        f(&mut self.0)
    }
}

/// A borrow that is handed to a value which lives longer, for the time of one call.
#[derive(Default)]
pub struct Lent(Option<*const (dyn crate::need::Source + 'static)>);

impl Lent {
    /// `slot` finds the place in `on`, which holds the borrow while `work` runs and no longer.
    pub fn lend<On, T>(
        on: &mut On,
        slot: fn(&mut On) -> &mut Lent,
        it: &dyn crate::need::Source,
        work: impl FnOnce(&mut On) -> T,
    ) -> T {
        struct Back<'a, On>(&'a mut On, fn(&mut On) -> &mut Lent);
        impl<On> Drop for Back<'_, On> {
            fn drop(&mut self) {
                self.1(self.0).0 = None;
            }
        }
        // SAFETY: only the lifetime changes, and `Back` takes the pointer away before the borrow ends.
        slot(on).0 = Some(unsafe {
            std::mem::transmute::<
                *const (dyn crate::need::Source + '_),
                *const (dyn crate::need::Source + 'static),
            >(it)
        });
        let back = Back(on, slot);
        work(back.0)
    }

    /// What `with` makes of the borrow and of what holds it. Nothing that the borrow lends gets out.
    pub fn with<On, T: 'static>(
        on: &mut On,
        slot: fn(&mut On) -> &mut Lent,
        with: impl FnOnce(&mut On, &dyn crate::need::Source) -> T,
    ) -> T {
        let it = slot(on).0.expect("a task has a source");
        // SAFETY: the pointer is there only while `lend` holds the borrow, and that call is below this one.
        with(on, unsafe { &*it })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::panic::{AssertUnwindSafe, catch_unwind};

    #[test]
    fn a_chunk_is_written_within_its_room_alone() {
        let words = Words::new(1 << 20);
        let [mut c, other] = [0; 2].map(|_| words.chunk(false, 8).expect("room"));
        assert!(c.places().end <= other.places().start);
        let room = c.room();
        assert_eq!(words.lay(&c, 1, &[5], &[6, 7]), [5, 6, 7]);
        let at = words.take(&mut c, [4], 3) as usize;
        assert_eq!(words.get(at, 4), [4, 5, 6, 7]);
        let past = |work: &mut dyn FnMut()| catch_unwind(AssertUnwindSafe(work)).is_err();
        assert!(past(&mut || _ = words.lay(&c, room - 4, &[1], &[])));
        assert!(past(&mut || _ = words.take(&mut c, [1], room - 4)));
        words.take_back(&mut c, 0);
        assert_eq!(c.room(), room);
    }

    #[test]
    fn no_chunk_lies_past_the_last_word_and_any_place_may_be_read() {
        let words = Words::new(1 << 20);
        assert!(words.chunk(false, (1 << 20) + 1).is_none());
        for at in [(1 << 20) - 1, 1 << 20, u32::MAX as usize, usize::MAX] {
            assert_eq!((words.word(at), words.three(at)), (0, [0; 3]));
            assert!(words.get(at, usize::MAX).iter().all(|&w| w == 0));
        }
    }

    #[test]
    fn cells_cut_a_place_to_their_number_and_are_released_to_zero() {
        // (it grows by 64 KiB at a time: so far apart are the addresses that Windows gives out, the widest of all systems here)
        let cells = Cells::new(1 << 13, 1 << 15).expect("room");
        assert!(cells.wider((1 << 15) + 1).is_none());
        let room = cells.wider(1 << 15).expect("room");
        room.at(usize::MAX).set(3);
        assert_eq!(room.at((1 << 15) - 1).get(), 3);
        room.all().iter().for_each(|w| w.set(1));
        release(&room.all()[3..5000]);
        let zero = |k: usize| room.at(k).get() == 0;
        assert!((0..1 << 15).all(|k| zero(k) == (3..5000).contains(&k)));
    }

    /// What `mmap` and `munmap` are on WebAssembly (`allocator_map`), run on the host.
    #[test]
    fn a_mapping_from_the_allocator_is_zeroed_aligned_and_reused_clean() {
        use super::allocator_map::{MAP_FAILED, mmap, munmap};
        let bytes = 65536 + 17;
        for _ in 0..3 {
            // SAFETY: an anonymous mapping, at no address.
            let p = unsafe { mmap(std::ptr::null_mut(), bytes, 0, 0, -1, 0) };
            assert_ne!(p, MAP_FAILED);
            assert_eq!(p as usize % 65536, 0);
            // SAFETY: `bytes` bytes, zeroed, and nobody else has them.
            let all = unsafe { std::slice::from_raw_parts_mut(p.cast::<u8>(), bytes) };
            assert!(all.iter().all(|&b| b == 0));
            all.fill(0xAB);
            // SAFETY: the whole mapping, once.
            assert_eq!(unsafe { munmap(p, bytes) }, 0);
        }
        // SAFETY: a request at an address, and one too large for any allocator.
        unsafe {
            assert_eq!(
                mmap(std::ptr::dangling_mut(), bytes, 0, 0, -1, 0),
                MAP_FAILED
            );
            assert_eq!(
                mmap(std::ptr::null_mut(), usize::MAX, 0, 0, -1, 0),
                MAP_FAILED
            );
        }
    }
}
