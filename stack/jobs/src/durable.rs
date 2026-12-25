//! A queue kept on one append-only file, so jobs survive restarts.
//!
//! A job is a kind and a byte payload given by the caller, with a bound on
//! how many times it may fail. The file holds one record per event —
//! enqueue, done and failed — each with a length and a checksum:
//!
//! ```text
//! record := u32le body_len | u32le !body_len | u32le checksum | body[body_len]
//! checksum := FNV-1a 32 over the length's bytes and the body
//! body := u8 tag | ...
//!   tag 1 (enqueue): u64le id | u32le max_attempts | u32le kind_len | kind | payload
//!   tag 2 (done):    u64le id
//!   tag 3 (failed):  u64le id
//!   tag 4 (next id): u64le id, written by `compact` so ids are not reused
//!   tag 5 (forget): u64le id of a dead job
//! ```
//!
//! Every record is written and fsynced before the call that added it
//! returns. So a crash can leave only the last record torn: short, or with
//! any of its bytes zero. On open the file is replayed, and a torn last record
//! or a tail of zeros is cut off the file; damage before the last record is
//! refused. The complement of the
//! length tells a damaged length from a record cut short. A job not marked done is
//! handed out again, so delivery is at-least-once: a job taken and not
//! resolved comes back after a restart. A job that fails `max_attempts`
//! times is dead and stays on the dead list until `forget` removes it.
//! `release` puts a taken job back without counting a failure; the file
//! does not record what is taken, so it writes nothing. `compact` rewrites the file
//! with the jobs not done and renames the new file over the old one; if it
//! is interrupted the old file is still there and the leftover new file is
//! ignored on the next open. One process at a time is enforced with a lock
//! the system holds on the file `<path>.lock`. It goes away with the
//! process, however the process ends, so a crash does not block the next
//! open. The file itself stays: removing it would let two openers lock two
//! different files. A job that is done is dropped from memory at once, but
//! its records stay in the file until `compact`, so call it now and then.
//! On Unix a new queue and its lock file are for their owner alone (mode
//! 0600), and `compact` keeps the permissions the queue's file has.

use std::fs::{File, OpenOptions, TryLockError};
use std::io::{Read, Write};
use std::path::{Path, PathBuf};

/// The largest payload `enqueue` accepts: 1 MiB.
pub const MAX_PAYLOAD: usize = 1024 * 1024;
/// The largest kind `enqueue` accepts: 4 KiB.
pub const MAX_KIND: usize = 4096;
/// How many jobs not done and not dead may be queued at once.
pub const MAX_PENDING: usize = 1000;

/// The largest body a record can have: an enqueue with a maximal kind and
/// payload.
const MAX_BODY: usize = 17 + MAX_KIND + MAX_PAYLOAD;

/// Why a durable queue operation failed.
#[derive(Debug)]
pub enum Error {
    /// An I/O error on the queue's file or its lock file.
    Io(std::io::Error),
    /// A record is damaged: a wrong length or checksum, or contents that
    /// do not follow from the records before it.
    Corrupt,
    /// The queue is already open, here or in another process.
    Locked,
    /// The kind or the payload is over its limit.
    TooBig,
    /// `MAX_PENDING` jobs are not done and not dead.
    Full,
    /// The id is unknown, already done or dead, or the job was not taken.
    NoJob,
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Error::Io(e) => write!(f, "I/O error: {e}"),
            Error::Corrupt => write!(f, "the queue file is corrupt"),
            Error::Locked => write!(f, "another process holds the queue lock"),
            Error::TooBig => write!(f, "kind or payload over the limit"),
            Error::Full => write!(f, "too many jobs not done and not dead"),
            Error::NoJob => write!(f, "no such job"),
        }
    }
}

impl std::error::Error for Error {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Error::Io(e) => Some(e),
            _ => None,
        }
    }
}

impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Error {
        Error::Io(e)
    }
}

/// A job in the durable queue, as `enqueue` stored it and as `take` and
/// `dead` hand it out.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Job {
    /// The id `enqueue` returned.
    pub id: u64,
    /// The kind, as given at enqueue.
    pub kind: String,
    /// The payload, as given at enqueue.
    pub payload: Vec<u8>,
    /// How many failures the job may have before it is dead (at least 1).
    pub max_attempts: u32,
    /// How many failures have been reported so far.
    pub failed: u32,
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum State {
    Pending,
    InFlight,
    Done,
    Dead,
}

