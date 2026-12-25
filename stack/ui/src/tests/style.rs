//! Styles: class lists, inline values, scoped sheets and the head entry.

use crate::element::{Element, Node};
use crate::render::render_to_string;
use crate::style::{classes, inline, scope, Sheet, StyleError};

#[test]
fn classes_keep_each_true_name_once_in_order() {
    assert_eq!(classes(&[("btn", true), ("off", false), ("big", true), ("btn", true)]), Ok("btn big".to_string()));
    assert_eq!(classes(&[("a", false)]), Ok(String::new()));
    assert_eq!(classes(&[("two words", true)]), Err(StyleError::BadClass("two words".to_string())));
    assert_eq!(classes(&[("", false)]), Err(StyleError::BadClass(String::new())));
}

#[test]
fn inline_refuses_values_that_break_out() {
    assert_eq!(inline(&[("color", "red"), ("--gap", " 4px ")]), Ok("color: red; --gap: 4px;".to_string()));
    for bad in ["red; x: y", "a}", "</style>", "a\\b", "", "  ", "a\nb"] {
        assert_eq!(inline(&[("color", bad)]), Err(StyleError::BadValue(bad.to_string())), "{bad:?}");
    }
    for bad in ["co lor", "--", "a:b", ""] {
        assert_eq!(inline(&[(bad, "red")]), Err(StyleError::BadProperty(bad.to_string())), "{bad:?}");
    }
}

#[test]
fn what_a_value_or_selector_opens_it_closes() {
    // Else the browser reads the rules after it as a part of it.
    for bad in ["\"a", "'a", "calc(1px", "red /* a", "[a", "a)", "(a]", "url(a", "url(a'b)", "url(x')')", "URL( a(b)", "url(\"a)", "#url(/*)", "@url([)", "a /* b", "/*/"] {
        assert_eq!(inline(&[("--x", bad)]), Err(StyleError::BadValue(bad.to_string())), "{bad:?}");
        assert!(Sheet::new("c").unwrap().rule("p", &[("--x", bad)]).is_err(), "{bad:?}");
    }
    for good in [
        "\"a ( ' /* b\"", "'\"'", "calc((1px + 2px) * 3)", "[full] 1fr [end]", "url(https://a.example/b/*.png)", "url( a.png )",
        "url(\"a'(b.png\")", "my-url(\"a\")", "12px / 1.5 \"A B\", serif", "red /* ( ' */", "",
    ] {
        assert_eq!(inline(&[("--x", good)]).is_ok(), !good.is_empty(), "{good:?}");
    }
    for bad in ["p:not(a", "p[a", "p /* a", "p)"] {
        assert_eq!(Sheet::new("c").unwrap().rule(bad, &[("color", "red")]), Err(StyleError::BadValue(bad.to_string())), "{bad:?}");
    }
    // A long list is looked at once, and not once for each of its parts.
    let started = std::time::Instant::now();
    assert!(Sheet::new("c").unwrap().rule(&vec!["p"; 40_000].join(","), &[("color", "red")]).is_ok());
    assert!(started.elapsed() < std::time::Duration::from_secs(5));
    // The scope would land in a comment, and the rule reach the whole page.
    for bad in ["/* & */ p", "p, /* the & itself */ body", "p /* a, b */"] {
        assert!(Sheet::new("c").unwrap().rule(bad, &[("color", "red")]).is_err(), "{bad:?}");
    }
    assert!(Sheet::new("c").unwrap().rule("p:not(.a), b[hidden], &:is(a, b)", &[("color", "red")]).is_ok());
}

#[test]
fn sheet_rules_reach_only_inside_their_scope() {
    let sheet = Sheet::new("card").unwrap().rule("p, &:hover > b", &[("color", "red")]).unwrap().rule("&", &[("margin", "0")]).unwrap();
    assert_eq!(
        sheet.css(),
        "[data-scope=\"card\"] p, [data-scope=\"card\"]:hover > b { color: red; } [data-scope=\"card\"] { margin: 0; }"
    );
    assert_eq!(scope("card"), Ok("card".to_string()));
    assert_eq!(Sheet::new("a b"), Err(StyleError::BadScope("a b".to_string())));
    for bad in ["p, ", "p{", "a[x=\"y\"]", "</style>"] {
        assert_eq!(Sheet::new("c").unwrap().rule(bad, &[("color", "red")]), Err(StyleError::BadValue(bad.to_string())), "{bad:?}");
    }
}

#[test]
fn every_instance_attaches_the_same_style_entry() {
    // The head writes equal entries once (`head.rs`), so equal sheets from
    // many instances must make equal entries holding the sheet's text.
    let make = || Sheet::new("card").unwrap().rule("& > p", &[("color", "red")]).unwrap();
    assert_eq!(make().attach(), make().attach());
    assert_eq!(make().attach(), crate::head::style(make().css()));
    let other = Sheet::new("card").unwrap().rule("& > p", &[("color", "blue")]).unwrap();
    assert_ne!(make().attach(), other.attach());
}

#[test]
fn style_text_that_could_close_it_stays_escaped() {
    let raw = Element::node(Node::new("style").unwrap().child(Element::text("a > b { }")).unwrap());
    assert_eq!(render_to_string(&raw), "<style>a > b { }</style>");
    let hostile = Element::node(Node::new("style").unwrap().child(Element::text("</style><script>")).unwrap());
    let out = render_to_string(&hostile);
    assert_eq!(out.matches('<').count(), 2, "{out}");
    // Outside `<style>` the same text is escaped as before.
    let p = Element::node(Node::new("p").unwrap().child(Element::text("a > b")).unwrap());
    assert_eq!(render_to_string(&p), "<p>a &gt; b</p>");
}
