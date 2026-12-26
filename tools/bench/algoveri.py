#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Run AlgoVeri on Linux. See tools/bench/README.md for isolation, scoring and the control."""
import argparse
import hashlib
import json
import os
import subprocess
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from algoveri_tasks import DESCRIPTIONS, answer, corpus, package, question
from proposals import HEADER, identity, report, require, unique


def isolated():
    return ['bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib64', '/lib64', '--dev', '/dev', '--proc', '/proc', '--dir', '/tmp',
            '--setenv', 'PATH', os.defpath, '--setenv', 'HOME', '/tmp', '--setenv', 'LANG', 'C.UTF-8']


def prove(kit, files):
    # No compiler process sees the checkout, previous answers, model directory or network.
    with tempfile.TemporaryDirectory() as tmp:
        for path, source in files.items():
            dest = Path(tmp) / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(source, encoding='utf-8')
        cmd = [*isolated(), '--ro-bind', kit, '/kit', '--setenv', 'RATTLE_COMPILER', '/kit',
               '--bind', tmp, '/work', '--chdir', '/work', '/kit/cargo-rattle', 'prove', '--offline',
               '--no-cache', '--no-unfold', '-j', '2', '--message-format', 'json']
        done = subprocess.run(cmd, capture_output=True, timeout=300, check=False)
        if not done.stdout:
            raise RuntimeError(done.stderr.decode(errors='replace')[-1500:] or 'missing prove stream')
        return report(done.stdout, done.returncode)


def grind(kit, files, name):
    """Use explicit answers. The compiler's default_tactic also tries grind_qf and isn't this control."""
    proof = f'{name}/proofs/Lib.antt'
    bare = {**files, proof: ''}
    goals, errors = prove(kit, bare)
    if errors or not goals:
        return goals, errors
    require(all(g['crate'] == name and g['status'] == 'open' for g in goals), 'unexpected control goals')
    # The compiler prints a pasteable answer for the first goal of each declaration.
    params = {}
    for goal in goals:
        for paste in goal['paste']:
            if paste['purpose'] == 'answer':
                lhs = paste['text'].splitlines()[-1].split(' = ', 1)[0]
                require(lhs.endswith(' known'), f'unexpected binder: {lhs}')
                params[goal['declaration']] = lhs.split(' ', 1)[1]
    names = [g['declaration'] + '-' + g['name'] for g in goals]
    require(len(set(names)) == len(names), 'duplicate control goals')
    lines = [*HEADER.split('\n'), f'from Rattle.{name}.crate.needs use ' + ', '.join(n + '-goal' for n in names)]
    for key, goal in zip(names, goals, strict=True):
        lines.append(f'pub {key} {{𝓁}} : {key}-goal {{𝓁}}')
        lines.append(f"{key} {params[goal['declaration']]} = grind")
    remaining, refused = prove(kit, {**files, proof: '\n'.join(lines) + '\n'})
    for error in refused:
        line = error['line']
        require(error['file'] == proof and line and 1 <= line <= len(lines) and lines[line - 1].endswith(' = grind'),
                f"control failed outside an answer: {error['message']}")
    return remaining, refused


def feedback(name, goals, errors):
    if not goals and not errors:
        return 'proved', ''
    for row in [*errors, *goals]:
        require(row['crate'] == name, f"failure outside the task: {row['message']}")
    if errors:
        first = errors[0]
        path = first['file'] or ''
        message = first['message']
        if 'needs a size' in message or 'has to end' in message:
            reason = 'termination'
        elif '/proofs/' in '/' + path:
            reason = 'proof file'
        elif '/src/' in '/' + path:
            reason = 'source'
        else:
            raise ValueError('unattributed failure: ' + first['message'])
        return reason, '\n'.join(e['rendered'] for e in errors)[:12000]
    key = goals[0]['name']
    reason = ('loop' if key.startswith('loop-') else 'postcondition' if key.startswith('returns')
              else 'safety' if key.startswith(('overflow_', 'in_bounds', 'cast-', 'nonzero')) else 'other obligation')
    # Repeated invariant templates and long fact lists can push even the names of later goals out
    # of the context. List the goals first and keep facts in their own scope.
    details = ['Open: ' + ', '.join(f"{g['declaration']}-{g['name']}" for g in goals)]
    details.extend(dict.fromkeys(p['text'] for g in goals for p in g['paste']
                                 if p['purpose'] in ('invariants', 'answer')))
    size = sum(map(len, details))
    for goal in goals:
        if size >= 12000:
            break
        facts = [f"{f['name']}: {f['text']}" for f in goal['facts']]
        group = '\n'.join([f"{goal['declaration']}-{goal['name']}: {goal['message']}", *facts, *goal['notes']])
        details.append(group)
        size += len(group)
    return reason, '\n'.join(details)[:12000]


def completion(args, prompt):
    if args.local:
        cmd = [*isolated(), '--ro-bind', args.local.resolve(), '/model', '--chdir', '/tmp', '/model/run']
    else:
        # A trusted transport, NOT model-generated commands. No language tools in the model session.
        cmd = [Path(__file__).with_name('algoveri_chat.py').resolve(), args.transport, args.model]
    with tempfile.TemporaryDirectory() as tmp:
        raw = subprocess.check_output(cmd, cwd=tmp, input=prompt.encode(), timeout=600)
    response = json.loads(raw, object_pairs_hook=unique)
    require(response['model'] == args.model, 'unexpected model')
    require(isinstance(response['answer'], str), 'missing completion text')
    for key in ('input_tokens', 'output_tokens'):
        require(type(response[key]) is int and response[key] >= 0, f'missing {key}')
    return response


