// Copyright 2026 Anthropic PBC
// SPDX-License-Identifier: Apache-2.0
// Modified by the Open Rattle contributors, 2026.

//! The process-level system calls that std does not offer safely: an exit status in place of an abort where memory runs out
//! ([`exit_where_memory_ran_out`]), no huge pages ([`no_huge_pages`]), an exit that runs nothing more ([`exit_now`]), an abort that says why, with an alarm on Unix to end a wait for a full pipe, within the limits stated there ([`say_and_abort`]), two
//! questions about processes, on Windows what a process and the machine hold of memory (`working_set_bytes`, `committed_bytes`, `machine_memory`), who an open file or folder is (`file_id`) and how many names it has (`link_count`), and on macOS the resident and physical memory sizes (`resident_bytes`, `physical_memory`)
//! and the load commands of the image that the caller is in and of the main program (`own_load_commands`). Each unsafe block carries its safety argument; nothing here touches antt's own data.
#![allow(unsafe_code)]
#![deny(unsafe_op_in_unsafe_fn, clippy::undocumented_unsafe_blocks)]

#[cfg(unix)]
use std::sync::atomic::{AtomicBool, Ordering};

/// End this process NOW with `code`: no destructors, no atexit handlers, no flushing beyond what
/// the caller did. For a thread that must end the whole process (the watcher of what the process holds).
pub fn exit_now(code: u8) -> ! {
    // SAFETY: _exit never returns and touches no Rust state.
    unsafe { libc::_exit(i32::from(code)) }
}

/// Write what `says` gives to standard error, then abort. For a caller that may only return or abort: nothing here
/// exits, and on Unix what is said can hold up the abort for about a second, but for the cases below.
///
/// On Unix a write can wait without end: a pipe is full and its reader doesn't read, or a terminal is paused. To ask
/// `poll` first would not do, since another writer may take the room in between. So `alarm` is set before anything
/// else. If the process still lives a second later, the signal's handler aborts it, from whichever thread it runs on.
/// That needs no new thread, takes no lock of std's (another thread may wait in a write while it holds the one of
/// standard error), and leaves the descriptor's flags alone, which other processes may share. `says` is under the
/// alarm too: if it can't have its memory, Rust writes a line of its own and aborts.
///
/// The second counts from a call of `alarm`, not from when a thread comes here. No thread writes before one has been
/// made. Once a thread has made it and noted that, those that come later make no other, so they can't put off the
/// abort, however many follow. Threads that came before it was noted may each make one more, and the second then counts
/// from the last of these.
///
/// What no alarm can end is a write that the kernel lets no signal interrupt, such as one to a file on a device or a
/// network share that hangs. No abort ends such a process either, before that write is over.
/// Nor does the alarm help while the process is stopped from outside. This also takes for granted that no other code in
/// the process sets the alarm or SIGALRM's action in that second, and that the system lets through `alarm` and the calls
/// that set up the signals, `signal` and `pthread_sigmask` (a seccomp filter may not). If the alarm was not set, each
/// thread still aborts after its own write, unless that write waits.
///
/// All this is about when the abort begins. The process ends once the system is done with it, a core dump included.
///
/// `says` must not panic: that would leave this function with the alarm set. Its one caller only formats text.
///
/// Elsewhere than on Unix there is no alarm: the line goes through std's standard error, and the abort waits for it.
pub fn say_and_abort(says: impl FnOnce() -> String) -> ! {
    #[cfg(unix)]
    {
        abort_soon();
        let line = says();
        // SAFETY: the pointer and the length are those of `line`, which lives past the call. One call, whose result
        // doesn't matter: the line is lost if it can't be written.
        unsafe { libc::write(libc::STDERR_FILENO, line.as_ptr().cast(), line.len()) };
    }
    #[cfg(not(unix))]
    {
        use std::io::Write as _;
        _ = std::io::stderr().write_all(says().as_bytes());
    }
    std::process::abort()
}

/// How long standard error has to take the line. It is the least that `alarm` can wait, and ample for a reader that
/// still reads. The cost: a reader that pauses for longer while its pipe is full loses the line.
#[cfg(unix)]
const SECONDS_TO_SAY: libc::c_uint = 1;

/// Has the process begin to abort [`SECONDS_TO_SAY`] after the last call of `alarm`, within the limits and assumptions that [`say_and_abort`] states.
#[cfg(unix)]
fn abort_soon() {
    // (a forked child would have the flag but not the alarm; antt doesn't fork)
    static IS_ALARM_SET: AtomicBool = AtomicBool::new(false);
    extern "C" fn on_alarm(_: libc::c_int) {
        // SAFETY: abort is async-signal-safe and never returns.
        unsafe { libc::abort() }
    }
    let on_alarm = on_alarm as extern "C" fn(libc::c_int) as libc::sighandler_t;
    let mut alarm = std::mem::MaybeUninit::<libc::sigset_t>::uninit();
    // SAFETY: the signals and what is to be done at each are valid. `sigemptyset` fills the set before it is read, and
    // a null pointer is where pthread_sigmask puts no old mask. (An ignored SIGALRM would not end the process, and one
    // without a handler would not end process 1 of a container.)
    unsafe {
        libc::signal(libc::SIGALRM, on_alarm);
        // (`exit_where_memory_ran_out` may have a handler that exits)
        libc::signal(libc::SIGABRT, libc::SIG_DFL);
        // (the write would otherwise kill the process if the reader has gone, and may stop it in the background)
        libc::signal(libc::SIGPIPE, libc::SIG_IGN);
        libc::signal(libc::SIGTTOU, libc::SIG_IGN);
        libc::sigemptyset(alarm.as_mut_ptr());
        libc::sigaddset(alarm.as_mut_ptr(), libc::SIGALRM);
        libc::pthread_sigmask(libc::SIG_UNBLOCK, alarm.as_ptr(), std::ptr::null_mut());
    }
    // Each thread does all of the above, so that none writes before the signals are set. But `alarm` would replace the time
    // that is left, so it isn't called again once the flag says that it was. The flag is set after the call: were it set
    // before, a thread held up in between would leave the others without an alarm.
    if !IS_ALARM_SET.load(Ordering::SeqCst) {
        // SAFETY: alarm has no preconditions, and SIGALRM has its handler by now.
        unsafe { libc::alarm(SECONDS_TO_SAY) };
        IS_ALARM_SET.store(true, Ordering::SeqCst);
    }
}

