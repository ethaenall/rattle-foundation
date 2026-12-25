//! A live OpenSSL server against `ClientConnection`: `openssl s_server` listens on the loopback address, the
//! client connects, the whole handshake runs, lines go both ways, the server's `KeyUpdate` (`K`: it asks for an
//! answer) and our own come in between, and our `close_notify` ends it. The key that signs `CertificateVerify`
//! is pinned: the test verifier takes the certificate that `openssl` made for the run and no other.
//!
//! The key and the certificate are made by `openssl` for each run and are thrown away with it. Where `openssl`
//! is not installed the test prints why and passes: a skip, not a check. RSA certificates are not tried: `crypto`
//! has no RSA yet, so the verifier here is for P-256 only.
//!
//! On Windows `s_server` runs with `-rev` (it sends each line back reversed, and does not read its standard input).
//! Its other mode cannot be driven through a pipe there: OpenSSL says that input is waiting whenever standard input
//! is not a console (`has_stdin_waiting`), and reads it before it looks at the socket, so a silent pipe stops even
//! the handshake. The server's own `KeyUpdate` (the command `K`) is for that reason not asked for on Windows.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::TcpStream;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::sync::mpsc;
use std::thread;
use std::time::{Duration, Instant};

use crate::client::harness::{self, Pinned};
use crate::client::{ClientConnection, Status};
use crate::connection::harness::Scripted;

const LIMIT: Duration = Duration::from_secs(30);

fn openssl(args: &[&str]) -> Option<Vec<u8>> {
    let out = Command::new("openssl").args(args).output().ok()?;
    out.status.success().then_some(out.stdout)
}

struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Server {
    child: Child,
    lines: mpsc::Receiver<String>,
}

