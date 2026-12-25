// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! A process killed while it commits, and a commit whose folder can't be
//! flushed. The system goes on after a kill, so that tests what each call
//! leaves for the next, and not what a power cut leaves of the disk:
//! `docs/CRASH.md` says what is known of that.

use crate::store::Database;
use crate::value::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

/// Adds the rows 1, 2, 3 and so on, each in a commit of its own, and says so
/// after each. It ends when it is killed.
fn insert_until_killed(path: &Path) {
    let mut db = Database::open(path).unwrap();
    db.execute("CREATE TABLE a (x INTEGER)", &[]).unwrap();
    for n in 1..100_000 {
        db.execute("INSERT INTO a VALUES (?)", &[Value::Int(n)]).unwrap();
        println!("done {n}");
        std::io::stdout().flush().unwrap();
    }
}

/// The number in a line `done 7`. The harness may have put its own words
/// before it.
fn reported(line: &str) -> Option<u64> {
    line.rsplit_once("done ")?.1.parse().ok()
}

#[test]
fn a_kill_leaves_the_old_or_the_new_tables() {
    // The child is this same test, run again with the path set.
    if let Some(path) = std::env::var_os("DB_KILLED_CHILD") {
        return insert_until_killed(Path::new(&path));
    }
    let dir = std::env::temp_dir().join(format!("db-kill-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    for round in 0..24u64 {
        let path = dir.join(format!("{round}.db"));
        let mut child = Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "--nocapture", "crash_tests::a_kill_leaves_the_old_or_the_new_tables"])
            .env("DB_KILLED_CHILD", &path)
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let mut lines = BufReader::new(child.stdout.take().unwrap()).lines();
        let mut done = 0u64;
        // The kill comes after some commits and then a little later each time,
        // so it lands in different calls of the next one.
        while done < 1 + round % 8 {
            done = reported(&lines.next().unwrap().unwrap()).unwrap_or(done);
        }
        let wait = Instant::now();
        while wait.elapsed() < Duration::from_micros(round * 31 % 400) {}
        child.kill().unwrap();
        child.wait().unwrap();
        // What it said before it died counts too; a last line may be cut.
        for line in lines.map_while(Result::ok) {
            done = reported(&line).unwrap_or(done);
        }
        let mut db = Database::open(&path).unwrap();
        let rows = db.execute("SELECT x FROM a", &[]).unwrap().rows;
        let count = rows.len() as u64;
        assert!(count == done || count == done + 1, "round {round}: {done} were committed, {count} are there");
        let wanted: Vec<Vec<Value>> = (1..=count).map(|n| vec![Value::Int(n as i64)]).collect();
        assert_eq!(rows, wanted, "round {round}");
    }
    std::fs::remove_dir_all(&dir).unwrap();
}

/// Lets the folder's files be made and renamed, but not the folder be opened,
/// and so not flushed. Gives false where that stops nobody, as for root.
#[cfg(unix)]
fn stop_opening(folder: &Path) -> bool {
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(folder, std::fs::Permissions::from_mode(0o300)).unwrap();
    std::fs::File::open(folder).is_err()
}

/// `Ok` says that a commit is durable, so a folder that can't be flushed is an
/// error, for a path with a folder part and for one with none.
#[cfg(unix)]
#[test]
fn a_commit_whose_folder_cant_be_flushed_is_an_error() {
    if let Some(path) = std::env::var_os("DB_NO_FLUSH_CHILD") {
        // The folder of the path, or the one that this process runs in.
        let mut db = Database::open(Path::new(&path)).unwrap();
        let error = db.execute("CREATE TABLE b (x INTEGER)", &[]).unwrap_err();
        assert!(error.contains("may not be durable"), "{error}");
        // This handle has the old tables still.
        assert!(db.execute("SELECT x FROM b", &[]).is_err());
        println!("done 1");
        return;
    }
    let dir = std::env::temp_dir().join(format!("db-flush-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let absolute = dir.join("a.db");
    let paths = [absolute.as_path(), Path::new("bare.db"), Path::new("./dot.db")];
    for path in paths {
        let mut db = Database::open(&dir.join(path)).unwrap();
        db.execute("CREATE TABLE a (x INTEGER)", &[]).unwrap();
    }
    let mut said = Vec::new();
    if stop_opening(&dir) {
        for path in paths {
            let out = Command::new(std::env::current_exe().unwrap())
                .args(["--exact", "--nocapture", "crash_tests::a_commit_whose_folder_cant_be_flushed_is_an_error"])
                .env("DB_NO_FLUSH_CHILD", path)
                .current_dir(&dir)
                .output()
                .unwrap();
            said.push((path, out));
        }
    }
    // First, so that a failure leaves no folder that nobody can remove.
    use std::os::unix::fs::PermissionsExt;
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700)).unwrap();
    for (path, out) in said {
        let said = String::from_utf8_lossy(&out.stdout).into_owned() + &String::from_utf8_lossy(&out.stderr);
        assert!(out.status.success() && said.contains("done 1"), "{}: {said}", path.display());
    }
    // The new file was in place by then. It is whole: the old tables or the new.
    for path in paths {
        let mut db = Database::open(&dir.join(path)).unwrap();
        assert!(db.execute("SELECT x FROM a", &[]).is_ok());
    }
    std::fs::remove_dir_all(&dir).unwrap();
}

