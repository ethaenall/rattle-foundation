//! TLS, against a fake server that speaks `SSLRequest` and then TLS 1.3 with `tls::ServerConnection`, with
//! certificates that the tests make themselves (no network beyond loopback, no `openssl`).
//!
//! What is kept: the certificate is checked (name, chain, time) before the start-up message, the password or a
//! statement goes out; a server that does not do TLS is an error and never plain text; bytes that come after the
//! `S` before the handshake are refused; a cut without `close_notify` is an error.

use super::*;
use crate::{upgrade, Tls};
use crypto::p256::SigningKey;
use std::io;
use std::sync::Arc;
use tls::connection::{EcdsaP256, Limits, ServerConfig, ServerConnection, Status, SystemRandom};
use tls::stream::Error as TlsError;
use tls::AlertDescription;
use x509::oid;
use x509::trust::Roots;

// ---- certificates ----

fn tlv(tag: u8, content: &[u8]) -> Vec<u8> {
    let mut out = vec![tag];
    let n = content.len();
    match n {
        0..=0x7f => out.push(n as u8),
        0x80..=0xff => out.extend([0x81, n as u8]),
        _ => out.extend([0x82, (n >> 8) as u8, n as u8]),
    }
    out.extend_from_slice(content);
    out
}

fn seq(items: &[&[u8]]) -> Vec<u8> {
    tlv(0x30, &items.concat())
}

fn id(content: &[u8]) -> Vec<u8> {
    tlv(0x06, content)
}

fn bits(unused: u8, bytes: &[u8]) -> Vec<u8> {
    tlv(0x03, &[&[unused][..], bytes].concat())
}

fn extension(oid: &[u8], value: &[u8]) -> Vec<u8> {
    seq(&[&id(oid), &tlv(0x01, &[0xFF]), &tlv(0x04, value)])
}

fn key(n: u8) -> SigningKey {
    SigningKey::from_bytes(&[n; 32]).unwrap()
}

fn dns(name: &str) -> Vec<u8> {
    tlv(0x82, name.as_bytes())
}

fn address(octets: &[u8]) -> Vec<u8> {
    tlv(0x87, octets)
}

const ECDSA: &[u8] = oid::ECDSA_WITH_SHA256;
const FROM: &str = "250101000000Z";
const TO: &str = "491231235959Z";

/// A certificate for `subject` (named `cn`) with `subject`'s key, signed by `issuer`'s key. A CA, or a server
/// certificate for `names`.
fn certificate(
    cn: &str,
    issuer_cn: &str,
    subject: &SigningKey,
    issuer: &SigningKey,
    names: Option<&[Vec<u8>]>,
    validity: (&str, &str),
) -> Vec<u8> {
    let name = |cn: &str| seq(&[&tlv(0x31, &seq(&[&id(oid::COMMON_NAME), &tlv(0x0C, cn.as_bytes())]))]);
    let spki = seq(&[&seq(&[&id(oid::EC_PUBLIC_KEY), &id(oid::SECP256R1)]), &bits(0, &subject.public_key())]);
    let extensions = match names {
        None => vec![
            extension(oid::BASIC_CONSTRAINTS, &seq(&[&tlv(0x01, &[0xFF])])),
            extension(oid::KEY_USAGE, &bits(2, &[0x04])),
        ],
        Some(names) => {
            let list: Vec<&[u8]> = names.iter().map(|n| n.as_slice()).collect();
            vec![
                seq(&[&id(oid::SUBJECT_ALT_NAME), &tlv(0x04, &seq(&list))]),
                extension(oid::KEY_USAGE, &bits(7, &[0x80])),
                seq(&[&id(oid::EXT_KEY_USAGE), &tlv(0x04, &seq(&[&id(oid::SERVER_AUTH)]))]),
            ]
        }
    };
    let list: Vec<&[u8]> = extensions.iter().map(|e| e.as_slice()).collect();
    let alg = seq(&[&id(ECDSA)]);
    let dates = seq(&[&tlv(0x17, validity.0.as_bytes()), &tlv(0x17, validity.1.as_bytes())]);
    let tbs = seq(&[
        &tlv(0xA0, &tlv(0x02, &[2])),
        &tlv(0x02, &[1]),
        &alg,
        &name(issuer_cn),
        &dates,
        &name(cn),
        &spki,
        &tlv(0xA3, &seq(&list)),
    ]);
    let signature = issuer.sign(&tbs).to_der();
    seq(&[&tbs, &alg, &bits(0, &signature)])
}

