// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! The file with the `unsafe` code, four calls of which term.rs answers for: memory that is reserved whole and committed as it is touched.
//! Where the system charges memory when it is committed (Windows), the machine's heap, tables and code are committed as the machine
//! comes to them ([`Cells::new`], [`ensure`]).

use crate::globals::Globals;
use crate::limit::{Limit, Meter, limit, stack_address};
use crate::machine::{Machine, Memory};
use std::cell::Cell;
use std::marker::PhantomData;
use std::ops::Range;
use std::sync::atomic::Ordering::{Relaxed, Release};
use std::sync::atomic::{AtomicU32, AtomicU64, AtomicUsize};
use std::sync::{Arc, Mutex};

#[cfg(test)]
mod tests;

/// Miri has not these three: what the system may do is done here.
#[cfg(miri)]
mod libc {
    pub use ::libc::*;

    pub const MAP_NORESERVE: c_int = 0;

    pub unsafe fn getrlimit(_: __rlimit_resource_t, limit: *mut rlimit) -> c_int {
        // SAFETY: the caller's.
        unsafe { (*limit).rlim_cur = RLIM_INFINITY };
        0
    }

    /// Of pages that are free to be taken, every other one is.
    pub unsafe fn madvise(at: *mut c_void, len: usize, how: c_int) -> c_int {
        let (page, step) = (super::page(), if how == MADV_FREE { 2 } else { 1 });
        for k in (0..len / page)
            .step_by(step)
            .filter(|_| how != MADV_POPULATE_WRITE)
        {
            // SAFETY: the caller's.
            unsafe { at.byte_add(k * page).write_bytes(0, page) };
        }
        0
    }
}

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

    /// What `raw/tests.rs` runs (the unsafe calls of this crate stay in this file): a mapping is zero, aligned and usable to its last byte, is unmapped and mapped again
    /// clean, and a request at an address or for too much is refused.
    #[cfg(test)]
    pub(super) fn exercise() {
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
    const RESET: u32 = 0x8_0000;
    const READWRITE: u32 = 4;
    const NOACCESS: u32 = 1;
    const FREE: u32 = 0x1_0000;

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

    /// Address space alone, `len` bytes at an address of the system's choosing: nothing is committed, and `commit` does
    /// that for the pages that are to be used. It is a whole number of 64 KiB.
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

    /// How many bytes of `at..at + len` are committed, by the system's own list of the pages.
    #[cfg(test)]
    pub unsafe fn committed(at: *const c_void, len: usize) -> usize {
        let (mut from, mut found) = (0, 0);
        while from < len {
            let mut pages = std::mem::MaybeUninit::<Pages>::uninit();
            // SAFETY: it writes to `pages` alone, and says how much.
            let pages = unsafe {
                assert_ne!(
                    VirtualQuery(at.byte_add(from), pages.as_mut_ptr(), size_of::<Pages>()),
                    0
                );
                pages.assume_init()
            };
            let to = pages.len.min(len - from);
            found += if pages.state == COMMIT { to } else { 0 };
            from += to;
        }
        found
    }

    /// Whether no page is mapped at `at`.
    #[cfg(test)]
    pub unsafe fn is_free(at: *const c_void) -> bool {
        let mut pages = std::mem::MaybeUninit::<Pages>::uninit();
        // SAFETY: it writes to `pages` alone, and says how much.
        unsafe {
            assert_ne!(VirtualQuery(at, pages.as_mut_ptr(), size_of::<Pages>()), 0);
            pages.assume_init().state == FREE
        }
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

/// The bytes that the process may map, or those that it may write if they are fewer.
pub fn address_space() -> usize {
    let [all, written] = [libc::RLIMIT_AS, libc::RLIMIT_DATA].map(|resource| {
        let mut limit = libc::rlimit {
            rlim_cur: 0,
            rlim_max: 0,
        };
        // SAFETY: it writes to `limit` alone.
        unsafe { libc::getrlimit(resource, &mut limit) };
        limit.rlim_cur as usize
    });
    all.min(written)
}

/// Whether the process may map less than 64 TiB.
pub fn is_short() -> bool {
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

/// Where memory is charged when it is committed (`LAZY`): address space for `total` bytes at an address of the system's choosing, of
/// which the first `first` are committed. None elsewhere, and where there is no such space.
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

fn page() -> usize {
    // SAFETY: it reads a number.
    unsafe { libc::sysconf(libc::_SC_PAGESIZE) as usize }
}

/// What threads write, on cache lines of its own.
#[derive(Default)]
#[repr(align(128))]
pub struct Apart<T>(pub T);

/// An array of `u32` that threads extend, each through a [`Chunk`] of its own. A word is written before anyone else
/// learns its place, and not again unless no one else has; but for [`Words::cell`]s, which are atomic from then on.
pub struct Words {
    base: *mut u32,
    /// A power of two, less one. So many words are mapped, as many again, or `LONGEST` if that is less, and 2¹⁴ more.
    mask: AtomicUsize,
    /// to how many it may grow
    most: usize,
    /// low places lie below this
    low: usize,
    /// the first place that no chunk holds, in the low part and above
    next: Apart<[AtomicUsize; 2]>,
    /// the words that were asked for in the low part
    asked: AtomicUsize,
    growing: Mutex<()>,
}

// SAFETY: chunks are disjoint, a place is handed to others only after its run was written, and cells are atomic.
unsafe impl Sync for Words {}
// SAFETY: it owns its mapping.
unsafe impl Send for Words {}

/// A part of [`Words`] that one thread may write.
#[derive(Default)]
pub struct Chunk {
    /// what was written from here on may be taken back
    mark: usize,
    next: usize,
    end: usize,
}

impl Chunk {
    pub fn room(&self) -> usize {
        self.end - self.next
    }

    pub fn mark(&mut self) {
        self.mark = self.next;
    }

    pub fn take_back(&mut self) {
        self.next = self.mark;
    }

    pub fn since_mark(&self, at: usize) -> bool {
        (self.mark..self.next).contains(&at)
    }
}

/// The longest run.
pub const LONGEST: usize = 1 << 23;
const CHUNK: usize = 1 << 16;
const FEW: usize = 1 << 19;

/// The bytes that are mapped for so many words.
fn mapped(len: usize) -> usize {
    4 * (len + len.min(LONGEST) + (1 << 14))
}

/// A place in [`Words`]. Its readers take `k` modulo 16, so they go at most 15 words past what `get` reaches.
#[derive(Clone, Copy)]
pub struct Near<'a>(*const u32, usize, PhantomData<&'a Words>);

impl<'a> Near<'a> {
    #[inline(always)]
    pub fn word(self, k: usize) -> u32 {
        // SAFETY: `mapped` maps 2¹⁴ words past all that `get` reaches, and the writers' callers see to it that it is not being written.
        unsafe { self.0.add(k % 16).read() }
    }

    #[inline(always)]
    pub fn fetch(self) {
        fetch(self.0);
    }

    /// The `len` words from the k-th on.
    #[inline(always)]
    pub fn run(self, k: usize, len: usize) -> &'a [u32] {
        // SAFETY: the same.
        unsafe { std::slice::from_raw_parts(self.0.add(k % 16), (len % LONGEST) & self.1) }
    }
}

impl Words {
    /// At most `most` words, a power of two. Unless address space is free, they begin as a few, at an address with
    /// much room behind it, and more are mapped there on need.
    pub fn new(most: usize) -> Words {
        Words::begin(most, is_short() && most > FEW)
    }

    fn begin(most: usize, short: bool) -> Words {
        let first = (stack_address() >> 20) * 61;
        let few = |k: usize| {
            // (where memory is charged when it is committed, all that may be needed is reserved at once, and `reach` commits it as it
            // comes to it; the few addresses of `roomy` are for the rest, and a hundred sessions use them up)
            let base = if LAZY {
                reserved(mapped(FEW), mapped(most))?
            } else {
                map(roomy(first + k)?, mapped(FEW))?
            };
            Some((FEW, most, base))
        };
        let fits = |k: u32| Some((most >> k, most >> k, map(0, mapped(most >> k))?));
        let tries = if LAZY { 1 } else { 2048 };
        let (len, most, base) = (short.then(|| (0..tries).find_map(few)).flatten())
            .or_else(|| (2 * u32::from(short)..most.ilog2()).find_map(fits))
            .unwrap_or_else(|| limit(Limit::Memory));
        let low = (len / 4).min(1 << 23);
        Words {
            base: base.cast(),
            mask: AtomicUsize::new(len - 1),
            most,
            low,
            next: Apart([AtomicUsize::new(low), AtomicUsize::new(8)]),
            asked: AtomicUsize::new(0),
            growing: Mutex::default(),
        }
    }

    /// Whether the places below `end` are there.
    fn reach(&self, end: usize) -> bool {
        let _alone = self.growing.lock();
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

    /// No place has been given from here on.
    #[cfg(test)]
    pub fn top(&self) -> usize {
        self.next.0[0].load(Relaxed)
    }

    /// All places are given that 31 bits can name.
    pub fn ended(&self) -> bool {
        self.next.0[0].load(Relaxed) >= 1 << 31
    }

    pub fn low_taken(&self) -> usize {
        self.asked.load(Relaxed)
    }

    /// Room for `need` words or more; `low`: beside the other lists, while there is room.
    pub fn chunk(&self, low: bool, need: usize) -> Option<Chunk> {
        let size = need.max(if low { 1 << 10 } else { CHUNK });
        let low = low && self.asked.fetch_add(size, Relaxed) + size < self.low / 2;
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
            mark: next,
            next,
            end,
        })
    }

    /// Gives back the pages of a chunk's free part.
    ///
    /// # Safety
    /// No one reads that part, or holds a borrow of it.
    pub unsafe fn recycle(&self, chunk: &mut Chunk) {
        let at = |place: usize| self.base.addr() + 4 * place;
        give_back(self.base, pages(at(chunk.next), at(chunk.end)));
    }

    /// Writes `head` and `tail`, and gives the place of `head`.
    ///
    /// # Safety
    /// No one reads the chunk's free part, or holds a borrow of it.
    #[inline]
    pub unsafe fn push<const N: usize>(&self, c: &mut Chunk, head: &[u32; N], tail: &[u32]) -> u32 {
        let at = c.next;
        assert!(N + tail.len() <= c.room() && c.end <= self.mask() + 1);
        c.next = at + N + tail.len();
        // SAFETY: at..c.next lies in that part, which is mapped.
        unsafe {
            self.base.add(at).cast::<[u32; N]>().write(*head);
            (tail.iter().zip(at + N..)).for_each(|(&word, k)| self.base.add(k).write(word));
        }
        at as u32
    }

    /// Writes a word again.
    ///
    /// # Safety
    /// No one reads it meanwhile, or holds a borrow of it.
    pub unsafe fn mend(&self, c: &mut Chunk, at: usize, word: u32) {
        assert!(c.since_mark(at));
        // SAFETY: it is mapped, and the rest is the caller's.
        unsafe { self.base.add(at & self.mask()).write(word) }
    }

    /// # Safety
    /// While the borrow lasts, and once others know its place, the word is used in this way alone.
    #[inline(always)]
    pub unsafe fn cell(&self, at: usize) -> &AtomicU32 {
        // SAFETY: it is mapped and aligned, and the rest is the caller's.
        unsafe { AtomicU32::from_ptr(self.base.add(at & self.mask())) }
    }

    #[inline(always)]
    fn mask(&self) -> usize {
        self.mask.load(Relaxed)
    }

    /// The `len` words from place `at` on.
    #[inline(always)]
    pub fn get(&self, at: usize, len: usize) -> &[u32] {
        let mask = self.mask();
        // SAFETY: every such range is mapped, and the writers' callers see to it that it is not written meanwhile.
        unsafe { std::slice::from_raw_parts(self.base.add(at & mask), (len % LONGEST) & mask) }
    }

    #[inline(always)]
    pub fn near(&self, at: usize) -> Near<'_> {
        let mask = self.mask();
        Near(self.base.wrapping_add(at & mask), mask, PhantomData)
    }

    #[inline(always)]
    pub fn word(&self, at: usize) -> u32 {
        // SAFETY: as above.
        unsafe { self.base.add(at & self.mask()).read() }
    }
}

