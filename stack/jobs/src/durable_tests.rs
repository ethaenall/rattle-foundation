//! Tests for `durable`: replay across restarts, a torn last record dropped
//! at every byte of it or with any of its bytes zero, refused corruption, the limits, the dead list,
//! compaction and the lock.

use crate::durable::{Durable, Error, MAX_KIND, MAX_PENDING, MAX_PAYLOAD};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(0);

/// A fresh directory for one test's queue files. The name comes from a
/// nanosecond timestamp and a counter, and the directory is created
/// atomically: if a directory left behind by an earlier run already has
/// the name, another is tried. So no cleanup is needed and a leftover
/// `.lock` file from an interrupted earlier run cannot refuse the open.
fn tempdir(name: &str) -> PathBuf {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let mut attempt = 0u32;
    loop {
        let dir = std::env::temp_dir().join(format!(
            "jobs-durable-{name}-{nanos}-{}-{attempt}",
            NEXT.fetch_add(1, Ordering::Relaxed)
        ));
        match std::fs::create_dir(&dir) {
            Ok(()) => return dir,
            Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => attempt += 1,
            Err(e) => panic!("cannot create {}: {e}", dir.display()),
        }
    }
}

/// FNV-1a 32 over the length's bytes and the body, as the records use.
fn checksum(len: &[u8], body: &[u8]) -> u32 {
    let mut hash = 2_166_136_261u32;
    for &b in len.iter().chain(body.iter()) {
        hash ^= b as u32;
        hash = hash.wrapping_mul(16_777_619);
    }
    hash
}

/// The bytes of one record: its length, the complement, its checksum and its
/// body.
fn record(body: &[u8]) -> Vec<u8> {
    let len = (body.len() as u32).to_le_bytes();
    let mut out = Vec::new();
    out.extend_from_slice(&len);
    out.extend_from_slice(&len.map(|b| !b));
    out.extend_from_slice(&checksum(&len, body).to_le_bytes());
    out.extend_from_slice(body);
    out
}

/// An enqueue record.
fn enqueue_record(id: u64, max_attempts: u32, kind: &str, payload: &[u8]) -> Vec<u8> {
    let mut body = Vec::new();
    body.push(1);
    body.extend_from_slice(&id.to_le_bytes());
    body.extend_from_slice(&max_attempts.to_le_bytes());
    body.extend_from_slice(&(kind.len() as u32).to_le_bytes());
    body.extend_from_slice(kind.as_bytes());
    body.extend_from_slice(payload);
    record(&body)
}

/// A done (tag 2) or failed (tag 3) record.
fn mark_record(tag: u8, id: u64) -> Vec<u8> {
    let mut body = Vec::new();
    body.push(tag);
    body.extend_from_slice(&id.to_le_bytes());
    record(&body)
}

/// Opens the queue, and tries again while it is locked: a test beside this one that starts a program just now holds
/// the lock of a queue that was dropped here, until that program runs.
fn open(path: &std::path::Path) -> Result<Durable, Error> {
    for _ in 0..500 {
        match Durable::open(path) {
            Err(Error::Locked) => std::thread::sleep(std::time::Duration::from_millis(10)),
            opened => return opened,
        }
    }
    Durable::open(path)
}

#[test]
fn jobs_survive_a_restart_and_undecided_ones_come_back() {
    let dir = tempdir("restart");
    let path = dir.join("queue.log");

    let mut q = open(&path).unwrap();
    let a = q.enqueue("mail", b"to: bob", 3).unwrap();
    let b = q.enqueue("report", b"month", 2).unwrap();
    assert_eq!((a, b), (1, 2));
    assert_eq!(q.pending(), 2);

    // Take one and leave it unresolved: after a restart it is handed out
    // again (at-least-once).
    let taken = q.take().unwrap();
    assert_eq!(taken.id, a);
    assert_eq!(taken.kind, "mail");
    assert_eq!(taken.payload, b"to: bob".to_vec());
    assert_eq!(taken.failed, 0);
    assert_eq!(q.pending(), 1);
    drop(q);

    let mut q = open(&path).unwrap();
    assert_eq!(q.pending(), 2);
    let first = q.take().unwrap();
    assert_eq!(first.id, a);
    q.done(a).unwrap();
    let second = q.take().unwrap();
    assert_eq!(second.id, b);
    q.fail(b).unwrap();
    assert_eq!(q.pending(), 1);
    drop(q);

    let mut q = open(&path).unwrap();
    assert_eq!(q.pending(), 1);
    assert!(q.dead().is_empty());
    let again = q.take().unwrap();
    assert_eq!(again.id, b);
    assert_eq!(again.failed, 1);
    q.fail(b).unwrap();
    // The second failure of two: dead, and not handed out again.
    assert_eq!(q.pending(), 0);
    assert!(q.take().is_none());
    let dead = q.dead();
    assert_eq!(dead.len(), 1);
    assert_eq!(dead[0].id, b);
    assert_eq!(dead[0].failed, 2);
    drop(q);

    let q = open(&path).unwrap();
    assert_eq!(q.pending(), 0);
    assert_eq!(q.dead().len(), 1);
}