struct Entry {
    job: Job,
    state: State,
}

impl Entry {
    /// Marks the job done. Only its id is needed from here on, to keep the
    /// entries in order, so the kind and the payload are freed.
    fn finish(&mut self) {
        self.state = State::Done;
        self.job.kind = String::new();
        self.job.payload = Vec::new();
    }
}

/// A durable queue on one append-only file. Dropping it releases the lock;
/// reopen the path to continue after a restart.
pub struct Durable {
    path: PathBuf,
    /// Holds the lock on `<path>.lock` for as long as the queue lives.
    lock: File,
    file: File,
    entries: Vec<Entry>,
    next_id: u64,
    broken: bool,
    cut_bytes: u64,
}

impl Durable {
    /// Opens (or creates) the queue's file at `path` and replays it. Fails
    /// with `Error::Locked` if the queue is already open, `Error::Corrupt`
    /// if the file is corrupt before its last record, and `Error::Io` on
    /// other I/O errors.
    ///
    /// A last record that isn't whole is cut off the file, as a crash while it
    /// was written leaves one, and no call had returned for it. But a last
    /// record that was synced and that a bad disk damaged later looks the same,
    /// and is cut too: then a job, or the word that one is done, is lost. The
    /// only sign of it is `cut_bytes`, so look at it when there was no crash.
    pub fn open(path: &Path) -> Result<Durable, Error> {
        let lock = private().write(true).create(true).truncate(false).open(with_suffix(path, ".lock"))?;
        match lock.try_lock() {
            Ok(()) => {}
            Err(TryLockError::WouldBlock) => return Err(Error::Locked),
            Err(TryLockError::Error(e)) => return Err(Error::Io(e)),
        }
        Self::open_locked(path, lock)
    }

    /// Opens the file and replays it; `lock` is already held.
    fn open_locked(path: &Path, lock: File) -> Result<Durable, Error> {
        let mut reader = private().read(true).write(true).create(true).open(path)?;
        let (entries, next_id, kept) = replay(&mut reader)?;
        let cut_bytes = reader.metadata()?.len().saturating_sub(kept);
        // A torn record left in place would sit in front of the next one.
        if cut_bytes > 0 {
            reader.set_len(kept)?;
        }
        // A process that was killed may have left a whole record that was never
        // flushed. It has to be on the disk before the next one is written, or a
        // crash could tear both.
        reader.sync_all()?;
        drop(reader);
        sync_directory(path)?;
        let file = OpenOptions::new().append(true).open(path)?;
        Ok(Durable {
            path: path.to_path_buf(),
            lock,
            file,
            entries,
            next_id,
            broken: false,
            cut_bytes,
        })
    }

    /// Adds a job and fsyncs it before returning its id. `max_attempts` is
    /// clamped to at least 1. Fails with `Error::TooBig` if the kind or the
    /// payload is over its limit, `Error::Full` if `MAX_PENDING` jobs are
    /// not done and not dead, and `Error::Io` on an I/O error (after which
    /// the queue is broken: drop it and reopen the path).
    pub fn enqueue(&mut self, kind: &str, payload: &[u8], max_attempts: u32) -> Result<u64, Error> {
        if self.broken {
            return Err(broken_error());
        }
        if kind.len() > MAX_KIND || payload.len() > MAX_PAYLOAD {
            return Err(Error::TooBig);
        }
        let unfinished = self.entries.iter().filter(|e| !matches!(e.state, State::Done | State::Dead)).count();
        if unfinished >= MAX_PENDING {
            return Err(Error::Full);
        }
        let id = self.next_id;
        let job = Job {
            id,
            kind: kind.to_string(),
            payload: payload.to_vec(),
            max_attempts: max_attempts.max(1),
            failed: 0,
        };
        self.append(&enqueue_body(&job))?;
        self.entries.push(Entry { job, state: State::Pending });
        self.next_id += 1;
        Ok(id)
    }

    /// Takes the next pending job, in enqueue order, and marks it in
    /// flight, or returns `None` if no job is waiting. A job taken and not
    /// resolved comes back after a restart: delivery is at-least-once.
    pub fn take(&mut self) -> Option<Job> {
        if self.broken {
            return None;
        }
        let index = self.entries.iter().position(|e| e.state == State::Pending)?;
        self.entries[index].state = State::InFlight;
        Some(self.entries[index].job.clone())
    }

