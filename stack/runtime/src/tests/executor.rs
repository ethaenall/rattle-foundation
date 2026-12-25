use crate::executor::polls;
use crate::{block_on, sleep, spawn, yield_now, JoinError, JoinHandle};
use std::cell::{Cell, RefCell};
use std::future::Future;
use std::pin::Pin;
use std::rc::Rc;
use std::sync::{Arc, Mutex};
use std::task::{Context, Poll, Wake, Waker};
use std::time::{Duration, Instant};

/// Sets its flag when dropped.
struct Dropped(Rc<Cell<bool>>);

impl Drop for Dropped {
    fn drop(&mut self) {
        self.0.set(true);
    }
}

#[test]
fn spawned_tasks_run_beside_the_main_future_and_give_their_output() {
    let order = Rc::new(RefCell::new(Vec::new()));
    let log = Rc::clone(&order);
    let outputs = block_on(async move {
        let first = Rc::clone(&log);
        let a = spawn(async move {
            first.borrow_mut().push("a starts");
            yield_now().await;
            first.borrow_mut().push("a ends");
            1
        });
        let second = Rc::clone(&log);
        let b = spawn(async move {
            second.borrow_mut().push("b runs");
            "two"
        });
        (a.await, b.await)
    });
    assert_eq!(outputs, (Ok(1), Ok("two")));
    // a yields, so b runs between its two halves.
    assert_eq!(*order.borrow(), ["a starts", "b runs", "a ends"]);
}

#[test]
fn a_panic_fails_only_its_task() {
    let (bad, good) = block_on(async {
        let bad = spawn(async {
            yield_now().await;
            panic!("boom");
        });
        let good = spawn(async {
            yield_now().await;
            yield_now().await;
            7
        });
        (bad.await, good.await)
    });
    assert_eq!(bad, Err::<(), _>(JoinError::Panicked("boom".into())));
    assert_eq!(good, Ok(7));
}

#[test]
fn abort_drops_the_task_where_it_waits() {
    let dropped = Rc::new(Cell::new(false));
    let flag = Rc::clone(&dropped);
    let result = block_on(async move {
        let task = spawn(async move {
            let _guard = Dropped(flag);
            sleep(Duration::from_secs(3600)).await;
            "never"
        });
        yield_now().await;
        assert!(!task.is_finished());
        task.abort();
        task.await
    });
    assert_eq!(result, Err(JoinError::Cancelled));
    assert!(dropped.get());
}

#[test]
fn tasks_left_running_are_cancelled_when_block_on_returns() {
    let dropped = Rc::new(Cell::new(false));
    let flag = Rc::clone(&dropped);
    let handle = block_on(async move {
        let handle = spawn(async move {
            let _guard = Dropped(flag);
            std::future::pending::<()>().await;
        });
        yield_now().await;
        handle
    });
    assert!(dropped.get());
    assert!(handle.is_finished());
    // The thread is free for the next runtime.
    assert_eq!(block_on(async { 5 }), 5);
}

/// Pending until its flag is set, then ready; keeps the last waker.
struct Gate {
    open: Arc<Mutex<(bool, Option<Waker>)>>,
}

impl Future for Gate {
    type Output = ();
    fn poll(self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<()> {
        let mut state = self.open.lock().unwrap();
        if state.0 {
            return Poll::Ready(());
        }
        state.1 = Some(cx.waker().clone());
        Poll::Pending
    }
}

#[test]
fn a_wake_from_another_thread_ends_the_wait() {
    let open = Arc::new(Mutex::new((false, None::<Waker>)));
    let theirs = Arc::clone(&open);
    let opener = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(50));
        let waker = {
            let mut state = theirs.lock().unwrap();
            state.0 = true;
            state.1.take()
        };
        waker.expect("the gate was polled first").wake();
    });
    let start = Instant::now();
    // Nothing else is due for 5 s: only the wake can end the wait sooner.
    let result = block_on(crate::timeout(Duration::from_secs(5), Gate { open }));
    assert_eq!(result, Ok(()));
    assert!(start.elapsed() < Duration::from_secs(4), "{:?}", start.elapsed());
    opener.join().unwrap();
}

#[test]
fn only_the_woken_task_is_polled() {
    block_on(async {
        // Ten tasks that wait forever, and one that ends and keeps its
        // waker; the next task takes its place in the table.
        for _ in 0..10 {
            spawn(std::future::pending::<()>());
        }
        let kept = Rc::new(RefCell::new(None::<Waker>));
        let keep = Rc::clone(&kept);
        let ended = spawn(std::future::poll_fn(move |cx| {
            *keep.borrow_mut() = Some(cx.waker().clone());
            Poll::Ready(())
        }));
        ended.await.unwrap();
        spawn(std::future::pending::<()>());
        yield_now().await;
        let before = polls();
        yield_now().await;
        assert_eq!(polls() - before, 1, "only the main future ran");
        // The old task's waker reaches no task, not the one in its slot.
        kept.borrow_mut().take().unwrap().wake();
        let before = polls();
        yield_now().await;
        assert_eq!(polls() - before, 1, "a stale waker polled a task");
    });
}

#[test]
fn block_on_inside_block_on_is_refused() {
    let caught = block_on(async { std::panic::catch_unwind(|| block_on(async {})).is_err() });
    assert!(caught);
}

#[test]
fn a_waker_can_ask_the_handle_before_it_returns() {
    thread_local! {
        static ASKED: RefCell<Option<JoinHandle<u8>>> = const { RefCell::new(None) };
        static TOLD: RefCell<Vec<bool>> = const { RefCell::new(Vec::new()) };
    }
    struct Asks;
    impl Wake for Asks {
        fn wake(self: Arc<Self>) {
            let handle = ASKED.with_borrow_mut(|asked| asked.take()).expect("woken once");
            TOLD.with_borrow_mut(|told| told.push(handle.is_finished()));
        }
    }
    let ask = |mut handle: JoinHandle<u8>| {
        let waker = Waker::from(Arc::new(Asks));
        let mut cx = Context::from_waker(&waker);
        assert!(Pin::new(&mut handle).poll(&mut cx).is_pending());
        ASKED.with_borrow_mut(|asked| *asked = Some(handle));
    };
    block_on(async {
        // Once for a task that ends, and once for one that is cancelled.
        ask(spawn(async { 5 }));
        yield_now().await;
        ask(spawn(std::future::pending()));
    });
    assert_eq!(TOLD.with_borrow(|told| told.clone()), [true, true]);
}