#[test]
fn a_torn_last_record_is_dropped_at_every_truncation() {
    let dir = tempdir("torn");
    let path = dir.join("queue.log");

    // Three records: two enqueues and a done. The file size after each
    // enqueue gives the records' boundaries.
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 2).unwrap();
    let first = std::fs::metadata(&path).unwrap().len() as usize;
    q.enqueue("b", b"2", 2).unwrap();
    let second = std::fs::metadata(&path).unwrap().len() as usize;
    q.take().unwrap();
    q.done(1).unwrap();
    drop(q);
    let bytes = std::fs::read(&path).unwrap();
    let full = bytes.len();
    assert!(first < second && second < full);

    // Cut the file at every byte: the records entirely before the cut
    // survive, the record the cut lands in is torn and dropped, and
    // everything after it is gone with the truncation.
    for cut in 0..full {
        std::fs::write(&path, &bytes[..cut]).unwrap();
        let q = open(&path).unwrap();
        let want = if cut < first { 0 } else if cut < second { 1 } else { 2 };
        assert_eq!(q.pending(), want, "cut at {cut}");
        assert!(q.dead().is_empty(), "cut at {cut}");
        drop(q);
    }

    // The complete file: the done record survives and job 1 is done.
    std::fs::write(&path, &bytes).unwrap();
    let mut q = open(&path).unwrap();
    assert_eq!(q.pending(), 1);
    let job = q.take().unwrap();
    assert_eq!(job.id, 2);
}

#[test]
fn corruption_is_refused() {
    let dir = tempdir("corrupt");
    let path = dir.join("queue.log");

    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 2).unwrap();
    q.enqueue("b", b"2", 2).unwrap();
    q.take().unwrap();
    q.done(1).unwrap();
    drop(q);
    let bytes = std::fs::read(&path).unwrap();

    // A flipped byte in the first record breaks its checksum.
    let mut flipped = bytes.clone();
    flipped[14] ^= 0xFF;
    std::fs::write(&path, &flipped).unwrap();
    assert!(matches!(open(&path), Err(Error::Corrupt)));

    // A damaged length in the first record, which would otherwise look like a
    // record cut short and lose the ones after it.
    let mut longer = bytes.clone();
    longer[1] = 1;
    std::fs::write(&path, &longer).unwrap();
    assert!(matches!(open(&path), Err(Error::Corrupt)));
    assert_eq!(std::fs::read(&path).unwrap(), longer, "a refused file is left as it was");

    // Hand-made files: an unknown tag, a done for an unknown job, a done
    // twice, a kind length past the end of the body, a kind that is not
    // UTF-8, and a record with no body at all.
    let cases: Vec<Vec<u8>> = vec![
        record(&[9]),
        mark_record(2, 99),
        [enqueue_record(1, 2, "a", b"1"), mark_record(2, 1), mark_record(2, 1)].concat(),
        record(&[1, 1, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 99, 0, 0, 0]),
        record(&[1, 1, 0, 0, 0, 0, 0, 0, 0, 2, 0, 0, 0, 1, 0, 0, 0, 0xFF]),
        record(&[]),
    ];
    for case in cases {
        std::fs::write(&path, &case).unwrap();
        assert!(matches!(open(&path), Err(Error::Corrupt)), "{case:?}");
    }
}

