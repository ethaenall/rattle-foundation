//! A live OpenSSL client against `ServerConnection`: `openssl s_client` connects over TCP on the loopback
//! address, the whole handshake runs, one line goes to the server and comes back, and the client ends the
//! connection with a `close_notify`. Nothing in this crate made the client's bytes.
//!
//! The key and the certificate are made by `openssl` for each run and are thrown away with it. Where `openssl`
//! is not installed the test prints why and passes: a skip, not a check.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::mpsc;
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use crate::connection::{EcdsaP256, Limits, ServerConfig, ServerConnection, Status, SystemRandom};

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

/// Writes `bytes` to the client and keeps a copy.
fn send(stream: &mut TcpStream, sent: &mut Vec<u8>, bytes: Vec<u8>) {
    sent.extend_from_slice(&bytes);
    stream.write_all(&bytes).ok();
}

/// What the server saw of one connection.
struct Seen {
    status: Status,
    echoed: Vec<u8>,
    clean_end: bool,
    /// Whether a HelloRetryRequest was among the bytes that the server wrote.
    retried: bool,
}

fn serve(listener: TcpListener, config: Arc<ServerConfig>) -> Seen {
    let (mut stream, _) = listener.accept().expect("a client");
    stream.set_read_timeout(Some(Duration::from_millis(50))).unwrap();
    let mut conn = ServerConnection::new(config, Box::new(SystemRandom));
    let started = Instant::now();
    let mut status = conn.status();
    let mut echoed = Vec::new();
    let mut sent = Vec::new();
    let mut buf = [0u8; 4096];
    let mut input_end = false;
    while started.elapsed() < LIMIT {
        match stream.read(&mut buf) {
            Ok(0) => input_end = true,
            Ok(n) => {
                let mut at = 0;
                while at < n {
                    match conn.receive(&buf[at..n]) {
                        Ok(taken) => at += taken,
                        Err(_) => break,
                    }
                    let data = conn.read(1 << 16);
                    echoed.extend_from_slice(&data);
                    conn.write(&data).ok();
                    send(&mut stream, &mut sent, conn.output());
                    if at < n && matches!(conn.status(), Status::Failed(_)) {
                        break;
                    }
                }
            }
            Err(e) if matches!(e.kind(), std::io::ErrorKind::WouldBlock | std::io::ErrorKind::TimedOut) => {}
            Err(_) => input_end = true,
        }
        if matches!(conn.status(), Status::Connected { .. }) {
            status = conn.status();
        }
        send(&mut stream, &mut sent, conn.output());
        match conn.status() {
            Status::Closing => {
                conn.close();
                send(&mut stream, &mut sent, conn.output());
                break;
            }
            Status::Failed(_) => break,
            _ => {}
        }
        if input_end {
            break;
        }
    }
    let clean_end = conn.end_of_input().is_ok();
    let retried = sent.windows(32).any(|w| w == crate::server::HELLO_RETRY_REQUEST_RANDOM);
    Seen { status, echoed, clean_end, retried }
}

const CHACHA: &str = "TLS_CHACHA20_POLY1305_SHA256";
const AES: &str = "TLS_AES_128_GCM_SHA256";