    /// Marks a taken job done and fsyncs the record. The id must be one
    /// `take` handed out and not yet resolved, else `Error::NoJob`.
    pub fn done(&mut self, id: u64) -> Result<(), Error> {
        if self.broken {
            return Err(broken_error());
        }
        let index = self.taken(id)?;
        self.append(&mark_body(2, id))?;
        self.entries[index].finish();
        Ok(())
    }

    /// Reports a failure of a taken job and fsyncs the record. When the job
    /// has now failed `max_attempts` times it is dead and stays on the dead
    /// list; otherwise it is pending again. The id must be one `take`
    /// handed out and not yet resolved, else `Error::NoJob`.
    pub fn fail(&mut self, id: u64) -> Result<(), Error> {
        if self.broken {
            return Err(broken_error());
        }
        let index = self.taken(id)?;
        self.append(&mark_body(3, id))?;
        let entry = &mut self.entries[index];
        entry.job.failed += 1;
        entry.state = if entry.job.failed == entry.job.max_attempts { State::Dead } else { State::Pending };
        Ok(())
    }

    /// Writes the next records to `file`, to see what a failure does. Only the
    /// test that uses it builds it, and that one runs on Linux alone.
    #[cfg(all(test, target_os = "linux"))]
    pub(crate) fn write_to(&mut self, file: File) {
        self.file = file;
    }

    /// How many bytes `open` cut off the end of the file: 0, or the size of a
    /// last record that wasn't whole. See `open` for what that may mean.
    pub fn cut_bytes(&self) -> u64 {
        self.cut_bytes
    }

    /// The bytes of kinds and payloads held in memory.
    #[cfg(test)]
    pub(crate) fn held_bytes(&self) -> usize {
        self.entries.iter().map(|e| e.job.kind.len() + e.job.payload.len()).sum()
    }

    /// Puts a taken job back without counting a failure, for a worker that
    /// cannot run it now or has gone away. It keeps its place: `take` hands
    /// it out before the jobs enqueued after it. The id must be one `take` handed
    /// out and not yet resolved, else `Error::NoJob`. Nothing is written:
    /// the file does not record what is taken.
    pub fn release(&mut self, id: u64) -> Result<(), Error> {
        if self.broken {
            return Err(broken_error());
        }
        let index = self.taken(id)?;
        self.entries[index].state = State::Pending;
        Ok(())
    }

    /// Removes a dead job from the dead list and fsyncs the record, so it
    /// does not come back after a restart. The id must be a dead job's,
    /// else `Error::NoJob`. Its bytes stay in the file until `compact`.
    pub fn forget(&mut self, id: u64) -> Result<(), Error> {
        if self.broken {
            return Err(broken_error());
        }
        let index = match find(&self.entries, id) {
            Some(index) if self.entries[index].state == State::Dead => index,
            _ => return Err(Error::NoJob),
        };
        self.append(&mark_body(5, id))?;
        self.entries.remove(index);
        Ok(())
    }

    /// How many jobs are waiting to be taken, not counting the ones in
    /// flight or dead.
    pub fn pending(&self) -> usize {
        self.entries.iter().filter(|e| e.state == State::Pending).count()
    }

    /// The dead list: the jobs that failed `max_attempts` times, in id
    /// order.
    pub fn dead(&self) -> Vec<Job> {
        self.entries.iter().filter(|e| e.state == State::Dead).map(|e| e.job.clone()).collect()
    }

    /// Rewrites the file with only the jobs not done — each as its enqueue
    /// record and its failure records — and renames the new file over the
    /// old one, so done jobs stop taking space. If it is interrupted, the
    /// old file is still there and the leftover new file is ignored on the
    /// next open. After a successful compaction the done jobs are
    /// forgotten. After a flush or a rename that failed the queue is broken:
    /// drop it and reopen the path.
    pub fn compact(&mut self) -> Result<(), Error> {
        self.compact_into(|tmp, old| {
            let out = create_beside(tmp)?;
            out.set_permissions(old.metadata()?.permissions())?;
            Ok(out)
        })
    }

