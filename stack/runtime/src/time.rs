//! Timers: `sleep`, `sleep_until` and `timeout`.
//!
//! Owns: the runtime's deadlines and the wakers waiting on them. Never
//! absorbs: the wait itself, which the executor hands to the reactor with
//! the next deadline.

use std::cmp::Reverse;
use std::collections::{BinaryHeap, HashMap};
use std::future::Future;
use std::pin::Pin;
use std::task::{Context, Poll, Waker};
use std::time::{Duration, Instant};

use crate::executor::current;

/// So many entries of dropped timers are never worth clearing.
const SPARE: usize = 64;

/// Deadlines in order. A dropped timer leaves its heap entry, which is
/// skipped once its key has no waker, and taken out before such entries
/// outnumber the others by much.
#[derive(Default)]
pub(crate) struct Timers {
    heap: BinaryHeap<Reverse<(Instant, u64)>>,
    wakers: HashMap<u64, Waker>,
    next_key: u64,
}

impl Timers {
    fn insert(&mut self, at: Instant, waker: Waker) -> u64 {
        let key = self.next_key;
        self.next_key += 1;
        self.heap.push(Reverse((at, key)));
        self.wakers.insert(key, waker);
        key
    }

    /// Forgets a dropped timer. Its entry is in the middle of the heap, so the
    /// heap is cleared of such entries only when they are more than half of
    /// it: then each costs little, and a program that ends many long timeouts
    /// early keeps none of them until their deadlines.
    fn remove(&mut self, key: u64) {
        self.wakers.remove(&key);
        if self.heap.len() > 2 * self.wakers.len() + SPARE {
            let wakers = &self.wakers;
            self.heap.retain(|Reverse((_, key))| wakers.contains_key(key));
        }
    }

    /// The wakers of every timer due at `now`, earliest first.
    pub(crate) fn due(&mut self, now: Instant) -> Vec<Waker> {
        let mut due = Vec::new();
        while let Some(&Reverse((at, key))) = self.heap.peek() {
            if at > now {
                break;
            }
            self.heap.pop();
            if let Some(waker) = self.wakers.remove(&key) {
                due.push(waker);
            }
        }
        due
    }

    /// The earliest deadline still waited on.
    pub(crate) fn next(&mut self) -> Option<Instant> {
        while let Some(&Reverse((at, key))) = self.heap.peek() {
            if self.wakers.contains_key(&key) {
                return Some(at);
            }
            self.heap.pop();
        }
        None
    }

    pub(crate) fn clear(&mut self) {
        self.heap.clear();
        self.wakers.clear();
    }

    /// Timers still waited on, for tests.
    pub(crate) fn len(&self) -> usize {
        self.wakers.len()
    }

    /// Heap entries, those of dropped timers too.
    #[cfg(test)]
    pub(crate) fn entries(&self) -> usize {
        self.heap.len()
    }
}

/// How many timers this thread's runtime holds, for tests that check a
/// dropped timer leaves nothing behind.
pub fn pending() -> usize {
    current("time::pending", |core| core.timers.borrow().len())
}

/// The entries of this thread's timers in the heap, those of dropped ones too.
#[cfg(test)]
pub(crate) fn entries() -> usize {
    current("time::entries", |core| core.timers.borrow().entries())
}

/// A future that ends at its deadline.
pub struct Sleep {
    /// `None` is a deadline too far away for the clock: it never comes.
    at: Option<Instant>,
    key: Option<u64>,
}

/// Ends `duration` from now. One too long for the clock, such as
/// `Duration::MAX`, never ends.
pub fn sleep(duration: Duration) -> Sleep {
    Sleep { at: Instant::now().checked_add(duration), key: None }
}

/// Ends at `at`, or at once if it has passed.
pub fn sleep_until(at: Instant) -> Sleep {
    Sleep { at: Some(at), key: None }
}

impl Future for Sleep {
    type Output = ();

    fn poll(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<()> {
        let Some(at) = self.at else { return Poll::Pending };
        if Instant::now() >= at {
            self.forget();
            return Poll::Ready(());
        }
        let key = self.key;
        let key = current("sleep", |core| {
            let mut timers = core.timers.borrow_mut();
            match key.and_then(|key| timers.wakers.get_mut(&key).map(|waker| (key, waker))) {
                Some((key, waker)) => {
                    waker.clone_from(cx.waker());
                    key
                }
                None => timers.insert(at, cx.waker().clone()),
            }
        });
        self.key = Some(key);
        Poll::Pending
    }
}

impl Sleep {
    fn forget(&mut self) {
        if let Some(key) = self.key.take() {
            // block_on may have ended; then there is nothing to forget.
            crate::executor::with_current(|core| {
                core.timers.borrow_mut().remove(key);
            });
        }
    }
}

impl Drop for Sleep {
    fn drop(&mut self) {
        self.forget();
    }
}

/// `timeout` ran out first.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Elapsed;

/// `future`'s output, or `Elapsed` if `duration` passes first; then
/// `future` is dropped where it waits.
pub async fn timeout<F: Future>(duration: Duration, future: F) -> Result<F::Output, Elapsed> {
    let mut future = std::pin::pin!(future);
    let mut timer = std::pin::pin!(sleep(duration));
    std::future::poll_fn(move |cx| {
        if let Poll::Ready(output) = future.as_mut().poll(cx) {
            return Poll::Ready(Ok(output));
        }
        timer.as_mut().poll(cx).map(|()| Err(Elapsed))
    })
    .await
}
