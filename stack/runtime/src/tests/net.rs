use crate::net::{self, TcpListener, TcpStream};
use crate::{block_on, spawn, timeout, Elapsed};
use std::cell::Cell;
use std::net::Shutdown;
use std::rc::Rc;
use std::time::Duration;

/// Echoes each connection back until its writer shuts down.
async fn echo(stream: TcpStream) {
    let mut buffer = [0; 4096];
    loop {
        match stream.read(&mut buffer).await.unwrap() {
            0 => break,
            n => stream.write_all(&buffer[..n]).await.unwrap(),
        }
    }
    stream.shutdown(Shutdown::Write).unwrap();
}

#[test]
fn many_streams_progress_at_once_on_one_thread() {
    block_on(async {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let server = spawn(async move {
            for _ in 0..2 {
                let (stream, _) = listener.accept().await.unwrap();
                spawn(echo(stream));
            }
        });
        let mut clients = Vec::new();
        for seed in [3u8, 7] {
            clients.push(spawn(async move {
                // Far more than socket buffers hold: the echo must read and
                // write while this client still writes, on the same thread.
                let sent: Vec<u8> = (0..4 << 20).map(|i: u32| (i as u8).wrapping_mul(seed)).collect();
                let stream = Rc::new(connect(address).await.unwrap());
                let writer = Rc::clone(&stream);
                let payload = sent.clone();
                let writing = spawn(async move {
                    writer.write_all(&payload).await.unwrap();
                    writer.shutdown(Shutdown::Write).unwrap();
                });
                let mut back = Vec::new();
                stream.read_to_end(&mut back).await.unwrap();
                writing.await.unwrap();
                back == sent
            }));
        }
        for client in clients {
            assert!(client.await.unwrap(), "an echo came back changed");
        }
        server.await.unwrap();
    });
}

#[test]
fn a_dropped_read_leaves_nothing_waiting() {
    block_on(async {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let accepting = spawn(async move { listener.accept().await.unwrap().0 });
        let stream = connect(address).await.unwrap();
        let _held = accepting.await.unwrap();
        let mut buffer = [0; 8];
        assert_eq!(timeout(Duration::from_millis(20), stream.read(&mut buffer)).await.unwrap_err(), Elapsed);
        assert_eq!(net::pending(), 0);
    });
}

#[test]
fn connecting_to_a_closed_port_fails() {
    // Port 0 is never listened on, so the connect fails whatever else runs.
    // (A port that a listener just gave up can be handed to another test's
    // listener, or a socket's own source port, before this connect: the connect
    // then succeeds and takes a connection that test is waiting for.)
    let address = std::net::SocketAddr::from(([127, 0, 0, 1], 0));
    let result = block_on(connect(address));
    assert!(result.is_err());
}

/// Connects, failing the test instead of hanging when the helper thread's
/// wake is lost.
async fn connect(address: std::net::SocketAddr) -> std::io::Result<TcpStream> {
    timeout(Duration::from_secs(5), TcpStream::connect(address)).await.expect("the connect's wake never arrived")
}

/// Two ends of a connection. All of `sent` has arrived at the first and waits there to be read.
fn filled(sent: &[u8]) -> (std::net::TcpStream, std::net::TcpStream) {
    use std::io::Write;
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let mut peer = std::net::TcpStream::connect(listener.local_addr().unwrap()).unwrap();
    let (accepted, _) = listener.accept().unwrap();
    accepted.set_read_timeout(Some(Duration::from_secs(5))).unwrap();
    peer.write_all(sent).unwrap();
    let mut seen = vec![0; sent.len()];
    while accepted.peek(&mut seen).unwrap() < sent.len() {
        std::thread::yield_now();
    }
    (accepted, peer)
}

#[test]
fn a_timeout_ends_a_future_whose_socket_is_always_ready() {
    let sent: Vec<u8> = (0..10_000_u32).map(|i| (i % 251) as u8).collect();
    let (accepted, _peer) = filled(&sent);
    block_on(async {
        let stream = TcpStream::from_std(accepted).unwrap();
        let done = Cell::new(0);
        let mut byte = [0; 1];
        let reading = async {
            while done.get() < sent.len() {
                stream.read_exact(&mut byte).await.unwrap();
                assert_eq!(byte[0], sent[done.get()]);
                done.set(done.get() + 1);
            }
        };
        // Every read finds its byte, so the future never waits for the socket.
        assert_eq!(timeout(Duration::ZERO, reading).await, Err(Elapsed), "{} bytes were read first", done.get());
        assert!(done.get() < sent.len() / 2, "{} bytes were read first", done.get());
        // The timeout took no byte away: the next read has the next one.
        stream.read_exact(&mut byte).await.unwrap();
        assert_eq!(byte[0], sent[done.get()]);

        // The same for writes, all of which the socket takes at once.
        let done = Cell::new(0);
        let writing = async {
            while done.get() < sent.len() {
                stream.write_all(&[1]).await.unwrap();
                done.set(done.get() + 1);
            }
        };
        assert_eq!(timeout(Duration::ZERO, writing).await, Err(Elapsed), "{} bytes were written first", done.get());
        assert!(done.get() < sent.len() / 2, "{} bytes were written first", done.get());
    });
}

