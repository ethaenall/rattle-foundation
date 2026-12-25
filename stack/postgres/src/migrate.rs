//! Schema migrations for `stack/postgres`.
//!
//! Owns: the migration list, the `schema_migrations` bookkeeping table, the
//! advisory lock that keeps two processes from migrating at once, the
//! checks that refuse a changed or unknown migration, and the one that
//! refuses a bookkeeping table of another role. Its tests are in
//! `migrate_tests.rs`, and `stack/migrate` has one against a real server.

use crate::error::Error;
use crate::message::TxStatus;
use crate::Connection;
use crypto::sha256;

/// One migration: a version number, a name and the SQL to run.
///
/// The SQL is one statement, run as written with no values bound to it.
/// The record of the migration travels beside its SQL in `Bind`, as
/// `$1`, `$2`, ... There is no function that builds SQL from values.
pub struct Migration<'a> {
    /// The version number. Versions in the list must be strictly increasing.
    pub version: i64,
    /// A short name for the migration, stored with its record.
    pub name: &'a str,
    /// The SQL to run, as one statement.
    pub sql: &'a str,
}

/// The key of the advisory lock. Two processes that migrate the same
/// database must use the same key; a different application on the same
/// database needs a different one.
pub(crate) const LOCK_KEY: i64 = 0x4F70_656E_5261_7474; // "OpenRatt"

/// Hex-encodes bytes in lower case, two digits per byte.
fn hex_lower(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// The SHA-256 of a migration's SQL, as hex text.
pub(crate) fn sql_hash(sql: &str) -> String {
    // The same file checked out with Windows line ends is the same migration.
    hex_lower(&sha256(sql.replace("\r\n", "\n").as_bytes()))
}

/// Checks the list itself: a name and SQL for each, versions strictly
/// increasing. Pure: no I/O.
fn check_list(migrations: &[Migration]) -> Result<(), Error> {
    let mut previous = None;
    for m in migrations {
        if m.name.is_empty() {
            return Err(Error::BadRequest("a migration has an empty name"));
        }
        if m.sql.is_empty() {
            return Err(Error::BadRequest("a migration has empty SQL"));
        }
        if let Some(p) = previous {
            if m.version <= p {
                return Err(Error::BadRequest("migration versions are duplicated or out of order"));
            }
        }
        previous = Some(m.version);
    }
    Ok(())
}

/// The table that a name stands for on a connection: its full name, and what is wrong with it.
///
/// Every function is named with its schema, and every comparison is between two values of one type, so that
/// nothing which another role made in a schema of the `search_path` is a better match.
const TABLE_AND_FAULT: &str = "WITH trusted AS (
  SELECT r.oid FROM pg_catalog.pg_roles r
  WHERE r.rolsuper OR r.rolname = current_user
     OR r.oid = (SELECT d.datdba FROM pg_catalog.pg_database d WHERE d.datname = pg_catalog.current_database())
)
SELECT pg_catalog.format('%I.%I', n.nspname, c.relname),
  CASE
    WHEN c.relkind <> 'r' THEN 'is not a plain table'
    WHEN c.relowner NOT IN (SELECT oid FROM trusted)
      THEN pg_catalog.format('belongs to the role %I', pg_catalog.pg_get_userbyid(c.relowner))
    WHEN EXISTS (
      SELECT 1 FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_proc p ON p.oid = t.tgfoid
      WHERE t.tgrelid = c.oid AND NOT t.tgisinternal
        AND (t.tgqual IS NOT NULL OR p.proowner NOT IN (SELECT oid FROM trusted))
    ) THEN 'has a trigger that can run the code of another role'
  END
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
WHERE c.oid = pg_catalog.to_regclass($1)::pg_catalog.oid";

/// The full name (`public.jobs`) of the table that `name` stands for on this connection, or `None` if there is
/// none. For a table whose rows the caller will believe, or that it writes with the rights of an administrator.
///
/// Refused with `Error::Untrusted`, since a role that may create tables in a schema of the `search_path` can make
/// the table before its rightful owner does (`CREATE TABLE IF NOT EXISTS` then takes it as it is), and could fill
/// it, or have its own code run by whoever writes to it:
///
/// - a table whose owner is not the role of this connection, the owner of the database or a superuser;
/// - a table with a trigger that calls the function of any other role, or that has a `WHEN` (it may call one);
/// - what is not a plain table: a view, for one, calls functions when it is read.
///
/// To be a member of the owner is not enough. The other members can act as the owner too, a superuser counts as a
/// member of every role, and since PostgreSQL 16 whoever creates a role is made a member of it: their code would run
/// with the rights of this connection. After `SET ROLE` to the owner it has the owner's rights and no more, and the
/// table is this role's own.
///
/// Rules, defaults and policies are the owner's alone to make. Rows are not looked at: a role that was granted
/// `INSERT` can write them.
pub fn trusted_table(conn: &mut Connection, name: &str) -> Result<Option<String>, Error> {
    let rows = conn.query(TABLE_AND_FAULT, &[&name])?;
    let Some(row) = rows.get(0) else { return Ok(None) };
    let table = row.get_text(0)?.ok_or(Error::BadValue("a table without a name"))?;
    match row.get_text(1)? {
        None => Ok(Some(table.to_string())),
        Some(fault) => Err(Error::Untrusted(format!(
            "the table {table} {fault}, and only one of this role, the owner of the database or a superuser is \
             trusted. Look at what it holds, then migrate as its owner (SET ROLE), make it yours \
             (ALTER TABLE ... OWNER TO), or drop it"
        ))),
    }
}