/// A root (key 1) and a server certificate (key 9) from it.
struct Pki {
    root: Vec<u8>,
    chain: Vec<Vec<u8>>,
}

impl Pki {
    /// For `db.example.test` and `127.0.0.1`.
    fn new() -> Pki {
        Pki::with(&[dns("db.example.test"), address(&[127, 0, 0, 1])], (FROM, TO), 1)
    }

    fn with(names: &[Vec<u8>], validity: (&str, &str), signer: u8) -> Pki {
        let root = certificate("Test Root", "Test Root", &key(1), &key(1), None, (FROM, TO));
        let leaf = certificate("db", "Test Root", &key(9), &key(signer), Some(names), validity);
        Pki { root, chain: vec![leaf] }
    }

    fn roots(&self) -> Arc<Roots> {
        Arc::new(Roots::from_der([self.root.as_slice()]).unwrap())
    }
}

// ---- the server's end of TLS ----

/// TLS on the server's side of a socket, as the `Channel` that `Peer` talks through.
struct Secure {
    tcp: TcpStream,
    conn: ServerConnection,
}

impl Secure {
    fn new(tcp: TcpStream, pki: &Pki, alpn: &[&[u8]]) -> Secure {
        let config = ServerConfig {
            chain: pki.chain.clone(),
            alpn: alpn.iter().map(|a| a.to_vec()).collect(),
            signer: Box::new(EcdsaP256(key(9))),
            limits: Limits::default(),
        };
        Secure { tcp, conn: ServerConnection::new(Arc::new(config), Box::new(SystemRandom)) }
    }

    fn send(&mut self) -> io::Result<()> {
        let out = self.conn.output();
        self.tcp.write_all(&out)
    }

    /// One read from the socket, given to the connection. `Ok(0)` is the end of the socket.
    fn step(&mut self) -> io::Result<usize> {
        let mut buf = [0u8; 4096];
        let n = self.tcp.read(&mut buf)?;
        let mut at = 0;
        while at < n {
            match self.conn.receive(&buf[at..n]) {
                Ok(taken) => at += taken,
                Err(failed) => {
                    let _ = self.send();
                    return Err(io::Error::new(io::ErrorKind::InvalidData, format!("{failed:?}")));
                }
            }
        }
        self.send()?;
        Ok(n)
    }

    /// Runs the handshake; an error if the client leaves or refuses.
    fn handshake(&mut self) -> io::Result<()> {
        // (`Closing`: the client's `Finished` and its `close_notify` came in one read)
        while !matches!(self.conn.status(), Status::Connected { .. } | Status::Closing) {
            if self.step()? == 0 {
                return Err(io::ErrorKind::UnexpectedEof.into());
            }
        }
        Ok(())
    }
}

impl Read for Secure {
    fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
        loop {
            let data = self.conn.read(buf.len());
            if !data.is_empty() {
                buf[..data.len()].copy_from_slice(&data);
                return Ok(data.len());
            }
            if self.conn.end_of_input().is_ok() {
                return Ok(0);
            }
            // The end of the socket without a `close_notify` is not the end of the data.
            if self.step()? == 0 {
                return if self.conn.end_of_input().is_ok() { Ok(0) } else { Err(io::ErrorKind::UnexpectedEof.into()) };
            }
        }
    }
}