/// For the tests, in which Miri judges each call.
#[cfg(test)]
impl Words {
    fn pushed<const N: usize>(&self, c: &mut Chunk, head: &[u32; N], tail: &[u32]) -> u32 {
        // SAFETY: the test's.
        unsafe { self.push(c, head, tail) }
    }

    fn mended(&self, c: &mut Chunk, at: usize, word: u32) {
        // SAFETY: the same.
        unsafe { self.mend(c, at, word) }
    }

    fn recycled(&self, c: &mut Chunk) {
        // SAFETY: the same.
        unsafe { self.recycle(c) }
    }

    fn link(&self, at: usize) -> &AtomicU32 {
        // SAFETY: the same.
        unsafe { self.cell(at) }
    }
}

impl Drop for Words {
    fn drop(&mut self) {
        // SAFETY: the mapping is this value's own, and no borrow of it is left.
        unsafe { libc::munmap(self.base.cast(), mapped(self.mask() + 1)) };
    }
}

/// So many words of a room, and of what is mapped past its end, that no `u16` lies outside.
pub type Window = [Cell<u64>; 1 << 16];

/// Words for one thread at a time, zero at first; a power of two of them.
pub struct Cells(*mut Cell<u64>, usize);

// SAFETY: it owns its mapping, and a `Room` cannot leave the thread that borrows it.
unsafe impl Send for Cells {}

