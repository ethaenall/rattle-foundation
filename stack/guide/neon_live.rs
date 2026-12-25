//! One check of the PostgreSQL client against a real Neon project, and of the guide's app on it, in a table that
//! has no secret in it. Built and run by `neon-live.sh`, which says how.
//!
//! `neon_live CONNECTION_FILE ROOT_FILE GUIDE_PROGRAM [--no-pooled] [--pooler-port PORT] [--wake] [--wake-pooled]`
//!
//! The first file holds one line, the connection string as the console shows it
//! (`postgresql://USER:PASSWORD@HOST/DATABASE?...`). It is read here and nowhere else: the password is never an
//! argument, never in the environment of this program, and never printed. What the program prints is cleaned of the
//! password, the user, the database and the host name before it is shown, and a message from the server is cleaned
//! the same way. The guide's program gets the settings in its own environment, as `psql` has them.
//!
//! Each check runs on the host as given with `-pooler` taken out (the direct one) and with it put in (the pooled
//! one). What PgBouncer in transaction mode does not do is expected to fail on the pooled host; those rows say
//! `info` and never fail the run.

use postgres::migrate::{migrate, Migration};
use postgres::{Config, Connection, Options, Pool, PoolOptions, Roots};
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::process::{Child, Command, Stdio};
use std::sync::Arc;
use std::time::{Duration, Instant};

struct Target {
    /// The host as written, for a host that is not a Neon endpoint (a test server): no pooled one then.
    plain: Option<String>,
    port: u16,
    /// For a host that is not Neon's: the port of a PgBouncer in front of it, which makes the "pooled" column
    /// (`--pooler-port`; a test, see `test-tls.sh`).
    pooler_port: Option<u16>,
    /// The string said `channel_binding=require`. This client does none; the table says so.
    channel_binding: bool,
    endpoint: String,
    region: String,
    user: String,
    password: String,
    database: String,
}

fn unescape(text: &str) -> Result<String, String> {
    let bytes = text.as_bytes();
    let mut out = Vec::new();
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            let hex = text.get(i + 1..i + 3).ok_or("a % that is not followed by two hex digits")?;
            out.push(u8::from_str_radix(hex, 16).map_err(|_| "a % that is not followed by two hex digits")?);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8(out).map_err(|_| "text that is not UTF-8".to_string())
}

/// `postgresql://USER:PASSWORD@HOST[:PORT]/DATABASE[?...]`. The query part is not read: the app takes its TLS
/// settings from its own variables, and `channel_binding` is not done by this client (it is optional on Neon).
fn parse(line: &str) -> Result<Target, String> {
    let rest = line
        .trim()
        .strip_prefix("postgresql://")
        .or_else(|| line.trim().strip_prefix("postgres://"))
        .ok_or("the connection string does not start with postgresql://")?;
    let channel_binding = rest.split_once('?').is_some_and(|(_, query)| query.split('&').any(|pair| pair == "channel_binding=require"));
    let rest = rest.split(['?', '#']).next().unwrap_or("");
    let (login, place) = rest.rsplit_once('@').ok_or("the connection string has no @")?;
    let (user, password) = login.split_once(':').ok_or("the connection string has no password")?;
    let (host, database) = place.split_once('/').ok_or("the connection string has no database")?;
    let (host, port) = match host.split_once(':') {
        Some((host, port)) => (host, port.parse().map_err(|_| "the port is not a number")?),
        None => (host, 5432),
    };
    let (first, region) = host.split_once('.').unwrap_or((host, ""));
    let endpoint = first.strip_suffix("-pooler").unwrap_or(first);
    let neon = endpoint.starts_with("ep-") && region.ends_with(".neon.tech");
    Ok(Target {
        plain: if neon { None } else { Some(host.to_string()) },
        port,
        pooler_port: None,
        channel_binding,
        endpoint: if neon { endpoint.to_string() } else { String::new() },
        region: if neon { region.to_string() } else { String::new() },
        user: unescape(user)?,
        password: unescape(password)?,
        database: unescape(database)?,
    })
}

