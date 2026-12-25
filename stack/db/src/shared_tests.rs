// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! Tables that a copy shares until one of them changes: a transaction, a rollback, a failed statement and a reader
//! beside a writer never show another what is not theirs.

use crate::store::Database;
use crate::value::Value;
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};

fn scratch() -> PathBuf {
    static N: AtomicUsize = AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!("db-shared-{}-{}", std::process::id(), N.fetch_add(1, Ordering::SeqCst)));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).unwrap();
    dir.join("test.db")
}

struct Random(u64);

impl Random {
    fn below(&mut self, n: u64) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0 % n
    }
}

fn all(db: &mut Database) -> Vec<(i64, i64)> {
    let rows = db.execute("SELECT id, a FROM t ORDER BY id", &[]).unwrap().rows;
    rows.into_iter()
        .map(|row| match (&row[0], &row[1]) {
            (Value::Int(id), Value::Int(a)) => (*id, *a),
            other => panic!("{other:?}"),
        })
        .collect()
}

#[test]
fn what_a_transaction_does_and_a_rollback_undoes_is_what_a_plain_model_says_and_a_reader_sees_only_commits() {
    let path = scratch();
    let mut db = Database::open(&path).unwrap();
    db.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, a INTEGER NOT NULL)", &[]).unwrap();
    db.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)", &[]).unwrap();
    let mut random = Random(0x9E37_79B9_7F4A_7C15);
    let mut committed: BTreeMap<i64, i64> = BTreeMap::new();
    let mut working = committed.clone();
    let mut open = false;
    for step in 0..6000 {
        let (id, a) = (random.below(40) as i64, random.below(9) as i64);
        match random.below(10) {
            0 if !open => {
                db.execute("BEGIN", &[]).unwrap();
                open = true;
            }
            1 if open => {
                db.execute("COMMIT", &[]).unwrap();
                committed = working.clone();
                open = false;
            }
            2 if open => {
                db.execute("ROLLBACK", &[]).unwrap();
                working = committed.clone();
                open = false;
            }
            3 | 4 => {
                // A row that is there already: refused, and nothing changes.
                let done = db.execute("INSERT INTO t VALUES (?, ?)", &[Value::Int(id), Value::Int(a)]);
                assert_eq!(done.is_ok(), !working.contains_key(&id), "step {step}");
                working.entry(id).or_insert(a);
            }
            5 => {
                db.execute("UPDATE t SET a = a + ? WHERE id < ?", &[Value::Int(a), Value::Int(id)]).unwrap();
                for (key, value) in working.iter_mut() {
                    if *key < id {
                        *value += a;
                    }
                }
            }
            6 => {
                // The rows that match all get the key 7: one of them may, two may not, and then nothing changes.
                let done = db.execute("UPDATE t SET id = 7 WHERE a >= ?", &[Value::Int(a)]);
                let hit: Vec<i64> = working.iter().filter(|(_, value)| **value >= a).map(|(key, _)| *key).collect();
                let fine = match hit.as_slice() {
                    [] => true,
                    [key] => *key == 7 || !working.contains_key(&7),
                    _ => false,
                };
                assert_eq!(done.is_ok(), fine, "step {step}");
                if fine {
                    if let [key] = hit.as_slice() {
                        let value = working.remove(key).unwrap();
                        working.insert(7, value);
                    }
                }
            }
            7 => {
                db.execute("DELETE FROM t WHERE a > ?", &[Value::Int(a)]).unwrap();
                working.retain(|_, value| *value <= a);
            }
            8 => {
                // Another table changes: the shared one is not copied for it, and is still the same.
                let _ = db.execute("INSERT INTO other VALUES (?)", &[Value::Int(id)]);
            }
            _ => {}
        }
        // The same as the model, in a transaction or not.
        let seen = all(&mut db);
        assert_eq!(seen, working.iter().map(|(k, v)| (*k, *v)).collect::<Vec<_>>(), "step {step}");
        // Outside a transaction a statement commits at once.
        if !open {
            committed = working.clone();
        }
        // A reader that opens the file sees what committed, never more.
        if step % 11 == 0 {
            let mut reader = Database::open(&path).unwrap();
            assert_eq!(all(&mut reader), committed.iter().map(|(k, v)| (*k, *v)).collect::<Vec<_>>(), "step {step}: the reader");
        }
    }
}
