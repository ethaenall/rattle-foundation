// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! What is asked of a declaration before an extension is bound to it (native-extensions.md, appendix B).

use crate::data::any_node;
use crate::globals::{Body, Data, DataId, DefId, Extension, Field, Given, Globals};
use crate::limit::{No, Res, want};
use crate::machine::Machine;
use crate::native::{gives, operation, takes};
use crate::term::{Node, Tm};
use crate::value::{Lenv, Val};
use std::sync::atomic::Ordering::{Acquire, Relaxed, Release};

#[derive(PartialEq)]
enum Shape {
    Own,
    Of(Extension),
    Proof,
}

/// The fields of the sort's constructors, in order.
fn shape(x: Extension) -> &'static [&'static [Shape]] {
    match x {
        Extension::Nat => &[&[], &[Shape::Own]],
        Extension::Char => &[&[Shape::Of(Extension::Nat), Shape::Proof]],
        Extension::String => &[&[], &[Shape::Of(Extension::Char), Shape::Own]],
    }
}

const ALL: [Extension; 3] = [Extension::Nat, Extension::Char, Extension::String];
const SHAPE: &str = "InvalidSignature";
const MISUSE: &str = "Internal";

/// One sort, and no level parameter, parameter, index or dimension.
fn stands_alone(data: &Data) -> bool {
    data.levels == 0 && data.sorts.len() == 1 && data.info().plain && data.info().closed
}

/// The extension whose literals inhabit the type that is written here.
fn extension_of(g: &Globals, ty: Tm) -> Option<Extension> {
    match g.terms.node(ty) {
        Node::Data(d, ..) => ALL.into_iter().find(|&x| g.sort_of(x) == Some(d)),
        _ => None,
    }
}

/// Every definition that the type reaches has a body to compute by, or is a bound operation.
fn computes_everywhere(g: &Globals, ty: Tm) -> bool {
    let (mut work, mut seen) = (vec![ty], Default::default());
    while let Some(t) = work.pop() {
        let stuck = any_node(&g.terms, t, &mut seen, |node| match node {
            Node::Def(d, _) if g.def(d).native.load(Relaxed) == 0 => {
                match (g.def(d).body, g.given(d)) {
                    (Body::Defined(body), _) | (Body::Late, Given::Body(body)) => {
                        work.extend([g.def(d).ty, body]);
                        false
                    }
                    _ => true,
                }
            }
            node => matches!(node, Node::Sym(_)),
        });
        if stuck {
            return false;
        }
    }
    true
}

/// What a binding asks of its host: no other door has a frame in progress (`wire.md`).
const IN_USE: &str = "a door is in use while an extension is bound";

/// The declaration has the extension's shape, and its witness opens all the way down.
pub fn bind_sort(m: &mut Machine, x: Extension, d: DataId) -> Res {
    let (g, data) = (m.g, m.g.data(d));
    assert!(g.busy.load(Acquire) <= 1, "{IN_USE}");
    // (a binding and a gift move the epoch one after the other, and two bindings do not both find a place free)
    let _alone = g.gifts.lock().unwrap_or_else(|e| e.into_inner());
    let taken = g.sort_of(x).is_some() || ALL.iter().any(|&y| g.sort_of(y) == Some(d));
    want(!taken, MISUSE)?;
    // (a numeral's node has no flag)
    want(x != Extension::Nat || g.sym(d.0) == 0, SHAPE)?;
    let found = |field: &Field| match field {
        &Field::Ext(ty) => Some(extension_of(g, ty).map_or(Shape::Proof, Shape::Of)),
        Field::Rec { doms, .. } => doms.is_empty().then_some(Shape::Own),
    };
    want(
        stands_alone(data) && data.cons.len() == shape(x).len(),
        SHAPE,
    )?;
    for (con, fields) in data.cons.iter().zip(shape(x)) {
        want(con.fields.len() == fields.len(), SHAPE)?;
        for (field, wanted) in con.fields.iter().zip(*fields) {
            want(found(field).as_ref() == Some(wanted), SHAPE)?;
            if let (&Field::Ext(ty), Shape::Proof) = (field, wanted) {
                want(computes_everywhere(g, ty), SHAPE)?;
                // the witness is U+0000
                let env = m.frame(Lenv::NONE, [Val::nat(0)]);
                let ty = m.eval(env, ty);
                want(m.open_record(ty).is_ok_and(|it| it.2.is_empty()), SHAPE)?;
            }
        }
    }
    want(g.bound[x as usize].set(d).is_ok(), MISUSE)?;
    g.bindings.fetch_add(1, Release);
    g.epoch.fetch_add(1, Release);
    Ok(())
}

/// The definition has a term, and its type is written `S₁ → … → Sₖ → R` with the operation's own sorts.
pub fn bind_op(g: &Globals, x: Extension, k: u64, d: DefId) -> Res {
    assert!(g.busy.load(Acquire) <= 1, "{IN_USE}");
    let _alone = g.gifts.lock().unwrap_or_else(|e| e.into_inner());
    let (def, op) = (g.def(d), operation(x, k).ok_or(No(MISUSE))?);
    let free = def.native.load(Relaxed) == 0 && g.operations.load(Relaxed) >> op & 1 == 0;
    want(free && g.sort_of(x).is_some(), MISUSE)?;
    want(!g.assumed(d) && !g.waits(d) && def.levels == 0, SHAPE)?;
    let mut ty = def.reference_type(&g.terms);
    for &takes in takes(op) {
        let Node::Pi(dom, cod) = g.terms.node(ty) else {
            return Err(No(SHAPE));
        };
        want(extension_of(g, dom) == Some(takes), SHAPE)?;
        ty = cod;
    }
    let fits = match (gives(op), g.terms.node(ty)) {
        (None, Node::Data(e, ..)) => {
            let cons = &g.data(e).cons;
            stands_alone(g.data(e)) && cons.len() >= 3 && cons.iter().all(|c| c.fields.is_empty())
        }
        (gives, _) => gives.is_some() && gives == extension_of(g, ty),
    };
    want(fits, SHAPE)?;
    def.native.store(op, Release);
    g.operations.fetch_or(1 << op, Release);
    g.bindings.fetch_add(1, Release);
    g.epoch.fetch_add(1, Release);
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A binding while another frame is in progress is the host's mistake, and the kernel says so in every build.
    #[test]
    #[should_panic(expected = "a door is in use while an extension is bound")]
    fn a_binding_with_another_frame_in_progress_is_refused() {
        let g = Globals::new(1 << 16);
        g.busy.store(2, Release);
        let _ = bind_op(&g, Extension::Nat, 0, DefId(0));
    }
}
