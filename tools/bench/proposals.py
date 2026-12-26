#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Try proof terms from a user's model against the same Rattle obligations (#446).

An experiment for self-contained packages, not a way to write to a checkout.
The adapter is a trusted program; only its reply is untrusted. See README.md.
"""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROOF = 'proofs/Lib.antt'
HEADER = 'from RattleGenerated.Prelude use ThisTarget\nmod proofs ⦃this_target : ThisTarget⦄ where\n'
DEFAULT = re.compile(r'^pub (?:from [\w.]+ use auto as default_tactic|ruleset default_tactic = \([^\n()]*\))$',
                     re.MULTILINE)
NAME = re.compile(r'[a-zA-Z_][a-zA-Z_0-9!-]*')


def require(condition, why):
    if not condition:
        raise ValueError(why)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), 'duplicate JSON key')
    return obj


def term_of(patch):
    """The entire edit surface is one expression, never a path or a declaration."""
    require(isinstance(patch, dict) and list(patch) == [PROOF], f'give just {PROOF}')
    term = patch[PROOF]
    require(isinstance(term, str) and 0 < len(term) <= 512 and term.strip() == term,
            'expected one proof term (1 to 512 characters)')
    # No newlines, comments, holes, quotes, binders for new declarations or layout changes.
    require(re.fullmatch(r'[\w.,() -]+', term) and '--' not in term and not re.search(
        r'\b(_|axiom|unproved|sorry|admit|postulate|mod|pub|where|use|from|ruleset)\b', term),
        'expected a term, not a declaration, hole or comment')
    depth = 0
    for c in term:
        depth += (c == '(') - (c == ')')
        require(depth >= 0, 'unbalanced term')
    require(depth == 0, 'unbalanced term')
    return term


def snapshot(root):
    """Freeze only the package inputs. Never inherit a target, a cache or a dependency outside the copy."""
    files = {}
    for name in ('Rattle.json', 'src', 'specs', 'lemmas', 'proofs'):
        top = root / name
        for path in [top, *sorted(top.rglob('*'))]:
            require(not path.is_symlink(), f'linked input: {path}')
            if path.is_dir() or not path.exists():
                continue
            require(path.is_file(), f'not a regular input: {path}')
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    require('Rattle.json' in files, f'{root}: missing Rattle.json')
    manifest = json.loads(files['Rattle.json'], object_pairs_hook=unique)
    crates = manifest.get('crates', {})
    require(set(manifest) <= {'name', 'version', 'crates'} and len(crates) == 1 and
            next(iter(crates.values())) == {'path': '.', 'deps': ['std']},
            'expected one root crate with only std')
    require(PROOF in files, f'missing {PROOF}')
    return files


def identity(files):
    h = hashlib.sha256()
    for name, data in sorted(files.items()):
        h.update(name.encode() + b'\0' + hashlib.sha256(data).digest())
    return h.hexdigest()


def reviewed(packages, expected):
    """Bind a human review to the exact inputs before asking any model."""
    inputs = [(root, snapshot(root)) for root in packages]
    digests = [identity(files) for _, files in inputs]
    require(len(set(digests)) == len(inputs), 'duplicate test package')
    revision = hashlib.sha256(''.join(digests).encode()).hexdigest()
    if not expected:
        for root, files in inputs:
            print(f'{root}: {", ".join(files)}', file=sys.stderr)
        raise ValueError('review the contracts, specs and assumptions first. Are the preconditions possible? '
                         'Which wrong results still pass? No model called. After review add --reviewed ' + revision)
    require(expected == revision, 'package inputs changed since review; review them again')
    return inputs


def report(data, status):
    lines = [json.loads(line, object_pairs_hook=unique) for line in data.splitlines()]
    require(lines and all(row.get('version') == 1 for row in lines), 'missing or unknown prove stream')
    end = lines.pop()
    require(end['reason'] == 'prove-finished' and end['exit_status'] == status and
            all(row['reason'] in ('error', 'goal') for row in lines), 'incomplete prove stream')
    goals = [row for row in lines if row['reason'] == 'goal']
    errors = [row for row in lines if row['reason'] == 'error']
    require((end['goals'], end['errors']) == (len(goals), len(errors)), 'inconsistent prove counts')
    errors = [row for row in errors if row['severity'] != 'warning']
    if end['verdict'] == 'proved':
        require(status == 0 and not goals and not errors and not end.get('assumed') and
                not end.get('assumed_may_lack'), 'not a clean proof')
    else:
        require(end['verdict'] == 'refused' and status == 101 and (errors or goals), end)
    return goals, errors


def prove(kit, files, proof):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / 'package'
        for name, data in files.items():
            dest = root / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(proof.encode() if name == PROOF else data)
        cmd = [kit / 'cargo-rattle', 'prove', '--offline', '--no-cache', '--no-unfold',
               '--message-format', 'json', '-j', '2']
        env = {'HOME': tmp, 'PATH': os.defpath, 'LANG': 'C.UTF-8', 'RATTLE_COMPILER': str(kit)}
        done = subprocess.run(cmd, cwd=root, env=env, stdout=subprocess.PIPE, timeout=300, check=False)
        return report(done.stdout, done.returncode)


def task(files, goal):
    """Use the compiler's declaration position, not a search for a function with the same name."""
    name = goal['declaration'] + '-' + goal['name']
    require(NAME.fullmatch(name) and '--' not in name and NAME.fullmatch(goal['crate']), name)
    rows = files[goal['file']].decode().splitlines()
    start = goal['declaration_at']['line'] - 1
    require(0 <= start < len(rows) and 'fn ' in rows[start], f'no function at {start + 1}')
    indent = rows[start][:len(rows[start]) - len(rows[start].lstrip())]
    stop = rows.index(indent + '}', start + 1)
    given = {key: goal[key] for key in ('crate', 'name', 'declaration', 'message', 'facts', 'notes', 'broken_by')}
    given['function'] = '\n'.join(rows[start:stop + 1])
    given['answer'] = name + ' known = '
    given['imports'] = ['from std.Path use refl', *[s for s in files[PROOF].decode().splitlines()
                                                  if s.startswith('from ')]]
    given['specs'] = {path: data.decode() for path, data in files.items() if path.startswith('specs/')}
    return name, given


