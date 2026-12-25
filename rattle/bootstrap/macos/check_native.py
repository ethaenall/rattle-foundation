#!/usr/bin/env python3
"""Run ARM64 engine regressions through the installed Rattle driver, without a network."""
from pathlib import Path
import argparse
import shutil
import signal
import subprocess as sp
import tempfile

TESTS = Path(__file__).resolve().parent / 'tests'

def private_io_test(source):
    # Use a private file. The bundled test writes to a fixed name under /tmp.
    data = source.read_text().replace('struct Big {', '#[derive(Drop)]\nstruct Big {')
    marker = 'let path: [u8; 27] = ['
    start = data.index(marker) + len(marker)
    end = data.index('];', start)
    name = b'rattle_codegen_scratch.tmp\0'
    assert len(name) == 27
    return data[:start] + ', '.join(map(str, name)) + data[end:]


def check(compiler, folder, suite, args, expected, stdout):
    lib = TESTS / ('features' if suite == 'registers' else suite)
    main = lib / 'app/src/main.rt'
    if suite == 'features':
        code = private_io_test(main)
        main = folder / 'main.rt'
        main.write_text(code)
    if suite == 'registers':
        main = TESTS / 'registers/main.rt'
    core = TESTS.parents[2] / 'library/core/src'
    if suite != 'smoke':
        # These two suites call operations that only `core` may declare, so a copy of `core` gets their declarations.
        copy = folder / f'core-{suite}{args[0]}'
        shutil.copytree(core, copy)
        with (copy / 'lib.rt').open('a') as file:
            file.write((lib / 'core_additions.rt').read_text())
        core = copy
    binary = folder / suite
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', 'core,std',
            f'core={core}/lib.rt', f'std={lib}/std/src/lib.rt,core',
            f'app={main},core,std'], cwd=folder, check=True, timeout=90)
    sp.run(['codesign', '--verify', binary], cwd=folder, check=True)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if (run.returncode, run.stdout) != (expected, stdout):
        raise SystemExit(f'{suite} {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    print(f'{suite} {args[0]} OK', flush=True)


def check_compiler_path(compiler, folder):
    """A symlink to the compiler must resolve to the executable itself."""
    (folder / 'compiler-link').symlink_to(compiler)
    for path in (compiler, './compiler-link'):
        run = sp.run([path, '--print', 'compiler-path'], cwd=folder, capture_output=True, timeout=30)
        if run.returncode or run.stdout != f'{compiler}\n'.encode() or run.stderr:
            raise SystemExit(f'compiler-path {path}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    print('compiler-path OK', flush=True)


def check_current_exe(compiler, folder, args):
    """Exercise a retry, a short read and an ordinary symlink in a native program."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    work = folder / f'current-exe-{args[0]}'
    binary = work / ('a' * 128) / ('b' * 128) / 'app'
    binary.parent.mkdir(parents=True)
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/current_exe/src/main.rt,core,os,std'], cwd=work, check=True, timeout=90)
    (work / 'ordinary-alias').symlink_to('payload')
    (work / 'launch').symlink_to(binary)
    run = sp.run(['./launch'], cwd=work, capture_output=True, timeout=30)
    if run.returncode or run.stdout != f'{binary.resolve()}\n'.encode() or run.stderr:
        raise SystemExit(f'current_exe {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    print(f'current_exe {args[0]} OK', flush=True)


def check_remainder(compiler, folder, args):
    """The remainder of floats, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'remainder'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/remainder/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 55:
        raise SystemExit(f'remainder {args}: exit={run.returncode}, {run.stderr!r}')
    print(f'remainder {args[0]} OK', flush=True)


def check_spawn_failure(compiler, folder, args):
    """A thread that can't get its own thread locals doesn't start, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'spawn_failure'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/spawn_failure/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'spawn_failure {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'spawn_failure {args[0]} OK', flush=True)


def check_extremes(compiler, folder, args):
    """The operators `min` and `max` of floats, which only a library crate can name."""
    core = TESTS.parents[2] / 'library/core/src/lib.rt'
    tests = TESTS / 'extremes'
    # `app` has cases by hand, and `grid` has each pair of edge cases and random bits, also in vectors.
    for name in ('app', 'grid'):
        binary = folder / f'extremes-{name}'
        sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
                '--crate-name', 'app', '--output', binary, '--library-crates', 'core,std',
                f'core={core}', f'std={tests}/std/src/lib.rt,core',
                f'app={tests}/{name}/src/main.rt,core,std'], cwd=folder, stdin=sp.DEVNULL, check=True, timeout=90)
        run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
        if run.returncode != 55:
            raise SystemExit(f'extremes {name} {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'extremes {args[0]} OK', flush=True)


def check_sockets(compiler, folder, args):
    """Socket addresses, which have Linux's bytes in a program, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'sockets'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/sockets/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'sockets {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'sockets {args[0]} OK', flush=True)


def check_syscall_verify(compiler, folder, args):
    """Calls whose numbers Linux and Darwin give differently (getcwd, pipe, clocks, lseek, kill, nanosleep)."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'syscall_verify'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/syscall_verify/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 0 or not run.stdout.endswith(b'syscall_verify ok\n'):
        raise SystemExit(f'syscall_verify {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    print(f'syscall_verify {args[0]} OK', flush=True)


def check_thread_stack(compiler, folder, args):
    """Stack sizes that a thread asks for, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'thread_stack'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/thread_stack/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'thread_stack {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'thread_stack {args[0]} OK', flush=True)


def check_thread_leak(compiler, folder, args):
    """A thread that has ended gives its stack back: `vmmap` shows no stack region for it."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / 'thread_leak'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/thread_leak/src/main.rt,core,os,std'], cwd=folder, check=True, timeout=90)
    threads = 3000
    process = sp.Popen([binary, str(threads)], cwd=folder, stdin=sp.PIPE, stdout=sp.PIPE, text=True)
    try:
        if process.stdout.readline().strip() != 'done':
            raise SystemExit(f'thread_leak {args}: the program did not finish')
        summary = sp.run(['vmmap', '-summary', str(process.pid)], capture_output=True, text=True,
                         timeout=30).stdout
        process.stdin.write('\n')
        process.stdin.close()
        code = process.wait(timeout=30)
    finally:
        process.kill()
    rows = [line.split() for line in summary.splitlines() if line.startswith('Stack ') and 'Guard' not in line]
    if code != 42 or len(rows) != 1:
        raise SystemExit(f'thread_leak {args}: exit {code}, vmmap rows {rows}')
    regions = int(rows[0][-1])
    # Without the fix there is one region for every thread that has run (about 3000 here).
    if regions > 100:
        raise SystemExit(f'thread_leak {args}: {regions} stack regions are left after {threads} threads')
    print(f'thread_leak {args[0]} OK ({regions} stack regions)', flush=True)


def check_callbacks(compiler, folder, args):
    """C calls an `extern "C" fn` on each kind of thread, with that thread's own locals."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    callers = folder / 'libcallers.dylib'
    sp.run(['cc', '-O1', '-dynamiclib', '-install_name', callers, '-o', callers, TESTS / 'callbacks/callers.c'],
           check=True, timeout=60)
    binary = folder / 'callbacks'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args, '--image', callers,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
            f'app={TESTS}/callbacks/src/main.rt,core,os,access,std'], cwd=folder, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=60)
    if run.returncode != 42:
        raise SystemExit(f'callbacks {args}: exit={run.returncode}, {run.stderr!r}')
    print(f'callbacks {args[0]} OK', flush=True)