impl Write for Secure {
    fn write(&mut self, buf: &[u8]) -> io::Result<usize> {
        let n = self.conn.write(buf).map_err(|f| io::Error::new(io::ErrorKind::InvalidData, format!("{f:?}")))?;
        self.send()?;
        Ok(n)
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

impl Channel for Secure {
    fn set_timeout(&mut self, timeout: Duration) {
        self.tcp.set_read_timeout(Some(timeout)).unwrap();
    }
    fn nodelay(&mut self) {
        self.tcp.set_nodelay(true).unwrap();
    }
    fn cut(&mut self) {
        self.tcp.shutdown(std::net::Shutdown::Both).unwrap();
    }
}

const SSL_REQUEST: [u8; 8] = [0, 0, 0, 8, 0x04, 0xd2, 0x16, 0x2f];

/// A server that takes `SSLRequest` (it has to be exactly the eight bytes of the docs), says `S`, runs the TLS
/// handshake with `pki`'s chain and gives the script the secured connection.
fn serve(pki: Pki, script: impl FnOnce(&mut Peer) + Send + 'static) -> Fake {
    Fake::raw(move |mut tcp| {
        let mut request = [0u8; 8];
        tcp.read_exact(&mut request).unwrap();
        assert_eq!(request, SSL_REQUEST);
        tcp.write_all(b"S").unwrap();
        let mut secure = Secure::new(tcp, &pki, &[]);
        secure.handshake().expect("the TLS handshake");
        script(&mut Peer { stream: Box::new(secure) });
    })
}

/// A server for `sslnegotiation=direct`: the first byte must be that of a TLS handshake record, not a request.
fn serve_direct(pki: Pki, alpn: &'static [&'static [u8]], script: impl FnOnce(&mut Peer) + Send + 'static) -> Fake {
    Fake::raw(move |tcp| {
        let mut first = [0u8; 1];
        assert_eq!(tcp.peek(&mut first).unwrap(), 1);
        assert_eq!(first[0], 0x16, "the first byte is a TLS handshake record");
        let mut secure = Secure::new(tcp, &pki, alpn);
        secure.handshake().expect("the TLS handshake");
        script(&mut Peer { stream: Box::new(secure) });
    })
}

/// A server whose handshake has to fail: the client refuses the certificate, and the script's `handshake` is an
/// error before anything of PostgreSQL could have been said.
fn serve_refused(pki: Pki) -> Fake {
    Fake::raw(move |mut tcp| {
        let mut request = [0u8; 8];
        tcp.read_exact(&mut request).unwrap();
        tcp.write_all(b"S").unwrap();
        let mut secure = Secure::new(tcp, &pki, &[]);
        assert!(secure.handshake().is_err(), "the client went on after a bad certificate");
        // Nothing but the end of the connection may follow.
        let mut rest = Vec::new();
        let _ = secure.tcp.read_to_end(&mut rest);
    })
}

fn secure(fake: &Fake, roots: Arc<Roots>) -> Config {
    fake.config().tls(roots)
}

fn refused_with(result: Result<Connection, Error>, alert: AlertDescription) {
    match result {
        Err(Error::Tls(TlsError::Failed(f))) => {
            assert!(!f.from_peer);
            assert_eq!(f.alert.description, alert, "{}", f.reason);
        }
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("connected"),
    }
}

// ---- the pure parts ----

#[test]
fn ssl_request_is_the_eight_bytes_of_the_docs() {
    assert_eq!(frontend::ssl_request(), SSL_REQUEST);
    assert_eq!(upgrade::SSL_REQUEST_CODE, (1234 << 16) | 5679);
}

#[test]
fn only_s_lets_the_handshake_begin() {
    assert_eq!(upgrade::answer(b'S'), Ok(()));
    assert_eq!(upgrade::answer(b'N'), Err(Error::NoTls));
    assert_eq!(upgrade::answer(b'E'), Err(Error::NoTls));
    for byte in (0..=255u8).filter(|b| ![b'S', b'N', b'E'].contains(b)) {
        assert!(matches!(upgrade::answer(byte), Err(Error::Protocol(_))), "{byte}");
    }
}

#[test]
fn nothing_may_be_waiting_after_the_s() {
    assert_eq!(upgrade::quiet(Some(0)), Ok(()));
    assert!(matches!(upgrade::quiet(Some(1)), Err(Error::Protocol(_))));
    assert!(matches!(upgrade::quiet(Some(500)), Err(Error::Protocol(_))));
    assert_eq!(upgrade::quiet(None), Err(Error::Io(io::ErrorKind::UnexpectedEof)));
}

// ---- the whole client against it ----

#[test]
fn a_session_over_tls_checks_the_certificate_then_signs_in_asks_and_ends_in_order() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        let start = p.startup();
        assert_eq!(start, b"\0\x03\0\0user\0alice\0client_encoding\0UTF8\0database\0shop\0\0");
        p.send(&auth(10, b"SCRAM-SHA-256\0\0"));
        assert!(p.scram("pencil", false));
        p.send(&ready(b'I'));
        let (sql, values) = p.query();
        assert_eq!(sql, "SELECT $1::int + 1");
        assert_eq!(values, vec![Some(b"41".to_vec())]);
        p.answer(&[("n", 23)], &[vec![Some(&b"42"[..])]], "SELECT 1", b'I');
        assert_eq!(p.msg(), (b'X', vec![]));
        assert!(p.closed());
    });
    // The host is an address, and the certificate has it among its names: that is the name that is checked.
    let mut conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    let rows = conn.query("SELECT $1::int + 1", &[&41i32]).unwrap();
    assert_eq!(rows.get(0).unwrap().get_i32(0).unwrap(), Some(42));
    conn.close().unwrap();
    fake.finish();
}