def examples(paths):
    """Only complete one-line examples. A subsequent indented line may still belong to a proof."""
    bank = {}
    for path in paths:
        lines = path.read_text(encoding='utf-8').splitlines()
        for i, line in enumerate(lines):
            name, sep, term = line.partition(' known = ')
            if not sep or not NAME.fullmatch(name) or (i + 1 < len(lines) and lines[i + 1].startswith(' ')):
                continue
            first = i - 1 if i and lines[i - 1].startswith('unfolding ') else i
            if not first or name + '-goal' not in lines[first - 1]:
                continue
            if re.fullmatch(r'(?:grind(?:_qf)?|omega|refl)(?: \(known\.[\w.-]+\))?', term):
                bank[name] = '\n'.join(lines[first:i + 1])
    return bank


def similar(name, bank):
    words = set(name.split('-'))
    matches = sorted(bank, key=lambda other: (-len(words.intersection(other.split('-'))), other))
    return [bank[other] for other in matches if other != name][:3]


def page(original, crate, answers):
    """Only the right side comes from the model. The checker must type it against the generated goal."""
    imports = f'from Rattle.{crate}.crate.needs use ' + ', '.join(k + '-goal' for k in answers)
    lines = [*HEADER.splitlines(), imports, 'from std.Path use refl', *original.splitlines()]
    places = {}
    for name, term in answers.items():
        lines.append(f'pub {name} {{𝓁}} : {name}-goal {{𝓁}}')
        lines.append(f'{name} known = {term}')
        places[len(lines)] = name
    return '\n'.join(lines) + '\n', places


def refusals(errors, places):
    """Only blame the term if the checker points to its line, never to an import or a declaration."""
    refused = {}
    for error in errors:
        require(error['file'] == PROOF and error['line'] in places, error['message'])
        refused[places[error['line']]] = error['message']
    return refused


def check_batch(kit, files, crate, answers):
    """Reprove the survivors. Absence of an error from a failed run is never a success."""
    left, rejected = answers.copy(), {}
    while left:
        text, places = page(files[PROOF].decode(), crate, left)
        goals, errors = prove(kit, files, text)
        if not goals and not errors:
            break
        if goals:
            raise ValueError(f"unexpected open goal: {goals[0]['name']}")
        for name, message in refusals(errors, places).items():
            rejected[name] = message
            del left[name]
    return rejected