/// A borrow of them, in which a place is cut to their number.
#[derive(Clone, Copy)]
pub struct Room<'h> {
    base: *const Cell<u64>,
    /// their number, less one
    mask: usize,
    of: PhantomData<&'h Cell<u64>>,
}

impl Cells {
    /// None: the address space is not to be had. Where memory is charged when it is committed (Windows) nothing is committed yet:
    /// [`ensure`] does that for every word that is to be read or written, before it is. Elsewhere pages cost nothing until they are
    /// touched.
    pub fn new(len: usize) -> Option<Cells> {
        assert!(len.is_power_of_two());
        reserve_lazily(len + size_of::<Window>() / 8).map(|base| Cells(base, len))
    }

    pub fn room(&self) -> Room<'_> {
        Room {
            base: self.0,
            mask: self.1 - 1,
            of: PhantomData,
        }
    }
}

/// Address space for `len` values of `T` where it is charged only when committed, else as [`reserve`].
#[cfg(all(windows, not(miri)))]
fn reserve_lazily<T>(len: usize) -> Option<*mut T> {
    // SAFETY: a fresh reservation aliases nothing.
    let p = unsafe { libc::reserve(len.checked_mul(size_of::<T>())?) };
    (p != libc::MAP_FAILED).then_some(p.cast())
}