#[test]
fn the_name_to_check_is_the_host_unless_another_is_given() {
    // A certificate for a host name only: the address in `host` is not in it.
    let only_name = || Pki::with(&[dns("db.example.test")], (FROM, TO), 1);
    let fake = serve_refused(only_name());
    let result = Connection::connect(&secure(&fake, only_name().roots()), &options());
    refused_with(result, AlertDescription::BadCertificate);
    fake.finish();

    let fake = serve(only_name(), |p| drop(p.trust_login()));
    let mut tls = Tls::new(only_name().roots());
    tls.server_name = Some("db.example.test".to_string());
    let conn = Connection::connect(&fake.config().with_tls(tls), &options()).unwrap();
    drop(conn);
    fake.finish();

    let fake = serve_refused(only_name());
    let mut tls = Tls::new(only_name().roots());
    tls.server_name = Some("other.example.test".to_string());
    refused_with(Connection::connect(&fake.config().with_tls(tls), &options()), AlertDescription::BadCertificate);
    fake.finish();
}

#[test]
fn a_certificate_that_does_not_verify_is_refused_before_anything_is_sent() {
    // Not signed by a root that we trust.
    let pki = Pki::new();
    let stranger = Pki::with(&[address(&[127, 0, 0, 1])], (FROM, TO), 1);
    let other_root = certificate("Other Root", "Other Root", &key(5), &key(5), None, (FROM, TO));
    let fake = serve_refused(stranger);
    let roots = Arc::new(Roots::from_der([other_root.as_slice()]).unwrap());
    refused_with(Connection::connect(&secure(&fake, roots), &options()), AlertDescription::UnknownCa);
    fake.finish();

    // No roots: nothing is trusted.
    let fake = serve_refused(Pki::new());
    refused_with(Connection::connect(&secure(&fake, Arc::new(Roots::new())), &options()), AlertDescription::UnknownCa);
    fake.finish();

    // Signed by a key that is not the root's, with the root's name on it.
    let forged = Pki::with(&[address(&[127, 0, 0, 1])], (FROM, TO), 7);
    let fake = serve_refused(forged);
    let result = Connection::connect(&secure(&fake, pki.roots()), &options());
    assert!(matches!(result, Err(Error::Tls(TlsError::Failed(_)))), "{:?}", result.err());
    fake.finish();

    // Out of its time: it ended in 2001.
    let old = Pki::with(&[address(&[127, 0, 0, 1])], ("000101000000Z", "010101000000Z"), 1);
    let roots = old.roots();
    let fake = serve_refused(old);
    refused_with(Connection::connect(&secure(&fake, roots), &options()), AlertDescription::CertificateExpired);
    fake.finish();
}

