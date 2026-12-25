//! The chain that a Neon endpoint sent (`src/testdata/neon-chain.txt`): an ECDSA P-384 certificate for a wildcard,
//! under Let's Encrypt YE1, Root YE, and ISRG Root X2 as it is cross-signed by ISRG Root X1. What Neon's docs say
//! ("the chain ends at ISRG Root X2, which ISRG Root X1 cross-signs"), held against the verifier.

use super::recorded::unhex;
use crate::verify::{ServerName, TrustAnchor, UnixTime, Verifier, VerifyError};

/// 2026-12-23 12:00 UTC, the day of the recording.
const RECORDED_AT: i64 = 1_798_027_200;
/// 2027-03-10 00:00 UTC, the day after the certificate ends.
const AFTER: i64 = 1_804_636_800;
/// 2026-12-09 00:00 UTC, the day the certificate starts.
const BEFORE: i64 = 1_796_774_400;

struct Neon {
    sent: Vec<Vec<u8>>,
    x2: Vec<u8>,
    x1: Vec<u8>,
}

fn neon() -> Neon {
    let mut chain = Neon { sent: Vec::new(), x2: Vec::new(), x1: Vec::new() };
    for line in include_str!("../testdata/neon-chain.txt").lines() {
        if line.starts_with('#') {
            continue;
        }
        let (kind, hex) = line.split_once(' ').unwrap();
        match kind {
            "sent" => chain.sent.push(unhex(hex)),
            "root-x2" => chain.x2 = unhex(hex),
            "root-x1" => chain.x1 = unhex(hex),
            _ => panic!("{line}"),
        }
    }
    assert_eq!(chain.sent.len(), 4);
    chain
}

fn verify(sent: &[&[u8]], root: &[u8], name: &str, now: i64) -> Result<(), VerifyError> {
    let anchors = [TrustAnchor::from_certificate(root).unwrap()];
    Verifier::new(&anchors, &[]).verify_server(sent, &ServerName::dns(name).unwrap(), UnixTime(now)).map(|_| ())
}

const DIRECT: &str = "ep-cool-darkness-123456.us-east-2.aws.neon.tech";
const POOLED: &str = "ep-cool-darkness-123456-pooler.us-east-2.aws.neon.tech";

#[test]
fn the_chain_leads_to_isrg_root_x2_for_a_direct_and_a_pooled_host() {
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent.iter().map(Vec::as_slice).collect();
    for name in [DIRECT, POOLED] {
        verify(&sent, &chain.x2, name, RECORDED_AT).unwrap_or_else(|e| panic!("{name}: {e:?}"));
    }
}

#[test]
fn the_chain_leads_to_isrg_root_x1_through_the_cross_signature() {
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent.iter().map(Vec::as_slice).collect();
    verify(&sent, &chain.x1, DIRECT, RECORDED_AT).unwrap();
    // With Root X1 as the anchor and the last certificate left out, the path has no way to Root YE's issuer.
    assert_eq!(verify(&sent[..3], &chain.x1, DIRECT, RECORDED_AT), Err(VerifyError::UnknownIssuer));
}

#[test]
fn a_server_that_leaves_out_the_cross_signed_root_is_still_reached_with_root_x2() {
    // The server sends everything up to the cross-signed X2: with X2 as anchor, the last one sent is not needed.
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent[..3].iter().map(Vec::as_slice).collect();
    verify(&sent, &chain.x2, DIRECT, RECORDED_AT).unwrap();
}

#[test]
fn only_a_host_one_label_under_the_region_is_named() {
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent.iter().map(Vec::as_slice).collect();
    for name in [
        "us-east-2.aws.neon.tech",
        "x.ep-cool-darkness-123456.us-east-2.aws.neon.tech",
        "ep-cool-darkness-123456.eu-central-1.aws.neon.tech",
        "neon.tech",
    ] {
        assert_eq!(verify(&sent, &chain.x2, name, RECORDED_AT), Err(VerifyError::NotValidForName), "{name}");
    }
}

#[test]
fn the_certificate_is_valid_from_9_december_to_9_march_and_no_other_time() {
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent.iter().map(Vec::as_slice).collect();
    assert!(matches!(verify(&sent, &chain.x2, DIRECT, AFTER), Err(VerifyError::Expired { .. })));
    assert!(matches!(verify(&sent, &chain.x2, DIRECT, BEFORE), Err(VerifyError::NotYetValid { .. })));
}

#[test]
fn a_root_with_another_key_under_the_same_name_does_not_end_the_chain() {
    let chain = neon();
    let sent: Vec<&[u8]> = chain.sent.iter().map(Vec::as_slice).collect();
    // One byte of the public key of Root X2 changed: the name is the one the chain names, the key is not.
    let key_at = chain.x2.windows(5).position(|w| w == [0x04, 0xCD, 0x9B, 0xD5, 0x9F]).expect("the point of Root X2");
    let mut other_key = chain.x2.clone();
    other_key[key_at + 10] ^= 1;
    assert!(verify(&sent, &other_key, DIRECT, RECORDED_AT).is_err());
}