/// A crash during a write can leave the last record at its full length with
/// some bytes zero, so a last record that is damaged is taken for a torn one.
#[test]
fn a_damaged_last_record_is_cut_and_reported() {
    let dir = tempdir("damaged-last");
    let path = dir.join("queue.log");
    let first = enqueue_record(1, 2, "a", b"1");
    let last = enqueue_record(2, 2, "b", b"2");
    let full = [first.clone(), last.clone()].concat();
    std::fs::write(&path, &full).unwrap();
    assert_eq!(open(&path).unwrap().cut_bytes(), 0);

    for at in 8..last.len() {
        let mut flipped = full.clone();
        flipped[first.len() + at] ^= 0xFF;
        std::fs::write(&path, &flipped).unwrap();
        let q = open(&path).unwrap();
        assert_eq!(q.pending(), 1, "byte {at}");
        assert_eq!(q.cut_bytes(), last.len() as u64, "byte {at}");
        drop(q);
        assert_eq!(std::fs::read(&path).unwrap(), first, "byte {at}");
        // The cut is made once.
        assert_eq!(open(&path).unwrap().cut_bytes(), 0);

        // The same damage with a record after it is refused.
        flipped.extend_from_slice(&enqueue_record(3, 2, "c", b"3"));
        std::fs::write(&path, &flipped).unwrap();
        assert!(matches!(open(&path), Err(Error::Corrupt)), "byte {at}");
        assert_eq!(std::fs::read(&path).unwrap(), flipped, "a refused file is left as it was");
    }
}

/// Any part of the record that was on its way may be missing, its length too.
#[test]
fn a_last_record_with_any_bytes_zero_is_cut() {
    let dir = tempdir("holes");
    let path = dir.join("queue.log");
    let first = enqueue_record(1, 2, "a", b"1");
    let last = enqueue_record(2, 2, "kind", &[7; 300]);
    let check = |tail: &[u8], what: &str| {
        std::fs::write(&path, [first.as_slice(), tail].concat()).unwrap();
        let q = open(&path).unwrap_or_else(|e| panic!("{what}: {e}"));
        let whole = tail == last;
        assert_eq!(q.pending(), if whole { 2 } else { 1 }, "{what}");
        assert_eq!(q.cut_bytes(), if whole { 0 } else { tail.len() as u64 }, "{what}");
    };
    // Each choice of the header's length bytes, with the rest there, gone or short.
    for lost in 0..256u32 {
        let mut torn = last.clone();
        for at in (0..8).filter(|at| lost >> at & 1 == 1) {
            torn[at] = 0;
        }
        check(&torn, &format!("length bytes {lost:08b}"));
        check(&torn[..100], &format!("length bytes {lost:08b}, short"));
        torn[200..].fill(0);
        check(&torn, &format!("length bytes {lost:08b}, no end"));
    }
    for from in (0..last.len()).step_by(7) {
        for to in (from..=last.len()).step_by(11) {
            let mut torn = last.clone();
            torn[from..to].fill(0);
            check(&torn, &format!("zeros at {from}..{to}"));
        }
    }
}

/// A length with zeros in it is only a tear if no record comes after it.
#[test]
fn a_damaged_length_before_other_records_is_refused() {
    let dir = tempdir("damaged-length");
    let path = dir.join("queue.log");
    let records = [enqueue_record(1, 2, "a", b"1"), enqueue_record(2, 2, "b", b"2")].concat();
    for lost in 1..256u32 {
        let mut bytes = records.clone();
        for at in (0..8).filter(|at| lost >> at & 1 == 1) {
            bytes[at] = 0;
        }
        if bytes == records {
            continue;
        }
        std::fs::write(&path, &bytes).unwrap();
        assert!(matches!(open(&path), Err(Error::Corrupt)), "length bytes {lost:08b}");
    }
    // Longer than any record, so not one record that is torn.
    let mut long = vec![0u8; 12 + 17 + MAX_KIND + MAX_PAYLOAD + 1];
    *long.last_mut().unwrap() = 1;
    std::fs::write(&path, &long).unwrap();
    assert!(matches!(open(&path), Err(Error::Corrupt)));
    long.remove(0);
    std::fs::write(&path, &long).unwrap();
    assert_eq!(open(&path).unwrap().cut_bytes(), long.len() as u64);
}