#[test]
fn a_name_that_no_certificate_can_be_for_is_refused_before_connecting() {
    // Nothing listens on port 1: a refused call must not even try.
    for host in ["", "a b", "x\0y"] {
        let config = Config::new(host, 1, "alice").tls(Arc::new(Roots::new()));
        assert!(matches!(Connection::connect(&config, &options()), Err(Error::BadRequest(_))), "{host:?}");
    }
}

#[test]
fn a_server_that_says_n_is_an_error_and_nothing_follows_the_request() {
    for answer in [&b"N"[..], &b"E"[..]] {
        let fake = Fake::raw(move |mut tcp| {
            let mut request = [0u8; 8];
            tcp.read_exact(&mut request).unwrap();
            assert_eq!(request, SSL_REQUEST);
            tcp.write_all(answer).unwrap();
            // The client may not start up in plain text: only the end of the connection comes.
            let mut rest = Vec::new();
            let _ = tcp.read_to_end(&mut rest);
            assert!(rest.is_empty(), "the client sent {} bytes in plain text", rest.len());
        });
        let config = Config::new("127.0.0.1", fake.port, "alice").password("pencil").tls(Pki::new().roots());
        assert_eq!(Connection::connect(&config, &options()).err(), Some(Error::NoTls));
        fake.finish();
    }
}

#[test]
fn another_answer_to_the_request_is_a_protocol_error() {
    let fake = Fake::raw(|mut tcp| {
        let mut request = [0u8; 8];
        tcp.read_exact(&mut request).unwrap();
        tcp.write_all(b"R").unwrap();
        let mut rest = Vec::new();
        let _ = tcp.read_to_end(&mut rest);
        assert!(rest.is_empty());
    });
    let result = Connection::connect(&secure(&fake, Pki::new().roots()), &options());
    assert!(matches!(result, Err(Error::Protocol(_))), "{:?}", result.err());
    fake.finish();
}

#[test]
fn a_server_that_closes_after_the_request_is_an_error() {
    let fake = Fake::raw(|mut tcp| {
        let mut request = [0u8; 8];
        tcp.read_exact(&mut request).unwrap();
    });
    let result = Connection::connect(&secure(&fake, Pki::new().roots()), &options());
    assert!(matches!(result, Err(Error::Io(_))), "{:?}", result.err());
    fake.finish();
}

#[test]
fn bytes_after_the_s_are_refused_and_no_handshake_starts() {
    // CVE-2021-23214: someone on the path adds bytes to the `S`. They are never read as TLS or as protocol.
    let junk: [&[u8]; 3] = [b"\x16\x03\x03\x00\x05hello", b"R\0\0\0\x08\0\0\0\0", b"\0"];
    for extra in junk {
        let fake = Fake::raw(move |mut tcp| {
            let mut request = [0u8; 8];
            tcp.read_exact(&mut request).unwrap();
            // One write, one segment: the client reads the `S` and the rest is already there.
            tcp.write_all(&[&b"S"[..], extra].concat()).unwrap();
            let mut rest = Vec::new();
            let _ = tcp.read_to_end(&mut rest);
            assert!(rest.is_empty(), "the client sent a hello after bytes that no server may send");
        });
        let result = Connection::connect(&secure(&fake, Pki::new().roots()), &options());
        assert!(matches!(result, Err(Error::Protocol(_))), "{:?}", result.err());
        fake.finish();
    }
}

