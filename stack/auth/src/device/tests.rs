// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! Both sign-ins at GitHub against a stand-in that answers as GitHub's pages
//! say it does. No network: GitHub itself has not been asked.

use super::*;
use crate::oauth::{AuthorizationRequest, RedirectResult, State, Verifier, authorization_url, check_redirect, code_request_body};
use crate::providers::{GITHUB, Identity};

/// GitHub's side of the device flow: pending, then too fast, then the token.
fn stand_in(body: &str, polls: &mut u32) -> &'static str {
    if !body.contains("device_code=") {
        assert_eq!(body, "client_id=Iv1.app&scope=read%3Auser");
        return r#"{"device_code":"3584d","user_code":"WDJB-MJHT","verification_uri":"https://github.com/login/device","expires_in":900,"interval":5}"#;
    }
    assert_eq!(body, "client_id=Iv1.app&device_code=3584d&grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Adevice_code");
    *polls += 1;
    match polls {
        1 => r#"{"error":"authorization_pending","error_description":"wait"}"#,
        2 => r#"{"error":"slow_down","interval":10}"#,
        _ => r#"{"access_token":"gho_x","token_type":"bearer","scope":"read:user"}"#,
    }
}

#[test]
fn the_device_flow_waits_as_asked_and_ends_with_a_token() {
    let mut polls = 0;
    let start = start_body("Iv1.app", Some("read:user")).unwrap();
    let code = parse_start(stand_in(&start, &mut polls)).unwrap();
    assert_eq!((code.user_code.as_str(), code.interval, code.expires_in), ("WDJB-MJHT", 5, 900));
    let mut interval = code.interval;
    let mut waits = Vec::new();
    let token = loop {
        match parse_poll(stand_in(&poll_body(&code, "Iv1.app").unwrap(), &mut polls), interval).unwrap() {
            Poll::Wait { interval: next } => {
                interval = next;
                waits.push(next);
            }
            Poll::Token(token) => break token,
            other => panic!("{other:?}"),
        }
    };
    assert_eq!(waits, [5, 10]);
    assert_eq!(token.access_token, "gho_x");
    assert!(!format!("{code:?}").contains("3584d") && !format!("{token:?}").contains("gho_x"));
}

#[test]
fn slow_down_never_shortens_the_wait() {
    let wait = |body: &str, now| match parse_poll(body, now).unwrap() {
        Poll::Wait { interval } => interval,
        other => panic!("{other:?}"),
    };
    assert_eq!(wait(r#"{"error":"slow_down"}"#, 5), 10);
    assert_eq!(wait(r#"{"error":"slow_down","interval":1}"#, 20), 25);
    assert_eq!(wait(r#"{"error":"slow_down","interval":60}"#, 5), 60);
}

#[test]
fn the_ends_of_a_sign_in_are_told_apart() {
    let poll = |body| parse_poll(body, 5).unwrap();
    assert!(matches!(poll(r#"{"error":"access_denied"}"#), Poll::Denied));
    assert!(matches!(poll(r#"{"error":"expired_token"}"#), Poll::Expired));
    assert!(matches!(poll(r#"{"error":"incorrect_client_credentials"}"#), Poll::Failed(_)));
    // An error answer is never a token, whatever else it holds.
    assert!(matches!(poll(r#"{"error":"access_denied","access_token":"a","token_type":"bearer"}"#), Poll::Denied));
    assert!(parse_poll("error=access_denied", 5).is_err());
}

#[test]
fn what_is_shown_to_a_person_is_checked() {
    let start = |code: &str, uri: &str| {
        parse_start(&format!(r#"{{"device_code":"d","user_code":"{code}","verification_uri":"{uri}","expires_in":9}}"#))
    };
    assert_eq!(start("A-B", "https://github.com/login/device").unwrap().interval, DEFAULT_INTERVAL);
    for (code, uri) in [(r"A\u001b[2J", "https://a.example"), ("A-B", "http://a.example"), ("A-B", "javascript:x"), ("", "https://a.example")] {
        assert!(start(code, uri).is_err(), "{code} {uri}");
    }
}

/// The browser flow with the settings of `providers::GITHUB`.
#[test]
fn the_web_flow_at_github_from_the_link_to_the_person() {
    let (state, verifier) = (State::new(&[7; 32]).unwrap(), Verifier::new(&[9; 32]).unwrap());
    let request = AuthorizationRequest {
        client_id: "Iv1.app",
        redirect_uri: "http://localhost:8080/back",
        scope: Some("read:user"),
        state: &state,
        verifier: &verifier,
        resource: None,
        nonce: None,
    };
    let url = authorization_url(GITHUB.authorization_endpoint, &request).unwrap();
    assert!(url.starts_with("https://github.com/login/oauth/authorize?") && url.contains("code_challenge_method=S256"));
    // GitHub sends the person back with the code and the state it was given.
    let query = format!("code=c0de&state={}", state.as_str());
    let RedirectResult::Code(code) = check_redirect(&query, &state, None).unwrap() else { panic!("no code") };
    let body = code_request_body(&code, "Iv1.app", "http://localhost:8080/back", &verifier, Some("s3cret")).unwrap();
    assert!(body.contains("code=c0de") && body.contains("client_secret=s3cret"));
    let token = parse_token_response(r#"{"access_token":"gho_y","token_type":"bearer","scope":""}"#).unwrap();
    assert_eq!(token.access_token, "gho_y");
    let Identity::Profile(profile) = GITHUB.identity else { panic!("GitHub has no ID token") };
    assert_eq!(profile.subject(r#"{"id":583231,"login":"octocat"}"#).as_deref(), Some("583231"));
    assert_eq!(profile.subject(r#"{"message":"Bad credentials"}"#), None);
}