/// `trusted_table` for one that is about to be written, inside a transaction: from here to the end of the
/// transaction nobody can give it a trigger. An error if there is no such table.
pub fn lock_trusted_table(conn: &mut Connection, name: &str) -> Result<String, Error> {
    let missing = Error::BadRequest("the table is gone");
    let Some(table) = trusted_table(conn, name)? else { return Err(missing) };
    // (`CREATE TRIGGER` waits for this lock, and an `INSERT` takes the same.)
    conn.execute(&format!("LOCK TABLE {table} IN ROW EXCLUSIVE MODE"), &[])?;
    trusted_table(conn, &table)?.ok_or(missing)
}

/// Applies the migrations that are not yet applied.
///
/// The list must have strictly increasing versions. Each migration and its
/// record in the `schema_migrations` table run in one transaction. An
/// advisory lock keeps two processes from migrating at once and is always
/// released: explicitly when the connection is usable, and by the session
/// ending otherwise.
///
/// Refuses to run when the connection is already inside a transaction, when
/// the list is not well formed, when an applied migration's SQL text
/// changed, when the database has a version the list lacks, when a
/// version that was not applied is older than one that was, or when the
/// `schema_migrations` table is not to be trusted (`trusted_table`).
///
/// Returns the versions that were applied, in order.
pub fn migrate(conn: &mut Connection, migrations: &[Migration]) -> Result<Vec<i64>, Error> {
    if conn.tx_status() != TxStatus::Idle {
        return Err(Error::BadRequest("migrations cannot run inside a transaction"));
    }
    check_list(migrations)?;
    let lock_key: i64 = LOCK_KEY;
    conn.execute("SELECT pg_catalog.pg_advisory_lock($1::pg_catalog.int8)", &[&lock_key])?;
    let result = migrate_locked(conn, migrations);
    if conn.is_usable() {
        let _ = conn.execute("SELECT pg_catalog.pg_advisory_unlock($1::pg_catalog.int8)", &[&lock_key]);
    }
    result
}

fn migrate_locked(conn: &mut Connection, migrations: &[Migration]) -> Result<Vec<i64>, Error> {
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations (version BIGINT PRIMARY KEY, name TEXT NOT NULL, sql_sha256 TEXT NOT NULL)",
        &[],
    )?;
    // Before a row is read. By its full name from here on, whatever a migration does to the `search_path`.
    let table = trusted_table(conn, "schema_migrations")?.ok_or(Error::BadRequest("the table schema_migrations is not on the search_path"))?;
    let rows = conn.query(&format!("SELECT version, name, sql_sha256 FROM {table} ORDER BY version"), &[])?;
    let mut applied: Vec<i64> = Vec::new();
    for row in &rows {
        let version = row.get_i64(0)?.ok_or(Error::BadValue("a migration version is NULL"))?;
        let hash = row.get_text(2)?.ok_or(Error::BadValue("a migration hash is NULL"))?;
        let Some(m) = migrations.iter().find(|m| m.version == version) else {
            return Err(Error::BadRequest("the database has a migration version the list lacks"));
        };
        if sql_hash(m.sql) != hash {
            return Err(Error::BadRequest("an applied migration's SQL text changed"));
        }
        applied.push(version);
    }
    // A version added below one already applied would run after it, on a
    // schema it was not written for: refused before anything runs.
    let newest = applied.last().copied();
    if migrations.iter().any(|m| Some(m.version) < newest && !applied.contains(&m.version)) {
        return Err(Error::BadRequest("a migration is older than one already applied, and was not applied"));
    }
    let mut done = Vec::new();
    for m in migrations {
        if applied.contains(&m.version) {
            continue;
        }
        let mut tx = conn.transaction()?;
        tx.execute(m.sql, &[])?;
        lock_trusted_table(tx.conn, &table)?;
        tx.execute(
            &format!("INSERT INTO {table} (version, name, sql_sha256) VALUES ($1, $2, $3)"),
            &[&m.version, &m.name, &sql_hash(m.sql)],
        )?;
        tx.commit()?;
        done.push(m.version);
    }
    Ok(done)
}