/// A path with no folder part is in the folder that the process runs in.
#[test]
fn a_bare_path_is_in_the_folder_dot() {
    use crate::store::folder_of;
    assert_eq!(folder_of(Path::new("x.db")), Path::new("."));
    assert_eq!(folder_of(Path::new("a/x.db")), Path::new("a"));
    assert_eq!(folder_of(Path::new("/x.db")), Path::new("/"));
}

/// A folder of its own for one test, which the test may stop from being
/// opened. It is made open again and removed when the test ends, so that a
/// failed test leaves no folder that nobody can remove.
#[cfg(unix)]
struct Folder(std::path::PathBuf);

#[cfg(unix)]
impl Folder {
    fn new(name: &str) -> Folder {
        let dir = std::env::temp_dir().join(format!("db-{name}-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        Folder(dir)
    }

    fn file(&self) -> std::path::PathBuf {
        self.0.join("a.db")
    }

    /// Whether the folder is stopped now, as `stop_opening` says.
    fn stop(&self) -> bool {
        stop_opening(&self.0)
    }

    fn heal(&self) {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&self.0, std::fs::Permissions::from_mode(0o700)).unwrap();
    }
}

#[cfg(unix)]
impl Drop for Folder {
    fn drop(&mut self) {
        self.heal();
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// A database with the table `a`, and the folder it is in.
#[cfg(unix)]
fn with_table(name: &str) -> (Folder, Database) {
    let folder = Folder::new(name);
    let mut db = Database::open(&folder.file()).unwrap();
    db.execute("CREATE TABLE a (x INTEGER)", &[]).unwrap();
    (folder, db)
}

/// What a new `Database` reads from the file: the rows of `a`.
#[cfg(unix)]
fn in_the_file(folder: &Folder) -> Vec<i64> {
    let rows = Database::open(&folder.file()).unwrap().execute("SELECT x FROM a", &[]).unwrap().rows;
    rows.into_iter().map(|row| if let Value::Int(n) = row[0] { n } else { panic!("{row:?}") }).collect()
}

#[cfg(unix)]
fn not_durable(result: Result<crate::engine::Output, String>) {
    let error = result.unwrap_err();
    assert!(error.contains("may not be durable"), "{error}");
}

/// After "the change may not be durable" the file has the new tables and the
/// handle the old ones. A COMMIT that leaves the tables as the handle has them
/// must not say `Ok` while the file holds something else.
#[cfg(unix)]
#[test]
fn a_commit_after_a_commit_that_may_not_be_durable_writes_the_file() {
    let (folder, mut db) = with_table("commit-again");
    db.execute("BEGIN", &[]).unwrap();
    db.execute("INSERT INTO a VALUES (1)", &[]).unwrap();
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("COMMIT", &[]));
    // The row is gone from the transaction, so its tables are the old ones.
    db.execute("DELETE FROM a WHERE x = 1", &[]).unwrap();
    // The folder still can't be flushed, so the file isn't known to be durable.
    not_durable(db.execute("COMMIT", &[]));
    folder.heal();
    db.execute("COMMIT", &[]).unwrap();
    assert!(!db.in_transaction());
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
}

#[cfg(unix)]
#[test]
fn a_commit_that_changes_nothing_writes_over_the_file_when_the_disk_is_back() {
    let (folder, mut db) = with_table("commit-healed");
    db.execute("BEGIN", &[]).unwrap();
    db.execute("INSERT INTO a VALUES (1)", &[]).unwrap();
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("COMMIT", &[]));
    folder.heal();
    db.execute("DELETE FROM a WHERE x = 1", &[]).unwrap();
    db.execute("COMMIT", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
}

/// The same for a statement outside BEGIN that leaves the tables as they are.
#[cfg(unix)]
#[test]
fn a_statement_after_one_that_may_not_be_durable_writes_the_file() {
    let (folder, mut db) = with_table("autocommit-again");
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("INSERT INTO a VALUES (1)", &[]));
    // This handle has no row 1, so the DELETE changes nothing in memory.
    not_durable(db.execute("DELETE FROM a WHERE x = 1", &[]));
    folder.heal();
    db.execute("DELETE FROM a WHERE x = 1", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
    assert!(db.execute("SELECT x FROM a", &[]).unwrap().rows.is_empty());
}

#[cfg(unix)]
#[test]
fn a_statement_that_changes_nothing_writes_over_the_file_when_the_disk_is_back() {
    let (folder, mut db) = with_table("autocommit-healed");
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("INSERT INTO a VALUES (1)", &[]));
    folder.heal();
    db.execute("DELETE FROM a WHERE x = 1", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
    // A DROP that finds nothing is a statement that writes, too.
    let (folder, mut db) = with_table("drop-healed");
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("INSERT INTO a VALUES (1)", &[]));
    folder.heal();
    db.execute("DROP TABLE IF EXISTS nothing", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
}

/// ROLLBACK forgets every change since BEGIN, also the one that the file has.
#[cfg(unix)]
#[test]
fn a_rollback_after_a_commit_that_may_not_be_durable_undoes_the_file() {
    let (folder, mut db) = with_table("rollback-healed");
    db.execute("BEGIN", &[]).unwrap();
    db.execute("INSERT INTO a VALUES (1)", &[]).unwrap();
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("COMMIT", &[]));
    folder.heal();
    db.execute("ROLLBACK", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
}

/// A rename that fails may have changed the name all the same, so ROLLBACK writes
/// the file then too. This one fails for there is a folder of that name.
#[cfg(unix)]
#[test]
fn a_rollback_after_a_rename_that_failed_writes_the_file() {
    let (folder, mut db) = with_table("rename");
    db.execute("BEGIN", &[]).unwrap();
    db.execute("INSERT INTO a VALUES (1)", &[]).unwrap();
    std::fs::remove_file(folder.file()).unwrap();
    std::fs::create_dir(folder.file()).unwrap();
    db.execute("COMMIT", &[]).unwrap_err();
    std::fs::remove_dir(folder.file()).unwrap();
    db.execute("ROLLBACK", &[]).unwrap();
    assert_eq!(in_the_file(&folder), Vec::<i64>::new());
}

/// If the file can't be written back, ROLLBACK says so, and still ends the
/// transaction, so that a caller who ignores the error isn't left in it. The
/// next write puts the file right.
#[cfg(unix)]
#[test]
fn a_rollback_that_cant_undo_the_file_says_so_and_ends_the_transaction() {
    let (folder, mut db) = with_table("rollback");
    db.execute("BEGIN", &[]).unwrap();
    db.execute("INSERT INTO a VALUES (1)", &[]).unwrap();
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("COMMIT", &[]));
    not_durable(db.execute("ROLLBACK", &[]));
    assert!(!db.in_transaction());
    folder.heal();
    db.execute("INSERT INTO a VALUES (2)", &[]).unwrap();
    assert_eq!(in_the_file(&folder), vec![2]);
}

/// Once a write has gone through, a commit that changes nothing writes nothing:
/// the mark is gone, and nothing is written for every call.
#[cfg(unix)]
#[test]
fn a_write_that_goes_through_ends_the_rewriting() {
    let (folder, mut db) = with_table("settled");
    if !folder.stop() {
        return;
    }
    not_durable(db.execute("INSERT INTO a VALUES (1)", &[]));
    folder.heal();
    db.execute("INSERT INTO a VALUES (2)", &[]).unwrap();
    assert_eq!(in_the_file(&folder), vec![2]);
    // Stopped again, a call that has nothing to write is not an error.
    assert!(folder.stop());
    db.execute("BEGIN", &[]).unwrap();
    db.execute("COMMIT", &[]).unwrap();
    db.execute("DELETE FROM a WHERE x = 99", &[]).unwrap();
    db.execute("BEGIN", &[]).unwrap();
    db.execute("ROLLBACK", &[]).unwrap();
}

/// If a power cut keeps the rename and loses the file's bytes (what `save`'s
/// flush of the file rules out, but a disk that lies about a flush does not),
/// the file is cut short or has zeros in it. `open` must refuse such a file and
/// never read other tables from it.
#[test]
fn a_file_that_is_cut_short_or_has_zeros_in_it_is_refused() {
    let dir = std::env::temp_dir().join(format!("db-torn-file-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    let path = dir.join("a.db");
    let mut db = Database::open(&path).unwrap();
    db.execute("CREATE TABLE a (x INTEGER, y TEXT)", &[]).unwrap();
    for n in 0..5 {
        db.execute("INSERT INTO a VALUES (?, ?)", &[Value::Int(n), Value::Text(format!("row {n}"))]).unwrap();
    }
    let whole = std::fs::read(&path).unwrap();
    crate::file::decode(&whole).unwrap(); // the whole file reads
    for len in 0..whole.len() {
        let result = crate::file::decode(&whole[..len]);
        assert!(result.is_err(), "cut to {len} bytes was read");
    }
    for from in 0..whole.len() {
        for run in [1, 2, 8, 64] {
            let mut torn = whole.clone();
            let to = (from + run).min(torn.len());
            torn[from..to].fill(0);
            if torn != whole {
                assert!(crate::file::decode(&torn).is_err(), "zeros at {from}..{to} were read");
            }
        }
    }
    let _ = std::fs::remove_dir_all(&dir);
}