/// After a failed flush nobody knows what is on the disk, so the queue
/// answers no call until it is opened again.
#[cfg(target_os = "linux")]
#[test]
fn a_failed_flush_ends_the_queue() {
    let refuses_all = |q: &mut Durable, id: u64| {
        // What it answers without a call that could say `Ok` doesn't change.
        let (pending, dead) = (q.pending(), q.dead());
        assert!(matches!(q.enqueue("a", b"", 1), Err(Error::Io(_))));
        assert!(matches!(q.done(id), Err(Error::Io(_))));
        assert!(matches!(q.fail(id), Err(Error::Io(_))));
        assert!(matches!(q.release(id), Err(Error::Io(_))));
        assert!(matches!(q.forget(id), Err(Error::Io(_))));
        assert!(matches!(q.compact(), Err(Error::Io(_))));
        assert!(q.take().is_none(), "`take` has no error to give, so it hands out nothing");
        assert_eq!((q.pending(), q.dead()), (pending, dead));
    };
    let dir = tempdir("failed-flush");
    let null = || std::fs::OpenOptions::new().write(true).open("/dev/null").unwrap();
    // It takes a write and refuses a flush.
    assert!(std::io::Write::write_all(&mut null(), b"1").is_ok() && null().sync_all().is_err());

    let path = dir.join("append.log");
    let mut q = open(&path).unwrap();
    let id = q.enqueue("a", b"1", 2).unwrap();
    q.enqueue("b", b"2", 2).unwrap();
    q.take().unwrap();
    q.write_to(null());
    assert!(matches!(q.done(id), Err(Error::Io(_))));
    refuses_all(&mut q, id);
    drop(q);
    assert_eq!(open(&path).unwrap().pending(), 2);

    let path = dir.join("compact.log");
    let mut q = open(&path).unwrap();
    let id = q.enqueue("a", b"1", 2).unwrap();
    q.enqueue("b", b"2", 2).unwrap();
    q.take().unwrap();
    assert!(matches!(q.compact_into(|_, _| Ok(null())), Err(Error::Io(_))));
    refuses_all(&mut q, id);
    drop(q);
    assert_eq!(open(&path).unwrap().pending(), 2);

    // A rename may fail and have changed the name all the same. This one fails
    // for there is a folder of that name.
    let path = dir.join("rename.log");
    let mut q = open(&path).unwrap();
    let id = q.enqueue("a", b"1", 2).unwrap();
    q.take().unwrap();
    std::fs::remove_file(&path).unwrap();
    std::fs::create_dir(&path).unwrap();
    assert!(matches!(q.compact(), Err(Error::Io(_))));
    refuses_all(&mut q, id);
}

#[test]
fn only_one_opener_holds_the_queue() {
    let dir = tempdir("lock");
    let path = dir.join("queue.log");
    let q = open(&path).unwrap();
    assert!(matches!(Durable::open(&path), Err(Error::Locked)));
    drop(q);
    assert!(open(&path).is_ok());
}

#[test]
fn the_limits_are_enforced() {
    let dir = tempdir("limits");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();

    assert!(matches!(q.enqueue("a", &vec![0; MAX_PAYLOAD + 1], 1), Err(Error::TooBig)));
    assert!(q.enqueue("a", &vec![0; MAX_PAYLOAD], 1).is_ok());
    assert!(matches!(q.enqueue(&"k".repeat(MAX_KIND + 1), b"", 1), Err(Error::TooBig)));
    assert!(q.enqueue(&"k".repeat(MAX_KIND), b"", 1).is_ok());

    // max_attempts is clamped to at least 1.
    let path2 = dir.join("clamp.log");
    let mut q2 = open(&path2).unwrap();
    q2.enqueue("c", b"", 0).unwrap();
    assert_eq!(q2.take().unwrap().max_attempts, 1);

    // MAX_PENDING jobs not done and not dead: the next one is Full, and a
    // done job frees its place.
    let path3 = dir.join("full.log");
    let mut q3 = open(&path3).unwrap();
    for _ in 0..MAX_PENDING {
        q3.enqueue("j", b"", 1).unwrap();
    }
    assert!(matches!(q3.enqueue("j", b"", 1), Err(Error::Full)));
    let id = q3.take().unwrap().id;
    q3.done(id).unwrap();
    assert!(q3.enqueue("j", b"", 1).is_ok());
}

