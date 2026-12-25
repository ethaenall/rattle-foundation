// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0
//! The workflows in `deploy/github/`, which people copy: GitHub's own advice for them.

const WORKFLOWS: &[(&str, &str)] = &[
    ("release.yml", include_str!("../github/release.yml")),
    ("scheduled.yml", include_str!("../github/scheduled.yml")),
    ("secrets.yml", include_str!("../github/secrets.yml")),
    ("pages.yml", include_str!("../github/pages.yml")),
    ("registry.yml", include_str!("../github/registry.yml")),
    ("registry-proved.yml", include_str!("../github/registry-proved.yml")),
];

fn lines(text: &str) -> impl Iterator<Item = &str> {
    text.lines().filter(|l| !l.trim_start().starts_with('#'))
}

#[test]
fn every_action_is_pinned_to_a_commit() {
    for (name, text) in WORKFLOWS {
        for line in lines(text).filter(|l| l.contains("uses:")) {
            let pin = line.split_once('@').map_or("", |(_, pin)| pin);
            let commit = pin.split(' ').next().unwrap_or("");
            assert!(commit.len() == 40 && commit.bytes().all(|b| b.is_ascii_hexdigit()), "{name}: {line}");
        }
    }
}

/// The first line of a script that holds an expression. A script is what follows `run:`, on its line or indented
/// under it, whichever block mark it has. A `#` there is part of the script, so no line is left out. A `run:` with
/// nothing after it is not a script: `secrets.yml` names a job so.
fn expression_in_a_script(text: &str) -> Option<&str> {
    let mut script = None;
    for line in text.lines() {
        let depth = line.len() - line.trim_start().len();
        if script.is_some_and(|s| depth <= s && !line.trim().is_empty()) {
            script = None;
        }
        let key = line.trim_start().trim_start_matches("- ");
        if key.strip_prefix("run:").is_some_and(|value| !value.trim().is_empty()) {
            script = Some(line.len() - key.len());
        }
        if script.is_some() && line.contains("${{") {
            return Some(line);
        }
    }
    None
}

#[test]
fn a_run_line_never_holds_an_expression() {
    // `${{ ... }}` in a script is pasted into it before the shell reads it.
    for (name, text) in WORKFLOWS {
        assert_eq!(expression_in_a_script(text), None, "{name}");
    }
}

#[test]
fn an_expression_is_found_under_every_block_mark() {
    for mark in ["|", "|-", "|+", ">", ">-", "|2"] {
        let step = format!("      - run: {mark}\n          # tag\n          echo ${{{{ github.ref_name }}}}\n");
        assert_eq!(expression_in_a_script(&step), Some("          echo ${{ github.ref_name }}"), "{mark}");
    }
    let after = "      - run: |-\n          true\n        env:\n          TOKEN: ${{ github.token }}\n";
    assert_eq!(expression_in_a_script(after), None);
}

#[test]
fn the_registry_workflows_build_and_push_an_image() {
    for name in ["registry.yml", "registry-proved.yml"] {
        let text = WORKFLOWS.iter().find(|(n, _)| *n == name).map_or("", |(_, text)| text);
        for start in ["docker build ", "docker push \"$IMAGE:$GITHUB_REF_NAME\"", "packages: write "] {
            assert!(lines(text).any(|l| l.contains(start)), "{name}: {start}");
        }
        assert!(lines(text).any(|l| l.contains("| docker login ghcr.io ")), "{name}");
    }
}

#[test]
fn the_secrets_workflow_hands_the_secret_to_the_program() {
    let text = include_str!("../github/secrets.yml");
    let hands = |step: &str| {
        lines(step).any(|l| l.trim() == "API_KEY: ${{ secrets.API_KEY }}")
            && lines(step).any(|l| l.trim() == "run: '\"target/prove/bin/$PROGRAM\"'")
    };
    assert!(text.split("\n      - ").any(hands));
}

#[test]
fn every_workflow_states_what_its_token_may_do() {
    for (name, text) in WORKFLOWS {
        assert!(lines(text).any(|l| l.starts_with("permissions:")), "{name}");
        assert!(!text.contains("write-all") && !text.contains("pull_request_target"), "{name}");
        // A checkout must not leave the token in the folder that the next steps read.
        let checkouts = text.matches("uses: actions/checkout@").count();
        assert_eq!(text.matches("persist-credentials: false").count(), checkouts, "{name}");
    }
}