impl Target {
    fn port(&self, pooled: bool) -> u16 {
        if pooled { self.pooler_port.unwrap_or(self.port) } else { self.port }
    }

    fn host(&self, pooled: bool) -> String {
        match &self.plain {
            Some(host) => host.clone(),
            None => format!("{}{}.{}", self.endpoint, if pooled { "-pooler" } else { "" }, self.region),
        }
    }

    fn config(&self, pooled: bool, roots: &Arc<Roots>) -> Config {
        Config::new(&self.host(pooled), self.port(pooled), &self.user).password(&self.password).database(&self.database).tls(roots.clone())
    }

    /// Text that is safe to print: nothing that names the project or the login is left in it.
    fn clean(&self, text: &str) -> String {
        let mut text = text.to_string();
        let host = self.plain.clone().unwrap_or_default();
        for (secret, word) in [(&self.password, "<password>"), (&self.endpoint, "<endpoint>"), (&host, "<host>"), (&self.user, "<user>"), (&self.database, "<database>")] {
            if !secret.is_empty() {
                text = text.replace(secret.as_str(), word);
            }
        }
        if self.region.is_empty() { text } else { text.replace(&self.region, "<region>") }
    }
}

// ---- the checks ----

type Outcome = Result<String, String>;

fn ms(since: Instant) -> String {
    format!("{} ms", since.elapsed().as_millis())
}

fn connect(target: &Target, pooled: bool, roots: &Arc<Roots>) -> Result<Connection, String> {
    let options = Options { connect_timeout: Duration::from_secs(30), ..Options::default() };
    Connection::connect(&target.config(pooled, roots), &options).map_err(|why| why.to_string())
}

fn first_text(rows: &postgres::Rows) -> Result<String, String> {
    let row = rows.get(0).ok_or("no row")?;
    Ok(row.get_text(0).map_err(|e| e.to_string())?.unwrap_or("NULL").to_string())
}

fn check_connect(target: &Target, pooled: bool, roots: &Arc<Roots>) -> Outcome {
    let started = Instant::now();
    let mut conn = connect(target, pooled, roots)?;
    let connected = ms(started);
    let version = first_text(&conn.query("SHOW server_version", &[]).map_err(|e| e.to_string())?)?;
    conn.close().map_err(|e| e.to_string())?;
    Ok(format!("{connected}, PostgreSQL {version}"))
}

fn check_query(conn: &mut Connection) -> Outcome {
    let started = Instant::now();
    let rows = conn.query("SELECT $1::int + $2::int, $3::text, $4::bool", &[&40, &2, &"a b'c", &true]).map_err(|e| e.to_string())?;
    let row = rows.get(0).ok_or("no row")?;
    let got = (row.get_i32(0).map_err(|e| e.to_string())?, row.get_text(1).map_err(|e| e.to_string())?.map(str::to_string), row.get_bool(2).map_err(|e| e.to_string())?);
    if got != (Some(42), Some("a b'c".to_string()), Some(true)) {
        return Err(format!("wrong values: {got:?}"));
    }
    // a statement the server refuses leaves the session usable
    match conn.query("SELECT 1 / ($1::int - 1)", &[&1]) {
        Err(postgres::Error::Server(e)) if e.sqlstate == "22012" => {}
        other => return Err(format!("expected 22012, got {other:?}")),
    }
    let after = first_text(&conn.query("SELECT 7", &[]).map_err(|e| e.to_string())?)?;
    if after != "7" {
        return Err("the session was not usable after a server error".into());
    }
    Ok(ms(started))
}

