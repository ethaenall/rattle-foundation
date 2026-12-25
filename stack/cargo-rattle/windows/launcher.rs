// Copyright 2026 Open Rattle contributors
// SPDX-License-Identifier: Apache-2.0

// cargo-rattle.exe: starts the Python program `cargo-rattle` that is beside it, so that `cargo rattle ...`
// works on Windows. Cargo looks on PATH for a file named cargo-rattle.exe and for nothing else (a .cmd, a
// .bat or a .py is not found), so something with that name has to be a program. This is the smallest one:
//
//     rustc --edition 2021 -O -C panic=abort windows\launcher.rs -o cargo-rattle.exe
//
// It looks for Python in `python\python.exe` beside it (a Python that is unpacked there), then the `py`
// launcher, then `python` in the absolute folders of PATH (never the current folder), and passes every
// argument on. A `py` that knows no Python, or none from 3.11 on, is passed over for a `python.exe` when
// there is one. That is decided by a probe (`py -3 -c ...`) before the real run, never by the exit code of
// the run: `cargo-rattle run` hands on the exit code of the user's program, which must run once. The probe is
// made only when there is a `python.exe` to fall back to. One outside `WindowsApps` is known by its name,
// with nothing started. If there is none, the one in `WindowsApps` is started to see whether it is a Python,
// and `py` is probed only if it is. Only an exit code of 0 counts as a pass (a crash ends with a negative
// code). Python's own Ctrl+C handling does the work, so this program answers Ctrl+C with nothing and waits.
//
// A probe costs a quarter of a second, and so does a `py` or a `python.exe` that only finds the real one. So
// what was found is kept in `__pycache__` beside this program, where the starter keeps its bytecode too: whoever
// can write there can write this program itself. It holds for the PATH, the `py.exe` and the `python.exe` for which
// it was found, and while the Python that it names is there as it was; else all is looked for as before. Where
// that folder can't be written, nothing is kept.
use std::cell::RefCell;
use std::collections::HashMap;
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{exit, Command, Stdio};
use std::time::UNIX_EPOCH;

#[cfg(windows)]
mod console {
    #[link(name = "kernel32")]
    extern "system" {
        fn SetConsoleCtrlHandler(
            handler: Option<unsafe extern "system" fn(u32) -> i32>,
            add: i32,
        ) -> i32;
    }

    /// Ctrl+C (CTRL_C_EVENT, 0) is dealt with here, by nothing; any other event goes on to Windows' own handler.
    unsafe extern "system" fn stay(event: u32) -> i32 {
        (event == 0) as i32
    }

    /// Makes this process outlive Ctrl+C. It has to be a handler of our own: a null one makes the process ignore
    /// Ctrl+C, and that is inherited, so Python, the compiler and your program would ignore it as well.
    pub fn outlive_ctrl_c() {
        // (address: of `stay`, which Windows calls while this process lives)
        unsafe {
            SetConsoleCtrlHandler(Some(stay), 1);
        }
    }
}

#[cfg(not(windows))]
mod console {
    pub fn outlive_ctrl_c() {}
}

fn is_store_folder(file: &Path) -> bool {
    file.to_string_lossy().replace('/', "\\").to_lowercase().contains("\\windowsapps\\")
}

thread_local! {
    /// What each start of a program has told: none is started twice to be asked.
    static ASKED: RefCell<HashMap<PathBuf, Option<PathBuf>>> = RefCell::default();
}

/// The Python that `file` starts, if it is one from 3.11 on: its own path, or `file` if that can't be told.
fn python_behind(file: &Path, first: &[&str]) -> Option<PathBuf> {
    if let Some(known) = ASKED.with_borrow(|it| it.get(file).cloned()) {
        return known;
    }
    let told = ask(file, first);
    ASKED.with_borrow_mut(|it| it.insert(file.to_path_buf(), told.clone()));
    told
}

fn ask(file: &Path, first: &[&str]) -> Option<PathBuf> {
    let asked = "import sys; ok = sys.version_info >= (3, 11); \
        ok and sys.stdout.buffer.write((sys.executable or '').encode('utf-8', 'replace')); sys.exit(0 if ok else 1)";
    let done = Command::new(file)
        .args(first)
        .args(["-c", asked])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .ok()
        .filter(|done| done.status.success())?;
    let own = String::from_utf8(done.stdout).ok().map(PathBuf::from);
    Some(own.filter(|it| it.is_absolute() && it.is_file()).unwrap_or_else(|| file.to_path_buf()))
}

fn runs_python(file: &Path, first: &[&str]) -> bool {
    python_behind(file, first).is_some()
}

#[derive(Clone, Copy, PartialEq)]
enum Look {
    /// Is such a file there? Starts nothing.
    Name,
    /// The same, but not in a `WindowsApps` folder. Starts nothing.
    NameOutsideStore,
    /// Also starts a program in a `WindowsApps` folder, to see whether it is a Python.
    Run,
}

fn on_path(name: &str, first: &[&str], look: Look) -> Option<PathBuf> {
    let paths = env::var_os("PATH")?;
    for folder in env::split_paths(&paths) {
        // An empty or relative entry means the current folder, where a cloned project could put
        // its own program: only an absolute entry counts.
        if !folder.is_absolute() {
            continue;
        }
        let file = folder.join(name);
        // The Microsoft Store's stand-in for python.exe only opens the Store: it is no Python. A Python that was
        // installed from the Store is in the same folder, so a program there is taken only if it runs code.
        let taken = match look {
            Look::Name => true,
            Look::NameOutsideStore => !is_store_folder(&file),
            Look::Run => !is_store_folder(&file) || runs_python(&file, first),
        };
        if file.is_file() && taken {
            return Some(file);
        }
    }
    None
}