#[test]
fn resolving_a_job_that_was_not_taken_is_refused() {
    let dir = tempdir("nojob");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    let id = q.enqueue("a", b"1", 2).unwrap();
    assert!(matches!(q.done(id), Err(Error::NoJob)));
    assert!(matches!(q.fail(id), Err(Error::NoJob)));
    assert!(matches!(q.done(999), Err(Error::NoJob)));
    q.take().unwrap();
    q.done(id).unwrap();
    assert!(matches!(q.done(id), Err(Error::NoJob)));
    assert!(matches!(q.fail(id), Err(Error::NoJob)));
    assert!(q.take().is_none());
    assert_eq!(q.pending(), 0);
}

#[test]
fn compaction_drops_done_jobs_and_keeps_the_rest() {
    let dir = tempdir("compact");
    let path = dir.join("queue.log");

    let mut q = open(&path).unwrap();
    let ids: Vec<u64> = (0..5).map(|i| q.enqueue(&format!("job {i}"), &[i as u8], 2).unwrap()).collect();
    // Job 0 is done, job 1 fails twice and is dead, jobs 2 to 4 wait.
    q.take().unwrap();
    q.done(ids[0]).unwrap();
    q.take().unwrap();
    q.fail(ids[1]).unwrap();
    q.take().unwrap();
    q.fail(ids[1]).unwrap();
    assert_eq!(q.pending(), 3);
    assert_eq!(q.dead().len(), 1);

    let before = std::fs::metadata(&path).unwrap().len();
    q.compact().unwrap();
    assert!(std::fs::metadata(&path).unwrap().len() < before);
    assert_eq!(q.pending(), 3);
    assert_eq!(q.dead().len(), 1);
    drop(q);

    let mut q = open(&path).unwrap();
    assert_eq!(q.pending(), 3);
    let dead = q.dead();
    assert_eq!(dead.len(), 1);
    assert_eq!(dead[0].id, ids[1]);
    assert_eq!(dead[0].failed, 2);
    // The waiting jobs come back in order, with their payloads.
    for (i, id) in ids[2..].iter().enumerate() {
        let job = q.take().unwrap();
        assert_eq!(job.id, *id);
        assert_eq!(job.kind, format!("job {}", i + 2));
        assert_eq!(job.payload, vec![(i + 2) as u8]);
        assert_eq!(job.failed, 0);
    }
    assert!(q.take().is_none());

    // A new enqueue still works and gets a fresh id.
    let fresh = q.enqueue("new", b"x", 1).unwrap();
    assert!(fresh > *ids.last().unwrap());

    // Jobs in flight when compacting are pending again after a reopen.
    q.compact().unwrap();
    drop(q);
    let q = open(&path).unwrap();
    assert_eq!(q.pending(), 4);
}

#[test]
fn a_leftover_compact_file_is_ignored_and_overwritten() {
    let dir = tempdir("stale");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 1).unwrap();
    drop(q);

    // A crash between writing the new file and renaming it leaves this.
    let mut name = path.as_os_str().to_os_string();
    name.push(".compact");
    let tmp = PathBuf::from(name);
    std::fs::write(&tmp, b"garbage from an interrupted compaction").unwrap();

    // Opening the queue ignores it, and compacting overwrites it.
    let mut q = open(&path).unwrap();
    assert_eq!(q.pending(), 1);
    q.compact().unwrap();
    assert!(!tmp.exists());
    drop(q);

    let q = open(&path).unwrap();
    assert_eq!(q.pending(), 1);
}

/// The permissions of a file, without its type.
#[cfg(unix)]
fn mode(path: &std::path::Path) -> u32 {
    use std::os::unix::fs::PermissionsExt;
    std::fs::metadata(path).unwrap().permissions().mode() & 0o777
}

