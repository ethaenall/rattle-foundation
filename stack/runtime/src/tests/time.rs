use crate::executor::time_left;
use crate::{block_on, sleep, sleep_until, spawn, time, timeout, yield_now, Elapsed};
use std::cell::RefCell;
use std::future::Future;
use std::rc::Rc;
use std::time::{Duration, Instant};

#[test]
fn the_wait_ends_at_the_next_deadline_and_not_a_moment_later() {
    // Exact, on instants the test chose: no clock is read, so no busy machine can change the answer.
    let now = Instant::now();
    let later = now + Duration::from_millis(200);
    assert_eq!(time_left(Some(later), now), Some(Duration::from_millis(200)));
    assert_eq!(time_left(Some(now), later), Some(Duration::ZERO), "a deadline that has passed");
    assert_eq!(time_left(None, now), None, "no timer: only a wake ends the wait");
}

#[test]
fn timers_fire_in_deadline_order_and_wait_together() {
    let order = block_on(async {
        let log = Rc::new(RefCell::new(Vec::new()));
        let mut tasks = Vec::new();
        for ms in [600, 200, 400] {
            let log = Rc::clone(&log);
            tasks.push(spawn(async move {
                let begun = Instant::now();
                sleep(Duration::from_millis(ms)).await;
                let slept = begun.elapsed();
                assert!(slept >= Duration::from_millis(ms), "woke early");
                // Not lost and found by chance much later; how long the wait is exactly has its own test.
                assert!(slept < Duration::from_secs(10), "{ms} ms timer woke after {slept:?}");
                log.borrow_mut().push(ms);
            }));
        }
        for task in tasks {
            task.await.unwrap();
        }
        assert_eq!(time::pending(), 0);
        Rc::try_unwrap(log).unwrap().into_inner()
    });
    // One after another, they would end in the order they were made: 600 first.
    assert_eq!(order, [200, 400, 600]);
}

#[test]
fn a_timeout_ends_a_slow_future_and_keeps_a_fast_ones_output() {
    block_on(async {
        let start = Instant::now();
        assert_eq!(timeout(Duration::from_millis(20), sleep(Duration::from_secs(3600))).await, Err(Elapsed));
        assert!(start.elapsed() >= Duration::from_millis(20));
        assert_eq!(timeout(Duration::from_secs(3600), async { 5 }).await, Ok(5));
        // Neither the hour-long sleep nor the hour-long timeout is left.
        assert_eq!(time::pending(), 0);
    });
}

#[test]
fn a_deadline_in_the_past_ends_at_once() {
    let start = Instant::now();
    block_on(sleep_until(start - Duration::from_secs(1).min(start.elapsed())));
    block_on(sleep(Duration::ZERO));
    assert!(start.elapsed() < Duration::from_secs(10));
}

#[test]
fn timeouts_that_end_early_do_not_pile_up_until_their_deadlines() {
    block_on(async {
        let hour = Duration::from_secs(3600);
        let mut kept: Vec<_> = (0..100).map(|_| Box::pin(sleep(hour))).collect();
        for timer in &mut kept {
            // Each starts its wait and doesn't end.
            assert!(std::future::poll_fn(|cx| std::task::Poll::Ready(timer.as_mut().poll(cx).is_pending())).await);
        }
        let mut most = 0;
        for _ in 0..10_000 {
            assert_eq!(timeout(hour, yield_now()).await, Ok(()));
            most = most.max(time::entries());
        }
        assert!(most <= 400, "{most} entries for 101 timers");
        assert_eq!(time::pending(), 100);
        // Those that still wait keep their entries: one is due in time.
        assert_eq!(timeout(Duration::from_millis(20), sleep(hour)).await, Err(Elapsed));
        drop(kept);
        assert_eq!(time::pending(), 0);
    });
}

#[test]
fn a_duration_too_long_for_the_clock_never_ends() {
    block_on(async {
        assert_eq!(timeout(Duration::MAX, async { 5 }).await, Ok(5));
        assert_eq!(timeout(Duration::from_millis(20), sleep(Duration::MAX)).await, Err(Elapsed));
        assert_eq!(time::pending(), 0);
    });
}
