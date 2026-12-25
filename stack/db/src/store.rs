// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! `Database`: one file on the disk, read whole when it opens and written
//! whole when a change commits. The only I/O of the crate.
//!
//! A commit writes the new file next to the old one, flushes it to the
//! disk, and renames it over the old one, so after a crash the file is the
//! old one or the new one, never a mix. When `execute` returns `Ok` the change
//! is durable; on Windows, which can't flush a folder, a power cut may still
//! bring back the file from before it. An error that says that the change may
//! not be durable came after the rename: the file has the change, this
//! `Database` doesn't. The `Database` remembers that (`unsettled`), and until
//! a write has gone through whole, every COMMIT, every statement outside BEGIN
//! that changes something, and every ROLLBACK writes its tables, even if they
//! are the ones that it holds already. So none of these three answers `Ok`
//! while the file holds something else. SELECT, BEGIN and the statements
//! inside a transaction still do: they speak of what this `Database` holds.
//! The mark is gone with the `Database`. One that opens the file afterwards
//! takes what is there, and `open` flushes no folder, so a power cut may
//! still take back what it shows.
//!
//! Outside BEGIN each statement that changes something commits on its own;
//! inside, COMMIT writes them all at once and ROLLBACK forgets them. Dropping
//! the `Database` forgets them too, unless a COMMIT has put them into the file
//! and could not make them durable: only ROLLBACK takes them out again then.
//!
//! A new database file is for its owner alone (mode 0600 on Unix). A commit
//! gives the new file the permissions of the old one, so they can be
//! widened or narrowed with `chmod` and stay that way.
//!
//! One process at a time: two that open the same file each keep their own
//! copy, and the last commit wins.

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};

use crate::engine::{self, Output, Tables};
use crate::file;
use crate::parse::{self, Statement};
use crate::value::Value;

/// A database file, open.
#[derive(Debug)]
pub struct Database {
    path: PathBuf,
    /// The tables as committed.
    tables: Tables,
    /// The tables of the open transaction, after BEGIN.
    working: Option<Tables>,
    /// Whether the file may hold other tables than `tables`: the last write
    /// failed at its rename or after it, so the file may have the new tables,
    /// and this handle has the old ones. Until a write has gone through whole, a
    /// commit or a rollback writes even when nothing changed in memory.
    unsettled: bool,
}