/// This process's id, for the names of the temporary files it makes. WebAssembly (WASI) has no
/// processes, and `std::process::id` panics there: the module is always process 1.
pub fn id() -> u32 {
    #[cfg(target_family = "wasm")]
    return 1;
    #[cfg(not(target_family = "wasm"))]
    return std::process::id();
}

/// Install `handler` for `sig` (SIG_IGN, SIG_DFL or a function), asserting in debug builds that the
/// kernel accepted it.
#[cfg(unix)]
fn set_signal(sig: libc::c_int, handler: libc::sighandler_t) {
    // SAFETY: signal(2) with a valid disposition; installing one has no memory preconditions
    // (what a HANDLER may do is argued where the handler is defined).
    let previous = unsafe { libc::signal(sig, handler) };
    debug_assert_ne!(previous, libc::SIG_ERR, "signal({sig}) refused");
}

/// From now on, a thread that aborts the process while its `errno` says "out of memory" writes `says` to standard error
/// and ends the process with status `code`, where the process would die of SIGABRT (a shell shows that as 134).
///
/// Where code that cannot go on without memory is refused it (a `Vec` that grows, a `Box`, a `String`), Rust prints
/// "memory allocation of N bytes failed" and aborts. Stable Rust offers no hook there, so the abort's signal is caught.
/// `abort(3)` raises it on the thread that calls it. What tells this abort from another is that thread's `errno`: the
/// system call that refused the allocator memory left ENOMEM there, and between the refusal and the abort Rust as a
/// rule only writes its line. To look at each allocation's result instead can be made exact, and was measured: about one
/// instruction in a hundred more, in every run.
///
/// Any other abort kills the process by the signal, as before: a bug in the program, a SIGABRT sent from outside.
///
/// The test is not exact, either way. It can miss: if Rust's line cannot be written (standard error is closed, or its
/// reader has gone), or Rust prints a backtrace after it (RUST_BACKTRACE is set), or the allocator refuses a size without asking the system, `errno` says something else, and the
/// process dies of the signal as before. And it can take too much: `errno` keeps its value until something else on the
/// thread sets it, so an abort after a refusal that the thread recovered from (a `try_reserve` that failed) is taken
/// for want of memory if nothing has set it in between. Rust's own line above `says`, or its absence, still tells the
/// two apart.
///
/// Forked children inherit the handler, and the forking thread's `errno`. Call it once; a second call changes nothing.
///
/// On Windows it does nothing: Rust aborts there with `__fastfail`, which raises no signal a handler could catch, so
/// the process ends with the fast-fail status as before.
pub fn exit_where_memory_ran_out(code: u8, says: &'static str) {
    #[cfg(unix)]
    on_unix(code, says);
    #[cfg(target_family = "wasm")]
    let _ = wasm_memory::ENDS.set((code, says));
    #[cfg(not(any(unix, target_family = "wasm")))]
    let _ = (code, says);
}

/// WebAssembly has no signals and no second thread to watch from, and a module's memory is fixed by its link (`--max-memory`): where it is used up, the allocator
/// refuses, and Rust aborts, which a page sees as a crash. [`Watch`] is the global allocator of the module, which looks at the module's memory before it
/// takes more of it and, past what it may hold, writes what [`exit_where_memory_ran_out`] was given and ends the module with that status, as the other systems do.
#[cfg(target_family = "wasm")]
pub mod wasm_memory {
    use std::alloc::{GlobalAlloc, Layout, System};
    use std::sync::OnceLock;

    /// What `exit_where_memory_ran_out` was given.
    pub(super) static ENDS: OnceLock<(u8, &'static str)> = OnceLock::new();

    /// The most the module's memory may come to, in bytes: what the link allows (1 GiB, `tools/cfg/wasm.toml`), less 24 MiB for what is not asked of this allocator (the stack of
    /// the engine's own, tables).
    pub const MOST: usize = (1 << 30) - (24 << 20);

    /// The system allocator, watched.
    pub struct Watch;

    fn held() -> usize {
        core::arch::wasm32::memory_size::<0>() * 65536
    }

    #[cold]
    fn over(asked: usize) -> ! {
        // The host ends the module by unwinding it, and what is cleaned up on the way may ask for memory again: that is not said twice, and not answered.
        static SAID: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
        if SAID.swap(true, std::sync::atomic::Ordering::Relaxed) {
            core::arch::wasm32::unreachable()
        }
        if let Some((code, says)) = ENDS.get() {
            use std::io::Write as _;
            let mut err = std::io::stderr();
            // how much was asked for, written without asking for memory
            let mut digits = [0u8; 20];
            let mut at = digits.len();
            let mut n = asked;
            loop {
                at -= 1;
                digits[at] = b'0' + (n % 10) as u8;
                n /= 10;
                if n == 0 {
                    break;
                }
            }
            let _ = err.write_all(b"antt: the last request was for ");
            let _ = err.write_all(&digits[at..]);
            let _ = err.write_all(b" bytes\n");
            let _ = err.write_all(says.as_bytes());
            let _ = err.flush();
            crate::exit_now(*code)
        }
        std::process::abort()
    }

    /// The system allocator asked first, and the module's memory looked at after: a request that a block that was given back can hold is answered, and the run ends only when the
    /// allocator has nothing (it returns null) or the memory had to grow past [`MOST`]. (Looking before, at what the memory would come to, refused such a request though the
    /// allocator could have served it from a free block.) What is free inside the memory is not known to this code, which is why the allocator is asked and not computed.
    // SAFETY: every call goes to the system allocator with the arguments it was given; the module's memory size is read before and after.
    unsafe impl GlobalAlloc for Watch {
        unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
            let before = held();
            // SAFETY: the caller's.
            let p = unsafe { System.alloc(layout) };
            if p.is_null() || grew_past(before) {
                over(layout.size());
            }
            p
        }
        unsafe fn alloc_zeroed(&self, layout: Layout) -> *mut u8 {
            let before = held();
            // SAFETY: the caller's.
            let p = unsafe { System.alloc_zeroed(layout) };
            if p.is_null() || grew_past(before) {
                over(layout.size());
            }
            p
        }
        unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
            // SAFETY: the caller's.
            unsafe { System.dealloc(ptr, layout) }
        }
        unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
            let before = held();
            // SAFETY: the caller's.
            let p = unsafe { System.realloc(ptr, layout, new_size) };
            if p.is_null() || grew_past(before) {
                over(new_size);
            }
            p
        }
    }

    /// Whether the memory has grown, since `before`, to more than [`MOST`].
    fn grew_past(before: usize) -> bool {
        let now = held();
        now > before && now > MOST
    }
}