/// The payloads are the caller's data. `compact` puts a new file in the place of the old one, so the permissions
/// have to be carried over.
#[cfg(unix)]
#[test]
fn a_new_queue_is_for_its_owner_alone_and_compaction_keeps_the_permissions() {
    use std::os::unix::fs::PermissionsExt;
    let dir = tempdir("mode");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 1).unwrap();
    assert_eq!(mode(&path) & 0o077, 0, "a new queue is open to others: {:o}", mode(&path));
    assert_eq!(mode(&dir.join("queue.log.lock")) & 0o077, 0, "the lock file is open to others");
    for chosen in [0o600, 0o640, 0o644] {
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(chosen)).unwrap();
        q.compact().unwrap();
        assert_eq!(mode(&path), chosen, "compact changed the permissions from {chosen:o} to {:o}", mode(&path));
    }
}

/// The name of the new file is known beforehand, so somebody who can write in the folder can put a link there.
#[cfg(unix)]
#[test]
fn compaction_does_not_write_through_a_link_at_the_new_file() {
    let dir = tempdir("link");
    let path = dir.join("queue.log");
    let other = dir.join("other");
    std::fs::write(&other, b"not a queue").unwrap();
    std::os::unix::fs::symlink(&other, dir.join("queue.log.compact")).unwrap();
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 1).unwrap();
    q.compact().unwrap();
    assert_eq!(std::fs::read(&other).unwrap(), b"not a queue", "the file behind the link was overwritten");
    // The same for a second name of the file.
    std::fs::hard_link(&other, dir.join("queue.log.compact")).unwrap();
    q.compact().unwrap();
    assert_eq!(std::fs::read(&other).unwrap(), b"not a queue", "the file with two names was overwritten");
}

#[test]
fn a_record_added_after_a_torn_one_is_read_again() {
    let dir = tempdir("after-torn");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"1", 1).unwrap();
    q.enqueue("b", b"2", 1).unwrap();
    drop(q);
    let bytes = std::fs::read(&path).unwrap();

    // A crash cut the second record, or left the file ending in zeros.
    let cut = bytes[..bytes.len() - 3].to_vec();
    let zeros = [cut.clone(), vec![0; 40]].concat();
    let zero_tail = [bytes.clone(), vec![0; 40]].concat();
    for (file, before) in [(cut, 1), (zero_tail, 2)] {
        std::fs::write(&path, &file).unwrap();
        let mut q = open(&path).unwrap();
        assert_eq!(q.pending(), before);
        q.enqueue("c", b"3", 1).unwrap();
        drop(q);
        assert_eq!(open(&path).unwrap().pending(), before + 1);
    }
    // Zeros that do not follow a record boundary are damage.
    std::fs::write(&path, &zeros).unwrap();
    assert!(matches!(open(&path), Err(Error::Corrupt)));
}

#[test]
fn ids_are_not_reused_after_compaction() {
    let dir = tempdir("ids");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    q.enqueue("a", b"", 1).unwrap();
    let last = q.enqueue("b", b"", 1).unwrap();
    for id in [1, last] {
        q.take().unwrap();
        q.done(id).unwrap();
    }
    q.compact().unwrap();
    drop(q);
    let mut q = open(&path).unwrap();
    assert_eq!(q.enqueue("c", b"", 1).unwrap(), last + 1);
}

#[test]
fn a_done_job_no_longer_holds_its_payload() {
    let dir = tempdir("release");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    q.enqueue("kind", &[7; 4096], 1).unwrap();
    let job = q.take().unwrap();
    q.done(job.id).unwrap();
    assert_eq!(q.held_bytes(), 0);
    drop(q);
    assert_eq!(open(&path).unwrap().held_bytes(), 0);
}

#[test]
fn a_queue_left_by_a_dead_process_can_be_opened() {
    // The child is this same test, run again with the path set: it opens the
    // queue and ends without dropping it, as a crash does.
    if let Some(path) = std::env::var_os("JOBS_HOLD_QUEUE") {
        let mut q = open(std::path::Path::new(&path)).unwrap();
        q.enqueue("kind", b"payload", 1).unwrap();
        std::process::exit(7);
    }
    let dir = tempdir("crash");
    let path = dir.join("queue.log");
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "durable_tests::a_queue_left_by_a_dead_process_can_be_opened"])
        .env("JOBS_HOLD_QUEUE", &path)
        .stdout(std::process::Stdio::null())
        .status()
        .unwrap();
    assert_eq!(status.code(), Some(7));
    assert_eq!(open(&path).unwrap().pending(), 1);
}