def check_variadic(compiler, folder, args):
    """What C reads for `...`: the calls that every target makes, and then Apple's rules, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    common = TESTS.parents[2] / 'tests/ffi/variadic'
    for name, test, expected, stdout in (('calls', common, 0, (common / 'expected.txt').read_bytes()),
                                         ('stack', TESTS / 'variadic', 42, b'')):
        # An `--image` stands in for the C library too, so it passes on what that has.
        readers = folder / f'lib{name}.dylib'
        sp.run(['cc', '-O1', '-dynamiclib', '-Wl,-reexport-lSystem', '-install_name', readers, '-o', readers,
                test / 'readers.c'], check=True, timeout=60)
        binary = folder / f'variadic_{name}'
        sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args, '--image', readers,
                '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
                *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
                f'app={test}/src/main.rt,core,os,std'], cwd=folder, stdin=sp.DEVNULL, check=True, timeout=90)
        run = sp.run([binary], cwd=folder, capture_output=True, timeout=60)
        if (run.returncode, run.stdout) != (expected, stdout):
            raise SystemExit(f'variadic {name} {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
        print(f'variadic {name} {args[0]} OK', flush=True)


def check_process(compiler, folder, args):
    """`Command` starts programs, waits for them and ends them: Linux's test, Mac's own, and the calls below them."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    tests, linux = TESTS / 'process', lib / 'std/tests/system/process'
    helper, library = folder / 'child', folder / 'libchild.dylib'
    sp.run(['cc', '-O1', '-o', helper, tests / 'child.c'], check=True, timeout=60)
    sp.run(['cc', '-O1', '-dynamiclib', '-install_name', library, '-o', library, tests / 'child.c'],
           check=True, timeout=60)
    for name, main, options, expected, stdout in (
            ('shared', linux / 'src/main.rs', [], 0, (linux / 'expected.txt').read_text()),
            ('mac', tests / 'src/main.rs', ['--image', library], 0, (tests / 'expected.txt').read_text()),
            ('calls', tests / 'src/calls.rt', ['--image', library], 42, 'kept\n')):
        binary = folder / f'process_{name}'
        sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args, *options,
                '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
                *(f'{crate}={lib}/{crate}/src/lib.rt{uses}' for crate, uses in crates.items()),
                f'app={main},core,os,std'], cwd=folder, stdin=sp.DEVNULL, check=True, timeout=90)
        run = sp.run([binary, helper], cwd=folder, stdin=sp.DEVNULL, capture_output=True, text=True, timeout=60)
        if (run.returncode, run.stdout) != (expected, stdout):
            raise SystemExit(f'process {name} {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
        print(f'process {name} {args[0]} OK', flush=True)


def check_casts(compiler, folder, args):
    """Casts to and from 128 bits, in both dialects, with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    for source in ('main.rt', 'rust.rs'):
        binary = folder / 'casts'
        sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args,
                '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
                *(f'{name}={lib}/{name}/src/lib.rt{uses}' for name, uses in crates.items()),
                f'app={TESTS}/casts/src/{source},core,os,std'], cwd=folder, check=True, timeout=90)
        run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
        if run.returncode != 55:
            raise SystemExit(f'casts {source} {args}: section {run.returncode - 1} differs from rustc, {run.stderr!r}')
        print(f'casts {source} {args[0]} OK', flush=True)


def build_with_library(compiler, folder, args, name, *options):
    """Builds the program in the folder `name` with the real library."""
    lib = TESTS.parents[2] / 'library'
    crates = {'core': '', 'os': ',core', 'global': ',core', 'access': ',core,os',
              'alloc': ',core,global', 'heap': ',core,os,access,alloc',
              'std': ',core,os,access,heap,global,alloc'}
    binary = folder / Path(name).name
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args, *options,
            '--crate-name', 'app', '--output', binary, '--library-crates', ','.join(crates),
            *(f'{crate}={lib}/{crate}/src/lib.rt{uses}' for crate, uses in crates.items()),
            f'app={TESTS}/{name}/src/main.rt,core,os,std'], cwd=folder, stdin=sp.DEVNULL, check=True, timeout=90)
    return binary


def check_constant_arguments(compiler, folder, args):
    """Constants of 16 bytes in calls of up to eleven arguments."""
    binary = build_with_library(compiler, folder, args, 'constant_arguments')
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'constant_arguments {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'constant_arguments {args[0]} OK', flush=True)


def check_large_frames(compiler, folder, args):
    """A function whose frame doesn't fit in the stack ends the program as a stack overflow, on any thread."""
    binary = build_with_library(compiler, folder, args, 'large_frames')
    for thread in ([], ['thread']):
        for frame in range(12):
            run = sp.run([binary, str(frame), *thread], cwd=folder, capture_output=True, timeout=30)
            if run.returncode != (42 if frame == 0 else -signal.SIGTRAP):
                raise SystemExit(f'large_frames {args} {frame} {thread}: exit={run.returncode}, {run.stderr!r}')
    print(f'large_frames {args[0]} OK', flush=True)


def check_mixed_homes(compiler, folder, args):
    """Locals of 1, 24 and 16 bytes, which `-O3` doesn't lay out in the order of their declarations."""
    binary = build_with_library(compiler, folder, args, 'mixed_homes')
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'mixed_homes {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'mixed_homes {args[0]} OK', flush=True)


def check_narrow_homes(compiler, folder, args):
    """Locals of one to four bytes in large frames, which `-O3` lays out nearest SP."""
    binary = build_with_library(compiler, folder, args, 'narrow_homes')
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 55:
        raise SystemExit(f'narrow_homes {args}: section {run.returncode - 1} differs from rustc, {run.stderr!r}')
    print(f'narrow_homes {args[0]} OK', flush=True)


def check_exit(compiler, folder, args):
    """A return from `main` and `process::exit` run C's `exit`, on any thread. A panic, abort or full stack doesn't."""
    # The program that says so for every target, with its C functions.
    shared = TESTS.parents[2] / 'tests/ffi'
    probes = folder / 'libprobes.dylib'
    sp.run(['cc', '-O1', '-dynamiclib', '-Wl,-reexport-lSystem', '-install_name', probes, '-o', probes,
            shared / 'probes/probes.c'], check=True, timeout=60)
    core = TESTS.parents[2] / 'library/core/src/lib.rt'
    binary = folder / 'exit_shared'
    sp.run([compiler, 'build', '--unproved', '--target', 'arm64-macos', *args, '--image', probes,
            '--crate-name', 'app', '--output', binary, '--library-crates', 'core', f'core={core}',
            f'probes={shared}/probes/src/lib.rt,core', f'app={shared}/exit/src/main.rt,core,probes'],
           cwd=folder, stdin=sp.DEVNULL, check=True, timeout=90)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if (run.returncode, run.stdout) != (7, (shared / 'exit/expected.txt').read_bytes()):
        raise SystemExit(f'exit shared {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')

    binary = build_with_library(compiler, folder, args, 'exit')
    # C's stream comes after the lines from Rattle, since `exit` flushes it last.
    ways = {'main': (7, b'from Rattle\nsecond handler, local 2\nfrom C\nfirst handler\n'),
            'exit': (8, b'from Rattle\nsecond handler, local 2\nfrom C\nfirst handler\n'),
            'thread': (9, b'from Rattle\nsecond handler, local 7\nfrom C\nfirst handler\n'),
            'again': (10, b'from Rattle\nsecond handler, local 2\nfrom C\nexits again\nfirst handler\n'),
            'busy': (11, b'from Rattle\nsecond handler, local 2\nfrom C\nthe other thread goes on\nfirst handler\n'),
            'panic': (-signal.SIGILL, b'from Rattle\n'), 'abort': (-signal.SIGILL, b'from Rattle\n'),
            'room': (-signal.SIGTRAP, b'from Rattle\n')}
    for way, expected in ways.items():
        run = sp.run([binary, way], cwd=folder, capture_output=True, timeout=30)
        if (run.returncode, run.stdout) != expected:
            raise SystemExit(f'exit {way} {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    # Two threads that exit at once share the handlers, and none runs twice. C's stream is flushed, though not in every run:
    # Darwin lets the one thread end the program while the other still writes. A program in C does the same.
    flushed = False
    for _ in range(30):
        run = sp.run([binary, 'together'], cwd=folder, capture_output=True, timeout=30)
        lines = run.stdout.splitlines()
        if run.returncode != 12 or len(lines) != len(set(lines)):
            raise SystemExit(f'exit together {args}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
        flushed |= b'from C' in lines
    if not flushed:
        raise SystemExit(f'exit together {args}: no run flushed the stream of C')
    print(f'exit {args[0]} OK', flush=True)


def check_large_counts(compiler, folder, args):
    """A call that asks to move more bytes than Darwin takes moves fewer, and says how many."""
    binary = build_with_library(compiler, folder, args, 'large_counts')
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=60)
    if run.returncode != 42:
        raise SystemExit(f'large_counts {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'large_counts {args[0]} OK', flush=True)


def check_closed_sockets(compiler, folder, args):
    """A write to a closed peer gives EPIPE and no signal, also on a socket from C."""
    # The second is the program that says so for every target.
    for name, expected in {'closed_sockets': 42, '../../../tests/ffi/closed_peer': 0}.items():
        binary = build_with_library(compiler, folder, args, name)
        run = sp.run([binary], cwd=folder, stdin=sp.DEVNULL, capture_output=True, timeout=30)
        if run.returncode != expected:
            raise SystemExit(f'{binary.name} {args}: exit={run.returncode}, {run.stderr!r}')
    print(f'closed_sockets {args[0]} OK', flush=True)


def check_foreign_thread(compiler, folder, args):
    """A thread that C starts drops its thread locals, in a program that starts none itself, with the real library."""
    # Each crate optimized alone goes through other passes than `--whole-program`.
    for options in (args, ['-O3', '--no-fallback']) if '-O3' in args else (args,):
        binary = build_with_library(compiler, folder, options, 'foreign_thread')
        run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
        if run.returncode != 42:
            raise SystemExit(f'foreign_thread {options}: check {run.returncode} failed, {run.stderr!r}')
        print(f'foreign_thread {" ".join(options)} OK', flush=True)


def check_c_enums(compiler, folder, args):
    """C gets and gives an enum with no fields as the integer that it is, by Apple's rules for short ones."""
    enums = folder / 'libenums.dylib'
    sp.run(['cc', '-O1', '-dynamiclib', '-install_name', enums, '-o', enums, TESTS / 'c_enums/enums.c'],
           check=True, timeout=60)
    binary = build_with_library(compiler, folder, args, 'c_enums', '--image', enums)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'c_enums {args}: check {run.returncode} failed, {run.stderr!r}')
    print(f'c_enums {args[0]} OK', flush=True)


def check_c_pointers(compiler, folder, args):
    """Calls through `extern "C" fn` pointers to C's functions and to the program's own, by each side."""
    callees = folder / 'libcallees.dylib'
    sp.run(['cc', '-O1', '-dynamiclib', '-install_name', callees, '-o', callees, TESTS / 'c_pointers/callees.c'],
           check=True, timeout=60)
    binary = build_with_library(compiler, folder, args, 'c_pointers', '--image', callees)
    run = sp.run([binary], cwd=folder, capture_output=True, timeout=30)
    if run.returncode != 42:
        raise SystemExit(f'c_pointers {args}: check {run.returncode} failed, {run.stderr!r}')
    # A panic that C's call would have to pass through ends the process there, and so does the end of the stack.
    for how, why, message in (('panic', signal.SIGILL, b'panicked'), ('deep', signal.SIGTRAP, b'')):
        run = sp.run([binary, how], cwd=folder, capture_output=True, timeout=30)
        if run.returncode != -why or run.stdout or message not in run.stderr:
            raise SystemExit(f'c_pointers {args} {how}: exit={run.returncode}, {run.stdout!r}, {run.stderr!r}')
    # The caller fits before the copy of its argument does, so one of these sizes has room for only the caller.
    codes = [sp.run([binary, str(size)], cwd=folder, capture_output=True, timeout=30).returncode
             for size in range(1, 17)]
    if set(codes) != {42, -signal.SIGTRAP}:
        raise SystemExit(f'c_pointers {args}: exit codes {codes} for a large argument')
    print(f'c_pointers {args[0]} OK', flush=True)


def check_debug_info(compiler, folder):
    """The ARM64 backend writes no line tables, so `-g` has to fail and not be ignored."""
    source = folder / 'debug_info.rt'
    source.write_text('fn main() {}\n')
    for target in ('arm64-macos', 'aarch64-linux'):
        for args in ([], ['--baseline'], ['-O3'], ['--incremental']):
            binary = folder / 'debug_info'
            run = sp.run([compiler, 'build', '--unproved', '-g', '--target', target, *args, '--crate-name', 'app',
                          '--output', binary, f'app={source}'], cwd=folder, capture_output=True, text=True,
                         stdin=sp.DEVNULL, timeout=30)
            if run.returncode == 0 or 'the ARM64 backend writes no line tables' not in run.stderr or binary.exists():
                raise SystemExit(f'-g {target} {args}: exit={run.returncode}, {run.stderr!r}')
        print(f'-g {target} refused OK', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('compiler', type=Path)
    compiler = parser.parse_args().compiler.resolve()
    with tempfile.TemporaryDirectory() as temp:
        check_compiler_path(compiler, Path(temp))
        check_debug_info(compiler, Path(temp))
        for args in (['--baseline'], ['-O3', '--whole-program', '--no-fallback']):
            check(compiler, Path(temp), 'smoke', args, 55, b'Hello from native Rattle ARM64 on macOS!\n')
            check(compiler, Path(temp), 'features', args, 0, b'ALL 7 SUITES PASSED OK!\n')
            check(compiler, Path(temp), 'registers', args, 0, b'')
            check_current_exe(compiler, Path(temp), args)
            check_remainder(compiler, Path(temp), args)
            check_spawn_failure(compiler, Path(temp), args)
            check_sockets(compiler, Path(temp), args)
            check_syscall_verify(compiler, Path(temp), args)
            check_thread_stack(compiler, Path(temp), args)
            check_thread_leak(compiler, Path(temp), args)
            check_callbacks(compiler, Path(temp), args)
            check_process(compiler, Path(temp), args)
            check_casts(compiler, Path(temp), args)
            check_narrow_homes(compiler, Path(temp), args)
        for args in (['--baseline'], ['-O3', '--whole-program', '--no-fallback'], ['--incremental']):
            check_exit(compiler, Path(temp), args)
            check_large_counts(compiler, Path(temp), args)
            check_closed_sockets(compiler, Path(temp), args)
            check_constant_arguments(compiler, Path(temp), args)
            check_large_frames(compiler, Path(temp), args)
            check_mixed_homes(compiler, Path(temp), args)
            check_variadic(compiler, Path(temp), args)
            check_extremes(compiler, Path(temp), args)
            check_foreign_thread(compiler, Path(temp), args)
            check_c_enums(compiler, Path(temp), args)
            check_c_pointers(compiler, Path(temp), args)


if __name__ == '__main__':
    main()