#[test]
fn a_task_whose_socket_is_always_ready_lets_other_tasks_and_timers_go_on() {
    let sent = [7; 10_000];
    let (accepted, _peer) = filled(&sent);
    block_on(async {
        let stream = TcpStream::from_std(accepted).unwrap();
        let done = Rc::new(Cell::new(0));
        let count = Rc::clone(&done);
        let reading = spawn(async move {
            let mut byte = [0; 1];
            while count.get() < 10_000 {
                stream.read_exact(&mut byte).await.unwrap();
                count.set(count.get() + 1);
            }
        });
        let count = Rc::clone(&done);
        let other = spawn(async move { count.get() });
        let count = Rc::clone(&done);
        let timer = spawn(async move {
            crate::sleep(Duration::from_nanos(1)).await;
            count.get()
        });
        let (other, timer) = (other.await.unwrap(), timer.await.unwrap());
        assert!(other < 5_000, "{other} bytes were read before another task ran");
        assert!(timer < 5_000, "{timer} bytes were read before a timer that was due ended");
        reading.await.unwrap();
        assert_eq!(done.get(), 10_000);
    });
}

#[test]
fn reads_that_need_no_wait_share_a_poll() {
    let sent = [7; 1_000];
    let (accepted, _peer) = filled(&sent);
    block_on(async {
        let stream = TcpStream::from_std(accepted).unwrap();
        let before = crate::executor::polls();
        for _ in 0..1_000 {
            stream.read_exact(&mut [0; 1]).await.unwrap();
        }
        let polls = crate::executor::polls() - before;
        assert!(polls < 100, "1000 reads of a socket that was ready took {polls} polls");
    });
}

#[test]
fn a_connection_that_std_made_is_served_without_blocking_and_goes_back_blocking() {
    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    // The peer sends its byte only after 300 ms, so a read that blocks the thread
    // would hold the other task for that long.
    let peer = std::thread::spawn(move || {
        use std::io::Write;
        let mut socket = std::net::TcpStream::connect(address).unwrap();
        std::thread::sleep(Duration::from_millis(300));
        socket.write_all(b"a").unwrap();
        std::thread::sleep(Duration::from_millis(300));
        socket.write_all(b"b").unwrap();
    });
    let (accepted, _) = listener.accept().unwrap();
    let back = block_on(async {
        let stream = TcpStream::from_std(accepted).unwrap();
        let mut buffer = [0; 1];
        let waiting = timeout(Duration::from_millis(50), stream.read(&mut buffer));
        let ticking = spawn(async { crate::sleep(Duration::from_millis(10)).await });
        assert_eq!(waiting.await.unwrap_err(), Elapsed, "the read waited on the socket, not on the thread");
        ticking.await.unwrap();
        stream.read_exact(&mut buffer).await.unwrap();
        assert_eq!(&buffer, b"a");
        stream.into_std().unwrap()
    });
    // Blocking again: this read waits for the second byte instead of failing with WouldBlock.
    use std::io::Read;
    let mut byte = [0; 1];
    (&back).read_exact(&mut byte).unwrap();
    assert_eq!(&byte, b"b");
    peer.join().unwrap();
}

