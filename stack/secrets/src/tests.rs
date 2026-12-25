//! Tests for `secrets`: loopback fake-server tests for GCP Secret Manager,
//! AWS Secrets Manager and Azure Key Vault, plus `https://` + `Options.tls`
//! roots, loopback-only `http://`, AWS STS session tokens, SigV4 signature
//! verification, redaction, base64 and strict input validation checks.

use crate::aws::{AwsClient, AwsConfig};
use crate::azure::{AzureClient, AzureConfig};
use crate::base64;
use crate::error::Error;
use crate::gcp::{GcpClient, GcpConfig};
use crate::secret::{validate_endpoint, SecretValue, MAX_NAME, MAX_SECRET_SIZE};
use client::{Options, Roots};
use object_store::sigv4::{self, Credentials, Date, Header};
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpListener};
use std::sync::Arc;
use std::thread::JoinHandle;

fn bind() -> (TcpListener, SocketAddr) {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    (listener, address)
}

fn fake_server(response: Vec<u8>) -> (SocketAddr, JoinHandle<Vec<u8>>) {
    let (listener, address) = bind();
    let handle = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        stream.set_nodelay(true).unwrap();
        let mut request = Vec::new();
        let mut byte = [0u8; 1];
        while !request.ends_with(b"\r\n\r\n") {
            if stream.read_exact(&mut byte).is_err() {
                break;
            }
            request.push(byte[0]);
        }
        let lower = String::from_utf8_lossy(&request).to_lowercase();
        let content_len = lower
            .split("content-length:")
            .nth(1)
            .and_then(|s| s.split("\r\n").next())
            .and_then(|s| s.trim().parse::<usize>().ok())
            .unwrap_or(0);
        if content_len > 0 {
            let mut body = vec![0u8; content_len];
            stream.read_exact(&mut body).unwrap();
            request.extend_from_slice(&body);
        }
        stream.write_all(&response).unwrap();
        request
    });
    (address, handle)
}

fn http_json(status: &str, body: &str) -> Vec<u8> {
    format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
    .into_bytes()
}

fn test_date() -> Date {
    Date { year: 2026, month: 4, day: 15, hour: 10, minute: 30, second: 0 }
}

fn test_aws_credentials() -> Credentials {
    Credentials::new("not-a-secret-access-key", "not-a-secret-signing-key")
}

