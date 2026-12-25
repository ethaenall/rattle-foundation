// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

//! `Command` starts real programs: the arguments and the environment arrive as given, a program that is missing
//! is `NotFound` from `spawn`, the streams are pipes, null or the parent's, nothing leaks into the child, and
//! `output` reads two full pipes without a deadlock. Rust's own `std` prints the same lines.
//!
//! macOS has no `/proc`, and a program can't yet tell by `cfg` that it is built for a Mac, so it looks at run time.

use std::io::{Read, Write};
use std::os::unix::process::ExitStatusExt;
use std::process::{Command, Stdio};

fn text(bytes: &[u8]) -> String {
    String::from_utf8(bytes.to_vec()).unwrap()
}

fn kind<T>(answer: &Result<T, std::io::Error>) -> String {
    match answer {
        Ok(_) => String::from("ok"),
        Err(error) => format!("{:?}", error.kind()),
    }
}

/// Whether the system has Linux's `/proc`.
fn has_proc() -> bool {
    std::path::Path::new("/proc/self/fd").exists()
}

/// On Linux `ls /proc/self/fd` opens fd 3 itself. Only add that 3 to a Mac result if the child had exactly
/// 0, 1 and 2. A real fd 3 in the child must still fail the comparison with expected.txt.
fn mac_descriptors(line: &str) -> String {
    let (found, _) = line.split_once(',').unwrap();
    if found == "descriptors 0 1 2" { String::from("0 1 2 3 ") } else { format!("the child has {found}") }
}

fn child_descriptors() -> String {
    if has_proc() {
        let output = Command::new("ls").arg("/proc/self/fd").output().unwrap();
        return text(&output.stdout).replace('\n', " ");
    }
    // On macOS `test -e /dev/fd/2` can miss a writable stderr. Use the child helper's fcntl(F_GETFD) scan.
    let helper = std::env::args().nth(1).unwrap();
    let output = Command::new(&helper).output().unwrap();
    assert!(output.status.success());
    mac_descriptors(&text(&output.stdout))
}

/// The signals that the child has blocked, and whether it ignores `SIGPIPE`. A Mac tells neither, so there the child
/// sends itself `SIGALRM`, `SIGPIPE` and `SIGTERM`: one that it has blocked or ignored doesn't end it.
fn child_signals() -> String {
    if has_proc() {
        let script = "v=$(grep SigIgn /proc/self/status | cut -f2); b=$(grep SigBlk /proc/self/status | cut -f2); echo \"blocked $b ignored $((0x$v & 0x1000))\"";
        return text(&sh(script).output().unwrap().stdout);
    }
    for (name, number) in [("ALRM", 14), ("PIPE", 13), ("TERM", 15)] {
        if sh(&format!("kill -{name} $$; exit 0")).status().unwrap().signal() != Some(number) {
            return format!("SIG{name} is blocked or ignored\n");
        }
    }
    String::from("blocked 0000000000000000 ignored 0\n")
}

/// Whether no process has this number, not even one that has ended and was not waited for.
fn gone(id: u32) -> bool {
    if has_proc() {
        return !std::path::Path::new(&format!("/proc/{id}")).exists();
    }
    !Command::new("ps").args(["-p", &id.to_string()]).output().unwrap().status.success()
}

fn sh(script: &str) -> Command {
    let mut command = Command::new("/bin/sh");
    command.arg("-c").arg(script);
    command
}