def trial(args, crates, name, description, log):
    files = package(crates, name, args.grind)
    base = identity({k: v.encode() for k, v in files.items()})
    prompt = '' if args.grind else question(files, name, description)
    for turn in range(1, 2 if args.grind else args.rounds + 1):
        entry = {'task': name, 'round': turn, 'snapshot': base, 'input_tokens': 0, 'output_tokens': 0}
        start = time.monotonic()
        if args.grind:
            reason, message = feedback(name, *grind(args.kit, files, name))
        else:
            result = completion(args, prompt)
            entry.update(input_tokens=result['input_tokens'], output_tokens=result['output_tokens'],
                         model_seconds=round(time.monotonic() - start, 3), answer=result['answer'],
                         prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest())
            try:
                submitted = answer(files, name, result['answer'])
            except ValueError as exc:
                reason, message = 'response format or edit policy', str(exc)
            else:
                try:
                    reason, message = feedback(name, *prove(args.kit, submitted))
                except subprocess.TimeoutExpired as exc:
                    reason, message = 'proof timeout', f'Checking this answer exceeded {exc.timeout} seconds.'
            if reason != 'proved':
                prompt += f"\n\nAttempt {turn}:\n{result['answer']}\n\nChecker:\n{message}\nSend a complete revision."
        entry.update(result=reason, feedback=message, seconds=round(time.monotonic() - start, 3))
        print(json.dumps(entry, ensure_ascii=False), file=log, flush=True)
        if reason == 'proved':
            break
    return reason


def summary(folder, names):
    totals = Counter()
    failed = Counter()
    for name in names:
        rows = [json.loads(s) for s in (folder / f'{name}.jsonl').read_text(encoding='utf-8').splitlines()]
        totals['attempts'] += len(rows)
        for row in rows:
            for key in ('input_tokens', 'output_tokens', 'seconds'):
                totals[key] += row[key]
        if rows[-1]['result'] == 'proved':
            totals['proved'] += 1
            totals['first_try'] += len(rows) == 1
        else:
            failed[rows[-1]['result']] += 1
    return {'tasks': len(names), 'proved': totals['proved'], 'first_try': totals['first_try'],
            'attempts': totals['attempts'], 'input_tokens': totals['input_tokens'], 'output_tokens': totals['output_tokens'],
            'task_seconds': round(totals['seconds'], 3), 'top_failures': failed.most_common(5)}


def run(args):
    crates, names, descriptions = corpus(args.data)
    if args.tasks:
        require(len(set(args.tasks)) == len(args.tasks) and set(args.tasks) <= set(names), 'unknown or duplicate task')
        names = args.tasks
    start = time.monotonic()
    args.out.mkdir(mode=0o700)
    metadata = {'kit': (args.kit / 'VERSION').read_text().splitlines()[:2], 'tasks': names,
                'mode': args.transport or ('grind' if args.grind else 'offline'), 'model': args.model,
                'rounds': 1 if args.grind else args.rounds, 'jobs': args.jobs}
    if not args.grind:
        metadata['descriptions_sha256'] = DESCRIPTIONS
    if args.transport:
        metadata['reasoning_effort'] = 'high'
    (args.out / 'run.json').write_text(json.dumps(metadata, indent=2) + '\n')

    def one(name):
        with (args.out / f'{name}.jsonl').open('x', encoding='utf-8') as log:
            result = trial(args, crates, name, descriptions.get(name), log)
        print(name, result, flush=True)

    with ThreadPoolExecutor(args.jobs) as pool:
        jobs = [pool.submit(one, n) for n in names]
        try:
            for job in as_completed(jobs):
                job.result()
        finally:
            for job in jobs:
                job.cancel()
    report_card = summary(args.out, names)
    report_card['wall_seconds'] = round(time.monotonic() - start, 3)
    (args.out / 'summary.json').write_text(json.dumps(report_card, indent=2) + '\n')
    print(json.dumps(report_card))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True, help='new directory for the private attempt logs')
    arm = parser.add_mutually_exclusive_group(required=True)
    arm.add_argument('--grind', action='store_true', help='reference code, explicit grind, no model')
    arm.add_argument('--local', type=Path, help='offline bundle containing run and weights')
    arm.add_argument('--transport', choices=('omp', 'codex'), help='opt in to a hosted text-only model')
    parser.add_argument('--model')
    parser.add_argument('--data', type=Path, help='pinned upstream algoveri_data folder')
    parser.add_argument('--rounds', type=int, choices=range(1, 16), default=15)
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('tasks', nargs='*', help='default: all 77')
    args = parser.parse_args()
    if args.jobs < 1 or (not args.grind and not (args.model and args.data)):
        parser.error('positive --jobs required; model runs require --model and --data')
    if args.grind and (args.model or args.data):
        parser.error('no model inputs in a control run')
    try:
        run(args)
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f'no score: {error}\n')


if __name__ == '__main__':
    main()