fn hex_digest(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Independently verifies the SigV4 signature on a raw HTTP request captured
/// by the fake server.
fn verify_wire_sigv4(
    raw_request: &str,
    secret_key: &str,
    date: &Date,
    region: &str,
    service: &str,
    expected_signed_headers: &[&str],
) {
    let (head, body) = raw_request.split_once("\r\n\r\n").unwrap();
    let mut lines = head.split("\r\n");
    let mut req_line = lines.next().unwrap().split(' ');
    let method = req_line.next().unwrap();
    let path = req_line.next().unwrap();

    let fields: Vec<(String, &str)> = lines
        .map(|line| line.split_once(':').unwrap())
        .map(|(n, v)| (n.to_ascii_lowercase(), v.trim()))
        .collect();
    let field = |name: &str| {
        fields
            .iter()
            .find(|(n, _)| n == name)
            .unwrap_or_else(|| panic!("missing header {name} in:\n{raw_request}"))
            .1
    };

    let payload_hash = hex_digest(&crypto::sha256(body.as_bytes()));
    assert_eq!(field("x-amz-content-sha256"), payload_hash);

    let mut canonical_headers = String::new();
    let mut signed_headers = String::new();
    for (i, name) in expected_signed_headers.iter().enumerate() {
        if i > 0 {
            signed_headers.push(';');
        }
        signed_headers.push_str(name);
        canonical_headers.push_str(name);
        canonical_headers.push(':');
        canonical_headers.push_str(field(name));
        canonical_headers.push('\n');
    }
    let canonical = format!(
        "{method}\n{path}\n\n{canonical_headers}\n{signed_headers}\n{payload_hash}"
    );
    let scope = format!("{}/{region}/{service}/aws4_request", date.date_stamp());
    let string_to_sign = format!(
        "AWS4-HMAC-SHA256\n{}\n{scope}\n{}",
        date.amz_date(),
        hex_digest(&crypto::sha256(canonical.as_bytes()))
    );
    let k_date = crypto::hmac_sha256(
        format!("AWS4{secret_key}").as_bytes(),
        date.date_stamp().as_bytes(),
    );
    let k_region = crypto::hmac_sha256(&k_date, region.as_bytes());
    let k_service = crypto::hmac_sha256(&k_region, service.as_bytes());
    let k_signing = crypto::hmac_sha256(&k_service, b"aws4_request");
    let expected_sig = hex_digest(&crypto::hmac_sha256(&k_signing, string_to_sign.as_bytes()));

    let auth = field("authorization");
    assert!(
        auth.contains(&format!("SignedHeaders={signed_headers}")),
        "unexpected SignedHeaders in {auth}"
    );
    assert!(
        auth.ends_with(&format!("Signature={expected_sig}")),
        "signature mismatch: got {auth}, expected Signature={expected_sig}"
    );
}

// ---- Base64 ----

#[test]
fn base64_round_trip_and_rfc_vectors() {
    assert_eq!(base64::encode(b""), "");
    assert_eq!(base64::encode(b"f"), "Zg==");
    assert_eq!(base64::encode(b"fo"), "Zm8=");
    assert_eq!(base64::encode(b"foo"), "Zm9v");
    assert_eq!(base64::encode(b"foobar"), "Zm9vYmFy");

    for sample in [b"".as_slice(), b"f", b"fo", b"foo", b"foobar", b"not-a-secret-value-123"] {
        let enc = base64::encode(sample);
        let dec = base64::decode(&enc).unwrap();
        assert_eq!(dec, sample);
    }
}

#[test]
fn base64_rejects_invalid_inputs() {
    for bad in ["abc", "Zg=", "Zm=v", "Z===", "!!!!", "Zh==", "Zm9="] {
        assert!(matches!(base64::decode(bad), Err(Error::Base64(_))), "accepted {bad:?}");
    }
}

// ---- Redaction ----

#[test]
fn secret_value_and_configs_redact_secrets_in_debug() {
    let secret = SecretValue::from_string("not-a-secret-db-password".to_string()).unwrap();
    assert_eq!(format!("{secret:?}"), "[redacted]");
    assert_eq!(secret.as_str(), Some("not-a-secret-db-password"));
    assert_eq!(secret.as_bytes(), b"not-a-secret-db-password");
    assert_eq!(secret.len(), "not-a-secret-db-password".len());
    assert!(!secret.is_empty());

    let gcp = GcpConfig::new("https://secretmanager.googleapis.com", "my-proj", "not-a-secret-gcp-token");
    let gcp_dbg = format!("{gcp:?}");
    assert!(!gcp_dbg.contains("not-a-secret-gcp-token"), "{gcp_dbg}");
    assert!(gcp_dbg.contains("[redacted]"), "{gcp_dbg}");

    let aws_creds = test_aws_credentials().with_session_token("not-a-secret-sts-token");
    let aws = AwsConfig::new("https://secretsmanager.us-east-1.amazonaws.com", "us-east-1", aws_creds);
    let aws_dbg = format!("{aws:?}");
    assert!(!aws_dbg.contains("not-a-secret-signing-key"), "{aws_dbg}");
    assert!(!aws_dbg.contains("not-a-secret-sts-token"), "{aws_dbg}");
    assert!(aws_dbg.contains("[redacted]"), "{aws_dbg}");

    let azure = AzureConfig::new("https://myvault.vault.azure.net", "not-a-secret-azure-token");
    let azure_dbg = format!("{azure:?}");
    assert!(!azure_dbg.contains("not-a-secret-azure-token"), "{azure_dbg}");
    assert!(azure_dbg.contains("[redacted]"), "{azure_dbg}");
}

#[test]
fn secret_value_enforces_size_limit() {
    assert_eq!(SecretValue::new(vec![b'x'; MAX_SECRET_SIZE]).unwrap().len(), MAX_SECRET_SIZE);
    let oversized = vec![b'x'; MAX_SECRET_SIZE + 1];
    assert!(matches!(SecretValue::new(oversized), Err(Error::TooLarge(_))));
}

// ---- Endpoint scheme & TLS ----

#[test]
fn endpoint_validation_allows_https_and_loopback_http_only() {
    for ok in [
        "https://secretmanager.googleapis.com",
        "https://secretsmanager.us-east-1.amazonaws.com",
        "https://myvault.vault.azure.net",
        "https://127.0.0.1:8443",
        "https://[::1]:8443",
        "http://localhost:8080",
        "http://127.0.0.1:8080",
        "http://[::1]:8080",
    ] {
        assert_eq!(validate_endpoint(ok), Ok(()), "rejected valid endpoint {ok:?}");
    }

    for bad in [
        "",
        "secretmanager.googleapis.com",
        "127.0.0.1:8080",
        "ftp://127.0.0.1:8080",
        "http://secretmanager.googleapis.com",
        "http://secretsmanager.us-east-1.amazonaws.com",
        "http://myvault.vault.azure.net",
        "http://10.0.0.5:8080",
        "http://192.168.1.1:8080",
        "https://example.com/extra",
        "https://user@example.com",
        "https://",
        "http://",
    ] {
        assert!(
            matches!(validate_endpoint(bad), Err(Error::BadInput(_))),
            "accepted forbidden endpoint {bad:?}"
        );
    }

    // All three clients refuse plain http:// to non-loopback hosts before connecting.
    let gcp = GcpClient::new(GcpConfig::new(
        "http://secretmanager.googleapis.com",
        "proj",
        "not-a-secret-tok",
    ));
    assert!(matches!(gcp.access_secret_version("db", "latest"), Err(Error::BadInput(_))));

    let aws = AwsClient::new(AwsConfig::new(
        "http://secretsmanager.us-east-1.amazonaws.com",
        "us-east-1",
        test_aws_credentials(),
    ));
    assert!(matches!(aws.get_secret_value("app", None, &test_date()), Err(Error::BadInput(_))));

    let azure = AzureClient::new(AzureConfig::new(
        "http://myvault.vault.azure.net",
        "not-a-secret-tok",
    ));
    assert!(matches!(azure.get_secret("api-key", None), Err(Error::BadInput(_))));
}

#[test]
fn https_endpoint_with_tls_roots_initiates_tls_handshake() {
    // Without Options.tls, client refuses https:// before connecting.
    let no_tls = GcpClient::new(GcpConfig::new(
        "https://127.0.0.1:1",
        "proj",
        "not-a-secret-gcp-bearer",
    ));
    assert_eq!(
        no_tls.access_secret_version("db", "latest"),
        Err(Error::Client("the URL is not valid"))
    );

    // With Options.tls configured, https:// connects and sends a TLS ClientHello
    // (0x16 0x03 ...), never a plaintext HTTP request or bearer token.
    let (listener, addr) = bind();
    let handle = std::thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut buf = [0u8; 64];
        let n = stream.read(&mut buf).unwrap_or(0);
        buf[..n].to_vec()
    });

    let options = Options { tls: Some(Arc::new(Roots::new())), ..Options::default() };
    let client = GcpClient::with_options(
        GcpConfig::new(
            &format!("https://127.0.0.1:{}", addr.port()),
            "proj",
            "not-a-secret-gcp-bearer",
        ),
        options,
    );
    let err = client.access_secret_version("db", "latest").unwrap_err();
    assert!(matches!(err, Error::Client(_)), "expected Client error, got {err:?}");

    let received = handle.join().unwrap();
    assert!(received.len() >= 2, "expected TLS ClientHello bytes, got {received:?}");
    assert_eq!(&received[..2], &[0x16, 0x03], "expected TLS handshake record, got {received:?}");
    let as_text = String::from_utf8_lossy(&received);
    assert!(!as_text.contains("not-a-secret-gcp-bearer"), "token sent in clear!");
}

