// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! A verdict names every axiom that it rests on, also where a module only passes another on whole (`pub use Low as L`): no item of the facade names the axiom, but a user of the facade meets it (C104).
//! A table: each way in which a name travels, by each way to a verdict.

use crate::hash::Map;
use crate::session::{
    AcceptedAxioms, Cache, CheckOptions, LibraryChecked, MemoryModules, Verdict, check_modules,
    check_with,
};

const TWO: &str = "pub data Two : Type 0 where\n  ff : Two\n  tt : Two\n\n";

/// A module `Low` that declares the axioms `a` and `P`, and a child and a block that declare one each.
fn low() -> Vec<(&'static str, String)> {
    let own = format!(
        "pub mod Sub\n\n{TWO}axiom pub a : Two\n\naxiom pub P : Type 0\n\npub mod K where\n  axiom pub k : Two\n"
    );
    vec![
        ("Low", own),
        ("Low.Sub", "axiom pub s : Type 0\n".to_string()),
    ]
}

/// One way in which a name travels: the modules besides `Low` and `Low.Sub`, the module `Face` whose list is asked, and the axioms that it must list.
struct Travel {
    way: &'static str,
    more: &'static [(&'static str, &'static str)],
    expect: &'static [&'static str],
}

const TRAVELS: &[Travel] = &[
    Travel {
        way: "pub use as",
        more: &[("Face", "pub use Low as L\n")],
        expect: &["Low.a", "Low.P", "Low.K.k", "Low.Sub.s"],
    },
    Travel {
        way: "pub use",
        more: &[("Face", "pub use Low\n")],
        expect: &["Low.a", "Low.P", "Low.Sub.s"],
    },
    Travel {
        way: "pub use of a child",
        more: &[("Face", "pub use Low.Sub as S\n")],
        expect: &["Low.Sub.s"],
    },
    Travel {
        way: "pub use of a block",
        more: &[("Face", "pub use Low.K as K\n")],
        expect: &["Low.K.k"],
    },
    Travel {
        way: "a facade of a facade",
        more: &[
            ("Mid", "pub use Low as L\n"),
            ("Face", "pub use Mid as M\n"),
        ],
        expect: &["Low.a", "Low.Sub.s"],
    },
    Travel {
        way: "a facade of a facade of a facade",
        more: &[
            ("Mid", "pub use Low as L\n"),
            ("Mid2", "pub use Mid as M\n"),
            ("Face", "pub use Mid2 as M\n"),
        ],
        expect: &["Low.a", "Low.Sub.s"],
    },
    Travel {
        way: "one item (control)",
        more: &[("Face", "pub from Low use a\n")],
        expect: &["Low.a"],
    },
    Travel {
        way: "an axiom in a type only (control)",
        more: &[("Face", "pub t : Low.P → Low.P\nt x = x\n")],
        expect: &["Low.P"],
    },
    Travel {
        way: "an axiom in a body only (control)",
        more: &[("Face", "pub u : Low.Two\nu = Low.a\n")],
        expect: &["Low.a"],
    },
    Travel {
        way: "no axiom (control: a facade of a free module says none)",
        more: &[
            ("Free", "pub data U : Type 0 where\n  u : U\n"),
            ("Face", "pub use Free as F\n"),
        ],
        expect: &[],
    },
];

/// How a check is asked: nothing is accepted, so that a verdict shows what a list holds.
fn run(
    texts: &[(&str, String)],
    roots: &[&str],
    cache: Option<&std::path::Path>,
) -> LibraryChecked {
    run_accepting(texts, roots, cache, &[])
}