fn client(port: u16, groups: &str, suite: &str) -> Child {
    Command::new("openssl")
        .args(["s_client", "-connect", &format!("127.0.0.1:{port}"), "-tls1_3"])
        .args(["-ciphersuites", suite, "-groups", groups])
        .args(["-alpn", "h2,http/1.1", "-servername", "localhost", "-msg"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .expect("openssl starts")
}

#[test]
fn openssl_s_client_completes_the_handshake_and_gets_its_line_back() {
    live("X25519", false, CHACHA);
}

#[test]
fn openssl_s_client_that_offers_aes_128_gcm_alone_completes_the_handshake_and_gets_its_line_back() {
    live("X25519", false, AES);
}

#[test]
fn openssl_s_client_with_aes_128_gcm_alone_answers_the_hello_retry_request() {
    live("P-256:X25519", true, AES);
}

/// With `-groups P-256:X25519` OpenSSL sends a share for P-256 only, so the server has to ask for X25519: a real
/// client that is made to answer a HelloRetryRequest (section 4.2.4), with the transcript of section 4.4.1.
#[test]
fn openssl_s_client_that_sends_a_p256_share_first_answers_the_hello_retry_request() {
    live("P-256:X25519", true, CHACHA);
}

fn live(groups: &str, retry: bool, suite: &str) {
    // Only OpenSSL 3: other programs called `openssl` (LibreSSL on macOS) take other options.
    let found = openssl(&["version"]).map(|v| String::from_utf8_lossy(&v).trim().to_string());
    match found.as_deref() {
        None => {
            println!("skipped: no `openssl` program on the path, so no live client to test against");
            return;
        }
        Some(version) if !version.starts_with("OpenSSL 3") => {
            println!(
                "skipped: `openssl version` says {version:?}, and the options of this test are those of OpenSSL 3"
            );
            return;
        }
        Some(_) => {}
    }
    let folder = Folder(std::env::temp_dir().join(format!("rattle-tls-live-{}-{}-{}", std::process::id(), retry, suite)));
    std::fs::create_dir_all(&folder.0).unwrap();
    let key_path = folder.0.join("key.der");
    let cert_path = folder.0.join("cert.der");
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
    // SEC1 ECPrivateKey: SEQUENCE { version 1, OCTET STRING (32 bytes of scalar), ... }.
    assert_eq!(key[..7], [0x30, 0x77, 0x02, 0x01, 0x01, 0x04, 0x20], "an unexpected key encoding");
    let scalar: [u8; 32] = key[7..39].try_into().unwrap();
    let signing = crypto::p256::SigningKey::from_bytes(&scalar).expect("a usable key");
    let config = Arc::new(ServerConfig {
        chain: vec![std::fs::read(&cert_path).unwrap()],
        alpn: vec![b"h2".to_vec()],
        signer: Box::new(EcdsaP256(signing)),
        limits: Limits::default(),
    });

    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let server = thread::spawn(move || serve(listener, config));
    let mut child = client(port, groups, suite);
    let mut stdin = child.stdin.take().unwrap();
    let (lines, heard) = mpsc::channel();
    let stdout = child.stdout.take().unwrap();
    thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if lines.send(line).is_err() {
                break;
            }
        }
    });
    let started = Instant::now();
    let mut transcript = Vec::new();
    // A line goes in, the echo of it comes out. `k` asks OpenSSL for a KeyUpdate that wants no answer, `K` for one
    // that wants one; each is a line of its own, and the next line goes in once OpenSSL says that it has sent the
    // update, under the new keys. Not after a fixed time: `s_client` takes all that waits in its input as one, so a
    // command and the line after it that wait there together are one command, and the line is lost (on Windows,
    // where it looks at its input once a second, 300 ms were not enough).
    let mut all_echoed = true;
    for (command, line) in [(None, "hello rattle"), (Some("k"), "second line"), (Some("K"), "third line")] {
        if let Some(command) = command {
            stdin.write_all(format!("{command}\n").as_bytes()).unwrap();
            stdin.flush().unwrap();
            while started.elapsed() < LIMIT {
                match heard.recv_timeout(Duration::from_millis(200)) {
                    Ok(heard_line) => {
                        let sent = heard_line.starts_with(">>>") && heard_line.contains("KeyUpdate");
                        transcript.push(heard_line);
                        if sent {
                            break;
                        }
                    }
                    Err(mpsc::RecvTimeoutError::Timeout) => {}
                    Err(mpsc::RecvTimeoutError::Disconnected) => break,
                }
            }
        }
        stdin.write_all(format!("{line}\n").as_bytes()).unwrap();
        stdin.flush().unwrap();
        let mut echoed = false;
        while started.elapsed() < LIMIT && !echoed {
            match heard.recv_timeout(Duration::from_millis(200)) {
                Ok(heard_line) => {
                    echoed = heard_line.trim_end() == line;
                    transcript.push(heard_line);
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {}
                Err(mpsc::RecvTimeoutError::Disconnected) => break,
            }
        }
        all_echoed &= echoed;
        if !echoed {
            break;
        }
    }
    drop(stdin);
    let seen = server.join().expect("the server thread ends");
    let _ = child.kill();
    let _ = child.wait();
    let shown = transcript.join("\n");
    assert!(all_echoed, "a line did not come back; openssl said:\n{shown}");
    assert!(shown.contains(suite), "{shown}");
    assert_eq!(seen.echoed, b"hello rattle\nsecond line\nthird line\n");
    // OpenSSL sent two KeyUpdate messages and got one back, for the one that asked (`-msg` shows them).
    let updates =
        |direction: &str| transcript.iter().filter(|l| l.starts_with(direction) && l.contains("KeyUpdate")).count();
    assert_eq!((updates(">>>"), updates("<<<")), (2, 1), "{shown}");
    assert_eq!(seen.status, Status::Connected { alpn: Some(b"h2".to_vec()), server_name: Some("localhost".into()) });
    assert!(seen.clean_end, "the client's close_notify did not come");
    assert_eq!(seen.retried, retry, "a HelloRetryRequest was {}expected", if retry { "" } else { "not " });
    assert!(shown.contains("X25519"), "the key exchange was not X25519:\n{shown}");
}
