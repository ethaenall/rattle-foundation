# postgres

A blocking PostgreSQL client for the Rattle back end, on `std::net`. It connects, signs in with SCRAM-SHA-256, runs statements through the extended query protocol, copies data in and out in text format, listens on channels and delivers their notifications (`LISTEN`/`NOTIFY`), and ends the session in order. Every decision lives in pure modules with no I/O (`message`, `frontend`, `scram`, `login`, `exchange`, `copy`, `row`, `param`, `value`, `reuse`, `upgrade`, `notify`), so they can be proved; what remains in `lib.rs` is a small amount of trusted I/O (the socket, the deadlines, the system's random bytes on Unix).

**TLS is on only when you ask for it** (`Config::tls`, below). Without it everything, the password proof included, crosses the network readable, so use that on a private network, never across the internet. A server that asks for a clear-text or an MD5 password is refused with an error that says why, and the password is never sent.

```rust
use postgres::{Config, Connection, Options};

let config = Config::new("10.0.0.7", 5432, "app").password(&secret).database("shop");
let mut db = Connection::connect(&config, &Options::default())?;

// Values go beside the SQL, never into it.
let rows = db.query("SELECT id, name FROM users WHERE name = $1 AND age > $2::int", &[&name, &18])?;
for row in &rows {
    println!("{:?} {:?}", row.get_i64(0)?, row.get_text(1)?);   // None is SQL NULL
}

let mut tx = db.transaction()?;          // dropped without commit: ROLLBACK
tx.execute("UPDATE accounts SET balance = balance - $1 WHERE id = $2", &[&50, &1])?;
tx.execute("UPDATE accounts SET balance = balance + $1 WHERE id = $2", &[&50, &2])?;
tx.commit()?;
db.close()?;
```

| Part | What it does |
|---|---|
| `Connection::connect` | Start-up (protocol 3.0, `client_encoding=UTF8`), then sign in. One deadline, `connect_timeout`, covers connecting and signing in |
| `query`, `execute` | `Parse`, `Bind`, `Describe`, `Execute`, `Sync` in one write. The SQL is one statement with `$1`, `$2`, ...; the values are sent in `Bind`, each with its own length, in text format. A raw `LISTEN` or `UNLISTEN` is refused here — use `listen` and `unlisten`, so the pool can tell a connection that listens. There is no function that builds SQL from values, and a NUL byte in the SQL is refused. `execute` returns the count from the command tag |
| `ToParam` | Strings, `bool`, the integer types, `f64`, `Bytea`, `Date`, `TimestampTz`, `Vec<T>` (a one-dimensional array), `&T` and `Option<T>` (`None` is NULL). A bare NULL has no type for the server to guess: write `$1::int` |
| `Rows`, `Row` | Columns (name and type OID), rows, the command tag. `Row::get` gives `Option<&[u8]>` (`None` is NULL), `get_text`, `get_i32`, `get_i64` and `get_bool` read it and say `BadValue` when it does not fit; `value` adds `get_f64`, `get_bytea`, `get_date`, `get_timestamptz` and `get_array` |
| `transaction` | `BEGIN`, and a guard that `ROLLBACK`s when dropped. `commit` says `RolledBack` when the transaction had failed and the server rolled it back instead. One inside another is refused |
| `Config::tls`, `Tls` | TLS 1.3 with the certificate checked. See "TLS" below |
| `copy_from_stdin`, `copy_to_stdout` | `COPY ... FROM STDIN` and `COPY ... TO STDOUT` in text format (chapter 55 of the protocol docs; see [COPY](#copy)) |
| `CopyIn` | The guard of a `COPY FROM STDIN`: `write` sends `CopyData`, `finish` sends `CopyDone` and gives the count from the `COPY n` tag, `fail` aborts with `CopyFail`. Dropping it without either aborts it too |
| `CopyOut` | The data of a `COPY TO STDOUT` and its command tag; `rows_affected` reads the count |
| `listen`, `unlisten`, `notify` | `LISTEN "channel"`, `UNLISTEN "channel"`, `NOTIFY "channel", E'payload'`. Channel names are quoted as identifiers (`"` doubled), payloads as escape string literals (`E'...'` with each `\` and each `'` doubled), so the payload is delivered exactly whether or not standard conforming strings are on; a NUL, an empty name or a name over 63 bytes is refused. `listen` and `unlisten` are refused with `BadRequest` while a transaction is open, because PostgreSQL applies them at commit and a rollback could make the record of what the session listens on wrong; a server error on `listen` means the channel is not recorded as listened |
| `next_notification` | Waits at most the given `Duration` for the next notification, oldest first; queued ones are returned without reading the socket. Says `Ok(None)` when the time is up between two messages — the connection stays usable, and the decoder keeps the bytes of a message that has only partly arrived. After a non-fatal server error the connection is read on to `ReadyForQuery` before the error is returned; a timeout during that read leaves the connection unusable |
| `is_listening`, `pending_notifications` | Whether the session has an active `LISTEN` channel, and how many notifications are waiting |
| `migrate` | Schema migrations: an ordered list of (version, name, SQL) from the caller, a `schema_migrations` table recording each applied one with the SHA-256 of its SQL, one transaction per migration and its record, and an advisory lock so two processes do not migrate at once (see below) |
| `close` | `Terminate`; a dropped connection sends it too |
| `Pool` | Connections kept for reuse, with a size limit and a wait limit (see below) |
| `Error` | `Connect`, `Timeout`, `Io`, `Protocol`, `NoTls`, `Tls`, `TooLarge`, `Unsupported`, `Auth`, `Server` (with the SQLSTATE, message, detail, hint and position), `BadRequest`, `Untrusted` (`migrate`, `trusted_table` or `lock_trusted_table` refused a table; see [Schema migrations](#schema-migrations)), `NoColumn`, `BadValue`, `RolledBack`, `Unusable` |

## TLS

```rust
use postgres::{Config, Roots};

let mut roots = Roots::new();
roots.add_der(&std::fs::read("root.der")?)?;            // the CA that signed the server's certificate
let config = Config::new("db.example.com", 5432, "app").password(&secret).tls(std::sync::Arc::new(roots));
```

`postgres::roots::from_pem(text)` reads the roots from the text of a PEM file, as libpq reads `sslrootcert`. This is libpq's **`sslmode=verify-full`** and nothing weaker. The server's certificate chain must lead to one of the roots you give (`sslrootcert`) and be valid now, and the certificate must be for the host name (or address) in `Config::host`, or for `Tls::server_name` when the name to check is not the one to connect to. A refusal, a server that does not do TLS, or a bad certificate is an error **before the start-up message, the password or any statement is sent**; the client never goes on in plain text.

- **There is no default set of roots** (the system's store is not read) and no setting that skips a check. An empty `Roots` trusts nothing. `sslmode=require` and `prefer` (encrypt, but talk to anyone) and `verify-ca` (no name check) are left out on purpose: they would give the feeling of safety without the thing that matters, that the server is the one you meant.
- **`SSLRequest`** is the way in by default: eight bytes, then one byte back. Only `S` goes on. `N`, an `ErrorResponse`, another byte and a closed connection are all errors (`Error::NoTls` for the first two). The server's own text is never read, because it has not proved who it is.
- **Bytes after the `S` are refused** (CVE-2021-23214: someone on the path adds bytes to the `S` so that they are read later as if they were part of the secure channel). The answer is read one byte at a time, and the socket is looked at straight afterwards: if anything is already waiting, the connection ends with a `Protocol` error and no `ClientHello` is sent. After the handshake the protocol decoder starts empty, so nothing from before the handshake can reach it.
- **`Tls::direct`** is `sslnegotiation=direct` (PostgreSQL 17 and later): no `SSLRequest`, the handshake starts at once, and the server has to pick the ALPN name `postgresql` or the connection is refused. (The name is also offered with `SSLRequest`, where it is not required, as libpq does.)
- The secure channel is `tls::stream::TlsStream`: TLS 1.3 with ChaCha20-Poly1305 or AES-128-GCM, and X25519MLKEM768, X25519 or P-256 key exchange (the client offers all three and a share of each, so the hybrid protects recorded traffic against a later quantum computer where the server takes it, certificates staying classical, and a server with only P-256, such as PostgreSQL before 18, is reached); A server that allows only `TLS_AES_256_GCM_SHA384` cannot be reached. An end of the connection without the server's `close_notify` is an error (`Error::Tls(Truncated)`), so a cut answer cannot look like a whole one. The statement deadline reaches the socket as it does for plain text. A dropped connection sends `Terminate` and then `close_notify`.
- `Options::connect_timeout` counts the handshake too. The system clock is read once for each handshake, for the validity of the certificates.

## A hosted database

A hosted PostgreSQL works if it speaks TLS 1.3 and SCRAM-SHA-256 and its certificate leads to a root that you give. It was tried with Neon on 23 December 2026 (a new project, PostgreSQL 18.7): connect, query, a transaction, `COPY`, a `Pool`, `LISTEN`, `migrate` and the guide's app all worked on the direct host, and all but `LISTEN` on the `-pooler` host. `stack/guide/neon-live.sh FILE` repeats this against your own project and prints a table without a secret. A first query, with the root that Neon's certificates end in (ISRG Root X2, SHA-256 of the DER `69729b8e...cb1470`, from `https://letsencrypt.org/certs/isrg-root-x2.pem`; check the fingerprint after the download):

```rust
use postgres::{roots, Config, Connection, Options};
use std::sync::Arc;

let roots = roots::from_pem(&std::fs::read_to_string("isrg-root-x2.pem")?)?;
let config = Config::new("ep-cool-darkness-123456.us-east-2.aws.neon.tech", 5432, "neondb_owner")
    .password(&std::env::var("PGPASSWORD")?).database("neondb").tls(Arc::new(roots));
let mut db = Connection::connect(&config, &Options::default())?;
let rows = db.query("SELECT version()", &[])?;
```

- `Config::host` is sent as the server name, which is how Neon picks the endpoint, and is checked against the certificate (ECDSA P-384 under Let's Encrypt). The client sends no `options`.
- Channel binding is not done. A connection string that says `channel_binding=require` has no place here: the guide's app refuses `PGCHANNELBINDING=require` in words, and Neon signed us in without it. The checked certificate is what protects the connection.
- The `-pooler` host is PgBouncer in transaction mode: `LISTEN`, session settings and the advisory lock of `migrate` are not meant to work there, so use the direct host for those; `query`, `transaction`, `copy_*` and `Pool` use the unnamed statement and worked.
- A database that scales to zero ends its idle sessions: the next statement on one fails, and the connection is `Unusable`. Open a new one (the guide's `Database` does after 30 idle seconds).
- Not done: the system's root store, `sslmode=require` and `verify-ca`, and `TLS_AES_256_GCM_SHA384` (a hello that offered ChaCha20-Poly1305 and AES-128-GCM was answered with ChaCha20-Poly1305).

## COPY

`COPY ... FROM STDIN` and `COPY ... TO STDOUT` in text format, as chapter 55 of the PostgreSQL protocol docs describes:

```rust
// Out: the whole copy comes back as text-format bytes and the tag.
let out = db.copy_to_stdout("COPY users TO STDOUT")?;
println!("{} rows", out.rows_affected().unwrap_or(0));

// In: a guard sends the data, ends the copy, or aborts it.
let mut copy = db.copy_from_stdin("COPY users FROM STDIN")?;
copy.write(&postgres::copy::text_row(&[Some("1"), Some("alice")]))?;
copy.write(b"2\tbob\n")?;
let n = copy.finish()?;                 // 2, from the `COPY 2` tag
// or copy.fail("the source ran out")?; // aborts with CopyFail
// dropping the guard without finish or fail aborts it too
```

- Only text format: a `CopyInResponse` or `CopyOutResponse` whose format codes are not all text is refused, and so is `COPY BOTH` (streaming replication). COPY statements take no parameters yet. `write` sends the bytes as they are, so **escaping is the caller's job**: a tab or a line feed left in a value would add a column or a row. `copy::text_row` writes one row with its values escaped and `None` as `\N`.
- Limits: each `CopyData` from the server is bounded by `max_message` as every message is; the whole `COPY TO STDOUT` is bounded by `max_result_bytes` and by `max_rows` (rows are counted by newline). A `CopyData` we send is framed with an Int32 length like every message to the server.
- An error in the middle of a copy — the server refusing a row in `FROM STDIN`, or failing while sending in `TO STDOUT` — is read on to `ReadyForQuery`, so the connection is usable again (a failed transaction stays failed until it is rolled back). `fail` aborts a `FROM STDIN` copy with `CopyFail`, and the connection stays usable too. Before each `write` of a `FROM STDIN` copy, what the server has already sent is read (a bounded amount), so an error in the middle stops the writes; the client then sends `CopyDone` to end copy-in mode (a server in copy-in mode discards further `CopyData` until `CopyDone` or `CopyFail` and only then sends `ReadyForQuery`, chapter 55).
- A COPY that arrives where this client does not expect one — started through `query` or `execute`, or in the wrong direction (`copy_from_stdin` on a `TO STDOUT` statement, and the reverse) — is refused and the connection becomes unusable: the server is mid-copy in a direction this client cannot finish.

## Text conversions

Beyond plain text, the `value` module converts `f64`, `bytea`, `date`,
`timestamptz` and one-dimensional arrays, as parameters (`ToParam`) and from
rows (the `Row` getters). The formats are PostgreSQL's own text output, so
what the client sends is what the server reads back and what it reads is what
the server wrote; malformed text is `Error::BadValue`, which leaves the
connection usable.

- `f64` (`float8`): Rust's own text form of the value, which reads back the
  same value but never uses exponent notation (a large value is written out
  in full decimal), with `NaN`, `Infinity` and `-Infinity` for the
  non-finite values. `row.get_f64(i)` reads it. Reading refuses text that
  overflows to an infinity (PostgreSQL's float8 input reports it out of
  range); only the spellings of an infinity itself read as one.
- `bytea`: the hex format, `\x` and two lowercase hex digits per byte (the
  server's default `bytea_output`); the escape format is refused. `Bytea` is
  the type; `row.get_bytea(i)` reads it.
- `date`: the ISO output `YYYY-MM-DD`, with ` BC` for a year before 1 AD and
  `infinity`/`-infinity`. The year stays in PostgreSQL's range, 4713 BC to
  5874897 AD, and the day must exist; `Date::new` checks both.
  `row.get_date(i)` reads it.
- `timestamptz`: `YYYY-MM-DD HH:MM:SS`, an optional fraction of one to six
  digits (the server removes trailing zeros) scaled to microseconds, then
  the UTC offset `+HH`, `+HH:MM` or `+HH:MM:SS` (`-` for west) — the civil
  time in the session's time zone with its offset (`+05:30` is 19800
  seconds) — plus `infinity`/`-infinity`. Only AD dates are read: a ` BC`
  value is refused, and the year stays in 1 to 294276 AD — the AD part of
  PostgreSQL's `timestamptz` range, which the docs give as 4713 BC to 294276
  AD (below `date`'s 5874897 AD). `TimestampTz` keeps the
  civil time and the offset as printed; `row.get_timestamptz(i)` reads it.
  `TimestampTz::from_unix_micros(i64)` builds the instant `micros`
  microseconds after 1970-01-01 00:00:00 UTC (offset zero, if in range), and
  `unix_micros()` gives them back (`None` for the infinities and for an
  instant past `i64::MAX` microseconds after 1970, which the top of
  PostgreSQL's range is); both use integer arithmetic only.
- Arrays: `{e1,e2,...}` (`{}` is empty), a NULL element is the unquoted word
  `NULL` in any letter case, and an element is double-quoted when it is empty,
  contains `{}`, `,`, `"`, `\` or white space, or is the word `NULL`; a
  backslash escapes the next character inside quotes and in unquoted
  elements alike. `Vec<T>` is a parameter for the scalar types `T` (each
  element's own text form, `None` a NULL element; a `Vec` of arrays is not a
  parameter) and `row.get_array::<T>(i)` reads a `Vec<Option<T>>` (the outer
  `None` is SQL NULL, each inner `None` a NULL element). Only one dimension:
  a nested `{` is refused, an empty unquoted element (`{a,}`, `{,}`) is
  refused (the server never writes one — it quotes an empty string as
  `""`), and the reader refuses an element type that is itself an array.

`Date` and `TimestampTz` keep their fields private (`DateDay` and `CivilTime`
have no public fields): a caller builds one only through the checked
constructor (`Date::new`, `TimestampTz::new`), and reads the fields through
getters (`year()`, `month()`, `day()`, and for `TimestampTz` also `hour()`,
`minute()`, `second()`, `microsecond()`, `offset_seconds()`), so a day that
does not exist or a year the server refuses cannot be constructed.

## A pool of connections

Each `Connection::connect` is a TCP connect and a SCRAM sign-in (PBKDF2, 4,096 rounds by default), so a server that opens one per request wastes most of its time there. `Pool` keeps connections and lends them out.

```rust
use postgres::{Pool, PoolOptions};

let pool = Pool::new(&config, &Options::default(), &PoolOptions { max_size: 8, ..PoolOptions::default() })?;
let handler_pool = pool.clone();            // cheap: clones share one pool

let mut db = handler_pool.get()?;           // waits at most checkout_timeout, then PoolError::Timeout
let rows = db.query("SELECT 1", &[])?;      // a PooledConnection is a Connection
drop(db);                                   // back to the pool
pool.close();
```

| Setting | Default | Meaning |
|---|---|---|
| `max_size` | 10 | Most connections open at once, in use and idle together. At least 1 |
| `checkout_timeout` | 30 s | How long `get` waits, a new sign-in included. Then `PoolError::Timeout { waited, max_size }` |
| `max_lifetime` | 30 min | A connection this old is closed when it is returned, or before it is handed out again. `None`: no limit |
| `max_idle_age` | 10 min | An idle connection this old is closed, not reused. `None`: no limit |

What it promises:

- A connection that saw an I/O error, a timeout, a protocol error or a fatal server error is closed when it is returned, never handed out again.
- A connection returned while it listens (`listen` without a matching `unlisten`; a raw `LISTEN` in `query` is refused, and `listen`/`unlisten` inside a transaction are refused too, so a rollback cannot make that record wrong) is closed, never handed to the next caller. Only `listen` is tracked: a `LISTEN` run from inside a `DO` block or a function is not seen. The pool drops the queued notifications of a connection it takes back.
- A connection that goes back to the pool is reset with `DISCARD ALL` first (one more round trip), so a setting, a role, a temporary table or an advisory lock of one caller is not there for the next; a connection that cannot be reset is closed.
- A connection returned inside a transaction, open or failed, is closed too. It is not repaired: ending the session makes the server roll the transaction back, and nothing is sent on a connection in an unknown state. Commit or roll back before you drop the guard.
- Old and long-idle connections are closed lazily, at the next `get` and at a return: there is no thread of its own, as in Go's `database/sql`. A quiet pool keeps its idle connections until the next `get` or `close`. A server that restarts leaves dead idle connections; the first statement on one fails with an error, the guard is dropped, and the next `get` opens a fresh one.
- `close` ends the idle sessions, wakes every waiting `get` with `PoolError::Closed`, and closes the connections in use as they are returned.
- Nothing is opened until the first `get`. A failed sign-in gives its place back.
- Waiting threads are not served in order of arrival. The count is per process: `max_size` times the number of processes must stay below PostgreSQL's `max_connections`.
- Bad settings (a size of 0, a time of zero) are an error from `Pool::new`, not a panic.

The module doc of `pool` cites the rules of r2d2, Go's `database/sql` and deadpool that these follow, and lists each property with its test. The decisions (what to do next, keep or close, too old or not) are in `reuse`, with no I/O and a clock that is a parameter.

## Schema migrations

`migrate` (module `migrate`) applies an ordered list of migrations that the caller gives it:

```rust
use postgres::migrate::{migrate, Migration};

let migrations = [
    Migration { version: 1, name: "create_users", sql: "CREATE TABLE users (id BIGINT PRIMARY KEY, name TEXT)" },
    Migration { version: 2, name: "index_users_name", sql: "CREATE INDEX users_name ON users (name)" },
];
let applied = migrate(&mut db, &migrations)?;   // the versions it applied, in order
```

- The list is a version, a name and one statement of SQL each. Versions must be strictly increasing; an empty name or SQL, or a duplicated or out-of-order version, is refused before anything is sent.
- Each applied migration is recorded in a `schema_migrations` table (created if needed) together with the SHA-256 of its SQL text (`crypto::sha256`, as lower-case hex, with `\r\n` read as `\n`). The migration and its record run in one transaction: if either fails, both are rolled back.
- An advisory lock (`pg_advisory_lock`) keeps two processes from migrating at once. It is released explicitly when the connection is usable, and by the session ending otherwise.
- The `schema_migrations` table counts only if it is a plain table of this connection's role, of the owner of the database or of a superuser, with no trigger that can run another role's function. It is looked at before it is read, and again, locked, before a record is written. A role that may create tables in the schema could otherwise make the table first, and so say what has run or have its own code run by whoever migrates. A table of any other role is refused, also when the connection's role is a member of that one, since its other members could do the same. The way out, after a look at what the table holds: migrate as the owner (`SET ROLE app_owner` before `migrate`, or once and for all `ALTER ROLE deployer SET role TO app_owner`), or give the table to the role that migrates (`ALTER TABLE schema_migrations OWNER TO deployer`). Rows are not judged, so grant nobody else `INSERT` on it. The two functions are public for a program with a table of the same kind: `trusted_table` and `lock_trusted_table`.
- It refuses to run when the connection is already inside a transaction, when an applied migration's SQL text changed (the stored hash no longer matches), when the database has a version the list lacks, or when a version that was not applied is older than one that was. Migrations already applied with an unchanged text are skipped.
- The migration SQL runs as written, with no values bound to it; the record's values travel in `Bind`, never inside the SQL.

## Signing in

SCRAM-SHA-256 as in RFC 5802 with the details of RFC 7677 and the PostgreSQL docs ("SCRAM-SHA-256 Authentication"). The nonce comes from `Options::nonce`, which is `crypto::random::fill` by default (`/dev/urandom` on Unix and `ProcessPrng` on Windows; on any other system sign-in fails with the error `this system has no source of random bytes here`) and which a test or a caller can replace. PBKDF2 is built on `crypto::hmac_sha256`. The client checks that:

- the server's nonce begins with ours and adds to it;
- the iteration count is at most `Options::max_iterations` (default 600,000; PostgreSQL uses 4,096), before any hashing is done, so a server cannot keep us busy;
- and at least `Options::min_iterations` (default 4,096): the server chooses the salt and the count, and the proof it gets lets it try passwords, so a small count would make each try cheap. A server that stores its passwords with fewer iterations (`scram_iterations`) is refused until the option is lowered;
- the server's signature is right, compared in constant time. After SCRAM has started, `AuthenticationOk` counts only once that has happened: a server that says "ok" without proving it knows the password is an error.
- when a password was given and there is no TLS, a server that says `AuthenticationOk` at once and never starts SCRAM is an error too (`Error::Auth`): nothing else shows that it is the server that was meant. With TLS the certificate has shown it, and with no password given a server that trusts the connection is as good as before.

Not done: SASLprep (RFC 4013/7613). The password is used as its UTF-8 bytes. For an ASCII password that is identical. For one with characters that SASLprep would change (such as a no-break space or a compatibility form), the proof differs from the server's and sign-in fails with `28P01`; it never succeeds wrongly. The user name is sent empty in the SCRAM message, as libpq does: PostgreSQL takes it from the start-up message. Channel binding (`SCRAM-SHA-256-PLUS`) is not done: the client never asks for it, so it sends `n,,` as before. With TLS and a checked certificate the server is already known; binding would also tie the password proof to this TLS connection.

## Base64 for SCRAM

The public `postgres::base64::{encode,decode}` API is exposed by `pub mod base64` in `src/lib.rs` for the Base64 used by SCRAM-SHA-256:

- `encode(bytes: &[u8]) -> String` implements RFC 4648 section 4: the alphabet is `A-Z`, `a-z`, `0-9`, `+`, `/` (not base64url), and padding is canonical: each group has four characters, with `=` only at the end when needed. SCRAM uses this encoding for the random nonce, the salt (`s=`), the client proof (`p=`) and the server signature (`v=`), as required by RFC 5802 section 2.2.
- `decode(text: &str) -> Option<Vec<u8>>` accepts only canonical RFC 4648/5802 input. It returns `None` for a length not divisible by four, padding in the middle or too much padding, characters outside the alphabet, or non-zero spare bits. Missing required padding, base64url characters, whitespace and otherwise non-canonical inputs are refused rather than silently normalized.

```rust
use postgres::base64::{encode, decode};

fn main() {
    assert_eq!(encode(b"foo"), "Zm9v");
    assert_eq!(decode("Zm9v"), Some(b"foo".to_vec()));
    assert_eq!(encode(b"f"), "Zg==");
    assert_eq!(decode("Zg="), None);   // missing required padding
    assert_eq!(decode("Zh=="), None);  // non-zero spare bits
}
```

## After an error

- A server error (`Error::Server`) is read on to `ReadyForQuery`, so the connection is in a known state and can carry on. A failed transaction stays failed (`tx_status()` says `Failed`) until it is rolled back.
- A fatal server error (`FATAL`, `PANIC`: for example the administrator ended the session), a broken or cut-off read, a timeout, a message that is not the protocol, a result over its limit, and a COPY that arrives where this client does not expect one (through `query` or `execute`, or in the wrong direction) all make the connection **unusable**: every later call says `Error::Unusable` and sends nothing, and the socket is shut down. A late answer to a statement that timed out can never be taken for the answer to the next. A COPY run through `copy_from_stdin` or `copy_to_stdout` is different: an error in the middle of it is read on to `ReadyForQuery` and the connection stays usable. A `next_notification` wait that runs out of time between two messages is the one exception: it says `Ok(None)` and the connection stays usable (a timeout while reading on to `ReadyForQuery` after a server error does make it unusable).
- A call that our own checks refuse (`BadRequest`, a NUL in the SQL) sends nothing and changes nothing. One exception: `fail` on a `COPY FROM STDIN` guard takes the guard by value, so a `fail` refused for a NUL in its message still drops the guard, and dropping an unfinished guard aborts the copy with `CopyFail` — the copy must be ended on the server, not leaked.

## Limits and deadlines

`Options`: `connect_timeout` 10 s; `timeout` 30 s for one statement (writing it and reading the whole answer, one deadline, so a server that sends a byte now and then cannot hold the caller); `max_message` 16 MiB, checked as soon as the five header bytes of a message are in, before anything is buffered, and 30,000 bytes until the sign-in is done (`login::MAX_MESSAGE`, as in libpq), since until then nothing has shown who the server is; the parameters it reports take at most 256 KiB (`login::MAX_PARAMETERS`); `max_rows` 1,000,000; `max_result_bytes` 256 MiB, in which each value counts as its bytes and 24 more (what a NULL costs in memory), so a million rows of a few small columns fit and a flood of NULLs does not; `max_iterations` 600,000 and `min_iterations` 4,096; `max_notifications` 1,000, the most notifications one connection holds at once, and `max_notification_bytes` 64 MiB, the most bytes of channel and payload text the queue holds at once (counted like `max_result_bytes`); a notification that arrives when the queue is full is `Error::TooLarge` and makes the connection unusable, so on a listening connection a statement that failed this way may still have taken effect. Every count and length inside a message is checked against the bytes that are left before anything is allocated, and the decoder never panics, whatever a server sends. It takes bytes in any split.

A `COPY TO STDOUT` is bounded by `max_result_bytes` and `max_rows` (rows counted by newline) as well as `max_message` per `CopyData`, and the `timeout` covers the whole copy. Each `write`, `finish` and `fail` of a `COPY FROM STDIN` gets one `timeout` deadline of its own, and reading what the copy has already sent is bounded too, so a server that keeps sending cannot hold the caller past the deadline or grow the buffer without bound.

Looking up a host name has no deadline (`std` cannot bound it); an address needs none.

## Where a message ends

[`src/framing/`](src/framing/src/Frame.antt) has a proof in AnTT about the first message in a buffer: `Says` lists what a buffer can say (more bytes are needed, a length under 4 as a signed Int32, a body over the limit, or a whole message with its type, its body and the bytes after it), and `step` is the function that answers.

- `step_says` and `says_step`: `step` gives the answer that `Says` allows, for every buffer and limit, and no other. So a length is refused from the five header bytes, whatever part of the body is there, and a body of exactly the limit passes.
- `step_message`: a message written with its length and followed by any bytes is cut out exactly, and those bytes are left as they are.
- `message_stays`, `under_four_stays`, `too_large_stays`: bytes that come later change no message and no refusal.

This is a proof about a function in AnTT, written by hand after `Decoder::step`, and not about the Rust code. Only the 20 cases of [`Cases.antt`](src/framing/src/Cases.antt) tie the two together: AnTT computes them, and a test in `src/frame_tests.rs` reads them and holds `Decoder` to the same answers. The 20,000 generated buffers there compare `Decoder` with a second copy of `step` written in Rust, not with AnTT. Outside the proof are what a body means (`decode_body`), how the decoder keeps its buffer, that it stays failed after an error, memory, and that `Says` is what the PostgreSQL docs say (people compare the two).

The second stage of CI runs the first command below for changes to PostgreSQL code or proofs. Draft pull requests skip that stage. Run it locally when changing a case or the decoder.

```sh
antt check --no-cache stack/postgres/src/framing/src
stack/test.sh postgres
```

It is adapted from `split` in Cascabel's PostgreSQL framing (jsl/cascabel, commit 407ad5c4, MIT OR Apache-2.0).

## Not here yet

Channel binding, a client certificate (`sslcert`, `sslkey`), a certificate revocation list, the system's root store, the `TLS_AES_256_GCM_SHA384` suite, `sslmode=require`/`prefer`/`verify-ca` (see above), binary formats (including binary COPY), parameters in COPY statements, `COPY BOTH` (streaming replication), cancelling a statement, prepared statements that live beyond one call, `Parse` with parameter types, sending several statements in one call, the other authentication methods (Kerberos, GSS, SSPI, clear-text, MD5).

```sh
stack/test.sh postgres
```

The tests run a scripted fake server over loopback for the order of messages and for servers that misbehave. They also use the example of RFC 7677. The pool's tests use a fake server that takes many connections. For TLS (`src/tests/secure.rs`) the fake server speaks `SSLRequest` and then TLS with `tls::ServerConnection`, with certificates that the tests build and sign themselves: a good chain, a wrong name, an unknown root, no roots, a forged signature, an expired certificate, `N`, bytes after the `S`, direct negotiation with and without the ALPN name, a cut without `close_notify` and a silent server. Real runs against an official `postgres` image, with and without `ssl=on`, are done by hand for now (see the PR): `a_pool_against_a_real_server_shares_few_sessions_and_drops_bad_ones` is `#[ignore]`d and runs with `PGHOST` (and `PGPORT`) set, a role `alice` with the password `pencil` and a database `shop`, as `postgres-tests --ignored`.
