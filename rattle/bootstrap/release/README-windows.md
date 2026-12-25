# Rattle compiler for Windows x86-64

**Nothing in this package is proved. In builds like these, even safe code can corrupt memory, and a program made here comes with no guarantee at all. It is for trying Rattle out and not for real use.**

This is the Rattle compiler for Windows, from [rattle-foundation/rattle](https://github.com/rattle-foundation/rattle): `rattle.exe` compiles a Rattle source file and writes a Windows `.exe` with no help from other tools. `BUILD-INFO.md` names the commit it was built from, the commands, and the sha256 of every file. The Linux compiler is a separate package, and only on Linux can the compiler prove programs.

## Try it

Unpack the zip anywhere (a path with spaces is fine), open a Command Prompt in the folder and run

    build.cmd hello.rt hello.exe
    hello.exe

`build.cmd` prints the command that it runs, which you can run by hand. It builds fast and the program runs slowly (`--baseline`). For a program that does real work, add `-O3` as a third argument: `build.cmd app.rt app.exe -O3`. The build then takes longer (about 17 seconds for a small program, and it reserves several gigabytes of memory), and the program runs much faster: in eight small test programs between 2 and 1,900 times, and within a factor of 2 of Rust's `-O`. For a source `app.rt` and an output `app.exe` the quick build is one line (`std\` holds the standard library, already compiled):

    rattle.exe build --unproved --baseline --target x86_64-windows --library-crates core,os,access,heap,global,alloc,std --crate-name app --output app.exe core=std\core.rti os=std\os.rti access=std\access.rti heap=std\heap.rti global=std\global.rti alloc=std\alloc.rti std=std\std.rti app=app.rt,core,os,access,heap,global,alloc,std

It prints `note: this build checks no proof, and nothing models Windows, so nothing about this program is proved`, and exits with 0. A source with an error is reported with its line and column, and the exit code is 1. Keep `rattle.exe` and `rattle_host.dll` side by side. No administrator rights are needed, and nothing is installed or fetched from the network. `examples\` holds more programs.

Windows may warn you ("Windows protected your PC", or SmartScreen) because the files are not signed. To check that you have the files that were published, compare the sha256 of the zip with `SHA256SUMS` on the release page:

    certutil -hashfile rattle-x86_64-windows.zip SHA256

After unpacking, `SHA256SUMS` in the folder lists the sha256 of every other file (`certutil -hashfile rattle.exe SHA256`, or in PowerShell `Get-FileHash rattle.exe`).

## What does not work yet

- **No proofs.** `prove`, `theorem` and `verdict` refuse the Windows target, since nothing models Windows yet. A program made here has no verdict.
- **A build with no proof checks each index, sum, difference, product, division and shift as the program runs**, as Rust's debug build does. A check that fails ends the program with the exception `0xC000001D` and a message on standard error that names the file and the line. `--unchecked` leaves the checks out. `as` and float operators are not checked.
- **`--baseline` or `-O3` is required.** A build with neither, with `--incremental` or with `--watch` is refused for Windows. `-O3` reads `std\*.rtb` in place of `std\*.rto`; its code is made with no cache, so a build takes seconds longer than one with `--baseline`.
- **Every build compiles the source again.** There is no cache. With `--baseline` the standard library is not compiled again; with `-O3` it is, and that is most of the time that the build takes.
- **A program that is still running can't be built over.** The build stops with `can't remove OUT: Permission denied (os error 13)` before it reads anything. Close the program first.
- **One file at a time** with this `build.cmd`; `rattle.exe --help` lists the steps and options.
- **Rattle is not Rust.** It looks like Rust, but some Rust code is refused.
- **Provisional parts of the standard library for Windows.** They work in the tests of the repository, but they are not finished or reviewed.
- **Sockets are partly there.** A TCP echo on 127.0.0.1 (a listener and a client in two threads) ran correctly in the release's own test. Some socket calls may still fail when they run, such as raw socket options; other network use was not tried.

## Where it was tested

On Windows Server 2025 Datacenter, version 10.0.26100, 64-bit, without administrator rights, in a fresh folder with only the Windows system folders on `PATH`: `hello.rt`, both programs in `examples\`, and three more (reading and writing a file, four threads, a TCP echo on 127.0.0.1) were built with `build.cmd` and run, and each gave the expected output. It has not been tried on Windows 10 or on a Windows 11 machine. If it fails for you, please say so at https://github.com/rattle-foundation/rattle/issues/29, with your Windows version and what it printed.

## What is in here

| File | What it is |
|---|---|
| `rattle.exe` | the compiler for Windows |
| `rattle_format.exe` | lays out Rattle source: `rattle_format FILE..` rewrites each file in place. It reads only files, prints `error: FILE: ...` for one that it refuses and leaves that file as it is. `cargo rattle fmt` runs it on a package and keeps CRLF line ends |
| `rattle_host.dll` | the compiler's Rust half (AnTT and its facade), which `rattle.exe` loads. It contains the Microsoft C runtime, linked in statically (`+crt-static`, built with the Visual Studio build tools), so it needs only the Windows system DLLs. The runtime code is Microsoft's, under the terms of the Visual Studio build tools that built it, and is not covered by Apache 2.0 |
| `std\` | the seven crates of the standard library (`core`, `os`, `access`, `heap`, `global`, `alloc`, `std`), compiled for Windows, as `.rti`, `.rtc`, `.rto` (for `--baseline`) and `.rtb` (for `-O3`), and the contracts of its traits' methods (`contracts.jsonl`, for `cargo rattle contracts`) |
| `build.cmd`, `hello.rt`, `examples\` | the command and the programs |
| `BUILD-INFO.md` | the commit, the commands and the checksum of every file |
| `LICENSE`, `NOTICE`, `licenses\` | see below |
| `SHA256SUMS` | the checksum of every other file |

## License

Apache License 2.0, as the repository: `LICENSE` and `NOTICE`. Rattle is Anthropic's work, and this repository is a modified version of it; `NOTICE` says whose work it builds on. `licenses\` holds the license and notice files of the repository and of the Rust crates that `rattle_host.dll` links.
