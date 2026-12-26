#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Time a second try at a proof, and check the answers against new processes (#445).

    python3 tools/bench/proof_attempts.py /path/to/rattle-x86_64-linux

Use the programs in the package, not the checkout: the same experiment can be run
on two releases. No editor diagnostic or result from watch certifies a program.
"""
import argparse
import json
import os
import signal
import statistics
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

HELPER = """from std.Bool use Bool
from std.List use List, reverse, reverse-reverse
from std.Path use ◌≡◌

pub cancel : (xs : List Bool) → reverse (reverse xs) ≡ xs
cancel xs = reverse-reverse xs
"""
WEAK = """from std.Bool use Bool
from std.List use List
from std.Path use ◌≡◌, refl

pub cancel : (xs : List Bool) → xs ≡ xs
cancel xs = refl
"""
IMPORTS = """from demo.Rules use cancel
from std.Bool use Bool
from std.List use List, reverse
from std.Path use ◌≡◌
"""
GOAL = IMPORTS + """
restore : (xs : List Bool) → reverse (reverse xs) ≡ xs
restore xs = """


# The seconds that one answer may take.
LIMIT = 300


def ms(start):
    return (time.perf_counter() - start) * 1000


def require(ok, detail):
    if not ok:
        raise RuntimeError(detail)


@contextmanager
def deadline(what):
    """Bound one answer. A fresh check between two edits is not time spent waiting for the editor."""
    def expired(*_):
        raise TimeoutError(f'no answer from {what}')

    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.alarm(LIMIT)
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@contextmanager
def session(command, cwd, env, *, stderr=None):
    """Give watch a chance to stop its child on failure."""
    with subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr) as p:
        try:
            yield p
        finally:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()


def send(p, method, params, **fields):
    body = json.dumps(dict(jsonrpc='2.0', method=method, params=params, **fields)).encode()
    p.stdin.write(b'Content-Length: %d\r\n\r\n' % len(body) + body)
    p.stdin.flush()


@deadline('antt lsp')
def receive(p):
    length = None
    while True:
        line = p.stdout.readline()
        require(line, 'antt lsp closed before replying')
        if line == b'\r\n':
            break
        if line.lower().startswith(b'content-length:'):
            length = int(line.split(b':')[1])
    require(length, 'missing Content-Length')
    return json.loads(p.stdout.read(length))


def compare(diagnostics, report, expected, case):
    """Compare kinds AND places, including goals (informational in the editor).

    The bodies under test are ASCII, so report columns and UTF-16 offsets there
    differ only by one. Do not equate two missing or refused answers with success.
    """
    declarations = report['declarations']
    require(len(declarations) == 1 and declarations[0]['name'] == 'restore', (case, declarations))
    decl = declarations[0]
    verdict = 'accepted' if expected == 'admitted' else 'rejected:user'
    require(report['verdict'] == verdict and decl['status'] == expected, (case, report['verdict'], decl))
    require(all(m['verdict'] == 'accepted' for m in report['modules']), (case, 'broken import'))
    fresh = []
    for item in decl['errors'] + decl['goals']:
        span = item['span']
        fresh.append((item.get('kind', 'Goal'), span['start'], span['end']))
    live = []
    for d in diagnostics:
        if d['severity'] == 1 or d['code'] == 'Goal':
            start, end = d['range']['start'], d['range']['end']
            live.append((d['code'], [start['line'] + 1, start['character'] + 1],
                         [end['line'] + 1, end['character'] + 1]))
    require(bool(fresh) == (expected != 'admitted') and sorted(live) == sorted(fresh), (case, live, fresh))


def diagnostics(p, doc):
    reply = receive(p)
    require(reply.get('method') == 'textDocument/publishDiagnostics' and reply['params']['uri'] == doc['uri'], reply)
    return reply['params']['diagnostics']


def change(p, doc, version, text):
    send(p, 'textDocument/didChange', {'textDocument': dict(doc, version=version),
                                       'contentChanges': [{'text': text}]})


def without_disk_cache(p, doc, version, cache, answers):
    """Does a second try need to read the 36 modules back from the editor's cache?"""
    files = sum(f.is_file() for f in cache.rglob('*'))
    if files:
        cache.rename(cache.with_name('put-aside'))
        cache.mkdir()
    samples = []
    for i in range(100):
        # These two texts were checked from scratch in the first experiment.
        text, status, reference = answers[i % 2]
        start = time.perf_counter()
        change(p, doc, version + i + 1, text)
        live = diagnostics(p, doc)
        samples.append(ms(start))
        compare(live, reference, status, f'edit {i + 1}')
    written = sum(f.is_file() for f in cache.rglob('*'))
    print(f'100 alternating edits, {files} cache files put aside, {written} now on disk (ms): '
          f'median {statistics.median(samples):.2f}, p95 {sorted(samples)[94]:.2f}, max {max(samples):.2f}')