/// The same, with the axioms `accepted` (the names that a project's `axioms` line holds).
fn run_accepting(
    texts: &[(&str, String)],
    roots: &[&str],
    cache: Option<&std::path::Path>,
    accepted: &[&str],
) -> LibraryChecked {
    let map: Map<String, String> = texts
        .iter()
        .map(|(n, s)| (n.to_string(), s.clone()))
        .collect();
    let roots: Vec<String> = roots.iter().map(|r| r.to_string()).collect();
    let accepted: Vec<String> = accepted.iter().map(|a| a.to_string()).collect();
    let cache = cache.map(|dir| Cache {
        dir: dir.to_path_buf(),
        threads: 0,
    });
    antt_terms::with_large_stack(move |stack| {
        let opts = CheckOptions {
            axioms: AcceptedAxioms::Only(accepted),
            cache,
            session_wanted: false,
            ..CheckOptions::on(stack)
        };
        check_modules(&roots, &mut MemoryModules(map), opts).expect("the session opens")
    })
}

fn texts(travel: &Travel) -> Vec<(&'static str, String)> {
    let mut all = low();
    all.extend(travel.more.iter().map(|(n, s)| (*n, s.to_string())));
    all
}

fn names(list: &[crate::session::RestedOn]) -> Vec<String> {
    let mut all: Vec<String> = list.iter().map(|a| a.whole_name()).collect();
    all.sort();
    all
}

/// The facade's list holds what it passes on: an axiom of the module itself, its child's and its block's.
fn holds(listed: &[String], expect: &[&str], what: &str) {
    for axiom in expect {
        if !listed.iter().any(|l| l == axiom) {
            FAULTS.with(|f| {
                f.borrow_mut()
                    .push(format!("{what}: {axiom} is not listed in {listed:?}"))
            });
        }
    }
    if expect.is_empty() && !listed.is_empty() {
        FAULTS.with(|f| {
            f.borrow_mut()
                .push(format!("{what}: {listed:?} is listed where none is"))
        });
    }
}