#[test]
fn a_listener_that_std_made_accepts_without_blocking() {
    let std_listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let address = std_listener.local_addr().unwrap();
    let clone = std_listener.try_clone().unwrap();
    // The client comes when it is told to, after the accept has timed out. An accept that held the thread would never
    // get there: the client comes by itself in the end, and the accept that takes it fails the test.
    let (timed_out, wait) = std::sync::mpsc::channel::<()>();
    let late = std::thread::spawn(move || {
        let _ = wait.recv_timeout(Duration::from_secs(30));
        std::net::TcpStream::connect(address).unwrap()
    });
    block_on(async {
        let listener = TcpListener::from_std(clone).unwrap();
        let waiting = timeout(Duration::from_millis(50), listener.accept());
        let tick = spawn(async { crate::sleep(Duration::from_millis(10)).await });
        assert!(waiting.await.is_err(), "nothing had come yet: the thread was held by the accept");
        tick.await.unwrap();
        timed_out.send(()).unwrap();
        let (stream, _) = timeout(Duration::from_secs(5), listener.accept()).await.unwrap().unwrap();
        drop(stream);
    });
    late.join().unwrap();
    drop(std_listener);
}

/// Two runtimes share a listener by a clone each, and one connection comes: one takes it, and the other must go on
/// waiting without holding its thread, so its timer still runs. (On Windows `accept` held it in some of the rounds.)
#[test]
fn a_connection_that_another_thread_takes_does_not_block_the_runtime() {
    for round in 0..300 {
        let first = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let _client = std::net::TcpStream::connect(first.local_addr().unwrap()).unwrap();
        let second = first.try_clone().unwrap();
        let start = std::sync::Arc::new(std::sync::Barrier::new(2));
        let (done, ended) = std::sync::mpsc::channel();
        for listener in [first, second] {
            let (start, done) = (start.clone(), done.clone());
            std::thread::spawn(move || {
                start.wait();
                crate::block_on(async {
                    let listener = crate::net::TcpListener::from_std(listener).unwrap();
                    let _ = crate::timeout(Duration::from_millis(1), listener.accept()).await;
                });
                let _ = done.send(());
            });
        }
        for _ in 0..2 {
            assert!(ended.recv_timeout(Duration::from_secs(5)).is_ok(), "round {round}: accept holds its thread");
        }
    }
}