fn check_transaction(conn: &mut Connection, table: &str) -> Outcome {
    let started = Instant::now();
    let e = |e: postgres::Error| e.to_string();
    conn.execute(&format!("CREATE TABLE {table} (id int PRIMARY KEY, v text)"), &[]).map_err(e)?;
    let result = (|| -> Outcome {
        let mut tx = conn.transaction().map_err(e)?;
        tx.execute(&format!("INSERT INTO {table} VALUES ($1, $2)"), &[&1, &"one"]).map_err(e)?;
        tx.execute(&format!("INSERT INTO {table} VALUES ($1, $2)"), &[&2, &"two"]).map_err(e)?;
        tx.commit().map_err(e)?;
        {
            let mut tx = conn.transaction().map_err(e)?;
            tx.execute(&format!("INSERT INTO {table} VALUES ($1, $2)"), &[&3, &"three"]).map_err(e)?;
            // dropped: ROLLBACK
        }
        let count = first_text(&conn.query(&format!("SELECT count(*) FROM {table}"), &[]).map_err(e)?)?;
        if count != "2" {
            return Err(format!("{count} rows after one commit and one rollback, expected 2"));
        }
        Ok(ms(started))
    })();
    result
}

fn check_copy(conn: &mut Connection, table: &str) -> Outcome {
    let started = Instant::now();
    let e = |e: postgres::Error| e.to_string();
    conn.execute(&format!("DELETE FROM {table}"), &[]).map_err(e)?;
    let mut copy = conn.copy_from_stdin(&format!("COPY {table} FROM STDIN")).map_err(e)?;
    for (id, v) in [("1", "a\tb"), ("2", "c\nd"), ("3", "\\e")] {
        copy.write(&postgres::copy::text_row(&[Some(id), Some(v)])).map_err(e)?;
    }
    let n = copy.finish().map_err(e)?;
    let out = conn.copy_to_stdout(&format!("COPY (SELECT id, v FROM {table} ORDER BY id) TO STDOUT")).map_err(e)?;
    let mut expected = Vec::new();
    for (id, v) in [("1", "a\tb"), ("2", "c\nd"), ("3", "\\e")] {
        expected.extend(postgres::copy::text_row(&[Some(id), Some(v)]));
    }
    if n != 3 || out.data != expected {
        return Err(format!("in {n}, out {} bytes, expected {}", out.data.len(), expected.len()));
    }
    Ok(ms(started))
}

fn check_pool(target: &Target, pooled: bool, roots: &Arc<Roots>) -> Outcome {
    let started = Instant::now();
    let options = Options { connect_timeout: Duration::from_secs(30), ..Options::default() };
    let pool = Pool::new(&target.config(pooled, roots), &options, &PoolOptions { max_size: 3, ..PoolOptions::default() }).map_err(|e| e.to_string())?;
    let slowest = std::sync::atomic::AtomicU64::new(0);
    let slowest = &slowest;
    let failures = std::thread::scope(|scope| {
        let handles: Vec<_> = (0..6)
            .map(|n| {
                let pool = pool.clone();
                scope.spawn(move || -> Result<(), String> {
                    for i in 0..5 {
                        let step = Instant::now();
                        let mut db = pool.get().map_err(|e| e.to_string())?;
                        let rows = db.query("SELECT $1::int", &[&(n * 10 + i)]).map_err(|e| e.to_string())?;
                        if first_text(&rows)? != (n * 10 + i).to_string() {
                            return Err("another thread's answer".into());
                        }
                        drop(db); // the reset (DISCARD ALL) is part of the step
                        slowest.fetch_max(step.elapsed().as_millis() as u64, std::sync::atomic::Ordering::Relaxed);
                    }
                    Ok(())
                })
            })
            .collect();
        handles.into_iter().filter_map(|h| h.join().unwrap().err()).collect::<Vec<_>>()
    });
    if let Some(first) = failures.first() {
        return Err(format!("{} of 6 threads failed: {first}", failures.len()));
    }
    // a session setting of one caller must not be there for the next (the pool sends DISCARD ALL on return)
    {
        let mut db = pool.get().map_err(|e| e.to_string())?;
        db.query("SELECT set_config('neon_live.x', 'left behind', false)", &[]).map_err(|e| e.to_string())?;
    }
    let mut leaked = false;
    for _ in 0..6 {
        let mut db = pool.get().map_err(|e| e.to_string())?;
        let rows = db.query("SELECT current_setting('neon_live.x', true)", &[]).map_err(|e| e.to_string())?;
        leaked |= first_text(&rows)? == "left behind";
    }
    let stats = pool.stats();
    pool.close();
    if leaked {
        return Err("a setting of one caller reached the next one".into());
    }
    Ok(format!("{}, {} open of at most {}, slowest step {} ms", ms(started), stats.open, stats.max_size, slowest.load(std::sync::atomic::Ordering::Relaxed)))
}

