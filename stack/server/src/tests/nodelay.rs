//! A small write must not wait for the client's delayed ACK (Nagle): the server sets `TCP_NODELAY` on what it
//! accepts, and a streamed answer leaves in one write with its head and first piece, the one that is there already.

use crate::{Plain, PlainStream, Server, Transport};
use http::response::{Response, Wire};
use http::router::Router;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// `Plain`, which notes whether each accepted socket has `TCP_NODELAY` and what each call of `write` was given.
#[derive(Clone, Default)]
struct Watching {
    nodelay: Arc<Mutex<Vec<bool>>>,
    writes: Arc<Mutex<Vec<Vec<u8>>>>,
}

struct Watched {
    inner: PlainStream,
    writes: Arc<Mutex<Vec<Vec<u8>>>>,
}

impl Read for Watched {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        self.inner.read(buf)
    }
}

impl Write for Watched {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        let n = self.inner.write(buf)?;
        self.writes.lock().unwrap().push(buf[..n].to_vec());
        Ok(n)
    }

    fn flush(&mut self) -> std::io::Result<()> {
        self.inner.flush()
    }
}

impl Wire for Watched {
    fn set_read_timeout(&self, wait: Option<Duration>) -> std::io::Result<()> {
        self.inner.set_read_timeout(wait)
    }

    fn set_write_timeout(&self, wait: Option<Duration>) -> std::io::Result<()> {
        self.inner.set_write_timeout(wait)
    }
}

impl Transport for Watching {
    type Stream = Watched;
    const RAW: bool = true;

    fn accept(&self, socket: &Arc<TcpStream>, deadline: Instant) -> std::io::Result<Watched> {
        self.nodelay.lock().unwrap().push(socket.nodelay()?);
        Ok(Watched { inner: Plain.accept(socket, deadline)?, writes: Arc::clone(&self.writes) })
    }

    fn is_secure(&self) -> bool {
        false
    }
}

/// Asks for `/path` over a new connection and returns all that came back.
fn ask(address: std::net::SocketAddr, path: &str) -> String {
    let mut stream = TcpStream::connect(address).unwrap();
    write!(stream, "GET {path} HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n").unwrap();
    let mut out = String::new();
    stream.read_to_string(&mut out).unwrap();
    out
}

fn watched_server() -> (std::net::SocketAddr, Watching) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    let pieces = || (0..3).map(|i| Ok(format!("piece {i}\n").into_bytes()));
    let router = Router::new()
        .route("GET", "/chunked", Box::new(move |_: &crate::Call| Response::streaming(200, pieces())) as crate::Handler)
        .route("GET", "/sized", Box::new(move |_: &crate::Call| Response::streaming_sized(200, 24, pieces())) as crate::Handler)
        .route("GET", "/empty-first", Box::new(|_: &crate::Call| {
            Response::streaming(200, [Vec::new(), b"late".to_vec()].into_iter().map(Ok))
        }) as crate::Handler);
    let watching = Watching::default();
    let server = Server::with_transport(listener, watching.clone()).unwrap();
    std::thread::spawn(move || server.serve(router));
    (address, watching)
}

#[test]
fn an_accepted_socket_has_tcp_nodelay_and_a_streamed_answer_starts_with_one_write() {
    let (address, watching) = watched_server();
    for (path, whole) in [("/chunked", "piece 0\n"), ("/sized", "piece 0\n")] {
        watching.writes.lock().unwrap().clear();
        let out = ask(address, path);
        assert!(out.contains("piece 1\n") && out.contains("piece 2\n"), "{out}");
        let writes = watching.writes.lock().unwrap().clone();
        let first = String::from_utf8_lossy(&writes[0]);
        assert!(first.starts_with("HTTP/1.1 200") && first.contains(whole), "{path}: the first write is {first:?}");
    }
    assert!(watching.nodelay.lock().unwrap().iter().all(|set| *set) && watching.nodelay.lock().unwrap().len() == 2);
}

#[test]
fn a_streamed_answer_with_an_empty_first_piece_is_the_same_as_before() {
    let (address, _) = watched_server();
    let out = ask(address, "/empty-first");
    // (chunked: an empty piece is no chunk, because it would end the body)
    let body = out.split_once("\r\n\r\n").unwrap().1;
    assert_eq!(body, "4\r\nlate\r\n0\r\n\r\n", "{out:?}");
}