#[cfg(unix)]
fn on_unix(code: u8, says: &'static str) {
    static ENDS: std::sync::OnceLock<(u8, &'static str)> = std::sync::OnceLock::new();
    if ENDS.set((code, says)).is_err() {
        return;
    }
    extern "C" fn on_abort(_: libc::c_int) {
        // (it reads the calling thread's errno and allocates nothing)
        let refused = std::io::Error::last_os_error().raw_os_error() == Some(libc::ENOMEM);
        if refused && let Some((code, says)) = ENDS.get() {
            // SAFETY: write and _exit are async-signal-safe (OnceLock::get is an acquire load of an initialized
            // cell); `says` is a static string, read for its own length; _exit never returns.
            unsafe {
                libc::write(2, says.as_ptr().cast(), says.len());
                libc::_exit(i32::from(*code));
            }
        }
        // SAFETY: signal and raise are async-signal-safe. The signal takes its default course.
        unsafe {
            libc::signal(libc::SIGABRT, libc::SIG_DFL);
            libc::raise(libc::SIGABRT);
        }
    }
    set_signal(
        libc::SIGABRT,
        on_abort as extern "C" fn(libc::c_int) as libc::sighandler_t,
    );
}

/// From now on the system gives this process no transparent huge pages, even where its allocator asks for them.
/// Children inherit this. Where the system refuses the call, or is not Linux, nothing changes.
pub fn no_huge_pages() {
    #[cfg(target_os = "linux")]
    {
        let (on, unused): (libc::c_ulong, libc::c_ulong) = (1, 0);
        // SAFETY: the call takes and returns plain numbers and touches no memory of ours.
        unsafe { libc::prctl(libc::PR_SET_THP_DISABLE, on, unused, unused, unused) };
    }
}

/// Whether another process group is in the foreground of standard error's terminal. Windows has
/// no process groups in a terminal's foreground: there it is always `false`.
#[cfg(unix)]
pub fn is_a_background_job() -> bool {
    // SAFETY: both calls take and return plain numbers and touch no memory of ours.
    let (in_front, own) = unsafe { (libc::tcgetpgrp(libc::STDERR_FILENO), libc::getpgrp()) };
    in_front != -1 && in_front != own
}

/// See the unix one: Windows has no foreground process group.
#[cfg(not(unix))]
pub fn is_a_background_job() -> bool {
    false
}

/// Whether a process with this id exists right now (`kill(pid, 0)`: no signal is sent). A process
/// of another user's counts as existing (EPERM).
#[cfg(unix)]
pub fn pid_alive(pid: u32) -> bool {
    let Ok(pid) = libc::pid_t::try_from(pid) else {
        return false;
    };
    if pid <= 0 {
        return false;
    }
    // SAFETY: kill with signal 0 performs only the existence and permission check.
    let r = unsafe { libc::kill(pid, 0) };
    r == 0 || std::io::Error::last_os_error().raw_os_error() == Some(libc::EPERM)
}

/// WebAssembly has no other process to ask about: none exists.
#[cfg(not(any(unix, windows)))]
pub fn pid_alive(_pid: u32) -> bool {
    false
}

/// Whether a process with this id exists and has not exited. A process the caller may not open
/// counts as existing (ERROR_ACCESS_DENIED), as EPERM does on unix.
#[cfg(windows)]
pub fn pid_alive(pid: u32) -> bool {
    use std::ffi::c_void;
    const PROCESS_QUERY_LIMITED_INFORMATION: u32 = 0x1000;
    const ERROR_ACCESS_DENIED: i32 = 5;
    const STILL_ACTIVE: u32 = 259;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn OpenProcess(access: u32, inherit: i32, pid: u32) -> *mut c_void;
        fn GetExitCodeProcess(process: *mut c_void, code: *mut u32) -> i32;
        fn CloseHandle(handle: *mut c_void) -> i32;
    }
    if pid == 0 {
        return false;
    }
    // SAFETY: OpenProcess takes plain numbers and returns a handle we own, or null.
    let process = unsafe { OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid) };
    if process.is_null() {
        return std::io::Error::last_os_error().raw_os_error() == Some(ERROR_ACCESS_DENIED);
    }
    let mut code = 0u32;
    // SAFETY: `process` is the open handle above, `code` a valid place for the exit code; the
    // handle is closed once, here.
    unsafe {
        let ok = GetExitCodeProcess(process, &mut code) != 0;
        CloseHandle(process);
        ok && code == STILL_ACTIVE
    }
}

/// This process's resident bytes, excluding address space it only reserved.
#[cfg(target_os = "macos")]
pub fn resident_bytes() -> Option<u64> {
    let mut info = std::mem::MaybeUninit::<libc::proc_taskinfo>::uninit();
    let size = size_of::<libc::proc_taskinfo>() as libc::c_int;
    // SAFETY: getpid takes no arguments. PROC_PIDTASKINFO writes at most `size` bytes
    // to the aligned buffer for one proc_taskinfo and returns the number written.
    let written = unsafe {
        libc::proc_pidinfo(
            libc::getpid(),
            libc::PROC_PIDTASKINFO,
            0,
            info.as_mut_ptr().cast(),
            size,
        )
    };
    if written != size {
        return None;
    }
    // SAFETY: the call filled the whole proc_taskinfo.
    Some(unsafe { info.assume_init() }.pti_resident_size)
}