fn check_listen(target: &Target, pooled: bool, roots: &Arc<Roots>) -> Outcome {
    let started = Instant::now();
    let e = |e: postgres::Error| e.to_string();
    let mut listener = connect(target, pooled, roots)?;
    listener.listen("neon_live").map_err(e)?;
    let mut sender = connect(target, pooled, roots)?;
    sender.notify("neon_live", "hello").map_err(e)?;
    match listener.next_notification(Duration::from_secs(5)).map_err(e)? {
        Some(n) if n.payload == "hello" => Ok(ms(started)),
        Some(n) => Err(format!("another payload: {}", n.payload.len())),
        None => Err("no notification within 5 s".into()),
    }
}

fn check_migrate(target: &Target, pooled: bool, roots: &Arc<Roots>, schema: &str) -> Outcome {
    let started = Instant::now();
    let e = |e: postgres::Error| e.to_string();
    let mut conn = connect(target, pooled, roots)?;
    conn.execute(&format!("CREATE SCHEMA {schema}"), &[]).map_err(e)?;
    let result = (|| -> Outcome {
        conn.execute(&format!("SET search_path TO {schema}"), &[]).map_err(e)?;
        let list = [
            Migration { version: 1, name: "create", sql: "CREATE TABLE things (id bigint PRIMARY KEY, name text)" },
            Migration { version: 2, name: "index", sql: "CREATE INDEX things_name ON things (name)" },
        ];
        let first = migrate(&mut conn, &list).map_err(e)?;
        let again = migrate(&mut conn, &list).map_err(e)?;
        if first != [1, 2] || !again.is_empty() {
            return Err(format!("applied {first:?}, then {again:?}"));
        }
        let rows = conn.query(&format!("SELECT count(*) FROM {schema}.schema_migrations"), &[]).map_err(e)?;
        if first_text(&rows)? != "2" {
            return Err("the record of the migrations is not what was applied".into());
        }
        Ok(ms(started))
    })();
    let _ = conn.execute(&format!("DROP SCHEMA {schema} CASCADE"), &[]);
    result
}

// ---- the guide's app ----

struct Guide {
    child: Child,
    port: u16,
}