    /// `compact`, with the new file that `create` makes of its path and the old file: a test gives one that fails.
    pub(crate) fn compact_into(&mut self, create: impl FnOnce(&Path, &File) -> std::io::Result<File>) -> Result<(), Error> {
        if self.broken {
            return Err(broken_error());
        }
        let tmp = with_suffix(&self.path, ".compact");
        {
            let mut out = create(&tmp, &self.file)?;
            for entry in &self.entries {
                if entry.state == State::Done {
                    continue;
                }
                out.write_all(&record(&enqueue_body(&entry.job)))?;
                for _ in 0..entry.job.failed {
                    out.write_all(&record(&mark_body(3, entry.job.id)))?;
                }
            }
            out.write_all(&record(&mark_body(4, self.next_id)))?;
            if let Err(e) = out.sync_all() {
                self.broken = true;
                return Err(Error::Io(e));
            }
        }
        // POSIX lets a rename that ends in EIO have changed the name all the
        // same. Records added to `self.file` would then be in no file.
        if let Err(e) = std::fs::rename(&tmp, &self.path).and_then(|()| sync_directory(&self.path)) {
            self.broken = true;
            return Err(Error::Io(e));
        }
        match OpenOptions::new().append(true).open(&self.path) {
            Ok(file) => {
                self.file = file;
                self.entries.retain(|e| e.state != State::Done);
                Ok(())
            }
            Err(e) => {
                self.broken = true;
                Err(Error::Io(e))
            }
        }
    }

    /// The entry of a job `take` handed out and not yet resolved.
    fn taken(&self, id: u64) -> Result<usize, Error> {
        match find(&self.entries, id) {
            Some(index) if self.entries[index].state == State::InFlight => Ok(index),
            _ => Err(Error::NoJob),
        }
    }

    /// Writes one record and fsyncs the file. On an I/O error the queue is
    /// broken — the file may end in a torn record — so further calls fail
    /// until the queue is dropped and reopened.
    fn append(&mut self, body: &[u8]) -> Result<(), Error> {
        let bytes = record(body);
        let result = match self.file.write_all(&bytes) {
            Ok(()) => self.file.sync_all(),
            Err(e) => Err(e),
        };
        match result {
            Ok(()) => Ok(()),
            Err(e) => {
                self.broken = true;
                Err(Error::Io(e))
            }
        }
    }
}

impl Drop for Durable {
    fn drop(&mut self) {
        // Said out loud: closing the handle alone may release it late.
        let _ = self.lock.unlock();
    }
}

/// Options that make a new file for its owner alone; one that is there keeps its permissions.
fn private() -> OpenOptions {
    #[cfg_attr(not(unix), allow(unused_mut))]
    let mut options = OpenOptions::new();
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options
}

/// Makes an empty file at `path`, for its owner alone, or empties the one that an interrupted compaction left
/// there. Anything else in its place is removed first: a link would lead the writes to another file, and so would
/// a second name of one.
fn create_beside(path: &Path) -> std::io::Result<File> {
    if std::fs::symlink_metadata(path).is_ok_and(|there| !is_plain(&there)) {
        std::fs::remove_file(path)?;
    }
    private().write(true).create(true).truncate(true).open(path)
}

/// Whether this is a file with one name.
fn is_plain(there: &std::fs::Metadata) -> bool {
    #[cfg(unix)]
    if std::os::unix::fs::MetadataExt::nlink(there) != 1 {
        return false;
    }
    there.is_file()
}

/// `path` with `suffix` appended to its file name.
fn with_suffix(path: &Path, suffix: &str) -> PathBuf {
    let mut name = path.as_os_str().to_os_string();
    name.push(suffix);
    PathBuf::from(name)
}

/// Makes the creation or renaming of `path` durable. Only Unix can open a
/// directory to do that.
fn sync_directory(path: &Path) -> std::io::Result<()> {
    if cfg!(unix) {
        let directory = path.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or(Path::new("."));
        File::open(directory)?.sync_all()?;
    }
    Ok(())
}

/// The index of the entry with `id`, the entries being in id order.
fn find(entries: &[Entry], id: u64) -> Option<usize> {
    entries.binary_search_by_key(&id, |e| e.job.id).ok()
}

/// Reads until `buf` is full or the file ends; returns how many bytes were
/// read.
fn read_up_to(file: &mut File, buf: &mut [u8]) -> Result<usize, Error> {
    let mut done = 0;
    while done < buf.len() {
        match file.read(&mut buf[done..]) {
            Ok(0) => break,
            Ok(n) => done += n,
            Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
            Err(e) => return Err(Error::Io(e)),
        }
    }
    Ok(done)
}