/// The machine's physical memory in bytes. macOS page sizes vary by architecture.
#[cfg(target_os = "macos")]
pub fn physical_memory() -> Option<u64> {
    // SAFETY: sysconf takes only the name of the value to read.
    let (pages, size) = unsafe {
        (
            libc::sysconf(libc::_SC_PHYS_PAGES),
            libc::sysconf(libc::_SC_PAGESIZE),
        )
    };
    if pages <= 0 || size <= 0 {
        return None;
    }
    (pages as u64).checked_mul(size as u64)
}

/// The load commands of the image that holds `code`, a function of the caller's, and those of the main program where that is
/// another image: a program can have its code in a dynamic library. Each is what [`load_commands_at`] copies. They are the
/// ones of the files that were loaded, even if a rebuild has since put others at their paths. `None` where the loader does not
/// know one of the two images, or one is not of the kind that it has to be.
#[cfg(target_os = "macos")]
pub fn own_load_commands(code: fn()) -> Option<(Vec<u8>, Option<Vec<u8>>)> {
    // (libc's binding of this call is deprecated in favor of the crate mach2; one declaration
    // here costs less than a dependency)
    unsafe extern "C" {
        /// dyld's header of loaded image `index`, or null: `<mach-o/dyld.h>`.
        fn _dyld_get_image_header(index: u32) -> *const u8;
    }
    // MH_EXECUTE, a program; MH_DYLIB and MH_BUNDLE, the kinds of library that dyld loads
    const EXECUTE: &[u32] = &[2];
    const LIBRARY: &[u32] = &[6, 8];
    let mut found = std::mem::MaybeUninit::<libc::Dl_info>::zeroed();
    // SAFETY: dladdr only compares the address with those of the loaded images, and writes a Dl_info into `found`, which is a
    // valid place for one.
    if unsafe { libc::dladdr(code as *const libc::c_void, found.as_mut_ptr()) } == 0 {
        return None;
    }
    // SAFETY: all zeros is a Dl_info (null pointers and an address of 0), and the call wrote over it.
    let own = unsafe { found.assume_init() }
        .dli_fbase
        .cast_const()
        .cast::<u8>();
    // SAFETY: the call takes a number and returns a pointer that the loader owns, or null.
    let program = unsafe { _dyld_get_image_header(0) };
    // Image 0 is the main executable, unless DYLD_INSERT_LIBRARIES put a library before it. Such a library can change what the
    // program does and no id covers it, so there the kind check gives nothing.
    // SAFETY: null, or the header of an image that was loaded at the launch: the main executable or an inserted library.
    // Neither is unloaded while the process runs.
    let commands = unsafe { load_commands_at(program, EXECUTE) }?;
    if own == program {
        return Some((commands, None));
    }
    // SAFETY: null, or the header of the image that holds `code`. That one stays loaded while there is a `fn()` into it.
    let of_library = unsafe { load_commands_at(own, LIBRARY) }?;
    Some((of_library, Some(commands)))
}

/// A copy of the load commands behind a 64-bit Mach-O header: the bytes after it, `sizeofcmds` long. `None` if the header is
/// null, not a 64-bit one, or of a file type that is not among `kinds`.
///
/// # Safety
/// `header` is null, or points at the header of an image that dyld has mapped and does not unload during the call.
#[cfg(target_os = "macos")]
unsafe fn load_commands_at(header: *const u8, kinds: &[u32]) -> Option<Vec<u8>> {
    // MH_MAGIC_64: a 64-bit header, in this machine's byte order; and that header's length
    const MAGIC_64: u32 = 0xfeed_facf;
    const HEADER_64: usize = 32;
    if header.is_null() {
        return None;
    }
    // SAFETY: a non-null `header` points at a mapped Mach-O header, at least 28 bytes, aligned to
    // 4. Its first field is `magic`, `filetype` is at byte 12 and `sizeofcmds` at byte 20, in the
    // 32-bit and the 64-bit header alike.
    let (magic, kind, size) = unsafe {
        (
            header.cast::<u32>().read(),
            header.add(12).cast::<u32>().read(),
            header.add(20).cast::<u32>().read(),
        )
    };
    if magic != MAGIC_64 || !kinds.contains(&kind) {
        return None;
    }
    // SAFETY: in a 64-bit image the load commands follow the 32-byte header directly, `sizeofcmds`
    // bytes in all, and the linker maps them with the header in the first segment. The image stays
    // loaded during the call, and nothing writes to that segment.
    Some(unsafe { std::slice::from_raw_parts(header.add(HEADER_64), size as usize) }.to_vec())
}

/// A module that the loader mapped into this process: the program, or a DLL ([`own_modules`]).
#[cfg(windows)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Module(usize);

/// The module that holds `code`, a function of the caller's, and the main program where that is another module: a program can
/// have its code in a DLL. `None` where the loader does not know one of them.
#[cfg(windows)]
pub fn own_modules(code: fn()) -> Option<(Module, Option<Module>)> {
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetModuleHandleW(name: *const u16) -> *mut c_void;
        fn GetModuleHandleExW(flags: u32, address: *const u16, module: *mut *mut c_void) -> i32;
    }
    // GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS: the second argument is an address in the module, not a name;
    // GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT: the call counts no use of it
    const FROM_ADDRESS: u32 = 4;
    const UNCHANGED_REFCOUNT: u32 = 2;
    // SAFETY: with no name it gives the address of the program's own image, and counts no use of it.
    let program = unsafe { GetModuleHandleW(std::ptr::null()) };
    let mut own = std::ptr::null_mut();
    // SAFETY: with FROM_ADDRESS the call only looks up which module holds the address. It writes a handle, or null, into `own`.
    let found = unsafe {
        GetModuleHandleExW(
            FROM_ADDRESS | UNCHANGED_REFCOUNT,
            code as *const u16,
            &mut own,
        )
    };
    if found == 0 || own.is_null() || program.is_null() {
        return None;
    }
    let module = |it: *mut c_void| Module(it.expose_provenance());
    Some((module(own), (own != program).then(|| module(program))))
}