#[test]
fn direct_negotiation_starts_the_handshake_at_once_and_needs_the_alpn_name() {
    let pki = Pki::new();
    let mut tls = Tls::new(pki.roots());
    tls.direct = true;
    let fake = serve_direct(pki, &[b"postgresql"], |p| {
        p.trust_login();
        let (sql, _) = p.query();
        assert_eq!(sql, "SELECT 1");
        p.answer(&[], &[], "SELECT 0", b'I');
        assert_eq!(p.msg(), (b'X', vec![]));
    });
    let mut conn = Connection::connect(&fake.config().with_tls(tls.clone()), &options()).unwrap();
    conn.execute("SELECT 1", &[]).unwrap();
    conn.close().unwrap();
    fake.finish();

    // A server that does not pick `postgresql`, or picks nothing, is not a PostgreSQL server: refused.
    let fake = serve_direct(Pki::new(), &[], |p| assert!(p.closed()));
    let result = Connection::connect(&fake.config().with_tls(tls), &options());
    assert!(matches!(result, Err(Error::Protocol(_))), "{:?}", result.err());
    fake.finish();
}

#[test]
fn a_connection_cut_without_close_notify_is_an_error_and_the_connection_unusable() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        p.query();
        // Gone, as an attacker would cut it: no `close_notify`.
    });
    let mut conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    assert_eq!(conn.query("SELECT 1", &[]).err(), Some(Error::Tls(TlsError::Truncated)));
    assert!(!conn.is_usable());
    assert_eq!(conn.query("SELECT 1", &[]).err(), Some(Error::Unusable));
    fake.finish();
}

#[test]
fn a_server_that_goes_quiet_inside_tls_ends_in_a_timeout() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        p.query();
        assert!(p.closed());
    });
    let options = Options { timeout: Duration::from_millis(300), ..options() };
    let mut conn = Connection::connect(&secure(&fake, roots), &options).unwrap();
    let started = Instant::now();
    assert_eq!(conn.query("SELECT 1", &[]).err(), Some(Error::Timeout));
    assert!(started.elapsed() < Duration::from_secs(3));
    assert!(!conn.is_usable());
    fake.finish();
}

#[test]
fn a_dropped_tls_connection_says_terminate_and_close_notify() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        assert_eq!(p.msg(), (b'X', vec![]));
        // After `Terminate` the stream ends the way TLS says: the client's `close_notify`, so this is a clean end.
        let mut one = [0u8; 1];
        assert_eq!(p.stream.read(&mut one).unwrap(), 0);
    });
    drop(Connection::connect(&secure(&fake, roots), &options()).unwrap());
    fake.finish();
}

#[test]
fn the_debug_form_shows_the_tls_settings_and_no_password() {
    let config = Config::new("db", 5432, "alice").password("pencil").tls(Pki::new().roots());
    let text = format!("{config:?}");
    assert!(text.contains("Tls { roots: 1, server_name: None, direct: false }"), "{text}");
    assert!(!text.contains("pencil"));
}

// ---- COPY goes through the secure channel, not the bare socket ----

/// A `CopyInResponse` or `CopyOutResponse` in text format for two columns.
fn copy_answer(kind: u8) -> Vec<u8> {
    frame(kind, &[0, 0, 2, 0, 0, 0, 0])
}