/// FNV-1a 32 over the length's bytes and the body.
fn checksum_of(len: &[u8], body: &[u8]) -> u32 {
    let mut hash = 2_166_136_261u32;
    for &b in len.iter().chain(body.iter()) {
        hash ^= b as u32;
        hash = hash.wrapping_mul(16_777_619);
    }
    hash
}

/// The body of an enqueue record for `job`.
fn enqueue_body(job: &Job) -> Vec<u8> {
    let mut body = Vec::with_capacity(17 + job.kind.len() + job.payload.len());
    body.push(1);
    body.extend_from_slice(&job.id.to_le_bytes());
    body.extend_from_slice(&job.max_attempts.to_le_bytes());
    body.extend_from_slice(&(job.kind.len() as u32).to_le_bytes());
    body.extend_from_slice(job.kind.as_bytes());
    body.extend_from_slice(&job.payload);
    body
}

/// The body of a done (tag 2), failed (tag 3), next id (tag 4) or forget
/// (tag 5) record.
fn mark_body(tag: u8, id: u64) -> Vec<u8> {
    let mut body = Vec::with_capacity(9);
    body.push(tag);
    body.extend_from_slice(&id.to_le_bytes());
    body
}

/// The bytes of one record: its length, its checksum and its body.
fn record(body: &[u8]) -> Vec<u8> {
    let len = (body.len() as u32).to_le_bytes();
    let mut out = Vec::with_capacity(12 + body.len());
    out.extend_from_slice(&len);
    out.extend_from_slice(&len.map(|b| !b));
    out.extend_from_slice(&checksum_of(&len, body).to_le_bytes());
    out.extend_from_slice(body);
    out
}

/// The error for a call on a queue whose previous append failed.
fn broken_error() -> Error {
    Error::Io(std::io::Error::other("the queue is broken after an I/O error; drop it and reopen the path"))
}

/// Applies one record body to the replayed state.
fn apply(entries: &mut Vec<Entry>, last_id: &mut u64, body: &[u8]) -> Result<(), Error> {
    match body[0] {
        1 => {
            if body.len() < 17 {
                return Err(Error::Corrupt);
            }
            let id = u64::from_le_bytes([body[1], body[2], body[3], body[4], body[5], body[6], body[7], body[8]]);
            let max_attempts = u32::from_le_bytes([body[9], body[10], body[11], body[12]]);
            let kind_len = u32::from_le_bytes([body[13], body[14], body[15], body[16]]) as usize;
            if max_attempts == 0 || kind_len > MAX_KIND {
                return Err(Error::Corrupt);
            }
            if 17 + kind_len > body.len() {
                return Err(Error::Corrupt);
            }
            let kind = std::str::from_utf8(&body[17..17 + kind_len]).map_err(|_| Error::Corrupt)?.to_string();
            let payload = body[17 + kind_len..].to_vec();
            if payload.len() > MAX_PAYLOAD || id <= *last_id || id == u64::MAX {
                return Err(Error::Corrupt);
            }
            *last_id = id;
            entries.push(Entry {
                job: Job { id, kind, payload, max_attempts, failed: 0 },
                state: State::Pending,
            });
            Ok(())
        }
        2 | 3 => {
            if body.len() != 9 {
                return Err(Error::Corrupt);
            }
            let id = u64::from_le_bytes([body[1], body[2], body[3], body[4], body[5], body[6], body[7], body[8]]);
            let index = find(entries, id).ok_or(Error::Corrupt)?;
            let entry = &mut entries[index];
            if entry.state != State::Pending {
                return Err(Error::Corrupt);
            }
            if body[0] == 2 {
                entry.finish();
            } else {
                entry.job.failed += 1;
                if entry.job.failed == entry.job.max_attempts {
                    entry.state = State::Dead;
                }
            }
            Ok(())
        }
        4 => {
            if body.len() != 9 {
                return Err(Error::Corrupt);
            }
            let next_id = u64::from_le_bytes([body[1], body[2], body[3], body[4], body[5], body[6], body[7], body[8]]);
            if next_id <= *last_id || next_id == u64::MAX {
                return Err(Error::Corrupt);
            }
            *last_id = next_id - 1;
            Ok(())
        }
        5 => {
            if body.len() != 9 {
                return Err(Error::Corrupt);
            }
            let id = u64::from_le_bytes([body[1], body[2], body[3], body[4], body[5], body[6], body[7], body[8]]);
            match find(entries, id) {
                Some(index) if entries[index].state == State::Dead => {
                    entries.remove(index);
                    Ok(())
                }
                _ => Err(Error::Corrupt),
            }
        }
        _ => Err(Error::Corrupt),
    }
}