#[cfg(not(all(windows, not(miri))))]
fn reserve_lazily<T>(len: usize) -> Option<*mut T> {
    reserve(len)
}

/// The bytes of these words that the system has committed (the tests' way to see what `ensure` does).
#[cfg(all(test, windows, not(miri)))]
fn committed_in(words: &[Cell<u64>]) -> usize {
    // SAFETY: it reads the system's list of pages, not the pages.
    unsafe { libc::committed(words.as_ptr().cast(), size_of_val(words)) }
}

/// Whether nothing is mapped where these words began.
#[cfg(all(test, windows, not(miri)))]
fn freed(words: *const Cell<u64>) -> bool {
    // SAFETY: it asks the system about the place, and reads none of it.
    unsafe { libc::is_free(words.cast()) }
}

/// Whether memory is charged when it is committed, so that [`Cells::new`] commits nothing, and [`ensure`] does.
pub const LAZY: bool = cfg!(all(windows, not(miri)));

/// Makes the pages of these words of a [`Cells::new`] ready to be read and written, and keeps what they hold. False if the
/// system will not commit them: the limit on memory. Where memory is charged when it is touched, there is nothing to do.
#[cfg(all(windows, not(miri)))]
#[must_use]
pub fn ensure(words: &[Cell<u64>]) -> bool {
    let all = words.as_ptr_range();
    let bytes = size_of_val(words);
    // SAFETY: the range lies in the reservation of the cells that the caller borrowed it from; no content is changed.
    bytes == 0 || unsafe { libc::commit(all.start.cast_mut().cast(), bytes) } == 0
}

#[cfg(not(all(windows, not(miri))))]
#[inline(always)]
#[must_use]
pub fn ensure(_: &[Cell<u64>]) -> bool {
    true
}

impl<'h> Room<'h> {
    #[inline(always)]
    pub fn at(self, place: usize) -> &'h Cell<u64> {
        &self.window(place)[0]
    }

    #[inline(always)]
    pub fn all(self) -> &'h [Cell<u64>] {
        // SAFETY: the mapping lives as long as the borrow, and all zeros is a value.
        unsafe { std::slice::from_raw_parts(self.base, self.mask + 1) }
    }

    #[inline(always)]
    fn window(self, place: usize) -> &'h Window {
        // SAFETY: the same; the place is cut to the room, and a window more is mapped.
        unsafe { &*self.base.add(place & self.mask).cast() }
    }

    /// From a place that needs no cutting, unless the caller is wrong.
    #[inline(always)]
    pub fn from(self, place: usize) -> &'h Window {
        assert!(place <= self.mask);
        self.window(place)
    }

    /// Where the window begins.
    #[inline(always)]
    pub fn place(self, it: &Window) -> usize {
        it.as_ptr().addr().wrapping_sub(self.base.addr()) / 8
    }
}