#[test]
fn copy_from_stdin_over_tls_reads_what_the_server_sent_through_the_channel() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        let frames: Vec<(u8, Vec<u8>)> = (0..4).map(|_| p.msg()).collect();
        assert_eq!(frames.iter().map(|f| f.0).collect::<Vec<u8>>(), b"PBEH");
        let mut out = frame(b'1', &[]);
        out.extend(frame(b'2', &[]));
        out.extend(copy_answer(b'G'));
        p.send(&out);
        // A notice that comes later, in a record of its own, while the copy is written: the client looks at
        // what has arrived between two writes, and it has to find this inside the channel (the socket holds
        // only encrypted bytes).
        std::thread::sleep(std::time::Duration::from_millis(50));
        p.send(&frame(b'N', &error_body(&[(b'S', "NOTICE"), (b'C', "00000"), (b'M', "going on")])));
        assert_eq!(p.msg(), (b'd', b"1\talice\n".to_vec()));
        assert_eq!(p.msg(), (b'd', b"2\tbob\n".to_vec()));
        assert_eq!(p.msg(), (b'c', vec![]));
        assert_eq!(p.msg(), (b'S', vec![]));
        let mut out = frame(b'C', &cstr("COPY 2"));
        out.extend(ready(b'I'));
        p.send(&out);
        let (sql, _) = p.query();
        assert_eq!(sql, "SELECT 1");
        p.answer(&[("x", 23)], &[vec![Some(&b"1"[..])]], "SELECT 1", b'I');
        assert_eq!(p.msg().0, b'X');
        assert!(p.closed());
    });
    let mut conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    let mut copy = conn.copy_from_stdin("COPY users FROM STDIN").unwrap();
    // Let the notice reach the client before the first write looks for it.
    std::thread::sleep(std::time::Duration::from_millis(100));
    copy.write(b"1\talice\n").unwrap();
    copy.write(b"2\tbob\n").unwrap();
    assert_eq!(copy.finish().unwrap(), 2);
    assert!(conn.is_usable());
    assert_eq!(conn.query("SELECT 1", &[]).unwrap().len(), 1);
    conn.close().unwrap();
    fake.finish();
}

#[test]
fn copy_to_stdout_over_tls_returns_the_data() {
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        let frames: Vec<(u8, Vec<u8>)> = (0..4).map(|_| p.msg()).collect();
        assert_eq!(frames.iter().map(|f| f.0).collect::<Vec<u8>>(), b"PBES");
        let mut out = frame(b'1', &[]);
        out.extend(frame(b'2', &[]));
        out.extend(copy_answer(b'H'));
        out.extend(frame(b'd', b"1\talice\n"));
        out.extend(frame(b'd', b"2\tbob\n"));
        out.extend(frame(b'c', &[]));
        out.extend(frame(b'C', &cstr("COPY 2")));
        out.extend(ready(b'I'));
        p.send(&out);
        assert_eq!(p.msg().0, b'X');
        assert!(p.closed());
    });
    let mut conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    let out = conn.copy_to_stdout("COPY users TO STDOUT").unwrap();
    assert_eq!(out.data, b"1\talice\n2\tbob\n");
    assert_eq!(out.rows_affected(), Some(2));
    conn.close().unwrap();
    fake.finish();
}

#[test]
fn a_tls_error_while_a_copy_looks_at_what_the_server_sent_is_a_tls_error() {
    // The server cuts the connection after `CopyInResponse`, with no `close_notify`. The look at what has
    // arrived, between two writes, has to report it as the secure channel does everywhere else
    // (`Error::Tls(Truncated)`), not as a bare socket error.
    let pki = Pki::new();
    let roots = pki.roots();
    let fake = serve(pki, |p| {
        p.trust_login();
        let frames: Vec<(u8, Vec<u8>)> = (0..4).map(|_| p.msg()).collect();
        assert_eq!(frames.iter().map(|f| f.0).collect::<Vec<u8>>(), b"PBEH");
        let mut out = frame(b'1', &[]);
        out.extend(frame(b'2', &[]));
        out.extend(copy_answer(b'G'));
        p.send(&out);
        p.stream.cut();
    });
    let mut conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    let mut copy = conn.copy_from_stdin("COPY users FROM STDIN").unwrap();
    std::thread::sleep(std::time::Duration::from_millis(200)); // let the end of the socket arrive
    assert_eq!(copy.write(b"1\talice\n").err(), Some(Error::Tls(TlsError::Truncated)));
    drop(copy);
    assert!(!conn.is_usable());
    fake.finish();
}

// ---- roots from the text of a PEM file ----

/// A certificate as `openssl x509` and every CA's download write it: 64 characters to a line.
fn pem_of(der: &[u8]) -> String {
    let body = crate::base64::encode(der);
    let lines: Vec<&str> = body.as_bytes().chunks(64).map(|c| std::str::from_utf8(c).unwrap()).collect();
    format!("-----BEGIN CERTIFICATE-----\n{}\n-----END CERTIFICATE-----\n", lines.join("\n"))
}