impl Guide {
    fn start(program: &str, target: &Target, pooled: bool, root: &str) -> Result<Guide, String> {
        let port = TcpListener::bind("127.0.0.1:0").and_then(|l| l.local_addr()).map_err(|e| e.to_string())?.port();
        let child = Command::new(program)
            .arg(format!("127.0.0.1:{port}"))
            .env("PGHOST", target.host(pooled))
            .env("PGPORT", target.port(pooled).to_string())
            .env("PGUSER", &target.user)
            .env("PGPASSWORD", &target.password)
            .env("PGDATABASE", &target.database)
            .env("PGSSLMODE", "verify-full")
            .env("PGSSLROOTCERT", root)
            .env("GUIDE_PLAIN_HTTP", "1")
            .stdout(Stdio::null())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| format!("cannot start {program}: {e}"))?;
        let mut guide = Guide { child, port };
        for _ in 0..600 {
            if let Some(status) = guide.child.try_wait().map_err(|e| e.to_string())? {
                let mut said = String::new();
                if let Some(mut err) = guide.child.stderr.take() {
                    let _ = err.read_to_string(&mut said);
                }
                return Err(format!("the app ended at the start ({status}): {}", said.trim()));
            }
            if matches!(guide.request("GET", "/health", &[], ""), Ok((200, _, _))) {
                return Ok(guide);
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        Err("the app did not start in 60 s".into())
    }

    fn request(&self, method: &str, path: &str, headers: &[(&str, &str)], body: &str) -> Result<(u16, String, String), String> {
        let mut stream = TcpStream::connect(("127.0.0.1", self.port)).map_err(|e| e.to_string())?;
        stream.set_read_timeout(Some(Duration::from_secs(60))).map_err(|e| e.to_string())?;
        let mut head = format!("{method} {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\nContent-Length: {}\r\n", body.len());
        for (name, value) in headers {
            head.push_str(&format!("{name}: {value}\r\n"));
        }
        stream.write_all(format!("{head}\r\n{body}").as_bytes()).map_err(|e| e.to_string())?;
        let mut text = Vec::new();
        stream.read_to_end(&mut text).map_err(|e| e.to_string())?;
        let text = String::from_utf8_lossy(&text).to_string();
        let (head, body) = text.split_once("\r\n\r\n").ok_or("no end of head")?;
        let status = head.split(' ').nth(1).and_then(|s| s.parse().ok()).ok_or("no status")?;
        Ok((status, head.to_string(), body.to_string()))
    }
}

impl Drop for Guide {
    fn drop(&mut self) {
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

fn cookie(head: &str) -> Result<String, String> {
    let line = head.lines().find(|l| l.to_ascii_lowercase().starts_with("set-cookie:")).ok_or("no cookie")?;
    Ok(line.split_once(':').unwrap().1.trim().split(';').next().unwrap().to_string())
}

fn check_guide(target: &Target, pooled: bool, _roots: &Arc<Roots>, program: &str, root: &str, token: &str) -> Outcome {
    let started = Instant::now();
    let name = format!("live_{token}");
    let note = format!("kept in Neon {token}");
    let form = format!("name={name}&password=correct+horse+live");
    let guide = Guide::start(program, target, pooled, root)?;
    let (status, head, _) = guide.request("POST", "/signup", &[("Content-Type", "application/x-www-form-urlencoded")], &form)?;
    if status != 303 {
        return Err(format!("sign-up gave {status}"));
    }
    let mine = cookie(&head)?;
    let (status, _, body) = guide.request("POST", "/api/notes", &[("Cookie", &mine), ("Content-Type", "application/json")], &format!("{{\"text\": \"{note}\"}}"))?;
    if status != 201 {
        return Err(format!("a note gave {status}: {}", body.chars().take(60).collect::<String>()));
    }
    drop(guide);
    let guide = Guide::start(program, target, pooled, root)?;
    let (_, _, notes) = guide.request("GET", "/api/notes", &[], "")?;
    if !notes.contains(&note) {
        return Err("the note did not survive a restart".into());
    }
    let (status, _, _) = guide.request("POST", "/login", &[("Content-Type", "application/x-www-form-urlencoded")], &form)?;
    if status != 303 {
        return Err(format!("the account did not survive a restart: login gave {status}"));
    }
    drop(guide);
    Ok(ms(started))
}

// ---- the wake-up ----

/// The row says this, and does not fail the run, when the compute did not go to sleep: nothing was proved then.
const NOT_TESTED: &str = "not tested: ";
const WAIT: Duration = Duration::from_secs(360);

/// When the server process started, as text. It changes when a compute has been suspended and started again.
fn start_time(conn: &mut Connection) -> Result<String, String> {
    let rows = conn.query("SELECT extract(epoch FROM pg_postmaster_start_time())::text", &[]).map_err(|e| e.to_string())?;
    first_text(&rows)
}

/// A compute that has slept is proved by a start time that has changed, not by a connection that answers. Neon's
/// documents say a compute is suspended after 5 minutes with no active query (an idle connection does not count),
/// so the first half waits with no connection at all, and the second with only the app's session held.
fn check_wake(target: &Target, pooled: bool, roots: &Arc<Roots>, program: &str, root: &str) -> Outcome {
    let mut conn = connect(target, pooled, roots)?;
    let mut before = start_time(&mut conn)?;
    drop(conn);
    let mut first = String::new();
    for round in 1..=2 {
        eprintln!("neon-live: waiting 6 minutes with no connection open (round {round}), so that the compute goes to sleep ...");
        std::thread::sleep(WAIT);
        let started = Instant::now();
        let mut fresh = connect(target, pooled, roots)?;
        let connected = ms(started);
        let started = Instant::now();
        let after = start_time(&mut fresh)?;
        if after != before {
            first = format!("slept with no connection open (the server had started again): connect {connected}, first query {}", ms(started));
            before = after;
            break;
        }
        drop(fresh);
    }
    if first.is_empty() {
        return Err(format!("{NOT_TESTED}the compute did not go to sleep in two waits of 6 minutes with no connection open"));
    }
    let guide = Guide::start(program, target, pooled, root)?;
    if guide.request("GET", "/api/notes", &[], "")?.0 != 200 {
        return Err("the app did not answer before the wait".into());
    }
    eprintln!("neon-live: waiting 6 minutes with only the app's session open ...");
    std::thread::sleep(WAIT);
    let mut fresh = connect(target, pooled, roots)?;
    let slept = start_time(&mut fresh)? != before;
    drop(fresh);
    let started = Instant::now();
    let (status, _, _) = guide.request("GET", "/api/notes", &[], "")?;
    if status != 200 {
        return Err(format!("{first}; the app answered {status} after the wait"));
    }
    if slept {
        Ok(format!("{first}; the app's session was cut and the app went on, {}", ms(started)))
    } else {
        Ok(format!("{first}; with the app's session held the compute did not sleep, so the app's wake-up is not tested"))
    }
}

// ---- what the app leaves ----

/// The app makes `users` and `notes` in the database it is given. They are removed at the end, also after a failure
/// or a panic, and only if they were not there at the start (`claim` refuses to start otherwise).
struct AppTables<'a> {
    target: &'a Target,
    roots: &'a Arc<Roots>,
}

impl<'a> AppTables<'a> {
    fn claim(target: &'a Target, roots: &'a Arc<Roots>) -> Result<AppTables<'a>, String> {
        let mut conn = connect(target, false, roots)?;
        let rows = conn
            .query("SELECT (to_regclass('users') IS NOT NULL OR to_regclass('notes') IS NOT NULL)::text", &[])
            .map_err(|e| e.to_string())?;
        if first_text(&rows)? == "true" {
            return Err("this database has a table called users or notes already, and the guide's app would use it: take an empty project or branch".into());
        }
        Ok(AppTables { target, roots })
    }