/// `len` bytes of a module, `at` bytes from where the loader mapped it into this process. They are the ones
/// of the file that was loaded, even if a rebuild has since put another file at its path. `None` if not all of them are there.
#[cfg(windows)]
pub fn image_of(module: Module, at: u32, len: usize) -> Option<Vec<u8>> {
    use std::ffi::c_void;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetCurrentProcess() -> *mut c_void;
        fn ReadProcessMemory(
            process: *mut c_void,
            from: *const c_void,
            to: *mut c_void,
            len: usize,
            read: *mut usize,
        ) -> i32;
    }
    let base = std::ptr::with_exposed_provenance::<c_void>(module.0);
    let (mut bytes, mut read) = (vec![0; len], 0);
    // SAFETY: the system copies `len` bytes into `bytes`, which has so many, and fails where the source cannot be read.
    let done = unsafe {
        ReadProcessMemory(
            GetCurrentProcess(),
            base.wrapping_byte_add(at as usize),
            bytes.as_mut_ptr().cast(),
            len,
            &mut read,
        )
    };
    (done != 0 && read == len).then_some(bytes)
}

/// What Windows says of the machine's memory, in bytes ([`machine_memory`]).
#[cfg(windows)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct MachineMemory {
    /// the physical memory that the machine has (`ullTotalPhys`)
    pub total: u64,
    /// the physical memory that can be reused at once, without writing its contents to disk (`ullAvailPhys`)
    pub available: u64,
    /// how much more this process can commit: the least of its own limit and the system's (`ullAvailPageFile`)
    pub commit_left: u64,
}

/// What the machine has, and what is left of it, as `GlobalMemoryStatusEx` says; `None` if it refuses.
/// It allocates nothing and takes no lock of ours.
#[cfg(windows)]
pub fn machine_memory() -> Option<MachineMemory> {
    /// `MEMORYSTATUSEX` of sysinfoapi.h: two `DWORD`s, then seven `DWORDLONG`s
    #[repr(C)]
    struct Status {
        length: u32,
        memory_load: u32,
        total_phys: u64,
        avail_phys: u64,
        total_page_file: u64,
        avail_page_file: u64,
        total_virtual: u64,
        avail_virtual: u64,
        avail_extended_virtual: u64,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GlobalMemoryStatusEx(status: *mut Status) -> i32;
    }
    let mut status = Status {
        length: size_of::<Status>() as u32,
        memory_load: 0,
        total_phys: 0,
        avail_phys: 0,
        total_page_file: 0,
        avail_page_file: 0,
        total_virtual: 0,
        avail_virtual: 0,
        avail_extended_virtual: 0,
    };
    // SAFETY: `status` is a valid place of the size that `length` says, and the call writes into it alone.
    let done = unsafe { GlobalMemoryStatusEx(&mut status) };
    (done != 0).then_some(MachineMemory {
        total: status.total_phys,
        available: status.avail_phys,
        commit_left: status.avail_page_file,
    })
}

/// The working set of this process in bytes: the pages of it that are in memory now (`WorkingSetSize` of
/// `GetProcessMemoryInfo`), as `VmRSS` is on Linux. Address space that is reserved, or committed but never touched
/// (the unused part of a thread's stack, a heap that the program committed whole), is not in it. `None` if the call fails.
/// It allocates nothing and takes no lock of ours.
#[cfg(windows)]
pub fn working_set_bytes() -> Option<u64> {
    memory_counters().map(|(working_set, _)| working_set)
}

/// The memory that this process has committed, in bytes (`PrivateUsage` of `GetProcessMemoryInfo`): what Windows charges
/// against the system's commit limit, touched or not. Reserved address space is not in it. `None` if the call fails.
/// It allocates nothing and takes no lock of ours.
#[cfg(windows)]
pub fn committed_bytes() -> Option<u64> {
    memory_counters().map(|(_, private)| private)
}

/// The working set and the private (committed) bytes of this process.
#[cfg(windows)]
fn memory_counters() -> Option<(u64, u64)> {
    use std::ffi::c_void;
    /// `PROCESS_MEMORY_COUNTERS_EX` of psapi.h: two `DWORD`s, then eight `SIZE_T`s
    #[repr(C)]
    struct Counters {
        cb: u32,
        page_fault_count: u32,
        peak_working_set_size: usize,
        working_set_size: usize,
        quota_peak_paged_pool_usage: usize,
        quota_paged_pool_usage: usize,
        quota_peak_non_paged_pool_usage: usize,
        quota_non_paged_pool_usage: usize,
        pagefile_usage: usize,
        peak_pagefile_usage: usize,
        private_usage: usize,
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetCurrentProcess() -> *mut c_void;
        /// `GetProcessMemoryInfo` of psapi.h, as Kernel32.dll exports it since Windows 7
        fn K32GetProcessMemoryInfo(process: *mut c_void, counters: *mut Counters, cb: u32) -> i32;
    }
    let mut counters = Counters {
        cb: size_of::<Counters>() as u32,
        page_fault_count: 0,
        peak_working_set_size: 0,
        working_set_size: 0,
        quota_peak_paged_pool_usage: 0,
        quota_paged_pool_usage: 0,
        quota_peak_non_paged_pool_usage: 0,
        quota_non_paged_pool_usage: 0,
        pagefile_usage: 0,
        peak_pagefile_usage: 0,
        private_usage: 0,
    };
    // SAFETY: the pseudo-handle of the current process needs no closing and has the access that the call asks for;
    // `counters` is a valid place of the size that `cb` says, and the call writes into it alone.
    let done = unsafe { K32GetProcessMemoryInfo(GetCurrentProcess(), &mut counters, counters.cb) };
    (done != 0).then_some((
        counters.working_set_size as u64,
        counters.private_usage as u64,
    ))
}