#[test]
fn a_released_job_is_taken_again_without_a_failure() {
    let dir = tempdir("release-taken");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    let id = q.enqueue("kind", b"payload", 1).unwrap();
    q.enqueue("later", b"", 1).unwrap();
    assert!(matches!(q.release(id), Err(Error::NoJob)), "not taken yet");
    q.take().unwrap();
    let before = std::fs::read(&path).unwrap();
    q.release(id).unwrap();
    assert_eq!(std::fs::read(&path).unwrap(), before);
    let job = q.take().unwrap();
    assert_eq!((job.id, job.failed), (id, 0));
    q.done(id).unwrap();
    assert!(matches!(q.release(id), Err(Error::NoJob)), "already done");
    assert!(matches!(q.release(99), Err(Error::NoJob)));
}

#[test]
fn a_forgotten_dead_job_stays_gone() {
    let dir = tempdir("forget");
    let path = dir.join("queue.log");
    let mut q = open(&path).unwrap();
    let dead = q.enqueue("dead", b"x", 1).unwrap();
    let waiting = q.enqueue("waiting", b"y", 1).unwrap();
    assert!(matches!(q.forget(waiting), Err(Error::NoJob)), "not dead");
    q.take().unwrap();
    assert!(matches!(q.forget(dead), Err(Error::NoJob)), "taken, not dead");
    q.fail(dead).unwrap();
    q.forget(dead).unwrap();
    assert!(q.dead().is_empty());
    assert!(matches!(q.forget(dead), Err(Error::NoJob)));
    drop(q);
    let mut q = open(&path).unwrap();
    assert!(q.dead().is_empty());
    assert_eq!(q.pending(), 1);
    q.compact().unwrap();
    drop(q);
    let mut q = open(&path).unwrap();
    assert!(q.dead().is_empty());
    assert_eq!(q.enqueue("next", b"", 1).unwrap(), waiting + 1);
}

#[test]
fn a_forget_record_for_a_job_that_is_not_dead_is_refused() {
    let dir = tempdir("forget-bad");
    let path = dir.join("queue.log");
    for records in [
        [enqueue_record(1, 1, "a", b""), mark_record(5, 1)].concat(),
        [enqueue_record(1, 1, "a", b""), mark_record(2, 1), mark_record(5, 1)].concat(),
        mark_record(5, 1),
    ] {
        std::fs::write(&path, &records).unwrap();
        assert!(matches!(open(&path), Err(Error::Corrupt)));
    }
}

#[test]
fn a_long_tail_of_zeros_is_cut_off() {
    let dir = tempdir("zeros");
    let path = dir.join("queue.log");
    let record = enqueue_record(1, 1, "a", b"");
    let zeros = vec![0u8; 3 * MAX_PAYLOAD];
    std::fs::write(&path, [record.clone(), zeros.clone()].concat()).unwrap();
    let q = open(&path).unwrap();
    assert_eq!(q.pending(), 1);
    drop(q);
    assert_eq!(std::fs::read(&path).unwrap(), record);
    // One byte that is not zero, however far, is damage.
    std::fs::write(&path, [record, zeros, vec![1]].concat()).unwrap();
    assert!(matches!(open(&path), Err(Error::Corrupt)));
}

/// Adds jobs with the ids 1, 2, 3 and so on, and says so after each. Every
/// third time it also compacts the file. It ends when it is killed.
fn enqueue_until_killed(path: &std::path::Path) {
    let mut q = open(path).unwrap();
    for n in 1..=MAX_PENDING as u64 {
        assert_eq!(q.enqueue("kind", &n.to_le_bytes(), 1).unwrap(), n);
        println!("done {n}");
        std::io::Write::flush(&mut std::io::stdout()).unwrap();
        if n % 3 == 0 {
            q.compact().unwrap();
        }
    }
}

/// The number in a line `done 7`. The harness may have put its own words
/// before it.
fn reported(line: &str) -> Option<u64> {
    line.rsplit_once("done ")?.1.parse().ok()
}