    /// Removes them and says whether none is left.
    fn remove(&self) -> bool {
        let Ok(mut conn) = connect(self.target, false, self.roots) else { return false };
        let _ = conn.execute("DROP TABLE IF EXISTS users, notes", &[]);
        conn.query("SELECT (to_regclass('users') IS NULL AND to_regclass('notes') IS NULL)::text", &[])
            .ok()
            .and_then(|rows| first_text(&rows).ok())
            .is_some_and(|text| text == "true")
    }
}

impl Drop for AppTables<'_> {
    fn drop(&mut self) {
        self.remove();
    }
}

// ---- the table ----

struct Row {
    check: &'static str,
    cells: [String; 2],
    expected_to_work: [bool; 2],
}

fn show(target: &Target, mut rows: Vec<Row>, pooled_on: bool) -> bool {
    let mut ok = true;
    let width = rows.iter().map(|r| r.check.len()).max().unwrap_or(5).max(5);
    let columns = if pooled_on { 2 } else { 1 };
    let cell_width: Vec<usize> = (0..columns).map(|c| rows.iter().map(|r| target.clean(&r.cells[c]).len()).max().unwrap_or(0).max(6)).collect();
    print!("{:<width$}  {:<w0$}", "check", "direct", w0 = cell_width[0]);
    if pooled_on {
        print!("  pooled");
    }
    println!();
    for row in rows.drain(..) {
        print!("{:<width$}  {:<w0$}", row.check, target.clean(&row.cells[0]), w0 = cell_width[0]);
        if pooled_on {
            print!("  {}", target.clean(&row.cells[1]));
        }
        println!();
        for c in 0..columns {
            if row.cells[c].starts_with("FAIL") && row.expected_to_work[c] {
                ok = false;
            }
        }
    }
    ok
}