/// Who an open file or folder is on a volume whose file ids stand still: the volume's serial number and the file's 128-bit id
/// (`FILE_ID_INFO`). Two of these are equal only if both handles name the same file.
#[cfg(windows)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct FileId {
    volume: u64,
    file: [u8; 16],
}

/// The [`FileId`] of an open file or folder, or `None` if it cannot be given with the guarantee below.
///
/// What Microsoft documents (`BY_HANDLE_FILE_INFORMATION`, `FILE_ID_INFO`): the volume serial number and the file id identify a file on one
/// computer, and two OPEN handles are of the same file if both are equal. A file that has an open handle is not freed, so while the caller
/// holds `file` open, no other file gets its id. (After the last handle is closed, NTFS may give the id away again, rarely: its low 16 bits
/// above the index are a sequence number that counts up for each reuse of the record. So an id that was read once and kept is no proof
/// once the file is closed. The caller must compare with the id of a handle that it still holds.)
///
/// `None` unless both of these hold, so that every volume that is not known to be fit is refused:
/// - `GetFileInformationByHandleEx` gives a `FileIdInfo` that is not all zero. FAT, FAT32 and exFAT answer `ERROR_INVALID_PARAMETER`; their
///   ids, if they had any, would come from the place of the directory entry and change on a rename ([MS-FSCC], Appendix B).
/// - The volume says `FILE_SUPPORTS_OPEN_BY_FILE_ID`, which NTFS and ReFS always set and a share on the network does not (measured: a
///   loopback SMB share of an NTFS volume answers the id but not the flag). An id that a server makes up for several file systems behind one share
///   need not be unique.
///
/// The file need not be opened for more than `FILE_READ_ATTRIBUTES`. A folder is opened for this with `FILE_FLAG_BACKUP_SEMANTICS`.
#[cfg(windows)]
pub fn file_id(file: &std::fs::File) -> Option<FileId> {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    /// `FILE_ID_INFO` of winbase.h: a `ULONGLONG`, then a `FILE_ID_128` (16 bytes)
    #[repr(C)]
    struct Info {
        volume: u64,
        file: [u8; 16],
    }
    /// `FileIdInfo` of `FILE_INFO_BY_HANDLE_CLASS`
    const FILE_ID_INFO: i32 = 18;
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandleEx(
            file: *mut c_void,
            class: i32,
            info: *mut Info,
            size: u32,
        ) -> i32;
        /// every out-parameter may be null
        fn GetVolumeInformationByHandleW(
            file: *mut c_void,
            volume_name: *mut u16,
            volume_name_size: u32,
            serial: *mut u32,
            max_component: *mut u32,
            flags: *mut u32,
            file_system_name: *mut u16,
            file_system_name_size: u32,
        ) -> i32;
    }
    let handle = file.as_raw_handle();
    let mut info = Info {
        volume: 0,
        file: [0; 16],
    };
    // SAFETY: `handle` is open for as long as `file` is borrowed; `info` is a valid place of the size that the call is told, and the call writes into it alone.
    let done = unsafe {
        GetFileInformationByHandleEx(handle, FILE_ID_INFO, &mut info, size_of::<Info>() as u32)
    };
    if done == 0 {
        return None;
    }
    let mut flags = 0u32;
    // SAFETY: as above; the names and the serial number are not asked for (null, size 0), and `flags` is a valid place that the call writes into alone.
    let done = unsafe {
        GetVolumeInformationByHandleW(
            handle,
            std::ptr::null_mut(),
            0,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
            &mut flags,
            std::ptr::null_mut(),
            0,
        )
    };
    if done == 0 {
        return None;
    }
    judge(info.volume, info.file, flags)
}

/// `file_id`'s verdict on what the two calls said: an id that is all zeros is none, and the volume must say `FILE_SUPPORTS_OPEN_BY_FILE_ID`.
#[cfg(windows)]
fn judge(volume: u64, file: [u8; 16], flags: u32) -> Option<FileId> {
    const FILE_SUPPORTS_OPEN_BY_FILE_ID: u32 = 0x0100_0000;
    (file != [0; 16] && flags & FILE_SUPPORTS_OPEN_BY_FILE_ID != 0)
        .then_some(FileId { volume, file })
}

/// How many names (hard links) the open file has: `nNumberOfLinks` of `BY_HANDLE_FILE_INFORMATION`, which `GetFileInformationByHandle` fills in.
/// Microsoft documents it as "the number of links to this file. For the FAT file system this member is always 1. For the NTFS file system, it can be
/// more than 1", and says that the call "may fail, return partial information, or full information" depending on the file system and the server.
/// `None` if the call fails. The same number as `MetadataExt::nlink` gives on Unix, which `std` offers on Windows only under an unstable feature.
///
/// The file need not be opened for more than `FILE_READ_ATTRIBUTES`.
#[cfg(windows)]
pub fn link_count(file: &std::fs::File) -> Option<u32> {
    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    /// `BY_HANDLE_FILE_INFORMATION` of fileapi.h: a `DWORD` of attributes, three `FILETIME`s (two `DWORD`s each), the volume's serial number,
    /// the size (two `DWORD`s), the number of links, and the file index (two `DWORD`s)
    #[repr(C)]
    struct Info {
        attributes: u32,
        times: [u32; 6],
        volume_serial_number: u32,
        size: [u32; 2],
        number_of_links: u32,
        index: [u32; 2],
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn GetFileInformationByHandle(file: *mut c_void, info: *mut Info) -> i32;
    }
    let mut info = Info {
        attributes: 0,
        times: [0; 6],
        volume_serial_number: 0,
        size: [0; 2],
        number_of_links: 0,
        index: [0; 2],
    };
    // SAFETY: the handle is open for as long as `file` is borrowed; `info` is a valid place of the size that the structure has, and the call writes into it alone.
    let done = unsafe { GetFileInformationByHandle(file.as_raw_handle(), &mut info) };
    (done != 0).then_some(info.number_of_links)
}