fn main() {
    // The simplest program, and its streams.
    let output = Command::new("echo").arg("hi").output().unwrap();
    println!("echo: {:?} {:?} {:?} {}", output.status.code(), text(&output.stdout), text(&output.stderr), output.status);

    // An argument reaches the program unchanged: spaces, quotes, a newline, a dollar sign, an empty one.
    let output = Command::new("/bin/sh")
        .args(["-c", "for a in \"$@\"; do printf '[%s]' \"$a\"; done", "sh"])
        .args(["a b", "it's", "say \"x\"", "line\nbreak", "$HOME", "", "tab\t", "\\n"])
        .output()
        .unwrap();
    println!("arguments: {}", text(&output.stdout).replace('\n', "<nl>").replace('\t', "<tab>"));

    // A zero byte is refused before anything starts.
    let refused = Command::new("echo").arg("a\0b").output();
    println!("nul: {}", kind(&refused));

    // A program that is not there is an error of `spawn`, and no child.
    let missing = Command::new("/no/such/program").spawn();
    println!("missing path: {} {}", kind(&missing), missing.err().unwrap());
    let missing = Command::new("no-such-program-anywhere").spawn();
    println!("missing name: {}", kind(&missing));
    let missing = Command::new("").spawn();
    println!("empty name: {}", kind(&missing));
    let directory = Command::new("/tmp").spawn();
    println!("a directory: {}", kind(&directory));
    let no_folder = sh("exit 0").current_dir("/no/such/folder").spawn();
    println!("no folder: {}", kind(&no_folder));
    let not_a_folder = sh("exit 0").current_dir("/etc/passwd").spawn();
    println!("not a folder: {}", kind(&not_a_folder));

    // A file that may not be run. Its name has the number of this process, since the variants of this test may
    // run together and share /tmp.
    let plain_path = format!("/tmp/process-test-plain-{}", std::process::id());
    std::fs::write(&plain_path, "#!/bin/sh\necho no\n").unwrap();
    let plain = Command::new(&plain_path).spawn();
    println!("not executable: {}", kind(&plain));
    std::fs::remove_file(&plain_path).unwrap();

    // How a program ended.
    for script in ["exit 0", "exit 3", "exit 255", "kill -9 $$", "kill -15 $$"] {
        let status = sh(script).status().unwrap();
        println!("{script}: success={} code={:?} signal={:?} | {status}", status.success(), status.code(), status.signal());
    }

    // The environment: all of it, none of it, some, and a removal.
    let output = Command::new("env").env_clear().env("A", "1").env("B", "two words").output().unwrap();
    println!("env_clear: {:?}", text(&output.stdout));
    let output = Command::new("/usr/bin/env").env_clear().output().unwrap();
    println!("env_clear only: {:?}", text(&output.stdout));
    let output = sh("echo \"$CHANGED/$REMOVED/$KEPT\"")
        .env("CHANGED", "new")
        .env("REMOVED", "gone")
        .env_remove("REMOVED")
        .env("KEPT", "k")
        .output()
        .unwrap();
    println!("env: {:?}", text(&output.stdout));
    let output = sh("echo \"${HOME:-unset}\"").env_remove("HOME").output().unwrap();
    println!("env_remove: {:?}", text(&output.stdout));

    // The search in `PATH` is the child's: the one that `env` sets.
    let missing = Command::new("sh").env("PATH", "/nonexistent").spawn();
    println!("path without sh: {}", kind(&missing));
    let found = Command::new("sh").env("PATH", "/nonexistent:/bin").arg("-c").arg("exit 4").status().unwrap();
    println!("path with sh: {:?}", found.code());
    let found = Command::new("sh").env("PATH", ":/bin").arg("-c").arg("exit 5").status().unwrap();
    println!("path with an empty directory: {:?}", found.code());

    // The directory.
    let output = Command::new("pwd").current_dir("/tmp").output().unwrap();
    // On a Mac `/tmp` is a link to `/private/tmp`, and `pwd` says where it leads.
    println!("current_dir: {:?}", text(&output.stdout).replace("/private/tmp", "/tmp"));
    let output = Command::new("pwd").current_dir("/").output().unwrap();
    println!("current_dir root: {:?}", text(&output.stdout));

    // The three streams: a pipe in, a pipe out, null, and both outputs apart.
    let mut child = Command::new("cat").stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap();
    child.stdin.take().unwrap().write_all(b"to cat\n").unwrap();
    let mut echoed = String::new();
    child.stdout.take().unwrap().read_to_string(&mut echoed).unwrap();
    println!("cat: {:?} {:?}", echoed, child.wait().unwrap().code());

    let output = sh("echo out; echo err >&2").output().unwrap();
    println!("both: {:?} {:?}", text(&output.stdout), text(&output.stderr));
    let output = sh("echo out; echo err >&2").stdout(Stdio::null()).output().unwrap();
    println!("null out: {:?} {:?}", text(&output.stdout), text(&output.stderr));
    let output = sh("echo out; echo err >&2").stderr(Stdio::null()).output().unwrap();
    println!("null err: {:?} {:?}", text(&output.stdout), text(&output.stderr));
    let output = sh("cat; echo done").stdin(Stdio::null()).output().unwrap();
    println!("null in: {:?}", text(&output.stdout));
    let output = sh("cat; echo done").output().unwrap();
    println!("output has no input: {:?}", text(&output.stdout));
    let output = sh("echo err >&2; echo out").stderr(Stdio::inherit()).stdout(Stdio::piped()).spawn().unwrap().wait_with_output().unwrap();
    println!("inherited error: {:?}", text(&output.stdout));

    // A child's own output on the parent's stream.
    std::io::stdout().flush().unwrap();
    let status = sh("echo inherited").status().unwrap();
    println!("inherit: {:?}", status.code());

    // A megabyte on each pipe, in each order: neither fills up and waits.
    let output = sh("head -c 1048576 /dev/zero; head -c 1048576 /dev/zero >&2").output().unwrap();
    println!("megabytes: {} {} {:?}", output.stdout.len(), output.stderr.len(), output.status.code());
    let output = sh("head -c 1048576 /dev/zero >&2; head -c 1048576 /dev/zero").output().unwrap();
    println!("megabytes, error first: {} {} {:?}", output.stdout.len(), output.stderr.len(), output.status.code());
    let output = sh("yes | head -c 3000000; yes | head -c 3000000 >&2").output().unwrap();
    println!("megabytes of text: {} {}", output.stdout.len(), output.stderr.len());

    // A child that runs, is watched, and is killed.
    let mut child = Command::new("sleep").arg("60").spawn().unwrap();
    println!("running: {:?}", child.try_wait().unwrap());
    child.kill().unwrap();
    let status = child.wait().unwrap();
    println!("killed: {:?} {:?} | {status}", status.code(), status.signal());
    println!("kill again: {:?}", child.kill().is_ok());
    println!("wait again: {:?}", child.wait().unwrap().signal());
    println!("try_wait again: {:?}", child.try_wait().unwrap().map(|status| status.signal()));

    // The number, and that nothing is left over after a wait.
    let mut child = sh("echo $$").stdout(Stdio::piped()).spawn().unwrap();
    let id = child.id();
    let mut said = String::new();
    child.stdout.take().unwrap().read_to_string(&mut said).unwrap();
    println!("id: {}", said.trim() == id.to_string());
    child.wait().unwrap();
    println!("no zombie: {}", gone(id));

    // Only 0, 1 and 2 reach the child, though the parent has more open, also in threads.
    if !has_proc() {
        assert!(mac_descriptors("descriptors 0 1 2 3, blocked 0, SIGPIPE default") != "0 1 2 3 ");
    }
    let _kept = std::fs::File::open("/dev/null").unwrap();
    let stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let mut openers = Vec::new();
    for _ in 0..4 {
        let stop = stop.clone();
        openers.push(std::thread::spawn(move || {
            while !stop.load(std::sync::atomic::Ordering::Relaxed) {
                let _file = std::fs::File::open("/dev/null").unwrap();
            }
        }));
    }
    let mut lists = std::collections::BTreeSet::new();
    for _ in 0..100 {
        lists.insert(child_descriptors());
    }
    stop.store(true, std::sync::atomic::Ordering::Relaxed);
    for opener in openers {
        opener.join().unwrap();
    }
    println!("descriptors in the child: {:?}", lists);

    // What the child inherits of the signals: none blocked, and `SIGPIPE` (13) back to its default, which the parent
    // ignores.
    println!("signals: {}", child_signals());

    // The parent keeps no descriptor after many starts, and a dropped child is no harm.
    // The parent counts its own descriptors. A second process that lists them would also see the end of the pipe
    // that tells the parent that the start worked, for as long as the parent has not closed it, so its count
    // would depend on which of the two runs first.
    let folder = if has_proc() { "/proc/self/fd" } else { "/dev/fd" };
    let list = || std::fs::read_dir(folder).unwrap().count();
    let before = list();
    for round in 0..200 {
        let mut command = Command::new("true");
        if round % 3 == 0 {
            command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
        }
        if round % 5 == 0 {
            drop(command.spawn().unwrap());
        } else {
            assert!(command.status().unwrap().success());
        }
        assert!(Command::new("/no/such/program").spawn().is_err());
    }
    println!("descriptors kept: {}", list() == before);
}