/// Whether all the rest of the file is zeros, as in a file that grew in a crash
/// before its data was written. The tail may be any length: it is read in
/// pieces.
fn only_zeros_left(file: &mut File) -> Result<bool, Error> {
    let mut piece = [0u8; 8192];
    loop {
        let read = read_up_to(file, &mut piece)?;
        if piece[..read].iter().any(|&b| b != 0) {
            return Ok(false);
        }
        if read < piece.len() {
            return Ok(true);
        }
    }
}

/// The length in a record's header, if it matches its complement and a record
/// can have it.
fn length_in(header: &[u8]) -> Option<usize> {
    let len = [header[0], header[1], header[2], header[3]];
    let body_len = u32::from_le_bytes(len) as usize;
    (header[4..8] == len.map(|b| !b) && body_len > 0 && body_len <= MAX_BODY).then_some(body_len)
}

/// Whether a crash may have left this of a good length: a byte that does not
/// match its complement is zero, or the complement is.
fn length_is_torn(header: &[u8]) -> bool {
    let matches = |i: usize| header[i + 4] == !header[i];
    (0..4).all(|i| matches(i) || header[i] == 0 || header[i + 4] == 0) && !(0..4).all(matches)
}

/// Whether a whole record starts anywhere in `bytes`.
fn holds_a_record(bytes: &[u8]) -> bool {
    bytes.windows(12).enumerate().any(|(at, header)| {
        length_in(header).is_some_and(|body_len| {
            let body = &bytes[at + 12..];
            body.len() >= body_len && header[8..] == checksum_of(&header[..4], &body[..body_len]).to_le_bytes()
        })
    })
}

/// Whether the record with this header, whose length is no good, is the last
/// one and torn. Its length can't say where it ends, so what is left has to fit
/// in one record and to hold no whole one. A payload that holds the bytes of a
/// whole record makes the answer no, for they may be a record that was synced.
fn is_torn_tail(file: &mut File, header: &[u8]) -> Result<bool, Error> {
    let mut rest = vec![0u8; MAX_BODY + 1];
    let read = read_up_to(file, &mut rest)?;
    rest.truncate(read);
    if header.iter().chain(&rest).all(|&b| b == 0) {
        return only_zeros_left(file);
    }
    Ok(length_is_torn(header) && rest.len() <= MAX_BODY && !holds_a_record(&rest))
}

/// Replays the file: the entries in id order, the next id and how many bytes
/// the complete records take. A torn last record is left out of that count;
/// damage before it is `Error::Corrupt`.
fn replay(file: &mut File) -> Result<(Vec<Entry>, u64, u64), Error> {
    let mut entries: Vec<Entry> = Vec::new();
    let mut last_id = 0u64;
    let mut kept = 0u64;
    loop {
        let mut header = [0u8; 12];
        if read_up_to(file, &mut header)? < header.len() {
            // A clean end of file, or a torn header of the last record.
            return Ok((entries, last_id + 1, kept));
        }
        let Some(body_len) = length_in(&header) else {
            if is_torn_tail(file, &header)? {
                return Ok((entries, last_id + 1, kept));
            }
            return Err(Error::Corrupt);
        };
        let mut body = vec![0u8; body_len];
        if read_up_to(file, &mut body)? < body_len {
            // A torn body of the last record.
            return Ok((entries, last_id + 1, kept));
        }
        if header[8..] != checksum_of(&header[..4], &body).to_le_bytes() {
            if read_up_to(file, &mut [0])? == 0 {
                // It ends where the file does: the last record, torn inside.
                return Ok((entries, last_id + 1, kept));
            }
            return Err(Error::Corrupt);
        }
        apply(&mut entries, &mut last_id, &body)?;
        kept += (header.len() + body_len) as u64;
    }
}