def antt_attempts(antt, library, root, env, repeats):
    src = root / 'src'
    src.mkdir(parents=True)
    (root / 'antt-project.json').write_text(json.dumps({'name': 'demo', 'mounts': {'std': str(library)}}))
    (src / 'Lib.antt').write_text('pub mod Helper\npub mod Rules\npub mod Goal\n')
    (src / 'Rules.antt').write_text('pub from demo.Helper use cancel\n')
    helper, file = src / 'Helper.antt', src / 'Goal.antt'
    helper.write_text(HELPER, encoding='utf-8')
    file.write_text(IMPORTS, encoding='utf-8')
    command = [antt, 'report', '--no-cache', file]
    start = time.perf_counter()
    control = json.loads(subprocess.check_output(command, cwd=root, env=env, timeout=300))
    require(control['verdict'] == 'accepted', control['verdict'])
    print(f'AnTT: fresh imports only ({len(control["modules"])} modules) {ms(start):.2f} ms')
    doc = {'uri': file.as_uri()}
    good = 'cancel xs'
    cases = [('open', good, 'admitted')] + [('repeat', None, 'admitted')] * repeats + [
        ('wrong body', 'xs', 'rejected'), ('repair', good, 'admitted'),
        ('hole', '?', 'has-holes'), ('fill', good, 'admitted'),
        ('weaker lemma', None, 'rejected'), ('restore lemma', None, 'admitted'),
    ]
    start = time.perf_counter()
    cache = root / 'editor-cache'
    answers = []
    with session([antt, 'lsp', '--stdio'], root, dict(env, ANTT_CACHE_DIR=str(cache))) as p:
        send(p, 'initialize', {'capabilities': {}}, id=1)
        reply = receive(p)
        require(reply.get('id') == 1 and 'result' in reply, reply)
        print(f'AnTT: start through initialize {ms(start):.2f} ms')
        send(p, 'initialized', {})
        print('case            live ms   fresh ms   elab µs  kernel µs  fresh declaration')
        for version, (case, body, expected) in enumerate(cases, 1):
            if case in ('weaker lemma', 'restore lemma'):
                helper.write_text(WEAK if case == 'weaker lemma' else HELPER, encoding='utf-8')
            if body is not None:
                text = GOAL + body + '\n'
                file.write_text(text, encoding='utf-8')
            start = time.perf_counter()
            if version == 1:
                send(p, 'textDocument/didOpen', {'textDocument': dict(doc, version=1, languageId='antt', text=text)})
            elif body is None:
                # Saving an unedited document asks for a reload. A no-op didChange does not.
                send(p, 'textDocument/didSave', {'textDocument': doc})
            else:
                change(p, doc, version, text)
            published = diagnostics(p, doc)
            live = ms(start)
            start = time.perf_counter()
            cold = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE, timeout=300, check=False)
            fresh = ms(start)
            require(cold.returncode == (0 if expected == 'admitted' else 1), (case, cold.returncode))
            report = json.loads(cold.stdout)
            compare(published, report, expected, case)
            if case in ('wrong body', 'repair'):
                answers.append((text, expected, report))
            costs = report['counters']
            print(f'{case:14} {live:8.2f} {fresh:10.2f} {costs["elab_micros"]:9} {costs["kernel_micros"]:10}  {expected}', flush=True)
        without_disk_cache(p, doc, len(cases), cache, answers)
        send(p, 'shutdown', None, id=2)
        require(receive(p) == {'jsonrpc': '2.0', 'id': 2, 'result': None}, 'unexpected response at shutdown')
        send(p, 'exit', None)
        require(p.wait(timeout=10) == 0, 'antt lsp failed')


PROGRAM = """#[total]
fn double(x: u8) -> u8
    requires { x < 128 }
    ensures { result ≡ x + x }
{
    %s
}

#[unconfined]
fn main() { println!("{}", double(21)); }
"""


def watch(lines, cycle):
    """A scan of the previous proof can also say 'proved'. Wait for this cycle's command."""
    checked = False
    started = None
    for line in lines:
        event = json.loads(line)
        if event.get('cycle', 0) < cycle:
            continue
        require(event['cycle'] == cycle, ('missed cycle', cycle, event))
        if event['reason'] == 'check-finished':
            require(event['verdict'] == 'checks' and not event['proved'], event)
            checked = True
        if event['reason'] != 'proof-state':
            continue
        if event['state'] == 'proving':
            require(checked, ('proof before check', event))
            started = time.perf_counter()
        elif event['state'] == 'refused':
            # A failed launch can finish in the very tick that started it. No later answer will come.
            require(started is not None and event['verdict'] == 'refused' and event['goals'] > 0, event)
            return 'refused', ms(started)
        elif event['state'] == 'proved' and 'seconds' in event:
            require(started is not None, ('missing proving marker', event))
            return 'proved', ms(started)
    raise RuntimeError('watch closed without a proof result')