#[test]
fn a_kill_loses_no_job_that_was_added() {
    // The child is this same test, run again with the path set. The system
    // goes on after a kill, so this tests what each call leaves for the next,
    // and not what a power cut leaves of the disk: see `docs/CRASH.md`.
    if let Some(path) = std::env::var_os("JOBS_KILLED_CHILD") {
        return enqueue_until_killed(std::path::Path::new(&path));
    }
    let dir = tempdir("kill");
    for round in 0..24u64 {
        let path = dir.join(format!("{round}.log"));
        let mut child = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "--nocapture", "durable_tests::a_kill_loses_no_job_that_was_added"])
            .env("JOBS_KILLED_CHILD", &path)
            .stdout(std::process::Stdio::piped())
            .spawn()
            .unwrap();
        let mut lines = std::io::BufRead::lines(std::io::BufReader::new(child.stdout.take().unwrap()));
        let mut done = 0u64;
        // The kill comes after some jobs and then a little later each time,
        // so it lands in different calls of the next one.
        while done < 1 + round % 8 {
            done = reported(&lines.next().unwrap().unwrap()).unwrap_or(done);
        }
        let wait = std::time::Instant::now();
        while wait.elapsed() < std::time::Duration::from_micros(round * 31 % 400) {}
        child.kill().unwrap();
        child.wait().unwrap();
        // What it said before it died counts too; a last line may be cut.
        for line in lines.map_while(Result::ok) {
            done = reported(&line).unwrap_or(done);
        }
        let mut q = open(&path).unwrap();
        let count = q.pending() as u64;
        assert!(count == done || count == done + 1, "round {round}: {done} were added, {count} are there");
        for n in 1..=count {
            let job = q.take().unwrap();
            assert_eq!((job.id, job.payload), (n, n.to_le_bytes().to_vec()), "round {round}");
        }
    }
}

/// A crash can tear a `done` or `failed` record as well as an enqueue, and a mark
/// is short, so every other byte of it is within reach. Whichever of its bytes
/// are zero, `open` reads the record whole or cuts it and reports the cut. The
/// queue then takes a new record, and a later `open` reads that one too.
#[test]
fn a_last_mark_record_with_any_bytes_zero_is_cut_or_whole() {
    let dir = tempdir("torn-mark");
    let path = dir.join("queue.log");
    let before = [enqueue_record(1, 3, "a", b"1"), enqueue_record(2, 3, "b", b"2")].concat();
    for tag in [2u8, 3] {
        let last = mark_record(tag, 1);
        let nonzero: Vec<usize> = (0..last.len()).filter(|&at| last[at] != 0).collect();
        let n = nonzero.len();
        let mut tried = 0;
        for mask in 0u32..(1 << n) {
            let zeroed = mask.count_ones() as usize;
            // The choices that zero at most two of its bytes, or all but two.
            if zeroed > 2 && n - zeroed > 2 {
                continue;
            }
            tried += 1;
            let mut torn = last.clone();
            for (k, &at) in nonzero.iter().enumerate() {
                if mask >> k & 1 == 1 {
                    torn[at] = 0;
                }
            }
            let what = format!("tag {tag}, zeroed {mask:b} of {n}");
            std::fs::write(&path, [before.as_slice(), &torn].concat()).unwrap();
            let mut q = open(&path).unwrap_or_else(|e| panic!("{what}: {e}"));
            let whole = mask == 0;
            // `done` takes job 1 away. `failed` leaves it pending, with one failure of three.
            let pending = if whole && tag == 2 { 1 } else { 2 };
            assert_eq!(q.pending(), pending, "{what}");
            assert_eq!(q.cut_bytes(), if whole { 0 } else { torn.len() as u64 }, "{what}");
            q.enqueue("c", b"3", 1).unwrap();
            drop(q);
            let q = open(&path).unwrap_or_else(|e| panic!("{what}, after a new record: {e}"));
            assert_eq!(q.pending(), pending + 1, "{what}, after a new record");
            assert_eq!(q.cut_bytes(), 0, "{what}, after a new record");
        }
        assert!(tried > 100, "only {tried} choices");
    }
}