#[test]
fn roots_read_from_pem_text_are_the_roots_that_a_server_is_checked_against() {
    let pki = Pki::new();
    // The file as a person has it: a comment before the block, and a second certificate after it.
    let other = certificate("Other Root", "Other Root", &key(2), &key(2), None, (FROM, TO));
    let text = format!("# the root of the test\n{}\n{}", pem_of(&pki.root), pem_of(&other));
    let roots = Arc::new(crate::roots::from_pem(&text).unwrap());
    assert_eq!(roots.len(), 2);
    let fake = serve(pki, |p| {
        p.trust_login();
        assert_eq!(p.msg(), (b'X', vec![]));
        assert!(p.closed());
    });
    let conn = Connection::connect(&secure(&fake, roots), &options()).unwrap();
    conn.close().unwrap();
    fake.finish();
}

#[test]
fn a_pem_file_with_the_wrong_root_does_not_let_a_server_in() {
    let pki = Pki::new();
    // Another CA: the chain does not lead to the root in the file.
    let stranger = certificate("Other Root", "Other Root", &key(2), &key(2), None, (FROM, TO));
    let roots = Arc::new(crate::roots::from_pem(&pem_of(&stranger)).unwrap());
    let fake = serve_refused(pki);
    let result = Connection::connect(&secure(&fake, roots), &options());
    assert!(matches!(result, Err(Error::Tls(_))), "{:?}", result.err());
}

#[test]
fn a_pem_text_that_holds_no_usable_certificate_says_so() {
    let pki = Pki::new();
    for text in ["", "not a certificate\n", "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n"] {
        let why = crate::roots::from_pem(text).unwrap_err();
        assert!(why.starts_with("no certificate could be read from it"), "{why}");
    }
    // A block that is well framed and is not a certificate.
    let why = crate::roots::from_pem("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n").unwrap_err();
    assert!(why.contains("no certificate could be read") || why.contains("cannot be used"), "{why}");
    // The root of the test is fine, and one cut short is not.
    assert!(crate::roots::from_pem(&pem_of(&pki.root)).is_ok());
    let mut broken = pki.root.clone();
    broken.truncate(broken.len() - 3);
    assert!(crate::roots::from_pem(&pem_of(&broken)).is_err());
}

/// One real handshake, and nothing after it: `SSLRequest`, the TLS handshake with the certificate checked, and the
/// connection dropped before the start-up message, so no user name, no password and no statement is sent. It needs
/// the network, so it is `#[ignore]`d: run it with `PROBE_HOST` (a host name that has a server) and `PROBE_ROOT`
/// (the file with the root certificate, PEM) set, as `postgres-tests --ignored a_real_server`.
#[test]
#[ignore]
fn a_real_server_is_reached_through_tls_with_the_certificate_checked_and_no_login() {
    let host = std::env::var("PROBE_HOST").expect("PROBE_HOST");
    let root = std::fs::read_to_string(std::env::var("PROBE_ROOT").expect("PROBE_ROOT")).unwrap();
    let config = Config::new(&host, 5432, "nobody").tls(Arc::new(crate::roots::from_pem(&root).unwrap()));
    let secure = crate::secure_config(&config, config.tls.as_ref().unwrap()).unwrap();
    let deadline = std::time::Instant::now() + Duration::from_secs(20);
    let mut tcp = TcpStream::connect((host.as_str(), 5432)).unwrap();
    crate::request_tls(&mut tcp, deadline).unwrap();
    let started = std::time::Instant::now();
    let stream = tls::stream::TlsStream::connect(tcp, secure, Some(deadline)).map_err(|e| format!("{e:?}"));
    assert!(stream.is_ok(), "{:?}", stream.err());
    eprintln!("handshake with {host}: {:?}", started.elapsed());
}