#[cfg(all(test, windows))]
mod tests {
    use std::os::windows::fs::OpenOptionsExt;

    /// `FILE_FLAG_BACKUP_SEMANTICS`, which opens a folder, and `FILE_READ_ATTRIBUTES`
    fn open(path: &std::path::Path) -> std::io::Result<std::fs::File> {
        let all = 0x1 | 0x2 | 0x4;
        let mut open = std::fs::OpenOptions::new();
        open.access_mode(0x80)
            .share_mode(all)
            .custom_flags(0x0200_0000);
        open.open(path)
    }

    /// A function of this program is in the program, so there is one module. One of a DLL is in that DLL, and the program comes beside it.
    #[test]
    fn a_function_is_in_the_module_that_holds_its_code() {
        #[link(name = "kernel32")]
        unsafe extern "system" {
            fn GetProcAddress(module: *mut std::ffi::c_void, name: *const u8) -> *const ();
            fn GetModuleHandleA(name: *const u8) -> *mut std::ffi::c_void;
        }
        fn here() {}
        let (program, other) = super::own_modules(here).expect("the program's module");
        assert_eq!(other, None);
        // SAFETY: both names end with a zero byte, and every process has kernel32.
        let code = unsafe {
            GetProcAddress(
                GetModuleHandleA(c"kernel32.dll".as_ptr().cast()),
                c"GetTickCount".as_ptr().cast(),
            )
        };
        assert!(!code.is_null());
        // SAFETY: it is the address of a function, and nobody calls it by this type.
        let code = unsafe { std::mem::transmute::<*const (), fn()>(code) };
        let (dll, other) = super::own_modules(code).expect("the DLL's module");
        assert_ne!(dll, program);
        assert_eq!(other, Some(program));

        // Each begins as an image does, and nothing is read from beyond it.
        for module in [program, dll] {
            assert_eq!(super::image_of(module, 0, 2).as_deref(), Some(&b"MZ"[..]));
        }
        let headers = |module| super::image_of(module, 0, 0x400).expect("its headers");
        assert_ne!(headers(program), headers(dll));
        assert_eq!(super::image_of(super::Module(0), 0, 2), None);
    }

    /// What the volume and the id must say. A FAT volume gives no id at all, and a share on the network has the id but not the flag (both measured).
    #[test]
    fn an_id_counts_only_where_the_volume_says_that_ids_stand_still() {
        let (open_by_id, other_flags) = (0x0100_0000, 0x00c7_00fe);
        let id = [1; 16];
        assert!(super::judge(7, id, open_by_id).is_some());
        assert!(super::judge(7, id, open_by_id | other_flags).is_some());
        assert_eq!(
            super::judge(7, id, other_flags),
            None,
            "a share on the network"
        );
        assert_eq!(super::judge(7, id, 0), None);
        assert_eq!(super::judge(7, [0; 16], open_by_id), None, "no id");
        assert_ne!(
            super::judge(7, id, open_by_id),
            super::judge(8, id, open_by_id)
        );
        assert_ne!(
            super::judge(7, id, open_by_id),
            super::judge(7, [2; 16], open_by_id)
        );
    }