fn cell(result: Outcome, expected: bool) -> String {
    match (result, expected) {
        (Ok(detail), true) => format!("ok {detail}"),
        (Ok(detail), false) => format!("info: worked, {detail}"),
        (Err(why), true) => format!("FAIL {why}"),
        (Err(why), false) => format!("info: refused, {why}"),
    }
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let pooler_port: Option<u16> = args.iter().position(|a| a == "--pooler-port").map(|i| {
        args.get(i + 1).and_then(|v| v.parse().ok()).unwrap_or_else(|| {
            eprintln!("neon-live: --pooler-port needs a port number");
            std::process::exit(2);
        })
    });
    let files: Vec<&String> = args.iter().enumerate().filter(|(i, a)| !a.starts_with("--") && !(*i > 0 && args[i - 1] == "--pooler-port")).map(|(_, a)| a).collect();
    let flag = |name: &str| args.iter().any(|a| a == name);
    if files.len() != 3 {
        eprintln!("usage: neon_live CONNECTION_FILE ROOT_FILE GUIDE_PROGRAM [--no-pooled] [--pooler-port PORT] [--wake] [--wake-pooled]");
        std::process::exit(2);
    }
    let line = std::fs::read_to_string(files[0]).unwrap_or_else(|why| {
        eprintln!("neon-live: cannot read the connection file: {why}");
        std::process::exit(2);
    });
    let mut target = parse(line.lines().find(|l| !l.trim().is_empty() && !l.starts_with('#')).unwrap_or("")).unwrap_or_else(|why| {
        eprintln!("neon-live: {why}");
        std::process::exit(2);
    });
    let root_text = std::fs::read_to_string(files[1]).unwrap_or_else(|why| {
        eprintln!("neon-live: cannot read the root file: {why}");
        std::process::exit(2);
    });
    let roots = Arc::new(postgres::roots::from_pem(&root_text).unwrap_or_else(|why| {
        eprintln!("neon-live: the root file: {why}");
        std::process::exit(2);
    }));
    target.pooler_port = pooler_port;
    let pooled_on = !flag("--no-pooled");
    if pooled_on && target.plain.is_some() && pooler_port.is_none() {
        eprintln!("neon-live: the host is not a Neon endpoint (ep-...neon.tech), so there is no pooled host: use --no-pooled");
        std::process::exit(2);
    }
    let tables = AppTables::claim(&target, &roots).unwrap_or_else(|why| {
        eprintln!("neon-live: {why}");
        std::process::exit(2);
    });
    let mut token = [0u8; 4];
    postgres::urandom(&mut token).expect("random bytes");
    let token: String = token.iter().map(|b| format!("{b:02x}")).collect();
    let (program, root) = (files[2].as_str(), files[1].as_str());

    println!("neon-live: TLS 1.3, verify-full against {} root(s); the guide app: {}", roots.len(), program);
    let variants: Vec<bool> = if pooled_on { vec![false, true] } else { vec![false] };
    let mut rows: Vec<Row> = Vec::new();
    let mut push = |check: &'static str, cells: [String; 2], expected: [bool; 2]| rows.push(Row { check, cells, expected_to_work: expected });
    let both = |f: &dyn Fn(bool) -> Outcome, expected: [bool; 2]| -> [String; 2] {
        let mut cells = [String::new(), String::new()];
        for &pooled in &variants {
            cells[pooled as usize] = cell(f(pooled), expected[pooled as usize]);
        }
        cells
    };
    let on = [true, true];
    let direct_only = [true, false];
    // one session per variant for the checks that share one, each with its own table
    let session = |pooled: bool, f: &dyn Fn(&mut Connection, &str) -> Outcome, kind: &str| -> Outcome {
        let mut conn = connect(&target, pooled, &roots)?;
        let table = format!("neon_live_{token}_{kind}{}", if pooled { "_p" } else { "_d" });
        let result = f(&mut conn, &table);
        if conn.is_usable() {
            let _ = conn.execute(&format!("DROP TABLE IF EXISTS {table}"), &[]);
        }
        result
    };
    push("connect", both(&|p| check_connect(&target, p, &roots), on), on);
    push("query", both(&|p| session(p, &|c, _| check_query(c), "q"), on), on);
    push("transaction", both(&|p| session(p, &|c, t| check_transaction(c, t), "t"), on), on);
    push("copy", both(&|p| session(p, &|c, t| {
        check_transaction(c, t)?;
        check_copy(c, t)
    }, "c"), on), on);
    push("pool", both(&|p| check_pool(&target, p, &roots), on), on);
    push("listen", both(&|p| check_listen(&target, p, &roots), direct_only), direct_only);
    push("guide app", both(&|p| check_guide(&target, p, &roots, program, root, &format!("{token}{}", if p { "p" } else { "d" })), on), on);
    // Last of all the checks (after the wake-up, too): `SET search_path` on a pooler in transaction mode reaches the
    // next client of the same server connection (it once made the app's tables fail with "no schema has been
    // selected"), so nothing that needs a clean session runs after it. It shows where the row sits in the table.
    for (flag_name, pooled) in [("--wake", false), ("--wake-pooled", true)] {
        if flag(flag_name) && variants.contains(&pooled) {
            let mut cells = [String::new(), String::new()];
            cells[pooled as usize] = match check_wake(&target, pooled, &roots, program, root) {
                Err(why) if why.starts_with(NOT_TESTED) => format!("info: {why}"),
                other => cell(other, true),
            };
            push("wake after sleep", cells, [!pooled, pooled]);
        }
    }
    let migrations = both(&|p| check_migrate(&target, p, &roots, &format!("neon_live_{token}_m{}", if p { "p" } else { "d" })), direct_only);
    rows.insert(6.min(rows.len()), Row { check: "migrations", cells: migrations, expected_to_work: direct_only }); // after "listen"
    let removed = tables.remove();
    drop(tables);
    let ok = show(&target, rows, pooled_on) && removed;
    println!("{}", if removed { "The tables users and notes, which the guide's app made, are removed again." } else { "FAIL: the tables users and notes could not be removed: drop them by hand." });
    println!("\"info\" rows are for what a pooler in transaction mode is not meant to do; they never fail the run.");
    if target.channel_binding {
        println!("note: the connection string says channel_binding=require. This client does not do channel binding (SCRAM-SHA-256-PLUS).");
        if ok {
            println!("      The checks above signed in without it: the server did not insist. The certificate check (verify-full) is what protects the connection.");
        } else {
            println!("      If the rows above failed at the sign-in, this may be the reason: the server may insist on it.");
        }
    }
    std::process::exit(if ok { 0 } else { 1 });
}