def ask(command, question):
    data = json.dumps(question, ensure_ascii=False).encode()
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        answer = subprocess.run(command, input=data, stdout=subprocess.PIPE, cwd=tmp, timeout=120, check=True).stdout
    cost = {'seconds': round(time.monotonic() - start, 4), 'input_bytes': len(data), 'output_bytes': len(answer)}
    try:
        require(len(answer) <= 4096, 'response too long')
        term = term_of(json.loads(answer.decode(), object_pairs_hook=unique))
    except ValueError as why:
        return None, str(why), cost
    return term, None, cost


def attempt(kit, files, tasks, model, bank, tries):
    pending = dict.fromkeys(tasks)
    results = {key: [] for key in tasks}
    for _ in range(tries):
        answers = {}
        for name, feedback in pending.items():
            question = dict(tasks[name], examples=similar(name, bank), previous=feedback)
            term, why, cost = ask(model, question)
            results[name].append(dict(cost, term=term, refused=why))
            if term:
                answers[name] = term
        if answers:
            rejected = check_batch(kit, files, next(iter(tasks.values()))['crate'], answers)
            for name, message in rejected.items():
                results[name][-1]['refused'] = message
        pending = {name: results[name][-1] for name in pending if results[name][-1]['refused'] is not None}
        if not pending:
            break
    return results


def study(args):
    bank = examples(args.example)
    require(bank, 'no one-line proof examples')
    for path in args.example:
        require(all(not path.resolve().is_relative_to(root.resolve()) for root in args.packages),
                f'{path}: example in test package')
    remaining = args.limit
    for root, files in reviewed(args.packages, args.reviewed):
        original = files[PROOF].decode()
        digest = identity(files)
        opened, count = DEFAULT.subn('', original)
        require(count == 1 and 'mod proofs' not in original, f'{root}: expected a top-level default tactic')
        require(prove(args.kit, files, original) == ([], []), f'{root}: baseline did not prove')
        goals, errors = prove(args.kit, files, opened)
        require(goals and not errors and all(g['status'] == 'open' for g in goals),
                f'{root}: expected open goals only: {errors[:1]}')
        tasks = {}
        for goal in goals:
            if goal['declaration'] == 'main':
                continue
            name, question = task(files, goal)
            require(name not in tasks, f'ambiguous answer: {name}')
            tasks[name] = question
            if len(tasks) == remaining:
                break
        require(tasks, f'{root}: no non-main goals')
        for label, model in args.model:
            for use_examples in (False, True):
                start = time.monotonic()
                results = attempt(args.kit, files, tasks, model, bank if use_examples else {}, args.tries)
                require(files == snapshot(root), f'{root} changed during the experiment')
                closed = sum(rows[-1]['refused'] is None for rows in results.values())
                print(json.dumps({'package': root.name, 'snapshot': digest, 'model': label,
                                  'examples': use_examples, 'goals': len(tasks), 'closed': closed,
                                  'seconds': round(time.monotonic() - start, 3), 'attempts': results}), flush=True)
        remaining -= len(tasks)
        if not remaining:
            break
    require(remaining == 0, f'not enough goals: {remaining} missing')


def adapter(value):
    label, _, command = value.partition('=')
    argv = shlex.split(command)
    if not label or not argv:
        raise ValueError('expected NAME=COMMAND')
    return label, argv


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kit', required=True, type=Path, help='unpacked Linux release')
    parser.add_argument('--model', action='append', required=True, type=adapter, metavar='NAME=COMMAND',
                        help='trusted adapter command (absolute paths, no shell)')
    parser.add_argument('--example', action='append', required=True, type=Path, help='held-out proof file')
    parser.add_argument('--reviewed', metavar='SHA256', help='pin the reviewed inputs (omit to list and stop)')
    parser.add_argument('--tries', type=int, default=1)
    parser.add_argument('--limit', type=int, default=100)
    parser.add_argument('packages', type=Path, nargs='+')
    args = parser.parse_args()
    args.kit = args.kit.resolve()
    if min(args.limit, args.tries) < 1 or len(dict(args.model)) != len(args.model):
        parser.error('give a positive limit, positive tries and distinct model names')
    try:
        study(args)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'experiment stopped: {error}\n')


if __name__ == '__main__':
    main()