impl Drop for Server {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

/// Moves bytes between the client and the socket until `done` says so.
fn pump(stream: &mut TcpStream, conn: &mut ClientConnection, mut done: impl FnMut(&mut ClientConnection) -> bool) {
    let started = Instant::now();
    let mut buf = [0u8; 4096];
    while started.elapsed() < LIMIT {
        let out = conn.output();
        if !out.is_empty() {
            stream.write_all(&out).expect("the server takes our bytes");
        }
        if done(conn) {
            return;
        }
        match stream.read(&mut buf) {
            Ok(0) => {
                assert!(done(conn), "the server closed the connection; the client is {:?}", conn.status());
                return;
            }
            Ok(n) => {
                let mut at = 0;
                while at < n {
                    at += conn.receive(&buf[at..n]).unwrap_or_else(|f| panic!("the client failed: {f:?}"));
                }
            }
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
            Err(e) => panic!("{e}"),
        }
    }
    panic!("no result in time; the client is {:?}", conn.status());
}

fn line(server: &Server, wanted: &str) {
    let started = Instant::now();
    while started.elapsed() < LIMIT {
        match server.lines.recv_timeout(Duration::from_millis(200)) {
            Ok(heard) if heard.trim_end() == wanted => return,
            Ok(_) | Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }
    panic!("the server did not print {wanted:?}");
}

/// The server has read the line `text`: it prints it, or on Windows (`-rev`) sends it back reversed.
fn arrived(server: &Server, stream: &mut TcpStream, conn: &mut ClientConnection, text: &str) {
    if !cfg!(windows) {
        return line(server, text);
    }
    let wanted = format!("{}\n", text.chars().rev().collect::<String>());
    let mut got = Vec::new();
    pump(stream, conn, |c| {
        got.extend(c.read(1 << 16));
        got.ends_with(wanted.as_bytes())
    });
}

/// The port `s_server` bound, from the `ACCEPT 127.0.0.1:PORT` line it prints once it listens.
fn listening_port(server: &Server) -> u16 {
    let started = Instant::now();
    while started.elapsed() < LIMIT {
        match server.lines.recv_timeout(Duration::from_millis(200)) {
            Ok(heard) => {
                if let Some(port) = heard.trim_end().strip_prefix("ACCEPT ").and_then(|at| at.rsplit_once(':')) {
                    return port.1.parse().expect("ACCEPT names a port");
                }
            }
            Err(mpsc::RecvTimeoutError::Timeout) => {}
            Err(mpsc::RecvTimeoutError::Disconnected) => break,
        }
    }
    panic!("s_server never said which port it listens on");
}

#[test]
fn the_client_finishes_with_openssl_s_server_and_sends_lines_across_key_updates() {
    live(false, None, CHACHA);
}

/// A server that has only P-256 (`-groups P-256`, as PostgreSQL before 18 has one group): the first hello has a
/// share for it, so there is no HelloRetryRequest.
#[test]
fn the_client_finishes_with_an_openssl_s_server_that_has_only_p256_without_a_retry() {
    live(false, Some("P-256"), CHACHA);
}

/// The same server and a hello with no share: it asks for P-256, and the client answers with a P-256 share.
#[test]
fn the_client_that_sends_no_share_answers_the_retry_request_of_a_p256_only_openssl() {
    live(true, Some("P-256"), CHACHA);
}

/// The hello has no share: `s_server` has to send a HelloRetryRequest (section 4.2.8), and the client answers it.
#[test]
fn the_client_that_sends_no_share_answers_the_hello_retry_request_of_openssl() {
    live(true, None, CHACHA);
}

/// The same as the first and the last of the tests above with a server that has AES-128-GCM alone.
#[test]
fn the_client_talks_to_an_openssl_s_server_that_has_only_aes_128_gcm() {
    live(false, None, AES);
    live(true, None, AES);
}

const CHACHA: &str = "TLS_CHACHA20_POLY1305_SHA256";
const AES: &str = "TLS_AES_128_GCM_SHA256";

fn live(ask_for_retry: bool, groups: Option<&str>, suite: &str) {
    let found = openssl(&["version"]).map(|v| String::from_utf8_lossy(&v).trim().to_string());
    match found.as_deref() {
        None => {
            println!("skipped: no `openssl` program on the path, so no live server to test against");
            return;
        }
        Some(version) if !version.starts_with("OpenSSL 3") => {
            println!("skipped: `openssl version` says {version:?}, the options here are those of OpenSSL 3");
            return;
        }
        Some(_) => {}
    }
    let groups_name = groups.unwrap_or("any");
    let name = format!("rattle-tls-client-{}-{ask_for_retry}-{groups_name}-{suite}", std::process::id());
    let folder = Folder(std::env::temp_dir().join(name));
    std::fs::create_dir_all(&folder.0).unwrap();
    let (key_path, cert_path) = (folder.0.join("key.der"), folder.0.join("cert.der"));
    let (key_arg, cert_arg) = (key_path.to_str().unwrap(), cert_path.to_str().unwrap());
    let Some(key) = openssl(&["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-outform", "DER"]) else {
        println!("skipped: this `openssl` cannot make a P-256 key");
        return;
    };
    std::fs::write(&key_path, &key).unwrap();
    let made = openssl(&[
        "req",
        "-new",
        "-x509",
        "-key",
        key_arg,
        "-keyform",
        "DER",
        "-subj",
        "/CN=localhost",
        "-days",
        "1",
        "-outform",
        "DER",
        "-out",
        cert_arg,
    ]);
    assert!(made.is_some(), "openssl made no certificate");
    let spki = openssl(&["pkey", "-in", key_arg, "-inform", "DER", "-pubout", "-outform", "DER"]);
    let spki = spki.expect("a public key");
    // SubjectPublicKeyInfo of a P-256 key: 26 bytes of header, then the 65 bytes of the point.
    assert_eq!(spki.len(), 91);
    let public = crypto::p256::VerifyingKey::from_bytes(&spki[26..]).expect("a P-256 point");

    // `s_server` binds port 0 itself and prints `ACCEPT 127.0.0.1:PORT` once it listens. Picking a free port here
    // and handing it over raced: the two tests run at once, and between our probe closing the port and `s_server`
    // binding it the other test could take it, so one server took both clients and reset one (docs/project/MISTAKES.yaml
    // test-port-picked-then-dropped). Without `-quiet` the server also prints its session details; `line` skips them.
    let mut child = Command::new("openssl")
        .args(["s_server", "-accept", "127.0.0.1:0", "-tls1_3"])
        .args(["-ciphersuites", suite, "-alpn", "h2,http/1.1"])
        .args(["-cert", cert_arg, "-certform", "DER", "-key", key_arg, "-keyform", "DER"])
        .args(groups.map(|g| ["-groups", g]).iter().flatten())
        .args(cfg!(windows).then_some("-rev"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("openssl starts");
    let mut stdin = child.stdin.take().unwrap();
    let stdout = child.stdout.take().unwrap();
    let (sender, lines) = mpsc::channel();
    thread::spawn(move || {
        for heard in BufReader::new(stdout).lines().map_while(Result::ok) {
            if sender.send(heard).is_err() {
                break;
            }
        }
    });
    let server = Server { child, lines };
    let port = listening_port(&server);

    let started = Instant::now();
    let mut stream = loop {
        match TcpStream::connect(("127.0.0.1", port)) {
            Ok(stream) => break stream,
            Err(_) if started.elapsed() < Duration::from_secs(10) => thread::sleep(Duration::from_millis(50)),
            Err(e) => panic!("no connection to s_server: {e}"),
        }
    };
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut config = harness::config(Box::new(Pinned { leaf: std::fs::read(&cert_path).unwrap(), key: public }));
    config.server_name = crate::client::ServerName::parse("localhost").unwrap();
    config.ask_for_retry = ask_for_retry;
    // Our own update comes after two records under one key.
    config.limits.rekey_after = 2;
    let mut conn = ClientConnection::new(Arc::new(config), Box::new(Scripted::new(77))).unwrap();
    pump(&mut stream, &mut conn, |c| matches!(c.status(), Status::Connected { .. }));
    assert_eq!(conn.status(), Status::Connected { alpn: Some(b"h2".to_vec()) });
    let expected = if ask_for_retry { "" } else { "not " };
    assert_eq!(harness::retried(&conn), ask_for_retry, "a HelloRetryRequest was {expected}expected");

    // Lines from the client, across our own updates (every second record).
    for text in ["hello server", "second line", "third line", "fourth line"] {
        conn.write(format!("{text}\n").as_bytes()).unwrap();
        pump(&mut stream, &mut conn, |_| true);
        arrived(&server, &mut stream, &mut conn, text);
    }
    // A line from the server, then one under the keys that its KeyUpdate (`K` asks for an answer) made.
    let from_server: &[_] = if cfg!(windows) {
        println!("not checked on Windows: a line and a KeyUpdate of the server's own (`s_server -rev`, see the module doc)");
        &[]
    } else {
        &[(None, "hello client"), (Some("K"), "after the update")]
    };
    for &(command, text) in from_server {
        if let Some(command) = command {
            stdin.write_all(format!("{command}\n").as_bytes()).unwrap();
            stdin.flush().unwrap();
            thread::sleep(Duration::from_millis(300));
        }
        stdin.write_all(format!("{text}\n").as_bytes()).unwrap();
        stdin.flush().unwrap();
        let mut got = Vec::new();
        pump(&mut stream, &mut conn, |c| {
            got.extend(c.read(1 << 16));
            got.ends_with(format!("{text}\n").as_bytes())
        });
    }
    // Our answer to that update worked: the server reads a line under the keys that came after it.
    conn.write(b"last line\n").unwrap();
    pump(&mut stream, &mut conn, |_| true);
    arrived(&server, &mut stream, &mut conn, "last line");
    conn.close();
    pump(&mut stream, &mut conn, |_| true);
    assert_eq!(conn.status(), Status::Closing);
    drop(stdin);
    drop(server);
}