    /// A folder keeps its id when it is renamed or looked at again, another folder has another, and a file has one too.
    #[test]
    fn a_folder_has_an_id_that_a_rename_keeps() {
        let dir = std::env::temp_dir().join(format!("antt-file-id-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        let (a, b) = (dir.join("a"), dir.join("b"));
        std::fs::create_dir_all(&a).expect("a folder");
        std::fs::create_dir_all(&b).expect("a folder");
        let held = open(&a).expect("held");
        let id = super::file_id(&held)
            .expect("an id: the temporary folder is on a local NTFS or ReFS volume");
        assert_eq!(super::file_id(&open(&a).expect("again")), Some(id));
        assert_ne!(super::file_id(&open(&b).expect("another")), Some(id));
        let moved = dir.join("moved");
        std::fs::rename(&a, &moved).expect("renamed while held");
        assert_eq!(super::file_id(&held), Some(id));
        assert_eq!(super::file_id(&open(&moved).expect("moved")), Some(id));
        std::fs::write(dir.join("f"), "").expect("a file");
        assert!(super::file_id(&open(&dir.join("f")).expect("a file")).is_some());
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// A file has one name, and two once a hard link is made to it. (Both are on the volume of the temporary folder: NTFS or ReFS, which have links.)
    #[test]
    fn a_hard_link_is_a_second_name() {
        let dir = std::env::temp_dir().join(format!("antt-link-count-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).expect("folder");
        let (a, b) = (dir.join("a"), dir.join("b"));
        std::fs::write(&a, "x").expect("write");
        assert_eq!(
            super::link_count(&std::fs::File::open(&a).expect("open")),
            Some(1)
        );
        std::fs::hard_link(&a, &b).expect("hard link");
        assert_eq!(
            super::link_count(&std::fs::File::open(&a).expect("open")),
            Some(2)
        );
        assert_eq!(
            super::link_count(&std::fs::File::open(&b).expect("open")),
            Some(2)
        );
        std::fs::remove_file(&b).expect("remove");
        assert_eq!(
            super::link_count(&std::fs::File::open(&a).expect("open")),
            Some(1)
        );
        let _ = std::fs::remove_dir_all(&dir);
    }
}

#[cfg(all(test, unix))]
mod tests_unix {
    // These tests run only on Unix. On Windows, `pid_alive` uses a different implementation
    // (`OpenProcess` / `GetExitCodeProcess`) and is not covered by these Unix tests.

    use std::io::Write as _;
    use std::os::fd::AsRawFd as _;
    use std::os::unix::process::ExitStatusExt as _;
    use std::process::Command;
    use std::time::{Duration, Instant};

    /// The current process exists.
    #[test]
    fn the_current_process_is_alive() {
        assert!(super::pid_alive(std::process::id()));
    }

    /// PID 0 is not a process: it is refused.
    #[test]
    fn pid_zero_is_not_alive() {
        assert!(!super::pid_alive(0));
    }

    /// A pid that does not fit in `pid_t` is refused.
    #[test]
    fn a_pid_too_large_is_refused() {
        assert!(!super::pid_alive(u32::MAX));
    }

    /// Set in the run of `later_threads_do_not_put_off_the_abort` that aborts.
    const ABORTS: &str = "ANTT_PROCESS_SYS_ABORTS";

    /// Threads come to `say_and_abort` 0.9 s apart, with a full pipe that nobody reads as standard error. The abort
    /// begins a second after the first, where an alarm set anew by each of the five would come after 4.6 s.
    #[test]
    fn later_threads_do_not_put_off_the_abort() {
        if std::env::var_os(ABORTS).is_some() {
            come_one_after_another();
        }

        let (reader, writer) = std::io::pipe().unwrap();
        fill(&writer);
        let name = "tests_unix::later_threads_do_not_put_off_the_abort";
        let mut again = Command::new(std::env::current_exe().unwrap());
        again
            .args(["--exact", name, "--nocapture"])
            .env(ABORTS, "1");
        let output = again.stderr(writer).output().unwrap();
        drop(reader);

        assert_eq!(output.status.signal(), Some(libc::SIGABRT));
        // The last beat shows when the abort began. The process may end later, once its core is dumped. An abort that
        // came at once would mean that no write waited, and would show nothing.
        let said = String::from_utf8_lossy(&output.stdout);
        let mut beats = said.lines().filter_map(|it| it.strip_prefix("beat "));
        let last: u64 = beats.next_back().expect("a beat").parse().unwrap();
        assert!(
            (500..2500).contains(&last),
            "the last beat came after {last} ms"
        );
    }

    /// Prints the milliseconds since the first thread came, until the process ends.
    fn come_one_after_another() -> ! {
        let begun = Instant::now();
        for k in 0..5 {
            std::thread::spawn(move || {
                std::thread::sleep(Duration::from_millis(900 * k));
                super::say_and_abort(|| "nobody reads this\n".into())
            });
        }
        while begun.elapsed() < Duration::from_secs(20) {
            println!("beat {}", begun.elapsed().as_millis());
            std::thread::sleep(Duration::from_millis(20));
        }
        std::process::exit(0)
    }

    /// Writes to the pipe until it takes no more.
    fn fill(mut pipe: &std::io::PipeWriter) {
        let set_flags = |flags: libc::c_int| {
            // SAFETY: fcntl with F_SETFL on an open descriptor touches no memory.
            let result = unsafe { libc::fcntl(pipe.as_raw_fd(), libc::F_SETFL, flags) };
            assert_eq!(result, 0);
        };
        set_flags(libc::O_NONBLOCK);
        for size in [4096, 1] {
            let why = loop {
                if let Err(why) = pipe.write(&[b'.'; 4096][..size]) {
                    break why;
                }
            };
            assert_eq!(why.kind(), std::io::ErrorKind::WouldBlock);
        }
        set_flags(0);
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests_macos {
    use super::own_load_commands;

    fn here() {}

    /// The address of a function in a library. It is never called: only its address is looked up.
    fn in_libc() -> fn() {
        // SAFETY: both are pointers to functions.
        unsafe { std::mem::transmute::<unsafe extern "C" fn() -> libc::pid_t, fn()>(libc::getpid) }
    }

    /// The code of a test is in the program itself: one image, and no second one.
    #[test]
    fn a_function_of_the_program_gives_the_programs_commands_alone() {
        let (own, program) = own_load_commands(here).expect("the program's header");
        assert!(!own.is_empty());
        assert_eq!(program, None);
    }

    /// A function in a dynamic library gives the commands of that library, and the program's beside them.
    #[test]
    fn a_function_of_a_library_gives_the_librarys_commands_and_the_programs() {
        let (library, program) = own_load_commands(in_libc()).expect("both headers");
        let (alone, _) = own_load_commands(here).expect("the program's header");
        assert!(!library.is_empty());
        assert_ne!(library, alone);
        assert_eq!(program, Some(alone));
    }

    /// With a library that DYLD_INSERT_LIBRARIES put before the program there is no answer: nothing else tells of that library.
    /// (The test starts itself again, with one that is on every Mac.)
    #[test]
    fn an_inserted_library_leaves_no_answer() {
        const NAME: &str = "tests_macos::an_inserted_library_leaves_no_answer";
        const INSERT: &str = "DYLD_INSERT_LIBRARIES";
        if std::env::var_os(INSERT).is_some() {
            assert_eq!(own_load_commands(here), None);
            // nor for code in a library: the inserted one is not taken for the main program
            assert_eq!(own_load_commands(in_libc()), None);
            return;
        }
        let run = std::process::Command::new(std::env::current_exe().unwrap())
            .args([NAME, "--exact"])
            .env(INSERT, "/usr/lib/libz.1.dylib")
            .output()
            .unwrap();
        let said = String::from_utf8_lossy(&run.stdout);
        assert!(run.status.success() && said.contains("1 passed"), "{said}");
    }

    /// Null, another magic number, and a kind that was not asked for give nothing.
    #[test]
    fn a_header_that_is_not_of_the_kind_gives_nothing() {
        let image = |magic: u32, kind: u32| [magic, 0, 0, kind, 1, 8, 0, 0, 7, 9];
        // SAFETY: each header is null, or an array laid out as a 64-bit header with 8 bytes of commands.
        let read = |it: *const u32| unsafe { super::load_commands_at(it.cast(), &[6, 8]) };
        let bytes = [7u32, 9].map(u32::to_ne_bytes).concat();
        assert_eq!(read(image(0xfeed_facf, 6).as_ptr()), Some(bytes));
        assert_eq!(read(std::ptr::null()), None);
        assert_eq!(read(image(0xfeed_face, 6).as_ptr()), None);
        assert_eq!(read(image(0xfeed_facf, 2).as_ptr()), None);
    }
}
