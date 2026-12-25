// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0

//! Whether items meet the premises of the theorems (`Cone` and `AxiomFree` in the proof). Not proved.
use crate::*;
use std::collections::HashSet;
use store::{aux, kid, len, tag};

type Met = HashSet<u64, std::hash::BuildHasherDefault<advice::cof::Mix>>;

#[derive(Debug, Default, PartialEq, Eq)]
pub struct Census {
    /// how many parts of the session came on trust
    pub on_trust: usize,
    /// how many of the items the kernel does not have
    pub absent: usize,
    /// the definitions with no body among the items and all that they rest on, in order
    pub without_a_body: Vec<u32>,
}

impl Kernel {
    /// `items`: by table and id, as on the wire.
    pub fn census(&self, items: &[(u8, u32)]) -> Census {
        let Some(shared) = &self.0 else {
            let absent = items.len();
            return Census {
                absent,
                ..Census::default()
            };
        };
        // (a table that is torn, or poisoned, has nothing that can be asked)
        let Ok(t) = within(|| shared.lock()) else {
            return Census {
                absent: items.len().max(1),
                ..Census::default()
            };
        };
        let kinds = [DEF, DATA, RECORD];
        let asked = Vec::from_iter(items.iter().filter_map(|&(table, id)| {
            let kind = *kinds.get(usize::from(table))?;
            Some(key(kind, id.into()))
        }));
        let unknown = items.len() - asked.len();
        let sorts = t.items.sorts.into_iter().flatten().map(|id| key(DATA, id));
        let (mut todo, mut met) = (
            Vec::from_iter(asked.into_iter().chain(sorts)),
            Met::default(),
        );
        let mut it = Census {
            on_trust: t.items.trusted,
            absent: unknown,
            ..Census::default()
        };
        while let Some(k) = todo.pop() {
            if !met.insert(k) {
                continue;
            }
            let (row, below) = (stored(&t.session.g.pages, k), stored(&t.session.order, k));
            if tag(row) == NONE {
                it.absent += 1;
            } else if k == key(DEF, k / 6) && tag(row) == LIST && tag(kid(row, 1)) == NONE {
                let shelved = advice::door::shelf_place(row).is_some();
                it.without_a_body
                    .extend((!shelved).then_some((k / 6) as u32));
            }
            todo.extend((0..len(below)).map(|i| aux(kid(below, i))));
        }
        it.without_a_body.sort_unstable();
        it
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_torn_table_is_all_absent_and_not_a_panic() {
        let kernel = Kernel::open();
        kernel.0.as_ref().expect("open").table.lock().unwrap().torn = true;
        let census = std::panic::catch_unwind(|| kernel.census(&[(0, 5), (1, 6)]));
        assert_eq!(census.expect("no panic").absent, 2);
    }

    #[test]
    fn a_table_that_does_not_exist_is_absent() {
        let kernel = Kernel::open();
        let census = std::panic::catch_unwind(|| kernel.census(&[(3, 0)]));
        assert_eq!(census.expect("no panic").absent, 1);
    }
}