/// Makes an empty file at `path`, for its owner alone, or empties the one that a crash left there. Anything else
/// in its place is removed first: a link would lead the writes to another file, and so would a second name of one.
fn create_private(path: &Path) -> std::io::Result<fs::File> {
    if fs::symlink_metadata(path).is_ok_and(|there| !is_plain(&there)) {
        fs::remove_file(path)?;
    }
    let mut options = fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

/// Whether this is a file with one name.
fn is_plain(there: &fs::Metadata) -> bool {
    #[cfg(unix)]
    if std::os::unix::fs::MetadataExt::nlink(there) != 1 {
        return false;
    }
    there.is_file()
}

impl Database {
    /// Opens the file at `path`, or a new empty database when there is no
    /// file yet (nothing is written until the first commit). A file that
    /// can't be read whole is refused.
    pub fn open(path: &Path) -> Result<Database, String> {
        let tables = match fs::read(path) {
            Ok(bytes) => file::decode(&bytes).map_err(|e| format!("{}: {e}", path.display()))?,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Tables::new(),
            Err(e) => return Err(format!("{}: {e}", path.display())),
        };
        Ok(Database { path: path.to_path_buf(), tables, working: None, unsettled: false })
    }

    /// Whether a transaction is open.
    pub fn in_transaction(&self) -> bool {
        self.working.is_some()
    }

    /// Runs one statement with `params` for its `?`, in order; there must
    /// be exactly as many as it has.
    pub fn execute(&mut self, sql: &str, params: &[Value]) -> Result<Output, String> {
        let (statement, wanted) = parse::parse(sql)?;
        if params.len() != wanted {
            return Err(format!("the statement has {wanted} parameters, {} were given", params.len()));
        }
        match statement {
            Statement::Begin => {
                if self.working.is_some() {
                    return Err("a transaction is open already".into());
                }
                self.working = Some(self.tables.clone());
                Ok(Output::default())
            }
            Statement::Commit => {
                let working = self.working.take().ok_or("no transaction is open")?;
                if working != self.tables || self.unsettled {
                    if let Err(e) = Self::save(&self.path, &working, &mut self.unsettled) {
                        self.working = Some(working);
                        return Err(e);
                    }
                    self.tables = working;
                }
                Ok(Output::default())
            }
            Statement::Rollback => {
                self.working.take().ok_or("no transaction is open")?;
                // The changes are forgotten in any case, so that a caller who
                // ignores an error doesn't find itself inside the transaction.
                if self.unsettled {
                    Self::save(&self.path, &self.tables, &mut self.unsettled).map_err(|e| {
                        format!("{e}; the transaction is rolled back, but the file may still hold its changes until a write goes through")
                    })?;
                }
                Ok(Output::default())
            }
            statement => {
                if let Some(working) = self.working.as_mut() {
                    return engine::run(working, &statement, params);
                }
                if !engine::writes(&statement) {
                    return engine::run(&mut self.tables.clone(), &statement, params);
                }
                let mut next = self.tables.clone();
                let output = engine::run(&mut next, &statement, params)?;
                if next != self.tables || self.unsettled {
                    Self::save(&self.path, &next, &mut self.unsettled)?;
                    self.tables = next;
                }
                Ok(output)
            }
        }
    }

    /// Writes the tables to the file at `path`. `Ok` means durable: they are there
    /// after any later crash, as far as the disk keeps what it has flushed. An error
    /// before the rename leaves the old file. An error after it means: not known
    /// to be durable, old or new. The new file is in place then, and after a
    /// crash it is that one or the old one, whole. An error of the rename itself
    /// leaves the old file, but for EIO, which POSIX lets come after the change.
    ///
    /// `unsettled` is true from the rename to the end of the flush of the folder,
    /// and so after an error in between. It stays true after an error before the
    /// rename, if it was true: the file is still not the one that the handle has.
    ///
    /// Windows has no flush of a folder. There `Ok` means that the new file is
    /// flushed and in place, and a power cut may still bring the old one back.
    fn save(path: &Path, tables: &Tables, unsettled: &mut bool) -> Result<(), String> {
        let shown = |e: std::io::Error| format!("{}: {e}", path.display());
        let mut partial = path.to_path_buf().into_os_string();
        partial.push(".partial");
        let partial = PathBuf::from(partial);
        let mut out = create_private(&partial).map_err(shown)?;
        match fs::metadata(path) {
            Ok(old) => out.set_permissions(old.permissions()).map_err(shown)?,
            // What a crash left may have been made for others too.
            #[cfg(unix)]
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {
                out.set_permissions(std::os::unix::fs::PermissionsExt::from_mode(0o600)).map_err(shown)?;
            }
            #[cfg(not(unix))]
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            Err(e) => return Err(shown(e)),
        }
        out.write_all(&file::encode(tables)).map_err(shown)?;
        out.sync_all().map_err(shown)?;
        drop(out);
        *unsettled = true;
        fs::rename(&partial, path).map_err(shown)?;
        // Make the rename itself durable. Only Unix can open a folder to do that.
        if cfg!(unix) {
            fs::File::open(folder_of(path))
                .and_then(|folder| folder.sync_all())
                .map_err(|e| format!("{} (the change may not be durable)", shown(e)))?;
        }
        *unsettled = false;
        Ok(())
    }
}

/// The folder that holds `path`.
pub(crate) fn folder_of(path: &Path) -> &Path {
    path.parent().filter(|p| !p.as_os_str().is_empty()).unwrap_or(Path::new("."))
}
