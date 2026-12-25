//! The reactor on Linux: `epoll(7)`, whose wait costs the same however many
//! sockets are idle, where `poll(2)` looks at every one each time.
//!
//! Owns: the epoll instance, the sockets tasks wait on and the `unsafe` for the
//! three system calls. Never absorbs: the wake pipe, which stays in `reactor`.
//! A socket is registered for one event at a time (`EPOLLONESHOT`) and registered
//! anew for each wait, so what is reported is always asked for by a task or left
//! from a wait that was dropped; either way it only makes a task try again. The
//! kernel takes out a socket that is closed.

use std::collections::{BTreeMap, BTreeSet};
use std::io;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::task::Waker;
use std::time::{Duration, Instant};

use crate::reactor::{milliseconds, Interest, Notify, Raw};

/// `O_CLOEXEC`, which `epoll_create1` takes as its flag: the descriptor does not survive an `exec`.
#[cfg(not(any(target_arch = "sparc", target_arch = "sparc64")))]
const EPOLL_CLOEXEC: i32 = 0x80000;
#[cfg(any(target_arch = "sparc", target_arch = "sparc64"))]
const EPOLL_CLOEXEC: i32 = 0x400000;
const EPOLL_CTL_ADD: i32 = 1;
const EPOLL_CTL_MOD: i32 = 3;
const EBADF: i32 = 9;
const EPOLLIN: u32 = 0x1;
const EPOLLOUT: u32 = 0x4;
const EPOLLONESHOT: u32 = 1 << 30;

/// `struct epoll_event`, which the kernel packs on x86-64 only.
#[cfg_attr(target_arch = "x86_64", repr(C, packed))]
#[cfg_attr(not(target_arch = "x86_64"), repr(C))]
#[derive(Clone, Copy)]
struct Event {
    events: u32,
    data: u64,
}

unsafe extern "C" {
    fn epoll_create1(flags: i32) -> i32;
    fn epoll_ctl(epoll: i32, what: i32, fd: i32, event: *mut Event) -> i32;
    fn epoll_wait(epoll: i32, events: *mut Event, count: i32, timeout_ms: i32) -> i32;
}

/// How long a wait lasts at most while some socket could not be given to the kernel (`epoll_ctl` refused it): those
/// are asked again at that pace, as `poll(2)` would, so that a program out of watches (`max_user_watches`) slows
/// down and does not spin.
const UNARMED_WAIT: Duration = Duration::from_millis(10);

pub(crate) struct Reactor {
    epoll: OwnedFd,
    /// When the waits in `unarmed` were last woken.
    retried: Instant,
    /// One-shot: each is woken once, at the first wait its socket is ready in.
    waiting: BTreeMap<(Raw, u64), (Interest, Waker)>,
    /// The waits among them that `epoll_ctl` refused, which the kernel will not report.
    unarmed: BTreeSet<(Raw, u64)>,
    next_key: u64,
}

impl Reactor {
    pub(crate) fn new(notify: &Notify) -> io::Result<Reactor> {
        // SAFETY: the call takes a flag and gives a new descriptor or -1.
        let fd = unsafe { epoll_create1(EPOLL_CLOEXEC) };
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        // SAFETY: `fd` was just opened and nothing else holds it.
        let reactor = Reactor { epoll: unsafe { OwnedFd::from_raw_fd(fd) }, waiting: BTreeMap::new(), unarmed: BTreeSet::new(), retried: Instant::now(), next_key: 0 };
        reactor.control(EPOLL_CTL_ADD, notify.fd(), EPOLLIN)?;
        Ok(reactor)
    }

    fn control(&self, what: i32, fd: Raw, events: u32) -> io::Result<()> {
        let mut event = Event { events, data: fd as u64 };
        // SAFETY: `event` is a live record that the call reads and keeps no pointer to; a descriptor that is
        // not open is refused.
        let result = unsafe { epoll_ctl(self.epoll.as_raw_fd(), what, fd, &mut event) };
        if result < 0 { Err(io::Error::last_os_error()) } else { Ok(()) }
    }

    /// Asks the kernel again for what the waits on `fd` are for, or sets them aside if it will not.
    fn rearm(&mut self, fd: Raw) {
        let events = self.waiting.range((fd, 0)..=(fd, u64::MAX)).fold(EPOLLONESHOT, |events, (_, (interest, _))| {
            events | if *interest == Interest::Read { EPOLLIN } else { EPOLLOUT }
        });
        if self.control(EPOLL_CTL_MOD, fd, events).or_else(|_| self.control(EPOLL_CTL_ADD, fd, events)).is_err() {
            let places: Vec<(Raw, u64)> = self.waiting.range((fd, 0)..=(fd, u64::MAX)).map(|(place, _)| *place).collect();
            self.unarmed.extend(places);
        }
    }