thread_local! {
    static FAULTS: std::cell::RefCell<Vec<String>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// A verdict that is not what the way to it should give.
fn says(ok: bool, what: String) {
    if !ok {
        FAULTS.with(|f| f.borrow_mut().push(what));
    }
}

/// Each way to a verdict says each axiom: a check from source; the same over the files that it wrote; and a check of a file alone.
#[test]
fn each_way_that_a_name_travels_lists_its_axioms_in_each_verdict() {
    for travel in TRAVELS {
        let all = texts(travel);
        let who = |route: &str| format!("{} / {route}", travel.way);
        let room = super::axioms::Room::new(&format!("passed-on-{}", travel.way.len()));
        // a check from source, and its verdict (nothing is accepted)
        let fresh = run(&all, &["Face", "Low.Sub"], Some(&room.0));
        let face = fresh.module("Face").expect("reported");
        for m in &fresh.modules {
            let first = m
                .stopped
                .iter()
                .chain(m.decls.iter().flat_map(|d| &d.errors))
                .next();
            says(
                first.is_none(),
                format!(
                    "{}: {} is refused: {:?}",
                    who("the texts"),
                    m.name,
                    first.map(|e| e.words().into_owned())
                ),
            );
        }
        holds(&names(&face.rests_on), travel.expect, &who("fresh"));
        match travel.expect.is_empty() {
            true => says(face.verdict() == Verdict::Accepted, who("fresh verdict")),
            false => {
                says(
                    face.verdict() == Verdict::RejectedUser,
                    format!("{}: {:?}", who("fresh verdict"), face.verdict()),
                );
                let said = crate::report::axioms_not_accepted_among(&fresh.modules).join("\n");
                for axiom in travel.expect {
                    says(
                        said.contains(axiom),
                        format!("{}: {axiom} in {said}", who("the words")),
                    );
                }
            }
        }
        // the same, over the files that it wrote
        let again = run(&all, &["Face", "Low.Sub"], Some(&room.0));
        let face = again.module("Face").expect("reported");
        let seen: Vec<String> = again
            .modules
            .iter()
            .map(|m| {
                format!(
                    "{} from its file: {}",
                    m.name,
                    m.origin.taken_from_its_file().is_some()
                )
            })
            .collect();

        says(
            face.origin.taken_from_its_file().is_some(),
            who("it is taken from its file"),
        );
        holds(
            &names(&face.rests_on),
            travel.expect,
            &format!("{} {seen:?}", who("from its file")),
        );
        says(
            (face.verdict() == Verdict::Accepted) == travel.expect.is_empty(),
            who("verdict from its file"),
        );
        // a file alone, over modules of a host
        let face_text = travel
            .more
            .iter()
            .find(|m| m.0 == "Face")
            .expect("a face")
            .1;
        let others = all.iter().filter(|(n, _)| *n != "Face");
        let map: Map<String, String> = others.map(|(n, s)| (n.to_string(), s.clone())).collect();
        let checked = antt_terms::with_large_stack(move |stack| {
            let opts = CheckOptions {
                axioms: AcceptedAxioms::Only(Vec::new()),
                ..CheckOptions::on(stack)
            };
            check_with(face_text, "Face", &mut MemoryModules(map), opts)
        });
        // (a file opens what its imports reach: a child that nothing names is not among them)
        let reached: Vec<&str> = travel
            .expect
            .iter()
            .copied()
            .filter(|a| !a.starts_with("Low.Sub."))
            .collect();
        if !reached.is_empty() || travel.expect.is_empty() {
            holds(
                &names(&checked.axioms_rested_on()),
                &reached,
                &who("a file"),
            );
            says(
                (checked.verdict() == Verdict::Accepted) == travel.expect.is_empty(),
                who("file verdict"),
            );
        }
    }
    let faults = FAULTS.with(|f| f.take());
    assert!(
        faults.is_empty(),
        "{} faults:\n{}",
        faults.len(),
        faults.join("\n")
    );
}

/// Today's behavior, pinned: C104 is narrowed, not closed. A project that only passes a library on (`pub use FacC as X`), where `FacC` has a child `C` that passes `Low` on and `Low` holds an axiom, is accepted and lists none. `C` is never opened in that run, so no report is there to close over. When this is mended, this test fails: change it to expect `Low.bad`.
#[test]
fn a_library_passed_on_whole_whose_child_passes_a_module_on_still_lists_nothing() {
    let all = vec![
        ("Low", format!("{TWO}axiom pub bad : Two\n")),
        ("FacC", "pub mod C\n".to_string()),
        ("FacC.C", "pub use Low as L\n".to_string()),
        ("Face", "pub use FacC as X\n".to_string()),
    ];
    let checked = run(&all, &["Face"], None);
    let face = checked.module("Face").expect("reported");
    assert_eq!(names(&face.rests_on), Vec::<String>::new());
    assert_eq!(face.verdict(), Verdict::Accepted);
}

/// The two texts of `Low`: with the axiom `a` (public or not), and without any.
fn low_with(axiom: Option<&str>) -> (&'static str, String) {
    ("Low", format!("{TWO}{}", axiom.unwrap_or_default()))
}

/// Whether the module `name` of a run was loaded from the file that an earlier check wrote.
fn from_its_file(run: &LibraryChecked, name: &str) -> bool {
    (run.module(name)).is_some_and(|m| m.origin.taken_from_its_file().is_some())
}

/// A facade that passes `Low` on whole, over a cache: `Low` changes and only `Low` is checked again
/// (which rewrites its file), then the facade is asked. Its list is never older than what `Low` has now,
/// whether `Low` gains an axiom or loses it, and whether that axiom is public or not. Each case asserts
/// how it got there: `Low` is checked again (not loaded) and the facade is loaded, so the list that is
/// right is the one that a load makes over the new `Low`, and not one that a new check made.
#[test]
fn a_facade_names_what_its_whole_module_has_now_when_only_that_module_was_checked_again() {
    let face = ("Face", "pub use Low as L\n".to_string());
    let (none, public, private) = (None, Some("axiom pub a : Two\n"), Some("axiom a : Two\n"));
    // (before, after, whether the facade is asked in between the two, what the facade lists after)
    let cases = [
        (none, public, false, &["Low.a"][..]),
        (none, public, true, &["Low.a"]),
        (none, private, true, &["Low.a"]),
        (public, none, true, &[]),
        (public, private, true, &["Low.a"]),
    ];
    let mut faults = Vec::new();
    for (at, (before, after, between, expect)) in cases.into_iter().enumerate() {
        let room = super::axioms::Room::new(&format!("passed-on-changed-{at}"));
        let texts = |low| vec![low_with(low), face.clone()];
        let first = run(&texts(before), &["Face"], Some(&room.0));
        let listed = names(&first.module("Face").expect("reported").rests_on);
        let started: &[&str] = if before.is_some() { &["Low.a"] } else { &[] };
        if listed != started {
            faults.push(format!("case {at}: the first check lists {listed:?}"));
        }
        // only `Low` is checked again: its file is written anew
        let only_low = run(&texts(after), &["Low"], Some(&room.0));
        if from_its_file(&only_low, "Low") {
            faults.push(format!("case {at}: Low was not checked again"));
        }
        if between {
            let _ = run(&texts(after), &["Face"], Some(&room.0));
        }
        let last = run(&texts(after), &["Face"], Some(&room.0));
        let face = last.module("Face").expect("reported");
        // (the point of the test: the facade's list was not made again, it comes with the file that the
        // first check wrote, over the new file of `Low`)
        for name in ["Face", "Low"] {
            if !from_its_file(&last, name) {
                faults.push(format!("case {at}: {name} was checked again, not loaded"));
            }
        }
        let listed = names(&face.rests_on);
        if listed != expect {
            faults.push(format!(
                "case {at}: the facade lists {listed:?} and not {expect:?}"
            ));
        }
        if (face.verdict() == Verdict::Accepted) != expect.is_empty() {
            faults.push(format!("case {at}: the verdict is {:?}", face.verdict()));
        }
    }
    assert!(
        faults.is_empty(),
        "{} faults:\n{}",
        faults.len(),
        faults.join("\n")
    );
}

/// A facade that has an axiom of its own, which the project accepts, besides passing `Low` on whole.
/// Its line over a cache has no text that states what it passes on (a module with an axiom has none),
/// so a line that stood would say that it passes nothing on, and the second check, over the cache that the
/// first one wrote, would accept what the first one refused. Each check, the first and the later ones, names
/// `Low.a` and refuses.
#[test]
fn a_facade_with_an_axiom_of_its_own_lists_what_it_passes_on_in_every_check_over_a_cache() {
    let all = vec![
        low_with(Some("axiom pub a : Two\n")),
        (
            "Face",
            "pub use Low as L\n\naxiom pub ok : Type 0\n".to_string(),
        ),
    ];
    let room = super::axioms::Room::new("passed-on-own-axiom");
    let mut faults = Vec::new();
    for nth in 1..=3 {
        let checked = run_accepting(&all, &["Face"], Some(&room.0), &["Face.ok"]);
        let face = checked.module("Face").expect("reported");
        let listed = names(&face.rests_on);
        if !listed.iter().any(|a| a == "Low.a") {
            faults.push(format!("check {nth}: the facade lists {listed:?}"));
        }
        if face.verdict() != Verdict::RejectedUser {
            faults.push(format!("check {nth}: the verdict is {:?}", face.verdict()));
        }
        let said = crate::report::axioms_not_accepted_among(&checked.modules).join("\n");
        if !said.contains("Low.a") {
            faults.push(format!("check {nth}: Low.a is not among {said:?}"));
        }
    }
    assert!(
        faults.is_empty(),
        "{} faults:\n{}",
        faults.len(),
        faults.join("\n")
    );
}
