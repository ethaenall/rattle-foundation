# Rattle on Windows

This page says how to get the Rattle compiler onto a Windows machine today, how to build and run a first program with it, and what does not work yet. Every step comes from a script or test in this repository, and each one names it. Read [What is missing](#what-is-missing) before you start.

Short version:

- Every release has a package for Windows, `rattle-x86_64-windows.zip` on the [releases page](https://github.com/rattle-foundation/rattle/releases): `rattle.exe`, `rattle_host.dll`, the standard library, `cargo-rattle`, `build.cmd` and examples. There is no installer.
- GitHub also builds that package from a commit once a week, and tests it on a Windows runner ([how](../../docs/ci.md#the-windows-package)). That zip is an artifact of the run, for testing, and not a release.
- To build `rattle.exe` yourself takes a Linux x86-64 machine and a Windows x86-64 machine.
- The programs it makes run on Windows. **Nothing about them is proved**: [a model](../../win-model/win-user/README.md) of 88 Windows functions exists, but no proof uses it yet, so the compiler refuses every proof step for Windows. A build with no proof [checks each index, sum, division and shift as the program runs](#bounds-and-overflow-checks).
- It is a preview. [`docs/project/FUNCTIONALITY-CHECKLIST.yaml`](../../docs/project/FUNCTIONALITY-CHECKLIST.yaml) lists "The Rattle compiler runs on Windows" and "Compile programs for Windows x86-64 and ARM64" ([#30](https://github.com/rattle-foundation/rattle/issues/30)) as `No`.

## Download `rattle.exe`

Take `rattle-x86_64-windows.zip` and `SHA256SUMS` from the release page, check the sum, and unpack the zip anywhere:

    certutil -hashfile rattle-x86_64-windows.zip SHA256

Open a Command Prompt in the folder it made and run `build.cmd hello.rt hello.exe`, then `hello.exe`. For a project, put the folder on your `PATH` and run `cargo-rattle new hello` (it needs Python 3.11 or later), then `cargo-rattle run` and `cargo-rattle build --release` in `hello`. [`cargo-rattle.exe`](../../stack/cargo-rattle/windows/launcher.rs) is what lets `cargo rattle ...` find the script. `cargo-rattle prove` says that nothing is proved on Windows and exits with 1.

The package has the layout that [the layout page](package-layout.md) describes. The workflow `windows-package.yml` makes the same layout from the tree: it unpacks the zip, runs [`tests/windows/build`](../tests/windows/build/README.md), and runs `cargo-rattle new`, `run` and `build --release` with it.

## What building it yourself needs

| Machine | Needs | Why |
|---|---|---|
| Linux, x86-64 with AVX2 | The prerequisites of [building from source](../README.md#building-from-source): about 12 cores, 32 GiB of memory, rustup, Bash 4.4 or later, GNU coreutils, and `python3` for `windows.sh` | `bootstrap.sh` builds the compiler there, and `bootstrap/windows.sh` cross-compiles `rattle.exe` |
| Windows, x86-64 | 64-bit Windows PowerShell 5.1, rustup and the Visual Studio build tools. The tests ran on Windows Server 2025 with 16 cores | `build.ps1` builds the compiler's Rust half as a DLL |

Windows ARM64 is not covered. The compiler targets x86-64 Windows only (`x86_64-windows`).

On the Windows machine, use a checkout in which `antt/` holds real files and not symlinks. `build.ps1` stops and says so if it finds a symlink that was checked out as a small text file. Three tracked paths of this repository are refused by Git for Windows; a copy made on Linux with `cp -rL` works too.

## Build `rattle.exe` yourself

The compiler is written in Rattle, so a Windows build starts from a Linux one. The steps below are those of [`bootstrap/windows.sh`](../bootstrap/windows.sh) and [`bootstrap/image/windows`](../bootstrap/image/windows/README.md). Run the Linux steps in `rattle/`.

1. **On Linux, build the compiler.** It takes four to six hours.

       ./bootstrap.sh

   The result is `build/rattle`. [The Linux bootstrap record](bootstrap-linux.md) shows what a run looks like.

2. **On Linux, write the shims.** They are the list of functions that the DLL has to export. It takes a few seconds.

       bash bootstrap/image/windows/write-shims.sh build/rattle OUT

   It writes `OUT/antt.shims` and prints how many functions it holds. A Linux stage 2 also writes `build/stage2/rattle.imports`. It is optional, and it lets the next step check the DLL against what the compiler imports.

3. **Copy `antt.shims` (and `rattle.imports`) to the Windows machine.** On it, in 64-bit Windows PowerShell, from `rattle\`:

       bootstrap\image\windows\build.ps1 -Shims C:\path\antt.shims -Imports C:\path\rattle.imports

   The first run downloads 16 crates from crates.io, and the lock file is enforced. The fat-LTO build takes about 15 to 20 minutes on 16 cores. It writes `build\windows-host\rattle_host.dll` (about 56 MB) and ends with a line like this one, from the run of the pull request that added the script:

       test-host: ok (141 exports, all 141 shims found, all 141 imports of the compiler found, 3 calls made)

4. **Copy the DLL back to Linux, and build `rattle.exe` there.**

       bash bootstrap/windows.sh PATH/TO/rattle_host.dll

   It checks its inputs, builds the Windows linker `link_windows`, compiles `std` and the compiler for `x86_64-windows`, links `build/windows/rattle.exe`, checks that every function it imports from `rattle_host.dll` is one that the DLL exports, and writes `build/windows/SHA256SUMS`. Every step is `--unproved`. Two runs write the same bytes ([the check](../tests/windows/compiler/README.md)).

   `build/windows/` now holds `rattle.exe`, `rattle_host.dll`, `std\` (21 files: an interface, a codegen interface and an object for each of seven crates) and `SHA256SUMS`.

5. **Copy `build/windows` to the Windows machine**, and keep `rattle.exe` and `rattle_host.dll` in one folder. Windows finds the DLL beside the program. Put them in a folder that only trusted users can write to: Windows looks for the DLL beside the program first, and then in folders that others may write to ([the reference](REFERENCE.md#a-crate) says why, in its paragraph on `--image`).

6. **Check that it starts.**

       .\rattle.exe --help

To compare it with the Linux compiler, run [`tests/windows/compiler`](../tests/windows/compiler/README.md): it prints one line for each of six steps, and the exit code is the number of the first one that failed. It needs the reference that `tests/windows/compiler/reference.sh` writes on Linux.

## Build and run a first program

`rattle.exe build` compiles and links a program in one process. It needs the standard library as built crates, so first give the files of `std\` the names that `build` looks for: `NAME.interface` becomes `NAME.rti`, `NAME.codegen-interface` becomes `NAME.rtc`, and `NAME.object` becomes `NAME.rto`. This is what [`tests/windows/build/build_check.ps1`](../tests/windows/build/README.md) does, in Windows PowerShell 5.1:

    $names = 'core', 'os', 'access', 'heap', 'global', 'alloc', 'std'
    New-Item -ItemType Directory -Force lib | Out-Null
    foreach ($n in $names) {
        Copy-Item "std\$n.interface"          "lib\$n.rti"
        Copy-Item "std\$n.codegen-interface"  "lib\$n.rtc"
        Copy-Item "std\$n.object"             "lib\$n.rto"
    }

Write a program. This one is the source that the test builds:

    Set-Content -Encoding ASCII hello.rt "#![dialect(Rust)]`nfn main() { println!(`"hello`"); }"

Build and run it:

    $libraries = $names -join ','
    $built = @($names | ForEach-Object { "$_=lib\$_.rti" })
    .\rattle.exe build --unproved --baseline --target x86_64-windows `
        --library-crates $libraries --crate-name app --output hello.exe `
        @built "app=hello.rt,$libraries"
    .\hello.exe

The build prints a note that nothing about the program is proved. The program prints `hello`.

### Bounds and overflow checks

**A build with no proof checks each index, sum, difference, product, division and shift as the program runs on Windows**, as Rust's debug build does, in a plain `.rt` file as in the Rust dialect. A check that fails ends the program with the exception `0xC000001D` (an illegal instruction) and a message on standard error that names the file and the line, such as `panicked at hello.rt:6:13:` and, on the next line, `attempt to add with overflow`. It was run for `+`, `-`, `*`, `/`, `<<` on `u8`, `usize` and `i32`, and for an index of an array, with `--baseline` and with `-O3`.

`--unchecked` leaves the checks out, and the build says so in a note. `as` and float operators are not checked. The checks are in each crate that you list, except those that `--library-crates` names, so the standard library is as it was built. [The reference](REFERENCE.md#starting-with-no-proofs) says more.

Larger programs to try are in [`tests/first_programs`](../tests/first_programs/README.md): `tests/windows/compiler/reference.sh` copies eight of them (`grades`, `game_of_life`, `bank`, `rpn`, `word_frequency`, `fraction_arithmetic`, `sequences`, `life`) with their `expected.txt`, and the test builds, runs and compares each one.

What each option does:

| Option | Meaning |
|---|---|
| `--unproved` | Required. No proof step runs, and no verdict is written |
| `--baseline` or `-O3` | One of them is required, since a dev build makes no code for Windows yet. `-O3` optimizes, and needs the library's bodies (below) |
| `--target x86_64-windows` | The target. The default of every `rattle` is `x86_64-linux` |
| `--library-crates`, `NAME=...rti` | The built standard library, as in [the Linux example](../README.md#building-without-proofs) |

For `-O3`, `build` reads `NAME.rtb` in place of `NAME.rto`. `std\` has no such files, so make them once from the library's sources: `tests/windows/compiler/reference.sh` writes those as `lib\`, here `reference\lib\`.

If `NAME.rts` is beside `NAME.rti`, `build -O3` links it in place of compiling that crate again with your program. `bootstrap/windows.sh` writes these objects as `std\NAME.optimized`: copy each to `lib\NAME.rts`, from the same run that wrote the `.rti`, `.rtc` and `.rtb` beside it. An object records the bodies that it was made from, and the build refuses one that was not made from the files beside it, with a message that names it: copy the right file, or remove it to compile that crate again with the program. It has to be an object that `windows.sh` wrote. Without them every crate is compiled in full on each build, which took 15 s for a program of ten lines on 8 cores, and with them 1.6 s. The program has the same bytes either way.

    $below = @{ core = @(); global = @('core'); os = @('core'); access = @('core', 'os'); heap = @('core', 'access', 'os')
        alloc = @('core', 'global'); std = @('core', 'access', 'alloc', 'global', 'heap', 'os') }
    foreach ($n in $names) {
        $options = @()
        foreach ($d in $below[$n]) { $options += '--interface', "std\$d.interface", '--codegen-interface', "std\$d.codegen-interface" }
        .\rattle.exe bodies --target x86_64-windows --library-crates $libraries --crate-name $n `
            --output "lib\$n.rtb" @options "reference\lib\$n\src\lib.rt"
    }
    .\rattle.exe build --unproved -O3 --whole-program --target x86_64-windows `
        --library-crates $libraries --crate-name app --output hello.exe `
        @built "app=hello.rt,$libraries"

`--whole-program` compiles only what the program reaches. Without it every crate is compiled in full, the library too, which takes longer. `-O3` needs about 1.5 GB of free memory for a crate of some size with eight threads. Its tables are much larger, 7 GB for each thread, but nearly empty: they are temporary files in your `TEMP` folder, `rattle-*.tmp`, which are gone when the compiler ends and are not written to the disk while there is memory. NTFS sets up to 100 MB aside for each. If that folder is not on a local NTFS disk with 8 GB free, `-O3` commits the 7 GB for each thread instead. It then uses fewer threads if there is too little memory, and says how many, or refuses.

`build` keeps no cache, so each run compiles your sources again. `--incremental` and `--watch` are refused for Windows. [`tests/windows/build`](../tests/windows/build/README.md) says what else is checked, including a program that is still running when it is built again: Windows will not replace a running file, so the build stops and names it.

To write for Windows only, put a file `NAME.windows.rt` beside `NAME.rt`: for Windows it takes the place of `NAME.rt`. A crate may list `#![targets("x86_64-windows")]`. [The reference](REFERENCE.md#a-crate) has the rules, and what a program may call: the Windows functions that it declares in `unsafe extern "win64"` blocks are checked against a closed list.

## Where `std` answers otherwise than Rust's

Built for Windows, `std` gives the answers that it gives on Linux, and Rust's gives Windows' own. A program that is right on both
systems with Rust is mostly right here too. These are the places where one that only knows Windows can go wrong:

| What the program does | Rust on Windows | Rattle on Windows |
|---|---|---|
| It reads `raw_os_error()`, or prints an error | Windows' number, and a text in the system's language | Linux's number and an English text: for a folder that isn't empty 39 and not 145. `kind()` is the same but for the rows below |
| It calls Windows itself, and makes an error of `GetLastError()` or `WSAGetLastError()` with `io::Error::from_raw_os_error` | The right error | The number is read as Linux's, so `kind()` is wrong. `io::Error::last_os_error()` has Rust's `kind()`, but for three kinds that `ErrorKind` lacks (`TooManyOpenFiles`, `FilesystemLoop`, `InputOutputError`: `Uncategorized`), and a Linux number for `raw_os_error()` |
| A socket's read runs into its timeout | `TimedOut` | `WouldBlock`. Ask for both, as Rust's documentation says |
| It sets a socket's timeout to more than 24 days | Cut to 49 days | Cut to 24 days |
| It receives a datagram into a buffer that is too small | An error | The part that fits. The rest is lost |
| It accepts from a nonblocking listener | The new stream is nonblocking too | The new stream blocks |
| `UdpSocket::send` with no peer | `NotConnected` | A kind with no name |
| `set_ttl(0)` | Accepted | `InvalidInput` |
| It opens a folder as a file | `PermissionDenied` | `File::open` works, and reading gives `IsADirectory`. `remove_file` of a folder gives that too |
| It names a file in a way that Windows refuses (`a?b`, or 300 letters) | `InvalidFilename` | `InvalidInput` |
| It locks a file, and then reads or writes it at an offset with the same `File` | `seek_read` and `seek_write` work, and move the position. There is no `read_at` | The same. `read_at` and `write_at`, which leave the position where it is, are `WouldBlock` until it unlocks the file. After `lock_shared`, `read_at` works |
| It writes to a file that is open for reading, or reads one that is open for writing | `PermissionDenied` | A kind with no name, and `InvalidInput` for `set_len` |
| It renames a folder over a file | The file is replaced | `NotADirectory`, and the file stays |
| It renames a file over an empty folder | `PermissionDenied` | `IsADirectory` |
| It removes a link to a folder with `fs::remove_dir` | The link is removed, and `remove_file` is `PermissionDenied` | `NotADirectory`. `remove_file` removes it |
| `fs::read_link` of a file that is no link, or a seek before the start | A kind with no name | `InvalidInput` |
| `fs::canonicalize` | `\\?\C:\Windows` | `C:\Windows` |
| It computes with `SystemTime` | Steps of 100 ns, from the year 1601 to 30828 | Steps of 1 ns, and no such limits. The times of files have steps of 100 ns all the same |
| It prints a name that is not valid UTF-16 | `\u{d800}` with `{:?}`, and one U+FFFD with `display()` | `\xED\xA0\x80`, and three U+FFFD. Such a name opens its file, as with Rust |
| It joins the two halves of a surrogate pair with `OsString::push` | One character | The halves stay two for `to_str()` and `==`. Windows gets the same pair |

[`tests/windows/differences`](../tests/windows/differences/README.md) prints all of them but the last two and the ones on links and locks, with the 100 lines or so of the
same program that agree. It ran on Windows 11 on 24 December 2026, and was compared with rustc 1.97.1. It doesn't cover everything
that `std` has.

## What is missing

Taken from the pages named in each row. The numbers are those of the day they were measured.

| Gap | What is true today |
|---|---|
| An installer | None. The release has a zip, and GitHub builds one of the tree each week for testing. Neither is signed, so Windows may warn you |
| Proofs | None for Windows. `--unproved` is required, and a step that makes or checks a proof refuses `--target x86_64-windows`. A `rattle.exe` has no verdict. The roadmap aims at level A2 here: calls into the OS would be stated assumptions. [`win-model/win-user`](../../win-model/win-user/README.md) states them for 88 functions and is tested on one machine, but no proof uses it yet, and nothing models how Windows loads a program |
| The compiler on Windows | A preview, built by cross-compiling. The checklist says `No` |
| The standard library | Most system calls have no Windows body yet and answer `-38` (`ENOSYS`). Programs that reach one can fail to link and say which |
| Programs | Of 441 test programs, 18 are not run on Windows (they say `#![targets("x86_64-linux")]`, or link C or Rust code, or need a signal). Of the 423 that run, 416 give the expected result and 7 are known to fail: raw socket options, `read_vectored` of a pipe, `dup2` onto descriptors 1 and 2, `TcpStream::try_clone`, `UnixStream::pair` and file attributes. Measured on `main` 54f640de4. [The list with each cause](../tests/windows/programs/README.md) |
| Threads | Windows gives each thread its whole stack at once, 8 MiB, where Linux gives a page when it is first used. 1,000 threads that do nothing took 8.1 GB of the memory that Windows can promise (the page file counts), of which they used 29 MB. Where that is not there, `spawn` fails. `thread::Builder::stack_size` asks for less, down to 256 KiB |
| Debugging | The code uses the red zone and has no unwind data, so a Windows exception handler cannot walk its frames. A panic ends the process with `0xC000001D`, and a stack overflow or full heap with `0x80000003` |
| Windows ARM64 | Not built. It is part of [#30](https://github.com/rattle-foundation/rattle/issues/30) |
| Self-rebuild | [`tests/windows/self-build`](../tests/windows/self-build/README.md) checks that the Windows compiler can rebuild itself, byte for byte. It is a test, not part of the steps above |

Other pieces that run on Windows:

- **AnTT** is being ported. Its CI lanes build it on Windows and run its tests there every day (`platforms.yml`). They are experimental and not required checks. The checklist lists "AnTT runs on Windows" as `No`. [How its cache tells builds apart on Windows](../../antt/docs/windows-build-id.md).
- **`cargo rattle`** is a Python script. The package has `cargo-rattle.exe`, which Cargo finds on Windows and which starts the script with the Python on your machine; from a checkout, run it as `python path\to\cargo-rattle`. [Its README](../../stack/cargo-rattle/README.md#install) says how. Its `test` and `install` commands need Bazel and a Linux compiler.

## Where to read more

- [`rfcs/0000-windows-target.md`](../../rfcs/0000-windows-target.md): the plan, and why each default was chosen ([#30](https://github.com/rattle-foundation/rattle/issues/30)).
- [`REFERENCE.md`](REFERENCE.md#a-crate): `--target`, `link_windows` and `--image`; [how a program ends on Windows](REFERENCE.md#a-panic-aborts).
- [`bootstrap/image/windows`](../bootstrap/image/windows/README.md): the DLL, and why its `Cargo.lock` is its own.
- [`tests/windows`](../tests/windows/): one folder for each thing that is checked on a Windows machine.