def fresh_proof(command, root, env, expected):
    """Time intervals between -v markers. Never execute a command from the log."""
    start = time.perf_counter()
    last, stage = start, 'setup'
    stages = []
    end = None
    with session(command, root, env, stderr=subprocess.STDOUT) as p, deadline('cargo rattle prove'):
        for line in p.stdout:
            if line.lstrip().startswith(b'Running `'):
                now = time.perf_counter()
                stages.append((stage, (now - last) * 1000))
                stage = line.partition(b' --crate-name ')[0].split()[-1].decode()
                if b' --tests ' in line:
                    stage += '(tests)'
                last = now
            if line.startswith(b'{'):
                event = json.loads(line)
                require(end is None, ('data after prove-finished', event))
                if event['reason'] == 'prove-finished':
                    end = event
        status = p.wait(timeout=10)
        stages.append((stage, ms(last)))
    require(end and end['verdict'] == expected and end['exit_status'] == status, (expected, status, end))
    require((status == 0) == (expected == 'proved') and (status == 0 or end['goals'] > 0), end)
    require(len(stages) > 1 and (expected != 'proved' or stage == 'verdict'), ('missing step markers', stages))
    return ms(start), stages


def rattle_attempts(kit, root, env):
    cargo = kit / 'cargo-rattle'
    start = time.perf_counter()
    subprocess.run([cargo, 'prove', '--check-kit'], cwd=root, env=env, check=True, timeout=300)
    print(f'Rattle: checking the kit alone {ms(start):.2f} ms', flush=True)
    subprocess.run([cargo, 'new', 'tiny', '--no-agents'], cwd=root, env=env, check=True, timeout=60)
    project = root / 'tiny'
    file = project / 'src/main.rt'
    args = ['--message-format', 'json', '-j', '2']
    cases = [('first', 'x + x', 'proved'), ('wrong body', 'x', 'refused'), ('repair', 'x + x', 'proved')]
    file.write_text(PROGRAM % cases[0][1], encoding='utf-8')
    live = []
    with session([cargo, 'watch', '--prove', '--prove-after', '0', *args], project, env) as p:
        for cycle, (case, body, expected) in enumerate(cases, 1):
            if cycle > 1:
                file.write_text(PROGRAM % body, encoding='utf-8')
            with deadline(f'cargo rattle watch cycle {cycle}'):
                result, elapsed = watch(p.stdout, cycle)
            require(result == expected, (case, result, expected))
            live.append(result)
            print(f'watch  {case:12} {elapsed:9.2f} ms  {result}', flush=True)
    # No watch process, kept proof, or target folder participates in the final check.
    for i, ((case, body, _), result) in enumerate(zip(cases, live)):
        file.write_text(PROGRAM % body, encoding='utf-8')
        command = [cargo, 'prove', '--no-cache', '--no-unfold', '-v', '--target-dir', root / f'cold{i}', *args]
        elapsed, stages = fresh_proof(command, project, env, result)
        print(f'fresh  {case:12} {elapsed:9.2f} ms  {result}', ' '.join(f'{k}={v:.2f}' for k, v in stages), flush=True)


def main():
    import resource  # Linux release; the comparison tests also run on Windows.
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kit', type=Path, help='unpacked Linux release')
    parser.add_argument('--antt-only', action='store_true', help='skip the watch and program checks')
    parser.add_argument('--repeats', type=int, default=3, help='unchanged saves after opening the document')
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error('--repeats must be positive')
    kit = args.kit.resolve()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        env = {'HOME': str(root), 'PATH': os.defpath, 'LANG': 'C.UTF-8', 'RATTLE_COMPILER': str(kit)}
        programs = ['antt'] if args.antt_only else ['antt', 'rattle', 'cargo-rattle']
        for program in programs:
            start = time.perf_counter()
            version = subprocess.check_output([kit / program, '--version'], env=env, cwd=root, timeout=60)
            print(f'{version.decode().strip()}  (--version {ms(start):.2f} ms)')
        antt_attempts(kit / 'antt', kit / 'lib', root / 'demo', env, args.repeats)
        if not args.antt_only:
            rattle_attempts(kit, root, env)
        print('Largest child peak RSS (KiB):', resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)


if __name__ == '__main__':
    main()
