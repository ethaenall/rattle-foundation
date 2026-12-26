// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! What a host is told when the system refuses the thread that antt's work needs.
//!
//! That thread's stack takes 1 GiB of address space, so under a smaller `ulimit -v` it is always refused. The limit
//! holds for a whole process, so each test runs itself again under it. macOS doesn't honor it.
#![cfg(target_os = "linux")]

use std::io::ErrorKind;
use std::io::PipeReader;
use std::io::PipeWriter;
use std::io::Write;
use std::os::fd::OwnedFd;
use std::os::unix::net::UnixStream;
use std::os::unix::process::ExitStatusExt;
use std::path::PathBuf;
use std::process::Command;
use std::process::Output;
use std::process::Stdio;
use std::time::Duration;
use std::time::Instant;

use antt_facade::Files;
use antt_facade::Parsed;
use antt_facade::Path;
use antt_facade::Project;

/// Set in the run that has the limit.
const IS_LIMITED: &str = "ANTT_FACADE_REFUSED_THREADS";

/// Where the limited run writes what it read, as a host writes its result.
const RESULT: &str = "ANTT_FACADE_RESULT";

const LIMIT_KIB: usize = 512 << 10;

const SIGABRT: i32 = 6;

fn is_limited() -> bool {
    std::env::var_os(IS_LIMITED).is_some()
}

/// Runs only this test again, under the limit and without a core dump.
fn limited(test: &str, result: &PathBuf) -> Command {
    let limits = format!("ulimit -c 0 && ulimit -v {LIMIT_KIB}");
    let script = format!("{limits} && exec \"$0\" --exact {test} --nocapture --test-threads=1");
    let mut shell = Command::new("sh");
    shell.arg("-c").arg(script).arg(std::env::current_exe().unwrap());
    shell.env(IS_LIMITED, "1").env(RESULT, result).env_remove("RUST_BACKTRACE");
    shell
}

fn run_limited(test: &str, result: &PathBuf) -> (Output, String) {
    let output = limited(test, result).output().unwrap();
    let stderr = String::from_utf8_lossy(&output.stderr).into_owned();
    (output, stderr)
}

fn temporary(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!("antt-facade-{}-threads-{name}", std::process::id()))
}

/// Returns whether the check left anything in its cache.
fn check_good_file(name: &str) -> (antt_facade::Report, bool) {
    let (mut path, mut files, mut project) = (Path::default(), Files::default(), Project::default());
    path.push("Good");
    files.add("Lib.antt", "pub good : Type 1\ngood = Type 0\n", 0);
    project.add_files(&path, files);

    let cache = temporary(name);
    let report = antt_facade::check(project, cache.to_str().unwrap(), 2);
    (report, cache.exists())
}

#[test]
fn a_check_without_its_thread_is_an_error() {
    if is_limited() {
        let (report, has_cache) = check_good_file("limited");
        assert!(!report.is_accepted() && report.interface().is_empty() && !has_cache);
        assert_eq!(report.error_count(), 1);
        assert_eq!(report.error(0).location_id(), antt_facade::NO_LOCATION);
        let message = report.error(0).message().to_string();
        assert!(message.starts_with("can't start a thread for antt, which reserves 1 GiB"), "{message}");
        assert!(message.contains("ulimit -u") && message.contains("ulimit -v"), "{message}");
        return;
    }

    assert!(check_good_file("free").0.is_accepted());
    let (output, stderr) = run_limited("a_check_without_its_thread_is_an_error", &temporary("unused"));
    assert!(output.status.success(), "{stderr}");
    assert!(String::from_utf8_lossy(&output.stdout).contains("1 passed"));
}

/// It can't be told from a text that doesn't parse, so nothing is returned.
#[test]
fn a_text_that_no_thread_can_read_aborts_with_a_message() {
    let count = || Parsed::new("f x").count();
    if is_limited() {
        std::fs::write(std::env::var_os(RESULT).unwrap(), count().to_string()).unwrap();
        return;
    }

    assert_eq!(count(), 2);
    let result = temporary("result");
    let (output, stderr) = run_limited("a_text_that_no_thread_can_read_aborts_with_a_message", &result);
    assert_eq!(output.status.signal(), Some(SIGABRT), "{stderr}");
    assert!(stderr.contains("error: can't start a thread for antt") && !stderr.contains("panicked"), "{stderr}");
    assert!(!result.exists());
}

/// A pipe that takes not one byte more, and that is again one at which a write waits. (Nothing here may be unsafe, so
/// a socket's method sets the flag, which works for any descriptor.)
fn full_pipe() -> (PipeReader, PipeWriter) {
    let set_nonblocking = |pipe: PipeWriter, is_on| {
        let socket = UnixStream::from(OwnedFd::from(pipe));
        socket.set_nonblocking(is_on).unwrap();
        PipeWriter::from(OwnedFd::from(socket))
    };
    let (reader, writer) = std::io::pipe().unwrap();
    let mut writer = set_nonblocking(writer, true);
    for size in [4096, 1] {
        let why = loop {
            if let Err(why) = writer.write(&[b'.'; 4096][..size]) {
                break why;
            }
        };
        assert_eq!(why.kind(), ErrorKind::WouldBlock);
    }
    (reader, set_nonblocking(writer, false))
}

/// The imports are assumed to end, whatever becomes of standard error. Here it is a pipe that is full and that nobody
/// reads, though its reader stays.
#[test]
fn a_full_standard_error_does_not_hold_up_the_abort() {
    if is_limited() {
        let begun = Instant::now();
        std::thread::spawn(move || {
            loop {
                println!("beat {}", begun.elapsed().as_millis());
                std::thread::sleep(Duration::from_millis(20));
            }
        });
        let count = Parsed::new("f x").count();
        std::fs::write(std::env::var_os(RESULT).unwrap(), count.to_string()).unwrap();
        return;
    }

    let (reader, writer) = full_pipe();
    let result = temporary("full-result");
    let mut command = limited("a_full_standard_error_does_not_hold_up_the_abort", &result);
    let begun = Instant::now();
    let mut child = command.stdout(Stdio::piped()).stderr(writer).spawn().unwrap();
    let status = loop {
        match child.try_wait().unwrap() {
            Some(status) => break Some(status),
            None if begun.elapsed() > Duration::from_secs(20) => break None,
            None => std::thread::sleep(Duration::from_millis(20)),
        }
    };
    if status.is_none() {
        child.kill().unwrap();
    }
    let output = child.wait_with_output().unwrap();
    drop(reader);
    let status = status.expect("it still waits after 20 seconds");
    assert_eq!(status.signal(), Some(SIGABRT));
    assert!(!result.exists());

    // The alarm waits for a second. An abort that came at once would mean that the write didn't wait, and would show
    // nothing. The last beat tells, and not the end of the process, which may first have its core dumped.
    let said = String::from_utf8_lossy(&output.stdout);
    let last = said.lines().filter_map(|it| it.strip_prefix("beat ")).next_back();
    let last: u64 = last.map_or(0, |it| it.parse().unwrap());
    assert!(last >= 500, "the abort began after {last} ms, so the write didn't wait");
}