/// The whole pages between two addresses.
fn pages(from: usize, to: usize) -> Range<usize> {
    let page = page();
    from.next_multiple_of(page).min(to)..(to / page * page).max(from.next_multiple_of(page).min(to))
}

/// Whether they were given back, of the memory to which `among` points. On Linux they then read as zero; elsewhere
/// only if they were zero before.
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

// For the tests: Windows refuses the commit of more than so many bytes to this process from here on.
#[cfg(all(test, windows, not(miri)))]
#[link(name = "kernel32")]
unsafe extern "system" {
    fn CreateJobObjectW(attributes: *mut u8, name: *const u16) -> isize;
    fn SetInformationJobObject(job: isize, class: i32, info: *const u64, len: u32) -> i32;
    fn AssignProcessToJobObject(job: isize, process: isize) -> i32;
    fn GetCurrentProcess() -> isize;
}

#[cfg(all(test, windows, not(miri)))]
pub(crate) fn commit_at_most(bytes: u64) {
    // JOBOBJECT_EXTENDED_LIMIT_INFORMATION: the flags at byte 16, `ProcessMemoryLimit` at byte 112 (JOB_OBJECT_LIMIT_PROCESS_MEMORY)
    let mut info = [0u64; 18];
    (info[2], info[14]) = (0x100, bytes);
    // SAFETY: plain calls of the system with a buffer of the size that it reads.
    unsafe {
        let job = CreateJobObjectW(std::ptr::null_mut(), std::ptr::null());
        assert!(job != 0);
        assert!(SetInformationJobObject(job, 9, info.as_ptr(), 144) != 0);
        assert!(AssignProcessToJobObject(job, GetCurrentProcess()) != 0);
    }
}

impl Drop for Cells {
    fn drop(&mut self) {
        // SAFETY: the mapping is this value's own, and no borrow of it is left.
        unsafe { libc::munmap(self.0.cast(), self.1 * 8 + size_of::<Window>()) };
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

#[inline(always)]
pub fn prefetch<T>(it: &T) {
    fetch(std::ptr::from_ref(it));
}

#[inline(always)]
fn fetch<T>(_at: *const T) {
    #[cfg(target_arch = "x86_64")]
    // SAFETY: a hint, which reads nothing.
    unsafe {
        use std::arch::x86_64::{_MM_HINT_T0, _mm_prefetch};
        _mm_prefetch::<_MM_HINT_T0>(_at.cast())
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
    #[expect(dead_code)] Box<Memory>,
    Arc<Globals>,
    /// the words of its heap
    usize,
);

// SAFETY: the machine and the memory, which it alone borrows, move together; the tables are `Sync`.
unsafe impl Send for Tied {}

impl Tied {
    /// With a heap of so many words. None: the address space is not to be had, or the session's machines would take
    /// more than half of it. For a heap past 2³² words it counts as 128 TiB at most, which is what systems give.
    pub fn new(g: Arc<Globals>, words: usize) -> Option<Tied> {
        let bits = if words as u64 > 1 << 32 { 47 } else { 63 };
        let space = (address_space() as u64).min(1 << bits);
        let fits = |all: usize| words <= 1 << 20 || (all + words) as u64 <= space / 2 / 14;
        (g.rooms
            .try_update(Relaxed, Relaxed, |all| fits(all).then_some(all + words)))
        .ok()?;
        let Some(memory) = Memory::new(words).map(Box::new) else {
            g.rooms.fetch_sub(words, Relaxed);
            return None;
        };
        // SAFETY: neither moves, both outlive the machine, and no borrow of them leaves `with`.
        let machine = unsafe { Machine::new(&*Arc::as_ptr(&g), &*std::ptr::from_ref(&*memory)) };
        Some(Tied(Box::new(machine), memory, g, words))
    }

    /// Another over the same tables, which takes this one's room among the terms.
    pub fn another(&mut self, words: usize) -> Option<Tied> {
        let mut other = Tied::new(self.2.clone(), words)?;
        std::mem::swap(&mut other.0.pen, &mut self.0.pen);
        Some(other)
    }

    pub fn with<R>(&mut self, f: impl for<'a> FnOnce(&mut Machine<'a>) -> R) -> R {
        f(&mut self.0)
    }

    pub fn meter(&mut self) -> &mut Meter {
        &mut self.0.meter
    }
}

impl Drop for Tied {
    fn drop(&mut self) {
        self.2.rooms.fetch_sub(self.3, Relaxed);
    }
}