/// What the program says when it ends within a minute. One that does not (a wait that never ends) is killed, so that
/// the test that runs it fails and does not hang.
#[cfg(unix)]
fn within(command: &mut std::process::Command) -> std::process::Output {
    use std::process::Stdio;
    let mut child = command.stdout(Stdio::piped()).stderr(Stdio::piped()).spawn().unwrap();
    let until = std::time::Instant::now() + Duration::from_secs(60);
    while child.try_wait().unwrap().is_none() {
        if std::time::Instant::now() > until {
            child.kill().unwrap();
            let mut output = child.wait_with_output().unwrap();
            output.stderr.extend_from_slice(b"\nthe program did not end within a minute\n");
            return output;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
    child.wait_with_output().unwrap()
}

/// `poll(2)` refuses more entries than the process may have files open. The
/// limit is the whole process's, so the test runs itself again with a low one.
#[cfg(unix)]
#[test]
fn more_waits_than_files_the_process_may_open_do_not_spin() {
    const NAME: &str = "tests::net::more_waits_than_files_the_process_may_open_do_not_spin";
    if std::env::var_os("RUNTIME_TEST_FEW_FILES").is_none() {
        let program = std::env::current_exe().unwrap();
        let mut shell = std::process::Command::new("sh");
        shell.args(["-c", "ulimit -n 64 && exec \"$0\" \"$@\""]).arg(program).args([NAME, "--exact", "--nocapture"]);
        let output = within(shell.env("RUNTIME_TEST_FEW_FILES", "1"));
        let said = String::from_utf8_lossy(&output.stdout);
        assert!(output.status.success() && said.contains("1 passed"), "{said}{}", String::from_utf8_lossy(&output.stderr));
        return;
    }
    block_on(async {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let stream = Rc::new(connect(listener.local_addr().unwrap()).await.unwrap());
        let (peer, _) = listener.accept().await.unwrap();
        // Fill the socket, so that writes wait too.
        while timeout(Duration::from_millis(100), stream.write(&[1; 65536])).await.is_ok() {}
        let mut reads = Vec::new();
        let mut writes = Vec::new();
        for _ in 0..50 {
            let (reader, writer) = (Rc::clone(&stream), Rc::clone(&stream));
            reads.push(spawn(async move { reader.read(&mut [0; 1]).await.unwrap() }));
            writes.push(spawn(async move { writer.write(&[2; 1]).await.unwrap() }));
        }
        crate::yield_now().await;
        assert_eq!(net::pending(), 100);
        let before = crate::executor::polls();
        crate::sleep(Duration::from_millis(300)).await;
        let polls = crate::executor::polls() - before;
        assert!(polls < 10, "{polls} polls while nothing happened");
        // What a wait is for still counts: bytes wake the reads alone.
        peer.write_all(&[3; 50]).await.unwrap();
        for read in reads {
            assert_eq!(read.await.unwrap(), 1);
        }
        // One for each read and a few of this task, but none of the 50 writes.
        let polls = crate::executor::polls() - before - polls;
        assert!(polls < 80, "{polls} polls for 50 reads");
        assert_eq!(net::pending(), 50, "the writes still wait");
        assert!(writes.iter().all(|write| !write.is_finished()));
    });
}

/// The epoll set holds a descriptor only while it is open: connections made and closed one after another give
/// their numbers out again and leave nothing behind. The test runs itself again alone, since the other tests
/// of the process open and close files too.
#[cfg(target_os = "linux")]
#[test]
fn ten_thousand_connections_one_after_another_leave_no_descriptor_open_and_each_wait_works() {
    const NAME: &str = "tests::net::ten_thousand_connections_one_after_another_leave_no_descriptor_open_and_each_wait_works";
    if std::env::var_os("RUNTIME_TEST_ALONE").is_none() {
        let program = std::env::current_exe().unwrap();
        let output = within(
            std::process::Command::new(program).args([NAME, "--exact", "--nocapture", "--test-threads=1"]).env("RUNTIME_TEST_ALONE", "1"),
        );
        let said = String::from_utf8_lossy(&output.stdout);
        assert!(output.status.success() && said.contains("1 passed"), "{said}{}", String::from_utf8_lossy(&output.stderr));
        return;
    }
    fn open_files() -> usize {
        std::fs::read_dir("/proc/self/fd").unwrap().count()
    }
    block_on(async {
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        let listener = &listener;
        let round = |byte: u8| async move {
            let client = connect(address).await.unwrap();
            let (server, _) = listener.accept().await.unwrap();
            // The read waits first (nothing to read yet), the write comes from the other end.
            let reading = spawn(async move {
                let mut buffer = [0; 1];
                let n = server.read(&mut buffer).await.unwrap();
                (n, buffer[0])
            });
            crate::yield_now().await;
            client.write_all(&[byte]).await.unwrap();
            assert_eq!(reading.await.unwrap(), (1, byte));
        };
        round(0).await;
        let before = open_files();
        for index in 0..10_000u32 {
            round(index as u8).await;
        }
        let after = open_files();
        assert_eq!(net::pending(), 0);
        assert_eq!(before, after, "{} descriptors left open", after.saturating_sub(before));
    });
}

#[cfg(target_os = "linux")]
/// Runs `body` on a thread of its own and fails if it does not end within a minute (a wait that never ends), where the
/// test would hang.
fn bounded(body: impl FnOnce() + Send + 'static) {
    let (done, ended) = std::sync::mpsc::channel();
    let thread = std::thread::spawn(move || {
        body();
        let _ = done.send(());
    });
    match ended.recv_timeout(Duration::from_secs(60)) {
        Err(std::sync::mpsc::RecvTimeoutError::Timeout) => panic!("the test did not end within a minute"),
        _ => thread.join().unwrap(),
    }
}

/// A wait on a socket that is dropped while it waits, and a new socket that gets the same descriptor number: the
/// new one is waited on as if the number had never been used.
#[cfg(target_os = "linux")]
#[test]
fn a_descriptor_number_given_out_again_is_waited_on_afresh() {
    bounded(|| {
        block_on(async {
            let listener = TcpListener::bind("127.0.0.1:0").unwrap();
            let address = listener.local_addr().unwrap();
            for round in 0..200u32 {
                let client = Rc::new(connect(address).await.unwrap());
                let (server, _) = listener.accept().await.unwrap();
                let waiting = Rc::clone(&client);
                let dropped = spawn(async move { waiting.read(&mut [0; 1]).await });
                crate::yield_now().await;
                assert_eq!(net::pending(), 1);
                // Aborted while it waits: the wait goes, then the socket closes and its number is free.
                dropped.abort();
                let _ = dropped.await;
                assert_eq!(net::pending(), 0, "round {round}");
                drop(client);
                drop(server);
            }
            // The last numbers are free: a new pair gets them and works.
            let client = connect(address).await.unwrap();
            let (server, _) = listener.accept().await.unwrap();
            let reading = spawn(async move {
                let mut buffer = [0; 3];
                server.read(&mut buffer).await.unwrap()
            });
            crate::yield_now().await;
            client.write_all(b"abc").await.unwrap();
            assert_eq!(reading.await.unwrap(), 3);
        });
    });
}