    /// Wakes `waker` once `fd` is ready for `interest`. The key forgets it.
    pub(crate) fn register(&mut self, fd: Raw, interest: Interest, waker: Waker) -> u64 {
        let key = self.next_key;
        self.next_key += 1;
        self.waiting.insert((fd, key), (interest, waker));
        let events = self.waiting.range((fd, 0)..=(fd, u64::MAX)).fold(EPOLLONESHOT, |events, (_, (interest, _))| {
            events | if *interest == Interest::Read { EPOLLIN } else { EPOLLOUT }
        });
        // The kernel has the socket already if an earlier wait of it was given (the descriptor number is the
        // key, and a closed descriptor is out of the set by itself, even if its number is given out again).
        if let Err(error) = self.control(EPOLL_CTL_MOD, fd, events).or_else(|_| self.control(EPOLL_CTL_ADD, fd, events)) {
            if error.raw_os_error() == Some(EBADF) {
                // Not a descriptor that is open: the task is woken at once, so that its next try says why.
                if let Some((_, waker)) = self.waiting.remove(&(fd, key)) {
                    waker.wake();
                }
            } else {
                // No watches left, or no memory: asked again at a slow pace (`UNARMED_WAIT`).
                self.unarmed.insert((fd, key));
            }
        }
        key
    }

    pub(crate) fn forget(&mut self, fd: Raw, key: u64) {
        self.waiting.remove(&(fd, key));
        self.unarmed.remove(&(fd, key));
    }

    /// Sockets waited on, for tests.
    pub(crate) fn len(&self) -> usize {
        self.waiting.len()
    }

    pub(crate) fn clear(&mut self) {
        self.waiting.clear();
        self.unarmed.clear();
    }

    /// Waits up to `timeout` (`None`: until something happens) and returns
    /// the wakers of the sockets that became ready, for reading or writing: a
    /// task whose side is not ready waits again. A waker from another thread
    /// ends the wait through `notify`.
    pub(crate) fn wait(&mut self, timeout: Option<Duration>, notify: &Notify) -> Vec<Waker> {
        let mut events = [Event { events: 0, data: 0 }; 128];
        let timeout = if self.unarmed.is_empty() { timeout } else { Some(timeout.map_or(UNARMED_WAIT, |timeout| timeout.min(UNARMED_WAIT))) };
        // SAFETY: `events` is a live, exclusively borrowed array of that many records, which the call writes
        // from the first on, as many as it returns, and keeps no pointer to.
        let count = unsafe {
            epoll_wait(self.epoll.as_raw_fd(), events.as_mut_ptr(), events.len() as i32, milliseconds(timeout))
        };
        if count < 0 {
            let error = io::Error::last_os_error();
            notify.stop_waiting(true);
            if error.kind() == io::ErrorKind::Interrupted {
                return Vec::new();
            }
            // A failed wait wakes every socket: each retries and sees why.
            self.unarmed.clear();
            return std::mem::take(&mut self.waiting).into_values().map(|(_, waker)| waker).collect();
        }
        let mut written = false;
        let mut woken = Vec::new();
        for event in &events[..count as usize] {
            let (fd, ready) = (event.data as Raw, event.events);
            written |= fd == notify.fd();
            // As `poll(2)` was read: what a wait on the other side is for says nothing here, and an error or a
            // hang-up is ready for both.
            let places: Vec<(Raw, u64)> = self
                .waiting
                .range((fd, 0)..=(fd, u64::MAX))
                .filter(|(_, (interest, _))| ready & !if *interest == Interest::Read { EPOLLOUT } else { EPOLLIN } != 0)
                .map(|(place, _)| *place)
                .collect();
            woken.extend(places.into_iter().filter_map(|place| self.waiting.remove(&place)).map(|(_, waker)| waker));
            // The kernel reported it once and keeps it quiet now (EPOLLONESHOT): what still waits on it is asked again.
            if self.waiting.range((fd, 0)..=(fd, u64::MAX)).next().is_some() && fd != notify.fd() {
                self.rearm(fd);
            }
        }
        notify.stop_waiting(written);
        if !self.unarmed.is_empty() && self.retried.elapsed() >= UNARMED_WAIT {
            self.retried = Instant::now();
            for place in std::mem::take(&mut self.unarmed) {
                woken.extend(self.waiting.remove(&place).map(|(_, waker)| waker));
            }
        }
        woken
    }
}