// ---- GCP Secret Manager ----

#[test]
fn gcp_access_secret_version_fetches_and_decodes_base64() {
    let encoded = base64::encode(b"not-a-secret-gcp-payload");
    let body = format!(r#"{{"name":"projects/p/secrets/db/versions/latest","payload":{{"data":"{encoded}"}}}}"#);
    let (addr, handle) = fake_server(http_json("200 OK", &body));

    let client = GcpClient::new(GcpConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "my-project",
        "not-a-secret-gcp-bearer",
    ));
    let secret = client.access_secret_version("db-pass", "latest").unwrap();
    assert_eq!(secret.as_str(), Some("not-a-secret-gcp-payload"));

    let req = String::from_utf8(handle.join().unwrap()).unwrap();
    assert!(
        req.starts_with("GET /v1/projects/my-project/secrets/db-pass/versions/latest:access HTTP/1.1\r\n"),
        "{req}"
    );
    assert!(req.contains("Authorization: Bearer not-a-secret-gcp-bearer\r\n"), "{req}");
}

#[test]
fn gcp_http_error_returns_status() {
    let (addr, _handle) = fake_server(http_json("404 Not Found", r#"{"error":{"code":404}}"#));
    let client = GcpClient::new(GcpConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "my-project",
        "not-a-secret-gcp-bearer",
    ));
    assert_eq!(client.access_secret_version("missing", "1"), Err(Error::Http(404)));
}

/// One answer of Secret Manager to `access`, with the checksum as given.
fn gcp_answer(status: &str, data: &str, crc: &str) -> Vec<u8> {
    http_json(status, &format!(r#"{{"name":"n","payload":{{"data":"{data}","dataCrc32c":{crc}}}}}"#))
}

fn gcp_at(address: SocketAddr) -> GcpClient {
    GcpClient::new(GcpConfig::new(&format!("http://127.0.0.1:{}", address.port()), "proj", "not-a-secret-tok"))
}

#[test]
fn gcp_checks_the_checksum_of_the_secret() {
    // CRC32C of "123456789" is 0xe3069283, the check value of RFC 3720's polynomial.
    let data = base64::encode(b"123456789");
    let (address, handle) = fake_server(gcp_answer("200 OK", &data, r#""3808858755""#));
    assert_eq!(gcp_at(address).access_secret_version("ok", "1").unwrap().as_str(), Some("123456789"));
    handle.join().unwrap();
    for wrong in [r#""3808858754""#, r#""""#, r#""x""#, "3808858755"] {
        let (address, handle) = fake_server(gcp_answer("200 OK", &data, wrong));
        assert_eq!(gcp_at(address).access_secret_version("ok", "1"), Err(Error::Checksum), "{wrong}");
        handle.join().unwrap();
    }
}

#[test]
fn gcp_asks_the_source_for_a_token_before_each_request() {
    let data = base64::encode(b"v");
    let asked = Arc::new(std::sync::atomic::AtomicUsize::new(0));
    let count = Arc::clone(&asked);
    let source = move || {
        let n = count.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
        Some(format!("Bearer not-a-secret-renewed-{n}"))
    };
    let body = format!(r#"{{"payload":{{"data":"{data}"}}}}"#);
    let (listener, address) = bind();
    let handle = std::thread::spawn(move || {
        let mut requests = Vec::new();
        for _ in 0..2 {
            let (mut stream, _) = listener.accept().unwrap();
            let (mut request, mut byte) = (Vec::new(), [0u8; 1]);
            while !request.ends_with(b"\r\n\r\n") && stream.read_exact(&mut byte).is_ok() {
                request.push(byte[0]);
            }
            stream.write_all(&http_json("200 OK", &body)).unwrap();
            requests.push(String::from_utf8(request).unwrap());
        }
        requests
    });
    let endpoint = format!("http://127.0.0.1:{}", address.port());
    let client = GcpClient::new(GcpConfig::renewed(&endpoint, "proj", source));
    let printed = format!("{client:?}");
    assert!(!printed.contains("not-a-secret"), "{printed}");
    client.access_secret_version("ok", "1").unwrap();
    client.access_secret_version("ok", "1").unwrap();
    for (n, request) in handle.join().unwrap().iter().enumerate() {
        assert!(request.contains(&format!("Authorization: Bearer not-a-secret-renewed-{n}\r\n")), "{request}");
    }
}

#[test]
fn gcp_sends_nothing_without_a_token_that_can_be_a_header() {
    let refused = |source: Option<&'static str>| {
        let config = GcpConfig::renewed("http://127.0.0.1:1", "proj", move || source.map(str::to_string));
        GcpClient::new(config).access_secret_version("ok", "1")
    };
    assert_eq!(refused(None), Err(Error::Client("no access token")));
    let added = Err(Error::BadInput("authorization token contains control characters"));
    assert_eq!(refused(Some("Bearer a\r\nx-added: 1")), added);
}

#[test]
fn gcp_errors_never_hold_the_secret() {
    let secret = "not-a-secret-but-must-stay-out";
    let data = base64::encode(secret.as_bytes());
    let answers = [
        gcp_answer("200 OK", &data, r#""1""#),
        gcp_answer("500 Internal Server Error", &data, r#""1""#),
        gcp_answer("200 OK", &format!("{data}!"), r#""1""#),
        gcp_answer("200 OK", &data, "}"),
        http_json("200 OK", &format!(r#"{{"payload":{{"other":"{secret}"}}}}"#)),
    ];
    for answer in answers {
        let (address, handle) = fake_server(answer);
        let error = gcp_at(address).access_secret_version("ok", "1").unwrap_err();
        handle.join().unwrap();
        let text = format!("{error} {error:?}");
        assert!(!text.contains(secret) && !text.contains(&data), "{text}");
    }
}

// ---- AWS Secrets Manager ----

#[test]
fn aws_get_secret_value_signs_request_and_verifies_wire_signature() {
    let body = r#"{"ARN":"arn:aws:secretsmanager:us-east-1:123:secret:app","Name":"app","SecretString":"not-a-secret-aws-value"}"#;
    let (addr, handle) = fake_server(http_json("200 OK", body));

    let client = AwsClient::new(AwsConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "us-east-1",
        test_aws_credentials(),
    ));
    let date = test_date();
    let secret = client.get_secret_value("prod/app", Some("v1"), &date).unwrap();
    assert_eq!(secret.as_str(), Some("not-a-secret-aws-value"));

    let req = String::from_utf8(handle.join().unwrap()).unwrap();
    assert!(req.starts_with("POST / HTTP/1.1\r\n"), "{req}");
    assert!(req.contains("Content-Type: application/x-amz-json-1.1\r\n"), "{req}");
    assert!(req.contains("X-Amz-Target: secretsmanager.GetSecretValue\r\n"), "{req}");
    assert!(req.contains("x-amz-date: 20260415T103000Z\r\n"), "{req}");
    let (_, req_body) = req.split_once("\r\n\r\n").unwrap();
    assert_eq!(req_body, r#"{"SecretId":"prod/app","VersionId":"v1"}"#);

    verify_wire_sigv4(
        &req,
        "not-a-secret-signing-key",
        &date,
        "us-east-1",
        "secretsmanager",
        &["content-type", "host", "x-amz-content-sha256", "x-amz-date", "x-amz-target"],
    );
}

#[test]
fn aws_get_secret_value_sends_and_signs_session_token() {
    let body = r#"{"SecretString":"not-a-secret-sts-value"}"#;
    let (addr, handle) = fake_server(http_json("200 OK", body));

    let creds = test_aws_credentials().with_session_token("not-a-secret-sts-session-token");
    let client = AwsClient::new(AwsConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "us-east-1",
        creds,
    ));
    let date = test_date();
    let secret = client.get_secret_value("role/app", None, &date).unwrap();
    assert_eq!(secret.as_str(), Some("not-a-secret-sts-value"));

    let req = String::from_utf8(handle.join().unwrap()).unwrap();
    assert!(
        req.contains("X-Amz-Security-Token: not-a-secret-sts-session-token\r\n"),
        "missing X-Amz-Security-Token header:\n{req}"
    );
    verify_wire_sigv4(
        &req,
        "not-a-secret-signing-key",
        &date,
        "us-east-1",
        "secretsmanager",
        &[
            "content-type",
            "host",
            "x-amz-content-sha256",
            "x-amz-date",
            "x-amz-security-token",
            "x-amz-target",
        ],
    );
}

#[test]
fn aws_sigv4_matches_official_aws_test_vector() {
    // Official AWS SigV4 documentation vector (GET /test.txt with Range header,
    // 20130524T000000Z, us-east-1, s3).
    let creds = Credentials::new("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY");
    let date = Date { year: 2013, month: 5, day: 24, hour: 0, minute: 0, second: 0 };
    let signed = sigv4::sign(
        &creds,
        "GET",
        "/test.txt",
        "",
        &[Header::new("range", "bytes=0-9")],
        b"",
        &date,
        "us-east-1",
        "s3",
        "examplebucket.s3.amazonaws.com",
    );
    assert_eq!(
        signed.authorization,
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20130524/us-east-1/s3/aws4_request, \
         SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, \
         Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    );
}

#[test]
fn aws_get_secret_value_supports_secret_binary() {
    let encoded = base64::encode(b"not-a-secret-binary-bytes");
    let body = format!(r#"{{"SecretBinary":"{encoded}"}}"#);
    let (addr, _handle) = fake_server(http_json("200 OK", &body));

    let client = AwsClient::new(AwsConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "us-west-2",
        test_aws_credentials(),
    ));
    let secret = client.get_secret_value("bin-secret", None, &test_date()).unwrap();
    assert_eq!(secret.as_bytes(), b"not-a-secret-binary-bytes");
}

#[test]
fn aws_rejects_invalid_date_and_bad_session_token_before_sending() {
    let client = AwsClient::new(AwsConfig::new(
        "http://127.0.0.1:1",
        "us-east-1",
        test_aws_credentials(),
    ));
    let bad_date = Date { year: 2026, month: 2, day: 30, hour: 0, minute: 0, second: 0 };
    assert!(matches!(client.get_secret_value("my-secret", None, &bad_date), Err(Error::BadDate(_))));

    let bad_tok_client = AwsClient::new(AwsConfig::new(
        "http://127.0.0.1:1",
        "us-east-1",
        test_aws_credentials().with_session_token("bad\r\ntoken"),
    ));
    assert!(matches!(
        bad_tok_client.get_secret_value("my-secret", None, &test_date()),
        Err(Error::BadInput(_))
    ));
}

// ---- Azure Key Vault ----

#[test]
fn azure_get_secret_with_and_without_version() {
    let body = r#"{"value":"not-a-secret-azure-value","id":"https://vault/secrets/api-key/v2"}"#;
    let (addr, handle) = fake_server(http_json("200 OK", body));

    let client = AzureClient::new(AzureConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "not-a-secret-azure-bearer",
    ));
    let secret = client.get_secret("api-key", Some("v2")).unwrap();
    assert_eq!(secret.as_str(), Some("not-a-secret-azure-value"));

    let req = String::from_utf8(handle.join().unwrap()).unwrap();
    assert!(req.starts_with("GET /secrets/api-key/v2?api-version=7.4 HTTP/1.1\r\n"), "{req}");
    assert!(req.contains("Authorization: Bearer not-a-secret-azure-bearer\r\n"), "{req}");

    let (addr2, handle2) = fake_server(http_json("200 OK", body));
    let client2 = AzureClient::new(AzureConfig::new(
        &format!("http://127.0.0.1:{}", addr2.port()),
        "not-a-secret-azure-bearer",
    ));
    let secret2 = client2.get_secret("api-key", None).unwrap();
    assert_eq!(secret2.as_str(), Some("not-a-secret-azure-value"));
    let req2 = String::from_utf8(handle2.join().unwrap()).unwrap();
    assert!(req2.starts_with("GET /secrets/api-key?api-version=7.4 HTTP/1.1\r\n"), "{req2}");
}

// ---- Input validation ----

#[test]
fn invalid_inputs_are_refused_before_sending() {
    let gcp = GcpClient::new(GcpConfig::new("http://127.0.0.1:1", "proj", "not-a-secret-tok"));
    let azure = AzureClient::new(AzureConfig::new("http://127.0.0.1:1", "not-a-secret-tok"));
    let aws = AwsClient::new(AwsConfig::new("http://127.0.0.1:1", "us-east-1", test_aws_credentials()));
    let d = test_date();

    for bad in ["", ".", "..", "../etc", "a..b", "a\nb", "a\rb", "a\0b", "a\"b", "a'b", "a?b", "a#b"] {
        assert!(matches!(gcp.access_secret_version(bad, "1"), Err(Error::BadInput(_))), "gcp name {bad:?}");
        assert!(matches!(gcp.access_secret_version("ok", bad), Err(Error::BadInput(_))), "gcp ver {bad:?}");
        assert!(matches!(azure.get_secret(bad, None), Err(Error::BadInput(_))), "azure name {bad:?}");
        assert!(matches!(aws.get_secret_value(bad, None, &d), Err(Error::BadInput(_))), "aws id {bad:?}");
    }

    let long_name = "a".repeat(MAX_NAME + 1);
    assert!(matches!(gcp.access_secret_version(&long_name, "1"), Err(Error::TooLarge(_))));
    assert!(matches!(azure.get_secret(&long_name, None), Err(Error::TooLarge(_))));
    assert!(matches!(aws.get_secret_value(&long_name, None, &d), Err(Error::TooLarge(_))));

    let bad_tok_gcp = GcpClient::new(GcpConfig::new("http://127.0.0.1:1", "proj", "bad\r\ntoken"));
    assert!(matches!(bad_tok_gcp.access_secret_version("ok", "1"), Err(Error::BadInput(_))));
}

#[test]
fn each_part_of_a_request_is_checked_before_anything_is_sent() {
    let endpoint = "http://127.0.0.1:1";
    let gcp = |project: &str, token: &str| GcpClient::new(GcpConfig::new(endpoint, project, token));
    let azure = |token: &str| AzureClient::new(AzureConfig::new(endpoint, token));
    let aws = |region: &str| AwsClient::new(AwsConfig::new(endpoint, region, test_aws_credentials()));
    let d = test_date();

    // In a path, most of these would name another secret or end the path early.
    for bad in ["", "..", "a/b", "a\\b", "a?b", "a#b", "a%2fb", "a b"] {
        assert_eq!(gcp(bad, "tok").access_secret_version("ok", "1"), Err(Error::BadInput("project")), "{bad:?}");
        assert_eq!(gcp("proj", "tok").access_secret_version(bad, "1"), Err(Error::BadInput("secret name")), "{bad:?}");
        assert_eq!(gcp("proj", "tok").access_secret_version("ok", bad), Err(Error::BadInput("secret version")), "{bad:?}");
        assert_eq!(azure("tok").get_secret(bad, None), Err(Error::BadInput("secret name")), "{bad:?}");
        assert_eq!(azure("tok").get_secret("ok", Some(bad)), Err(Error::BadInput("secret version")), "{bad:?}");
        assert_eq!(aws(bad).get_secret_value("ok", None, &d), Err(Error::BadInput("region")), "{bad:?}");
        assert_eq!(aws("us-east-1").get_secret_value("ok", Some(bad), &d), Err(Error::BadInput("version_id")), "{bad:?}");
    }

    let empty = Err(Error::BadInput("authorization token is empty"));
    assert_eq!(gcp("proj", "").access_secret_version("ok", "1"), empty);
    assert_eq!(azure("").get_secret("ok", None), empty);
}

#[test]
fn malformed_json_and_missing_fields_are_reported() {
    let (addr, _h) = fake_server(http_json("200 OK", "not json"));
    let gcp = GcpClient::new(GcpConfig::new(
        &format!("http://127.0.0.1:{}", addr.port()),
        "proj",
        "not-a-secret-tok",
    ));
    assert!(matches!(gcp.access_secret_version("ok", "1"), Err(Error::Json(_))));

    let (addr2, _h2) = fake_server(http_json("200 OK", "{}"));
    let azure = AzureClient::new(AzureConfig::new(
        &format!("http://127.0.0.1:{}", addr2.port()),
        "not-a-secret-tok",
    ));
    assert!(matches!(azure.get_secret("ok", None), Err(Error::Json(_))));
}