fn python(here: &Path) -> Option<(PathBuf, Vec<&'static str>)> {
    let own = here.join("python").join("python.exe");
    if own.is_file() {
        return Some((own, vec![]));
    }
    let kept = Kept::new(here);
    if let Some(known) = kept.python() {
        return Some((known, vec![]));
    }
    let (found, first) = look_for_python()?;
    // (one that was not asked yet is asked only where the answer can be kept: that is one more start)
    let is_known = ASKED.with_borrow(|it| it.contains_key(&found));
    if is_known || kept.may_write() {
        if let Some(real) = python_behind(&found, &first) {
            kept.write(&real);
            return Some((real, vec![]));
        }
    }
    Some((found, first))
}

/// What an earlier run found, and for what.
struct Kept {
    file: PathBuf,
    /// PATH, what tells `py` which Python it is to take, and the programs that the search meets first
    asked: Option<String>,
}

impl Kept {
    fn new(here: &Path) -> Kept {
        let variable = |name: &str| match env::var(name) {
            Ok(text) => Some(text),
            Err(env::VarError::NotPresent) => Some(String::new()),
            Err(env::VarError::NotUnicode(_)) => None,
        };
        let asked = || {
            let mut all = vec!["cargo-rattle: Python, 1".to_string()];
            for name in ["PATH", "PY_PYTHON", "PY_PYTHON3"] {
                all.push(variable(name)?);
            }
            for name in ["py.exe", "python.exe"] {
                all.push(match on_path(name, &[], Look::Name) {
                    Some(file) => stamp(&file)?,
                    None => String::new(),
                });
            }
            let one_line_each = all.iter().all(|it| !it.contains(['\n', '\r']));
            one_line_each.then(|| all.join("\n"))
        };
        Kept { file: here.join("__pycache__").join("cargo-rattle.python"), asked: asked() }
    }

    fn python(&self) -> Option<PathBuf> {
        let text = fs::read_to_string(&self.file).ok()?;
        let (asked, found) = text.rsplit_once('\n')?;
        let python = PathBuf::from(found.split('|').next()?);
        (Some(asked) == self.asked.as_deref() && stamp(&python).as_deref() == Some(found)).then_some(python)
    }

    fn may_write(&self) -> bool {
        let Some(folder) = self.file.parent().filter(|_| self.asked.is_some()) else {
            return false;
        };
        let new = self.new_file();
        let made = fs::create_dir_all(folder).and_then(|()| fs::write(&new, ""));
        let _ = fs::remove_file(new);
        made.is_ok()
    }

    fn new_file(&self) -> PathBuf {
        self.file.with_extension(format!("python.{}", std::process::id()))
    }

    /// (A run that can't write it, or is cut off, leaves the next one to look again.)
    fn write(&self, python: &Path) {
        if let (Some(asked), Some(found)) = (&self.asked, stamp(python)) {
            let new = self.new_file();
            let put = fs::write(&new, format!("{asked}\n{found}")).and_then(|()| fs::rename(&new, &self.file));
            if put.is_err() {
                let _ = fs::remove_file(new);
            }
        }
    }
}

/// A program's path, length and time. (Of the program itself, and not of what a link of the Store's leads to.)
fn stamp(file: &Path) -> Option<String> {
    let (about, name) = (fs::symlink_metadata(file).ok()?, file.to_str()?);
    let time = about.modified().ok()?.duration_since(UNIX_EPOCH).ok()?.as_nanos();
    let is_plain = file.is_absolute() && !name.contains(['|', '\n', '\r']);
    is_plain.then(|| format!("{name}|{}|{time}", about.len()))
}

fn look_for_python() -> Option<(PathBuf, Vec<&'static str>)> {
    let Some(py) = on_path("py.exe", &["-3"], Look::Run) else {
        return on_path("python.exe", &[], Look::Run).map(|p| (p, vec![]));
    };
    // `py` is probed only when there is a python.exe to fall back to, and a python.exe is started only when that
    // is needed to know. One outside `WindowsApps` is known by its name. If there is none, the one in `WindowsApps`
    // is started to see whether it is a Python (the Store's stand-in is not), as before the probe existed.
    let has_fallback = on_path("python.exe", &[], Look::NameOutsideStore).is_some()
        || on_path("python.exe", &[], Look::Run).is_some();
    if has_fallback && !runs_python(&py, &["-3"]) {
        if let Some(plain) = on_path("python.exe", &[], Look::Run) {
            return Some((plain, vec![]));
        }
    }
    Some((py, vec!["-3"]))
}

fn main() {
    let exe = env::current_exe().unwrap_or_else(|e| {
        eprintln!("cargo-rattle: cannot tell where it is: {e}");
        exit(1)
    });
    let here = exe.parent().unwrap_or(Path::new("."));
    let script = here.join("cargo-rattle");
    if !script.is_file() {
        eprintln!(
            "cargo-rattle: {} is missing: keep cargo-rattle.exe and the file cargo-rattle together",
            script.display()
        );
        exit(1);
    }
    let Some((python, first)) = python(here) else {
        eprintln!("cargo-rattle: this needs Python 3.11 or later, and there is none on PATH. Install it from https://www.python.org/downloads/ (tick \"Add python.exe to PATH\"), or unpack Python into the folder `python` beside cargo-rattle.exe.");
        exit(1)
    };
    console::outlive_ctrl_c();
    let status = Command::new(&python)
        .args(first)
        .arg(&script)
        .args(env::args_os().skip(1))
        .status();
    match status {
        Ok(status) => exit(status.code().unwrap_or(1)),
        Err(e) => {
            eprintln!("cargo-rattle: could not start {}: {e}", python.display());
            exit(1)
        }
    }
}
