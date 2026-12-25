// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! E269: behind a name that is both a module and a type, an operator in infix form meant the module's, and in prefix
//! form the type's member. A false equation passed. `antt check` now refuses the infix form where the type has a member
//! of that name, unless both mean one definition, and says which two it is torn between.

mod common;

use std::path::PathBuf;
use std::process::Command;

const BASE: &str = "pub data ℕ : Type 0 where\n  zero : ℕ\n  suc : ℕ → ℕ\n\
infix 4 ◌≡◌\nabbrev pub ◌≡◌ {a} : {A : Type a} → A → A → Type a\n◌≡◌ {A = A} x y = Path A x y\n\
abbrev pub refl {a} : {A : Type a} → {x : A} → x ≡ x\nrefl {x = x} = λ i. x\n";

/// The type `M` has the constructor `◌∷◌`; the module `M` has an operator of that name that returns its second operand.
const TYPE: &str = "from lib.Base use ℕ\npub data M : Type 0 where\n  nil : M\n  infixr 5 ◌∷◌\n  ◌∷◌ : ℕ → M → M\n";
const MODULE: &str = "from lib.Base use ℕ\nfrom lib.T use M as Ty\ninfixr 5 ◌∷◌\nabbrev pub ◌∷◌ : ℕ → Ty → Ty\n◌∷◌ x t = t\n";

/// A library `lib` with the modules `Base`, `T`, `M`, and the module `Test` of the given text. Returns its folder.
fn project(tag: &str, test: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!("antt-e269-{tag}-{}", common::unique()));
    let files = [
        ("antt-project.json", "{\"name\": \"lib\"}"),
        (
            "src/Lib.antt",
            "pub mod Base\npub mod T\npub mod M\npub mod Test\n",
        ),
        ("src/Base.antt", BASE),
        ("src/T.antt", TYPE),
        ("src/M.antt", MODULE),
        ("src/Test.antt", test),
    ];
    for (name, text) in files {
        let file = dir.join(name);
        std::fs::create_dir_all(file.parent().expect("a folder")).expect("made");
        common::write(file, text).expect("written");
    }
    dir
}

fn check(dir: &PathBuf, flags: &[&str]) -> (i32, String) {
    let out = Command::new(common::antt_program())
        .arg("check")
        .args(flags)
        .arg(".")
        .current_dir(dir)
        .env("ANTT_CACHE_DIR", dir.join("cache"))
        .output()
        .expect("antt runs");
    let said = [out.stdout, out.stderr].map(|bytes| String::from_utf8_lossy(&bytes).into_owned());
    (out.status.code().unwrap_or(-1), said.join("\n"))
}

const PREAMBLE: &str = "from lib.T use M, nil\nfrom lib.Base use ℕ, zero, ◌≡◌, refl\n";

/// The infix form means the module's operator, so `nil ≡ zero M.∷ nil` was proved by `refl`: false as the type's member
/// reads it. Refused now, with and without the cache, and the message names both.
#[test]
fn the_infix_form_behind_a_shared_name_is_refused() {
    let text = format!("use lib.M\n{PREAMBLE}\npub claim : nil ≡ (zero M.∷ nil)\nclaim = refl\n");
    for flags in [&[][..], &["--no-cache"]] {
        let dir = project("infix", &text);
        let (code, said) = check(&dir, flags);
        assert_eq!(code, 1, "{flags:?}: {said}");
        assert!(
            said.contains("is a member of `M`, which covers the module's"),
            "{said}"
        );
    }
}

/// The prefix form was always the type's member, and stays refused as the false equation it is; the infix form of the
/// module, brought in under another name, is the module's operator and is accepted.
#[test]
fn the_module_is_reached_under_another_name_or_the_member_in_prefix_form() {
    let text = format!(
        "use lib.M as Other\n{PREAMBLE}\npub keeps : nil ≡ (zero Other.∷ nil)\nkeeps = refl\n"
    );
    let (code, said) = check(&project("renamed", &text), &["--no-cache"]);
    assert_eq!(code, 0, "{said}");
    let text = format!("use lib.M\n{PREAMBLE}\npub claim : nil ≡ M.◌∷◌ zero nil\nclaim = refl\n");
    let (code, said) = check(&project("prefix", &text), &["--no-cache"]);
    assert_eq!(code, 1, "{said}");
    assert!(said.contains("TypeMismatch"), "{said}");
}

/// Where the module's operator IS the type's constructor, both forms mean one thing and the infix form stays accepted.
#[test]
fn a_module_that_passes_on_the_constructor_keeps_the_infix_form() {
    let list = "from lib.Base use ℕ\npub data L : Type 0 where\n  nil : L\n  infixr 5 ◌∷◌\n  ◌∷◌ : ℕ → L → L\n";
    let text = "use lib.L\nfrom lib.L use L\nfrom lib.Base use ℕ, zero\n\npub term : L\nterm = zero L.∷ L.nil\n";
    let dir = project("same", text);
    common::write(dir.join("src/L.antt"), list).expect("written");
    common::write(
        dir.join("src/Lib.antt"),
        "pub mod Base\npub mod T\npub mod M\npub mod L\npub mod Test\n",
    )
    .expect("written");
    let (code, said) = check(&dir, &["--no-cache"]);
    assert_eq!(code, 0, "{said}");
}
